# -*- coding: utf-8 -*-
"""成本/利润/利润率派生字段: 按参考利润表的口径, 收入 - 货物成本 = 利润, 利润率 = 利润 / 收入.

数据来源:
  * 收入: 行内 实付金额 / 应付金额 / 实际支付金额 / 商品总金额 / 总销售额 / 当日全商品总销售额 ... (逐行取第一个有值的)
  * 成本: 行内 成本合计 / 当日总成本 / 商品成本 / 成本 等已有数值列; 没有时用 商品明细 items 的 数量 x 商品成本价
          (成本价来自 Daily IO 里的「商品成本价」表, 按 商品编码/款式编码/商品名称 匹配)
  * 缺成本价的订单: 成本/利润/利润率 一律留空, 不用 0 充数(否则利润虚高)
  * 取消/作废状态的订单: 不参与成本/利润计算, 三项留空
"""
from __future__ import annotations

import json
import re
from typing import Any, Dict, List, Optional, Tuple

from .common import RATE_COLUMN_NAMES, cell_text, to_number

COST_COLUMN = "成本"
PROFIT_COLUMN = "利润"
MARGIN_COLUMN = "利润率"
PROFIT_COLUMNS = (COST_COLUMN, PROFIT_COLUMN, MARGIN_COLUMN)

STATUS_KEYS = ("状态", "订单状态", "status", "src_status")
ITEMS_KEYS = ("商品明细", "items", "item_list", "items_list", "order_items", "details", "明细")
SKU_KEYS = ("商品编码", "sku_id", "sku_code", "商家编码", "商家SKU", "sku", "货号")
IID_KEYS = ("款式编码", "i_id", "style_code", "款号", "商品款号")
NAME_KEYS = ("商品名称", "name", "sku_name", "i_name", "商品名")
COST_PRICE_KEYS = ("成本价", "cost_price", "平均成本价", "avg_cost_price", "平均成本", "avg_cost",
                   "单位成本", "unit_cost", "成本单价")
ITEM_COST_KEYS = ("成本价", "cost_price", "平均成本价", "avg_cost", "unit_cost", "单位成本", "cost")
QTY_KEYS = ("数量", "qty", "quantity", "商品数量", "销售数量", "num")
REVENUE_KEYS = ("实付金额", "应付金额", "实际支付金额", "商品总金额", "总销售额",
                "当日全商品总销售额", "销售额", "金额", "paid_amount", "pay_amount",
                "actual_paid_amount", "amount", "total_amount")
DIRECT_COST_KEYS = ("成本合计", "当日总成本", "商品成本", "成本", "cost_total", "total_cost", "cost")
PROFIT_KEYS = ("利润", "当日利润", "profit")
MARGIN_KEYS = ("利润率", "毛利率", "净利润率", "经营利润率", "margin", "profit_rate")

CANCEL_RE = re.compile(r"cancel|取消|作废|关闭", re.I)


def _pick_column(columns: List[str], names: Tuple[str, ...]) -> Optional[str]:
    lowered = {str(c).lower(): c for c in columns}
    for name in names:
        if name in columns:
            return name
        col = lowered.get(name.lower())
        if col:
            return col
    return None


def _pick_columns(columns: List[str], names: Tuple[str, ...]) -> List[str]:
    lowered = {str(c).lower(): c for c in columns}
    out: List[str] = []
    for name in names:
        col = lowered.get(name.lower())
        if col and col not in out:
            out.append(col)
    return out


def parse_items(value: Any) -> Optional[List[Dict[str, Any]]]:
    """商品明细列: 可能是 list/dict, 也可能是 JSON 字符串."""
    if isinstance(value, list):
        return [x for x in value if isinstance(x, dict)]
    if isinstance(value, dict):
        return [value]
    if not isinstance(value, str):
        return None
    text = value.strip()
    if not text or text[0] not in "[{":
        return None
    try:
        data = json.loads(text)
    except ValueError:
        return None
    if isinstance(data, dict):
        data = [data]
    if isinstance(data, list):
        return [x for x in data if isinstance(x, dict)]
    return None


def revenue_columns(columns: List[str]) -> List[str]:
    return _pick_columns(columns, REVENUE_KEYS)


def row_revenue(row: Dict[str, Any], rev_cols: List[str]) -> Optional[float]:
    for col in rev_cols:
        value = to_number(row.get(col))
        if value is not None:
            return value
    return None


