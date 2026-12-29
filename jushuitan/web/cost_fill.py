"""空成本价自动回填(只改本次导出的成本表, 不回写 ERP)。

规则:
* 组合商品: 读取商品资料里的组合明细(combineSkus), 每个子件按「子件成本价 × 数量 × per_unit」
  汇总; 子件本身也是组合/空成本时可递归计算, 带循环引用保护。
* 普通商品(含代发): 用商品资料里的供应商 ID 查询供应商报价(costPrice), 只有正数才采用。
* 仍然取不到时不写 0、不猜测: 成本价保持空白, 并在 cost_note 写明原因。
"""
from __future__ import annotations
import json
import math
from typing import Any, Callable, Dict, List, Optional, Tuple

COST_SOURCE_COLUMN = "cost_source"
COST_NOTE_COLUMN = "cost_note"
SOURCE_ERP = "ERP成本价"
SOURCE_COMBINE = "组合明细计算"
SOURCE_SUPPLIER = "供应商报价"
SOURCE_MISSING = "未取到成本价"
COMBINE_TYPES = ("combine", "组合商品", "组合装")


def cost_number(value: Any) -> Optional[float]:
    """把成本/数量转成有限浮点数; 空白、非数字、布尔值返回 None。"""
    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        number = float(value)
        return number if math.isfinite(number) else None
    text = str(value).strip().replace(",", "").replace("¥", "").replace("￥", "")
    if not text or text.endswith("%"):
        return None
    try:
        number = float(text)
    except (TypeError, ValueError):
        return None
    return number if math.isfinite(number) else None


def is_blank_cost(row: Dict[str, Any]) -> bool:
    """成本价为空或不是有效数字。0 是明确数值, 不当作空。"""
    return cost_number(row.get("cost_price")) is None


def is_combine_row(row: Dict[str, Any]) -> bool:
    kind = str(row.get("sku_type") or "").strip().lower()
    return kind in COMBINE_TYPES or "组合商品" in kind


def _sku_of(row: Dict[str, Any]) -> str:
    return str(row.get("sku_id") or row.get("i_id") or "").strip()


def _fmt(value: Any) -> str:
    text = "{:.4f}".format(float(value)).rstrip("0").rstrip(".")
    return text or "0"


def combine_components(payload: Any) -> List[Dict[str, Any]]:
    """从 GetEditOrCreateCombineSku 的返回里取组合明细, 统一成 {src_sku_id, qty, per_unit}。

    返回结构不对会抛 ValueError(由调用方记为未回填原因, 不中断整次抓取)。
    """
    data = payload
    if isinstance(data, dict) and "data" in data:
        data = data.get("data")
    if isinstance(data, str):
        try:
            data = json.loads(data)
        except ValueError:
            raise ValueError("组合明细返回格式不正确")
    if not isinstance(data, dict):
        raise ValueError("组合明细返回格式不正确")
    raw = data.get("combineSkus")
    if raw is None:
        raw = data.get("combine_skus")
    if raw is None:
        return []
    if not isinstance(raw, list):
        raise ValueError("组合明细不是列表")
    result: List[Dict[str, Any]] = []
    for item in raw:
        if not isinstance(item, dict):
            continue
        src = str(item.get("src_sku_id") or item.get("srcSkuId") or "").strip()
        qty = cost_number(item.get("qty"))
        per_unit_raw = item.get("per_unit", item.get("perUnit"))
        per_unit = 1.0 if per_unit_raw is None else cost_number(per_unit_raw)
        if not src:
            raise ValueError("组合明细缺少子件编码")
        if qty is None or qty <= 0:
            raise ValueError("组合子件 {} 的用量无效".format(src))
        if per_unit is None or per_unit <= 0:
            raise ValueError("组合子件 {} 的换算(per_unit)无效".format(src))
        result.append({"src_sku_id": src, "qty": qty, "per_unit": per_unit})
    return result


