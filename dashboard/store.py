# -*- coding: utf-8 -*-
"""数据源扫描、读取、字段识别与统计查询(Store)。"""
from __future__ import annotations

import sqlite3
import time
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Tuple

from . import profit as profit_util
from jushuitan.common import COST_FILENAME, COST_STEM
from .common import (
    CATEGORY_NAMES, DATE_NAMES, DATA_CACHE_SIZE, KEY_NAMES, MAX_ROWS, PROVINCE_COLUMN_NAMES,
    RATE_COLUMN_NAMES, SKIP_COLUMNS, amount_candidates, category_candidates, cell_text, jsonable,
    localize_dataset, log, looks_like_amount_name, normalize_province, parse_date, pick_amount, sid,
    table_columns, to_number,
)


class Store:
    def __init__(self, data_dirs: Callable[[], List[Path]],
                 source_cache: Dict[str, Any], data_cache: Dict[str, Any],
                 labels: Callable[[], Dict[str, str]], root: Callable[[], Path],
                 display_path: Callable[[Path], str],
                 cache_ttl: float = 2.0, cache_size: int = DATA_CACHE_SIZE,
                 max_rows: int = MAX_ROWS):
        self.data_dirs = data_dirs
        self.source_cache = source_cache
        self.data_cache = data_cache
        self.labels = labels
        self.root = root
        self.display_path = display_path
        self.cache_ttl = cache_ttl
        self.cache_size = cache_size
        self.max_rows = max_rows
        self._cost_cache: Dict[str, Any] = {"sig": None, "lookup": None, "sources": []}

    # ------------------------------------------------------------------
    # 扫描与读取
    # ------------------------------------------------------------------
    def xlsx_sheets(self, path: Path) -> List[str]:
        try:
            from openpyxl import load_workbook
        except ImportError:
            return []
        try:
            wb = load_workbook(filename=str(path), read_only=True, data_only=True)
            try:
                return list(wb.sheetnames)
            finally:
                wb.close()
        except Exception as exc:  # 损坏/加密/被占用
            log("跳过 Excel {}: {}".format(path.name, exc))
            return []

    def sqlite_tables(self, path: Path) -> List[Tuple[str, int]]:
        try:
            conn = sqlite3.connect("file:{}?mode=ro".format(path.as_posix()), uri=True)
            try:
                names = [r[0] for r in conn.execute(
                    "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'")]
                out = []
                for name in names:
                    try:
                        count = conn.execute(
                            'SELECT COUNT(*) FROM "{}"'.format(name.replace('"', '""'))).fetchone()[0]
                    except sqlite3.Error:
                        count = 0
                    out.append((name, int(count)))
                return out
            finally:
                conn.close()
        except sqlite3.Error:
            return []

    def scan_sources(self, force: bool = False) -> Dict[str, Any]:
        now = time.time()
        cache = self.source_cache
        if not force and now - cache["ts"] < self.cache_ttl:
            return {"items": cache["items"], "map": cache["map"]}

        items: List[Dict[str, Any]] = []
        mapping: Dict[str, Dict[str, Any]] = {}
        xlsx_descs: List[Dict[str, Any]] = []

        for folder in self.data_dirs():
            if not folder.exists():
                continue
            for path in sorted(folder.glob("*.xlsx")):
                if path.name.startswith("~$"):
                    continue
                sheets = self.xlsx_sheets(path)
                if not sheets:
                    continue
                stat = path.stat()
                for sheet in sheets:
                    desc = {"kind": "xlsx", "path": str(path), "sheet": sheet}
                    item_id = sid(desc)
                    label = path.name if len(sheets) == 1 else "{} · {}".format(path.name, sheet)
                    item = {"id": item_id, "kind": "xlsx", "label": label,
                            "path": self.display_path(path), "sheet": sheet,
                            "mtime": stat.st_mtime, "size": stat.st_size}
                    items.append(item)
                    mapping[item_id] = desc
                    xlsx_descs.append(desc)

            for path in sorted(folder.glob("*.db")):
                stat = path.stat()
                for table, count in self.sqlite_tables(path):
                    desc = {"kind": "sqlite", "path": str(path), "table": table}
                    item_id = sid(desc)
                    items.append({"id": item_id, "kind": "sqlite",
                                  "label": "{} · {}".format(path.name, table),
                                  "path": self.display_path(path), "sheet": table,
                                  "mtime": stat.st_mtime, "size": stat.st_size, "rows_hint": count})
                    mapping[item_id] = desc

        if len(xlsx_descs) > 1:
            desc = {"kind": "merged", "parts": [d["path"] + "#" + d["sheet"] for d in xlsx_descs]}
            item_id = sid(desc)
            first_path = Path(xlsx_descs[0]["path"])
            items.insert(0, {"id": item_id, "kind": "merged",
                             "label": "全部 Excel 合并({} 个)".format(len(xlsx_descs)),
                             "path": self.display_path(first_path.parent), "sheet": "",
                             "mtime": max([i["mtime"] for i in items if i["kind"] == "xlsx"] or [0]),
                             "size": 0})
            mapping[item_id] = desc

        items.sort(key=lambda i: (i["kind"] != "merged", i["kind"] != "xlsx", -i["mtime"]))
        cache.update({"ts": now, "items": items, "map": mapping})
        return {"items": items, "map": mapping}

    def read_xlsx(self, desc: Dict[str, Any]) -> Tuple[List[str], List[Dict[str, Any]]]:
        from openpyxl import load_workbook

        wb = load_workbook(filename=desc["path"], read_only=True, data_only=True)
        try:
            ws = wb[desc["sheet"]] if desc.get("sheet") in wb.sheetnames else wb.worksheets[0]
            iterator = ws.iter_rows(values_only=True)
            try:
                header_row = next(iterator)
            except StopIteration:
                return [], []
            columns: List[str] = []
            seen: Dict[str, int] = {}
            for index, value in enumerate(header_row):
                name = cell_text(value).strip() or "col{}".format(index + 1)
                if name in seen:
                    seen[name] += 1
                    name = "{}_{}".format(name, seen[name])
                else:
                    seen[name] = 1
                columns.append(name)
            rows: List[Dict[str, Any]] = []
            for values in iterator:
                if values is None or all(v is None or cell_text(v).strip() == "" for v in values):
                    continue
                rows.append({columns[i]: values[i] for i in range(len(columns)) if i < len(values)})
                if len(rows) >= self.max_rows:
                    break
            return localize_dataset(columns, rows, self.labels())
        finally:
            wb.close()

    def read_sqlite(self, desc: Dict[str, Any]) -> Tuple[List[str], List[Dict[str, Any]]]:
        conn = sqlite3.connect("file:{}?mode=ro".format(Path(desc["path"]).as_posix()), uri=True)
        try:
            conn.row_factory = sqlite3.Row
            table = desc["table"]
            cur = conn.execute(
                'SELECT * FROM "{}" LIMIT {}'.format(table.replace('"', '""'), self.max_rows))
            columns = [d[0] for d in cur.description]
            rows = [dict(r) for r in cur.fetchall()]
            return localize_dataset(columns, rows, self.labels())
        finally:
            conn.close()

    def read_merged(self, desc: Dict[str, Any]) -> Tuple[List[str], List[Dict[str, Any]]]:
        parts: List[Tuple[str, str]] = []
        for token in desc["parts"]:
            path, _, sheet = token.rpartition("#")
            parts.append((path, sheet))
        columns: List[str] = []
        seen_cols = set()
        per_part: List[Tuple[str, str, List[Dict[str, Any]]]] = []
        for path, sheet in parts:
            local_cols, rows = self.read_xlsx({"path": path, "sheet": sheet})
            for column in local_cols:
                if column not in seen_cols:
                    seen_cols.add(column)
                    columns.append(column)
            per_part.append((path, sheet, rows))

        # 选去重主键: 在"每个文件内部"必须唯一(跨文件重复正是要合并掉的东西),
        # 且大部分行有值。像"商品编码"这种每行都有值、但一个文件里只有几十个不同
        # 取值的列不能当主键, 否则合并后整批数据会被压成几十行。
        key = None
        for candidate in KEY_NAMES:
            if candidate not in columns:
                continue
            ok = True
            for _, _, rows in per_part:
                if not rows:
                    continue
                values = [cell_text(row.get(candidate)).strip() for row in rows]
                filled = [v for v in values if v]
                if len(filled) < len(values) * 0.6 or len(set(filled)) < len(filled) * 0.98:
                    ok = False
                    break
            if ok:
                key = candidate
                break

        merged: List[Dict[str, Any]] = []
        seen_keys = set()
        for _, _, rows in per_part:
            for row in rows:
                if key:
                    value = cell_text(row.get(key)).strip()
                    if value:
                        if value in seen_keys:
                            continue
                        seen_keys.add(value)
                merged.append(row)
                if len(merged) >= self.max_rows:
                    break
            if len(merged) >= self.max_rows:
                break
        return columns, merged

    def cache_key(self, desc: Dict[str, Any]) -> str:
        """缓存键带上文件时间: 重新抓取覆盖同名文件后不会继续读旧数据。"""
        parts = [str(sid(desc))]
        try:
            if desc.get("kind") == "merged":
                for token in desc.get("parts") or []:
                    path = Path(token.rpartition("#")[0])
                    parts.append("{:.3f}".format(path.stat().st_mtime))
            else:
                path = Path(desc["path"])
                stat = path.stat()
                parts.append("{:.0f}:{:.3f}".format(stat.st_size, stat.st_mtime))
        except OSError:
            pass
        return "|".join(parts)

    def cost_file(self) -> Optional[Dict[str, Any]]:
        """固定成本表文件的元信息: 只认输出目录里的 商品成本价.xlsx, 不再按日期/相似文件名猜."""
        for folder in self.data_dirs():
            path = folder / COST_FILENAME
            try:
                stat = path.stat()
            except OSError:
                continue
            if not path.is_file():
                continue
            return {"kind": "xlsx", "label": COST_FILENAME, "path": str(path),
                    "sheet": COST_STEM, "size": stat.st_size, "mtime": stat.st_mtime,
                    "mtime_ns": stat.st_mtime_ns}
        return None

    def _cost_sources(self) -> List[Tuple[Dict[str, Any], Dict[str, Any]]]:
        """成本只读固定文件 商品成本价.xlsx(不再合并所有名字带 成本/cost 的表)."""
        info = self.cost_file()
        if not info:
            return []
        desc = {"kind": "xlsx", "path": info["path"], "sheet": info.get("sheet") or COST_STEM}
        return [(info, desc)]

    def cost_lookup(self) -> Optional[Dict[str, Any]]:
        """把固定成本表读成成本价索引 {'by_sku','by_iid','by_name','rows'}; 文件被覆盖后按 size/mtime_ns 自动重读."""
        sources = self._cost_sources()
        sig = "|".join("{}:{}:{}:{}".format(item.get("path"), item.get("size"), item.get("mtime_ns"),
                                               desc.get("sheet"))
                       for item, desc in sources)
        cache = self._cost_cache
        if cache.get("sig") == sig:
            return cache.get("lookup")
        lookup: Optional[Dict[str, Any]] = None
        used: List[str] = []
        if sources:
            item, desc = sources[0]
            try:
                cols, rows = self.read_xlsx(desc)
            except Exception as exc:  # 损坏/被占用的成本表: 当作暂无成本, 下次文件变化再读
                log("读取固定成本表失败 {}: {}".format(item.get("label"), exc))
            else:
                lookup = profit_util.build_cost_lookup(cols, rows)
                if lookup:
                    used = [str(item.get("label") or COST_FILENAME)]
        self._cost_cache = {"sig": sig, "lookup": lookup, "sources": used}
        return lookup

    def _dataset_key(self, desc: Dict[str, Any]) -> str:
        self.cost_lookup()
        sig = self._cost_cache.get("sig") or ""
        return self.cache_key(desc) + "|c|" + sig

    def load_dataset(self, desc: Dict[str, Any]) -> Tuple[List[str], List[Dict[str, Any]]]:
        key = self._dataset_key(desc)
        cached = self.data_cache.get(key)
        if cached:
            return cached["columns"], cached["rows"]

        if desc["kind"] == "xlsx":
            columns, rows = self.read_xlsx(desc)
        elif desc["kind"] == "sqlite":
            columns, rows = self.read_sqlite(desc)
        elif desc["kind"] == "merged":
            columns, rows = self.read_merged(desc)
        else:
            raise ValueError("未知数据源类型: {}".format(desc["kind"]))

        lookup = self.cost_lookup()
        columns, rows, info = profit_util.enrich_dataset(columns, rows, lookup)
        if len(self.data_cache) >= self.cache_size:
            oldest = min(self.data_cache, key=lambda k: self.data_cache[k]["at"])
            self.data_cache.pop(oldest, None)
        self.data_cache[key] = {"columns": columns, "rows": rows, "at": time.time(),
                                "profit": info}
        return columns, rows

    def profit_info(self, desc: Dict[str, Any]) -> Optional[Dict[str, Any]]:
        key = self._dataset_key(desc)
        cached = self.data_cache.get(key)
        if not cached:
            self.load_dataset(desc)
            cached = self.data_cache.get(key)
        return cached.get("profit") if cached else None

    # ------------------------------------------------------------------
    # 字段识别与统计
    # ------------------------------------------------------------------
    @staticmethod
    def find_named(columns: List[str], names: List[str], rows: List[Dict[str, Any]],
                   test, ratio: float) -> Optional[str]:
        lowered = {c.lower(): c for c in columns}
        ordered = []
        for name in names:
            if name.lower() in lowered:
                ordered.append(lowered[name.lower()])
        ordered += [c for c in columns if c not in ordered]
        sample = rows[:400]
        for column in ordered:
            values = [r.get(column) for r in sample]
            values = [v for v in values if cell_text(v).strip() != ""]
            if len(values) < max(1, len(sample) // 3):
                continue
            hits = sum(1 for v in values if test(v))
            if hits >= len(values) * ratio:
                return column
        return None

    def detect_fields(self, columns: List[str], rows: List[Dict[str, Any]]) -> Dict[str, Optional[str]]:
        date_col = self.find_named(columns, DATE_NAMES, rows,
                                   lambda v: parse_date(v) is not None, 0.6)
        amount_list = amount_candidates(columns, rows)
        amount_col = amount_list[0] if amount_list else None

        cat_candidates: List[str] = []
        lowered = {c.lower(): c for c in columns}
        for name in CATEGORY_NAMES:
            if name.lower() in lowered:
                cat_candidates.append(lowered[name.lower()])
        for column in columns:
            if column in cat_candidates or column in (date_col, amount_col) or column in SKIP_COLUMNS:
                continue
            # 派生/自带的成本、利润、利润率不是分类维度, 不参与分类字段自动识别
            if column in profit_util.PROFIT_COLUMNS or column in RATE_COLUMN_NAMES:
                continue
            sample = rows[:400]
            values = [cell_text(r.get(column)).strip() for r in sample]
            values = [v for v in values if v]
            if not values:
                continue
            distinct = len(set(values))
            if 2 <= distinct <= 40 and distinct < max(3, len(values) * 0.9):
                cat_candidates.append(column)

        category = cat_candidates[0] if cat_candidates else None
        category2 = None
        for column in cat_candidates[1:]:
            if column != category and len({cell_text(r.get(column)) for r in rows[:400]}) >= 2:
                category2 = column
                break
        province_col = self.find_named(columns, PROVINCE_COLUMN_NAMES, rows,
                                       lambda v: normalize_province(v) is not None, 0.5)
        return {"date": date_col, "amount": amount_col,
                "category": category, "category2": category2, "province": province_col}

    @staticmethod
    def pick(columns: List[str], requested: Optional[str], fallback: Optional[str]) -> Optional[str]:
        if requested and requested in columns:
            return requested
        return fallback if fallback in columns else None

    @staticmethod
    def filter_rows(rows: List[Dict[str, Any]], date_col: Optional[str],
                    start: Optional[str], end: Optional[str]) -> List[Dict[str, Any]]:
        if not date_col or (not start and not end):
            return rows
        lo = parse_date(start) if start else None
        hi = parse_date(end) if end else None
        hi_exclusive = None
        if hi is not None and len(str(end).strip()) <= 10:
            # 只给了日期(没有时分秒)时, 结束日当天整天都算在区间内
            hi_exclusive = hi + timedelta(days=1)
        out = []
        for row in rows:
            moment = parse_date(row.get(date_col))
            if moment is None:
                continue
            if lo and moment < lo:
                continue
            if hi_exclusive is not None and moment >= hi_exclusive:
                continue
            if hi_exclusive is None and hi and moment > hi:
                continue
            out.append(row)
        return out

    def build_overview(self, desc: Dict[str, Any], params: Dict[str, str]) -> Dict[str, Any]:
        columns, rows = self.load_dataset(desc)
        profit_info = self.profit_info(desc)
        detected = self.detect_fields(columns, rows)
        date_col = self.pick(columns, params.get("date"), detected["date"])
        amount_col = pick_amount(columns, rows, params.get("amount"), detected["amount"])
        category = self.pick(columns, params.get("category"), detected["category"])
        category2 = self.pick(columns, params.get("category2"), detected["category2"])
        province_col = self.pick(columns, params.get("province"), detected["province"])

        rows = self.filter_rows(rows, date_col, params.get("start"), params.get("end"))
        # 金额字段选的是「利润率/毛利率」这类比率时: 不能求和, 按加权平均 Σ(比率×收入)/Σ收入
        rate_mode = bool(amount_col and amount_col in RATE_COLUMN_NAMES)
        rev_cols = profit_util.revenue_columns(columns)

        def make_acc() -> Dict[str, Any]:
            return {"sum_w": 0.0, "sum_wv": 0.0, "count_w": 0, "sum_plain": 0.0, "count_plain": 0}

        def acc_add(acc: Dict[str, Any], row: Dict[str, Any]) -> None:
            if not amount_col:
                return
            value = to_number(row.get(amount_col))
            if value is None:
                return
            if rate_mode:
                weight = profit_util.row_revenue(row, rev_cols)
                if weight is not None and weight != 0:
                    acc["sum_w"] += weight
                    acc["sum_wv"] += value * weight
                    acc["count_w"] += 1
                else:
                    acc["sum_plain"] += value
                    acc["count_plain"] += 1
            else:
                acc["sum_plain"] += value
                acc["count_plain"] += 1

        def acc_merge(into: Dict[str, Any], other: Dict[str, Any]) -> None:
            for key in ("sum_w", "sum_wv", "count_w", "sum_plain", "count_plain"):
                into[key] += other[key]

        def acc_value(acc: Dict[str, Any]) -> Optional[float]:
            if not amount_col:
                return 0.0
            if rate_mode:
                if acc["count_w"] and acc["sum_w"]:
                    return round(acc["sum_wv"] / acc["sum_w"], 6)
                if acc["count_plain"]:
                    return round(acc["sum_plain"] / acc["count_plain"], 6)
                return None
            return round(acc["sum_plain"], 2)

        total_acc = make_acc()
        for row in rows:
            acc_add(total_acc, row)
        total_amount: Optional[float] = acc_value(total_acc)

        trend: List[Dict[str, Any]] = []
        if date_col:
            buckets: Dict[str, Dict[str, Any]] = {}
            for row in rows:
                moment = parse_date(row.get(date_col))
                if moment is None:
                    continue
                key = moment.strftime("%Y-%m-%d")
                bucket = buckets.setdefault(key, {"date": key, "count": 0, "acc": make_acc()})
                bucket["count"] += 1
                acc_add(bucket["acc"], row)
            for k, v in sorted(buckets.items()):
                value = acc_value(v["acc"])
                if value is None and not rate_mode:
                    value = 0.0
                trend.append({"date": k, "count": v["count"], "amount": value})

        def aggregate(column: Optional[str], limit: int) -> List[Dict[str, Any]]:
            if not column:
                return []
            groups: Dict[str, Dict[str, Any]] = {}
            for row in rows:
                label = cell_text(row.get(column)).strip() or "(空)"
                group = groups.setdefault(label, {"name": label, "count": 0, "acc": make_acc()})
                group["count"] += 1
                acc_add(group["acc"], row)
            ordered = sorted(groups.values(), key=lambda g: (-g["count"], g["name"]))
            if len(ordered) > limit:
                rest = ordered[limit - 1:]
                rest_acc = make_acc()
                for group in rest:
                    acc_merge(rest_acc, group["acc"])
                ordered = ordered[:limit - 1] + [{
                    "name": "其他({} 类)".format(len(rest)),
                    "count": sum(g["count"] for g in rest),
                    "acc": rest_acc}]
            out: List[Dict[str, Any]] = []
            for group in ordered:
                value = acc_value(group["acc"])
                if value is None and not rate_mode:
                    value = 0.0
                out.append({"name": group["name"], "count": group["count"], "amount": value})
            return out

        category_stats = aggregate(category, 10)
        category2_stats = aggregate(category2, 8)

        # 收货省份分布: 全称/英文统一成地图短名; 认不出的保留原值;
        # 空值不算省份(例如合并进来的销售日报没有省份列), 只记 blank 并在页面提示"未计入", 不进地图/饼图
        province_items: List[Dict[str, Any]] = []
        province_matched = 0
        province_blank = 0
        if province_col:
            prov_groups: Dict[str, Dict[str, Any]] = {}
            for row in rows:
                raw = cell_text(row.get(province_col)).strip()
                if not raw:
                    province_blank += 1
                    continue
                short = normalize_province(raw)
                name = short if short else raw
                group = prov_groups.setdefault(
                    name, {"name": name, "count": 0, "known": bool(short), "acc": make_acc()})
                group["count"] += 1
                acc_add(group["acc"], row)
                if short:
                    province_matched += 1
            province_items = []
            for g in sorted(prov_groups.values(), key=lambda x: (-x["count"], x["name"])):
                value = acc_value(g["acc"])
                if value is None and not rate_mode:
                    value = 0.0
                province_items.append({"name": g["name"], "count": g["count"],
                                       "amount": value, "known": g["known"]})

        if rate_mode:
            kpi_amount = total_amount
            kpi_avg = total_amount
        else:
            kpi_amount = total_amount if total_amount is not None else 0.0
            kpi_avg = round(kpi_amount / len(rows), 2) if rows else 0
        valued = total_acc["count_w"] + total_acc["count_plain"] if amount_col else 0

        return {
            "columns": columns,
            "fields": {"date": date_col, "amount": amount_col, "category": category,
                       "category2": category2, "province": province_col,
                       "amount_kind": "rate" if rate_mode else "money"},
            "candidates": {
                "date": [c for c in columns if any(parse_date(r.get(c)) for r in rows[:50])],
                "amount": amount_candidates(columns, rows),
                "category": category_candidates(columns),
            },
            "kpis": {
                "rows": len(rows),
                "amount": kpi_amount,
                "avg": kpi_avg,
                "valued": valued,
                "categories": len({cell_text(r.get(category)).strip() for r in rows}) if category else 0,
                "days": len(trend),
            },
            "trend": trend,
            "category": category_stats,
            "category2": category2_stats,
            "province": {
                "column": province_col,
                "items": province_items,
                "matched": province_matched,
                "blank": province_blank,
                "total": len(rows),
            },
            "table_columns": table_columns(columns),
            "profit": profit_info or {},
            "source": {"label": params.get("_label", ""), "kind": desc["kind"]},
        }

    def build_page(self, desc: Dict[str, Any], params: Dict[str, str]) -> Dict[str, Any]:
        columns, rows = self.load_dataset(desc)
        rows = self.query_rows(desc, params, columns=columns, rows=rows)

        page_size = max(1, min(200, int(params.get("page_size") or 20)))
        try:
            page = max(1, int(params.get("page") or 1))
        except ValueError:
            page = 1
        total = len(rows)
        start = (page - 1) * page_size
        chunk = rows[start:start + page_size]
        columns_out = table_columns(columns)
        rate_cols = [c for c in columns_out if c in RATE_COLUMN_NAMES]
        records = []
        for r in chunk:
            rec = {}
            for c in columns_out:
                value = r.get(c)
                if c in rate_cols:
                    number = to_number(value)
                    rec[c] = "{:.2f}%".format(number * 100) if number is not None else ""
                else:
                    rec[c] = jsonable(value)
            records.append(rec)
        return {"page": page, "page_size": page_size, "total": total,
                "pages": (total + page_size - 1) // page_size or 1,
                "columns": columns_out, "rows": records}

    def query_rows(self, desc: Dict[str, Any], params: Dict[str, str],
                   columns: Optional[List[str]] = None,
                   rows: Optional[List[Dict[str, Any]]] = None) -> List[Dict[str, Any]]:
        if columns is None or rows is None:
            columns, rows = self.load_dataset(desc)
        detected = self.detect_fields(columns, rows)
        date_col = self.pick(columns, params.get("date"), detected["date"])
        rows = self.filter_rows(rows, date_col, params.get("start"), params.get("end"))

        query = (params.get("q") or "").strip().lower()
        if query:
            rows = [r for r in rows if any(query in cell_text(v).lower() for v in r.values())]

        sort = params.get("sort") or ""
        direction = (params.get("dir") or "desc").lower()
        if sort in columns:
            def sort_key(row: Dict[str, Any]):
                value = row.get(sort)
                number = to_number(value)
                if number is not None:
                    return (0, number, "")
                moment = parse_date(value)
                if moment is not None:
                    return (1, moment.timestamp(), "")
                return (2, 0.0, cell_text(value))
            rows = sorted(rows, key=sort_key, reverse=(direction == "desc"))
        elif date_col:
            rows = sorted(rows, key=lambda r: parse_date(r.get(date_col)) or datetime.min,
                          reverse=(direction != "asc"))
        return rows