def build_cost_lookup(columns: List[str], rows: List[Dict[str, Any]]) -> Optional[Dict[str, Any]]:
    """商品成本表 -> {'by_sku','by_iid','by_name','rows'}; 没有成本价列返回 None."""
    cost_col = _pick_column(columns, COST_PRICE_KEYS)
    if not cost_col:
        return None
    sku_cols = _pick_columns(columns, SKU_KEYS)
    iid_cols = _pick_columns(columns, IID_KEYS)
    name_cols = _pick_columns(columns, NAME_KEYS)
    lookup: Dict[str, Any] = {"by_sku": {}, "by_iid": {}, "by_name": {}, "rows": 0}
    for row in rows:
        cost = to_number(row.get(cost_col))
        if cost is None or cost < 0:
            continue
        lookup["rows"] += 1
        for col in sku_cols:
            key = cell_text(row.get(col)).strip()
            if key:
                lookup["by_sku"][key] = cost
        for col in iid_cols:
            key = cell_text(row.get(col)).strip()
            if key:
                lookup["by_iid"][key] = cost
        for col in name_cols:
            key = cell_text(row.get(col)).strip()
            if key:
                lookup["by_name"][key] = cost
    if lookup["rows"] == 0:
        return None
    return lookup


def merge_lookups(into: Dict[str, Any], other: Dict[str, Any]) -> None:
    for key in ("by_sku", "by_iid", "by_name"):
        into[key].update(other.get(key) or {})
    into["rows"] = into.get("rows", 0) + other.get("rows", 0)


def _lookup_in(mapping: Dict[str, Any], item: Dict[str, Any], keys: Tuple[str, ...]) -> Optional[float]:
    for key in keys:
        value = item.get(key)
        if value is None:
            continue
        text = cell_text(value).strip()
        if text and text in mapping:
            return mapping[text]
    return None


def item_cost(item: Dict[str, Any], lookup: Optional[Dict[str, Any]]) -> Optional[float]:
    cost = None
    if isinstance(item, dict):
        col = _pick_column(list(item.keys()), ITEM_COST_KEYS)
        if col:
            cost = to_number(item.get(col))
            if cost is not None and cost >= 0:
                return cost
    if not lookup:
        return None
    for mapping_key, keys in (("by_sku", SKU_KEYS), ("by_iid", IID_KEYS), ("by_name", NAME_KEYS)):
        mapping = lookup.get(mapping_key) or {}
        if not mapping:
            continue
        val = _lookup_in(mapping, item, keys)
        if val is not None:
            return val
    return None


def _usable_direct_cost_cols(columns: List[str], rows: List[Dict[str, Any]]) -> List[str]:
    """行内已有的成本列: 整列全为 0 的列(如订单里的「商品成本」)视为未填, 不当作 0 成本."""
    out: List[str] = []
    sample = rows[:5000]
    for col in _pick_columns(columns, DIRECT_COST_KEYS):
        if col in (PROFIT_COLUMN, MARGIN_COLUMN):
            continue
        values = []
        for row in sample:
            value = to_number(row.get(col))
            if value is not None:
                values.append(value)
        if not values:
            continue
        if all(abs(v) < 1e-12 for v in values):
            continue
        out.append(col)
    return out


def _item_qty(item: Dict[str, Any]) -> float:
    col = _pick_column(list(item.keys()), QTY_KEYS)
    qty = to_number(item.get(col)) if col else None
    return qty if qty is not None else 1.0