def fill_blank_costs(rows: List[Dict[str, Any]], get_combine: Optional[Callable[[str], Any]] = None,
                     get_supplier_price: Optional[Callable[[str, Any], Any]] = None,
                     supplier_ids: Optional[Dict[str, Any]] = None,
                     max_depth: int = 24) -> Dict[str, Any]:
    """就地回填空成本价并写入成本来源/成本说明, 返回统计报告。

    get_combine(sku_id) -> GetEditOrCreateCombineSku 的解析结果。
    get_supplier_price(sku_id, supplier_id) -> 供应商报价数值或原始响应字段值。
    回调抛出的异常只让该商品保持空白并写明原因, 不会中断整体。
    """
    supplier_ids = supplier_ids or {}
    outcomes: Dict[str, Tuple[Optional[float], str, str]] = {}
    stats = {"combine_calls": 0, "supplier_calls": 0}
    by_sku: Dict[str, Dict[str, Any]] = {}
    for row in rows:
        sku = _sku_of(row)
        if sku and sku not in by_sku:
            by_sku[sku] = row
        if not is_blank_cost(row) and not row.get(COST_SOURCE_COLUMN):
            row[COST_SOURCE_COLUMN] = SOURCE_ERP
    initial_blanks = [row for row in rows if is_blank_cost(row)]

    def resolve(sku: str, stack: Tuple[str, ...]) -> Tuple[Optional[float], str, str]:
        if sku in outcomes:
            return outcomes[sku]
        row = by_sku.get(sku)
        if row is None:
            return (None, SOURCE_MISSING, "成本表中没有子件 {} (可能已删除或未抓取)".format(sku))
        existing = cost_number(row.get("cost_price"))
        if existing is not None:
            return (existing, str(row.get(COST_SOURCE_COLUMN) or SOURCE_ERP), str(row.get(COST_NOTE_COLUMN) or ""))
        if sku in stack:
            return (None, SOURCE_MISSING, "组合明细循环引用: {}".format(" → ".join(stack + (sku,))))

        if not is_combine_row(row):
            sid = supplier_ids.get(sku)
            if sid in (None, ""):
                result: Tuple[Optional[float], str, str] = (None, SOURCE_MISSING, "普通商品未填写成本价, 且未设置供应商/代发报价")
            elif get_supplier_price is None:
                result = (None, SOURCE_MISSING, "未提供供应商报价查询")
            else:
                try:
                    stats["supplier_calls"] += 1
                    price = cost_number(get_supplier_price(sku, sid))
                except Exception as exc:  # 单个商品失败不影响其它商品
                    result = (None, SOURCE_MISSING, "供应商报价查询失败: {}".format(str(exc)[:160]))
                else:
                    if price is not None and price > 0:
                        note = "供应商报价(supplier_id={}): {}".format(sid, _fmt(price))
                        result = (round(price, 4), SOURCE_SUPPLIER, note)
                    else:
                        who = "「{}」".format(row.get("supplier_name")) if row.get("supplier_name") else "(supplier_id={})".format(sid)
                        result = (None, SOURCE_MISSING, "供应商{}未配置有效报价(报价为空或为 0)".format(who))
            outcomes[sku] = result
            return result

        if len(stack) >= max_depth:
            result = (None, SOURCE_MISSING, "组合明细嵌套超过 {} 层".format(max_depth))
            outcomes[sku] = result
            return result
        if get_combine is None:
            result = (None, SOURCE_MISSING, "未提供组合明细查询")
            outcomes[sku] = result
            return result
        stats["combine_calls"] += 1
        try:
            payload = get_combine(sku)
            components = combine_components(payload)
        except Exception as exc:
            result = (None, SOURCE_MISSING, "读取组合明细失败: {}".format(str(exc)[:160]))
            outcomes[sku] = result
            return result
        if not components:
            result = (None, SOURCE_MISSING, "组合明细为空, 无法计算成本")
            outcomes[sku] = result
            return result

        total = 0.0
        parts: List[str] = []
        missing: List[str] = []
        for comp in components:
            child = comp["src_sku_id"]
            child_value, _child_source, child_note = resolve(child, stack + (sku,))
            if child_value is None:
                missing.append("{}: {}".format(child, child_note))
                continue
            qty = comp["qty"]
            per_unit = comp["per_unit"]
            total += child_value * qty * per_unit
            part = "{} {}×{}".format(child, _fmt(child_value), _fmt(qty))
            if abs(per_unit - 1.0) > 1e-12:
                part += "×{}".format(_fmt(per_unit))
            parts.append(part)
        if missing:
            result = (None, SOURCE_MISSING, "子件缺成本: " + "; ".join(missing))
        else:
            total = round(total, 4)
            result = (total, SOURCE_COMBINE, " + ".join(parts) + " = " + _fmt(total))
        outcomes[sku] = result
        return result

    for row in initial_blanks:
        sku = _sku_of(row)
        if not sku:
            row[COST_SOURCE_COLUMN] = SOURCE_MISSING
            row[COST_NOTE_COLUMN] = "缺少商品编码, 无法查找成本"
            continue
        value, source, note = resolve(sku, ())
        if value is None:
            row[COST_SOURCE_COLUMN] = SOURCE_MISSING
            row[COST_NOTE_COLUMN] = note
        else:
            row["cost_price"] = value
            row[COST_SOURCE_COLUMN] = source
            row[COST_NOTE_COLUMN] = note

    items: List[Dict[str, Any]] = []
    filled = 0
    for row in initial_blanks:
        value = cost_number(row.get("cost_price"))
        ok = value is not None
        if ok:
            filled += 1
        items.append({
            "sku_id": _sku_of(row),
            "name": str(row.get("name") or ""),
            "sku_type": str(row.get("sku_type") or ""),
            "status": "filled" if ok else "unresolved",
            "value": value,
            "source": str(row.get(COST_SOURCE_COLUMN) or ""),
            "note": str(row.get(COST_NOTE_COLUMN) or ""),
        })
    return {
        "blanks": len(initial_blanks),
        "filled": filled,
        "unresolved": len(initial_blanks) - filled,
        "items": items,
        "combine_calls": stats["combine_calls"],
        "supplier_calls": stats["supplier_calls"],
    }
