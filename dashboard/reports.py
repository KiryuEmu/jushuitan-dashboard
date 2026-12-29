# -*- coding: utf-8 -*-
"""销售日报生成: 汇总看板由 app 负责, 这里负责调用日报模块并落盘。"""
from __future__ import annotations

from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Tuple

from jushuitan.common import COST_FILENAME


def generate(payload: Dict[str, Any], *, scan_sources: Callable[..., Dict[str, Any]],
             load_dataset, data_dirs: Callable[[], List[Path]],
             display_path: Callable[[Path], str], load_report_module,
             root: Optional[Path] = None, refresh: Optional[Callable[..., Any]] = None) -> Dict[str, Any]:
    """把选中的订单数据源聚合成销售日报(Excel), 写到第一个数据目录(Daily IO)。"""
    # 每次强制重扫: 成本表被覆盖替换后, 同一个文件名也要立即读到最新版本
    sources = scan_sources(force=True)

    def source_label(sid: str) -> str:
        for item in sources["items"]:
            if item["id"] == sid:
                return item.get("label") or sid
        return sid

    src = str(payload.get("source") or "").strip()
    if not src:
        raise ValueError("请选择订单数据源")
    desc = sources["map"].get(src)
    if not desc:
        raise LookupError("数据源不存在或已过期, 请刷新页面")
    columns, rows = load_dataset(desc)
    # 成本表固定文件名: 不看旧版 dated 成本表, 也不接受手动挑选, 自动读取同输出目录的 商品成本价.xlsx
    cost_columns = cost_rows = None
    cost_name = ""
    cost_item = None
    for item in sources.get("items") or []:
        item_desc = sources["map"].get(item.get("id"))
        if item.get("kind") == "xlsx" and item_desc and Path(str(item_desc.get("path") or "")).name == COST_FILENAME:
            cost_item = item
            break
    if cost_item is not None:
        cdesc = sources["map"].get(cost_item["id"])
        cost_columns, cost_rows = load_dataset(cdesc)
        cost_name = cost_item.get("label") or COST_FILENAME
    exclude_raw = payload.get("exclude_cancelled", True)
    if isinstance(exclude_raw, str):
        exclude = exclude_raw.strip().lower() not in ("0", "false", "no", "off", "")
    else:
        exclude = bool(exclude_raw)
    date = str(payload.get("date") or "").strip()
    all_dates = bool(payload.get("all_dates"))
    label = source_label(src)
    module = load_report_module()
    report = module.build_report(rows, columns, cost_rows, cost_columns, date=date,
                                 all_dates=all_dates, exclude_cancelled=exclude,
                                 source_name=label, cost_source_name=cost_name)
    if not report["entries"]:
        raise ValueError("这份数据里没有可用的订单明细(需要店铺、日期、商品名称/编码、数量、单价或金额): "
                         "确认它是不是订单列表; 只有汇总行或商品编码列的数据算不出日报")
    dirs = data_dirs()
    out_dir = dirs[0] if dirs else ((root / "Daily IO") if root is not None else Path("Daily IO"))
    path = module.write_report_xlsx(report, out_dir)
    (refresh or scan_sources)(force=True)
    return {
        "path": display_path(path),
        "name": path.name,
        "date": report["date"],
        "dates": report["dates"],
        "summary": report["summary"],
        "total": report["total"],
        "entry_count": report["entries"],
        "detail_count": len(report["details"]),
        "product_count": len(report["products"]),
        "entries_without_cost": report["entries_without_cost"],
        "excluded_cancelled": report["excluded_cancelled"],
        "cost_lookup_rows": report["cost_lookup_rows"],
        "notes": report["notes"],
        "source": label,
        "cost_source": cost_name,
    }