def enrich_dataset(columns: List[str], rows: List[Dict[str, Any]],
                   lookup: Optional[Dict[str, Any]]) -> Tuple[List[str], List[Dict[str, Any]], Dict[str, Any]]:
    """给数据集追加/填充 成本/利润/利润率 三列, 返回 (columns, rows, info). 原始数据会被就地扩展."""
    columns = list(columns)
    info: Dict[str, Any] = {
        "available": False, "reason": "", "message": "",
        "cost_price_rows": (lookup or {}).get("rows", 0),
        "direct_cost_columns": [], "revenue_columns": [],
        "rows": len(rows), "cost_rows": 0, "profit_rows": 0, "margin_rows": 0,
        "missing_cost_rows": 0, "columns_added": [],
    }
    rev_cols = revenue_columns(columns)
    info["revenue_columns"] = rev_cols
    if not rev_cols:
        info["reason"] = "missing_revenue"
        info["message"] = "当前数据没有销售额/实付金额列, 无法计算成本/利润/利润率。"
        return columns, rows, info
    items_col = _pick_column(columns, ITEMS_KEYS)
    direct_cols = _usable_direct_cost_cols(columns, rows)
    info["direct_cost_columns"] = direct_cols
    existing_profit_cols = _pick_columns(columns, PROFIT_KEYS)
    status_col = _pick_column(columns, STATUS_KEYS)

    # 已有「利润」列(例如销售日报/合并源)就复用该列(只为空值补算), 否则新增「利润」;
    # 「利润率」固定用这个名字(不顶替销售日报里的「毛利率」列, 两者口径不同)
    profit_col = existing_profit_cols[0] if existing_profit_cols else PROFIT_COLUMN
    margin_col = MARGIN_COLUMN
    cost_col = COST_COLUMN if COST_COLUMN in columns else None
    need_cost = cost_col is None
    need_profit = PROFIT_COLUMN not in columns and profit_col == PROFIT_COLUMN
    need_margin = MARGIN_COLUMN not in columns

    computed: List[Tuple[Dict[str, Any], Optional[float], Optional[float], Optional[float], bool]] = []
    for row in rows:
        status = cell_text(row.get(status_col)).strip() if status_col else ""
        if status and CANCEL_RE.search(status):
            computed.append((row, None, None, None, True))
            continue
        cost: Optional[float] = None
        source = ""
        for col in direct_cols:
            value = to_number(row.get(col))
            if value is not None:
                cost = value
                source = "direct"
                break
        if cost is None and items_col is not None:
            items = parse_items(row.get(items_col))
            if items:
                total = 0.0
                ok = True
                for item in items:
                    c = item_cost(item, lookup)
                    if c is None:
                        ok = False
                        break
                    total += _item_qty(item) * c
                if ok:
                    cost = total
                    source = "items"
        revenue = row_revenue(row, rev_cols)
        profit: Optional[float] = None
        margin: Optional[float] = None
        if cost is not None and revenue is not None:
            profit = round(revenue - cost, 2)
            cost = round(cost, 2)
            if revenue:
                margin = round(profit / revenue, 6)
        elif cost is not None:
            cost = round(cost, 2)
        # 已有利润列: 保留原值, 仅当为空且能算出来时补上
        existing_p = None
        pcol = _pick_column(list(row.keys()), existing_profit_cols) if existing_profit_cols else None
        if pcol:
            existing_p = to_number(row.get(pcol))
        if existing_p is not None:
            profit = existing_p
            if margin is None and revenue:
                margin = round(profit / revenue, 6)
        computed.append((row, cost, profit, margin, False))

    any_cost = any(c is not None for _, c, _, _, _ in computed)
    any_profit = any(p is not None for _, _, p, _, _ in computed)
    any_margin = any(m is not None for _, _, _, m, _ in computed)
    if not (any_cost or any_profit or any_margin):
        if lookup and lookup.get("rows"):
            info["reason"] = "no_match"
            info["message"] = ("已找到商品成本价表({} 条), 但订单商品都没匹配上(按商品编码/款式编码/商品名称)。"
                               "新版抓取成本价时会自动回填空成本: 组合商品查组合明细汇总, 普通/代发商品查供应商报价(见成本表的成本来源/成本说明列)。"
                               "请确认成本表是最新抓取的完整版(含普通商品+组合商品+停用商品), "
                               "并检查订单商品是否已在聚水潭商品资料建档/关联(sku_correspond=0 的商品无法自动取成本), 或在 ERP 补成本价。")
        else:
            info["reason"] = "missing_cost"
            info["message"] = ("尚未找到商品成本价: 成本/利润/利润率暂不可用。请先到左侧「抓取数据」"
                               "选择「商品成本价(内置一键)」抓一次, 再回来看板(订单里的「商品成本」全为 0, 不能当作成本)。")
        return columns, rows, info

    added: List[str] = []
    if need_cost:
        columns.append(COST_COLUMN)
        added.append(COST_COLUMN)
    if need_profit and profit_col not in columns:
        columns.append(profit_col)
        added.append(profit_col)
    if need_margin and margin_col not in columns:
        columns.append(margin_col)
        added.append(margin_col)
    for row, cost, profit, margin, cancelled in computed:
        if cost is not None and (row.get(COST_COLUMN) is None or cell_text(row.get(COST_COLUMN)).strip() == ""):
            row[COST_COLUMN] = cost
        if profit is not None and (row.get(profit_col) is None or cell_text(row.get(profit_col)).strip() == ""):
            row[profit_col] = profit
        if margin is not None and (row.get(margin_col) is None or cell_text(row.get(margin_col)).strip() == ""):
            row[margin_col] = margin
        if cost is not None:
            info["cost_rows"] += 1
        if profit is not None:
            info["profit_rows"] += 1
        if margin is not None:
            info["margin_rows"] += 1
        if not cancelled and revenue_available(row, rev_cols) and cost is None:
            info["missing_cost_rows"] += 1
    info["columns_added"] = added
    info["available"] = bool(COST_COLUMN in columns or profit_col in columns or margin_col in columns)
    info["reason"] = "ok"
    info["message"] = ""
    return columns, rows, info


def revenue_available(row: Dict[str, Any], rev_cols: List[str]) -> bool:
    return row_revenue(row, rev_cols) is not None
