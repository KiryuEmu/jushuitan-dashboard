"""导出与文件命名: CSV / Excel / JSONL / SQLite。"""
from __future__ import annotations
import argparse
import csv
import datetime as _dt
import hashlib
import json
import os
import sqlite3
import sys
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Tuple

from .common import HERE, DAILY_DIR, TIME_NAME_FMT, VERSION, log, truthy, fmt_dt
from .config import Config
from .fields import FIELD_LABELS  # noqa: F401

def resolve_out_dir(raw: Any, cfg: "Config") -> Path:
    """输出目录: 命令行 > 配置 > 脚本目录/Daily IO; 相对路径按脚本所在目录解析。"""
    text = str(raw or "").strip() or cfg.get("output", "dir").strip() or DAILY_DIR
    path = Path(text).expanduser()
    if not path.is_absolute():
        path = HERE / path
    path.mkdir(parents=True, exist_ok=True)
    return path


def time_stem(moment: Optional[datetime] = None) -> str:
    """用抓取时间做文件名, 精确到秒, 例如 2026-12-13_12-49-03"""
    return (moment or datetime.now()).strftime(TIME_NAME_FMT)


def unique_stem(out_dir: Path, stem: str) -> str:
    """同一秒里导出多次时自动加 _2 / _3, 避免互相覆盖。"""
    candidate, index = stem, 2
    suffixes = (".xlsx", ".csv", ".jsonl", ".json", ".db")
    while any((out_dir / (candidate + ext)).exists() for ext in suffixes):
        candidate = "{}_{}".format(stem, index)
        index += 1
    return candidate


def name_by_time(args: argparse.Namespace, cfg: "Config") -> bool:
    """文件名是否只用抓取时间(默认是)。"""
    value = getattr(args, "name_by_time", None)
    if value is not None:
        return bool(value)
    return truthy(cfg.get("output", "name_by_time"), True)


def export_formats(args: argparse.Namespace, cfg: "Config") -> List[str]:
    raw = getattr(args, "format", "") or cfg.get("output", "format") or "xlsx"
    return [f.strip().lower() for f in raw.split(",") if f.strip()]


def use_cn_headers(args: argparse.Namespace, cfg: "Config") -> bool:
    return bool(getattr(args, "cn_headers", False)
                or truthy(cfg.get("output", "cn_headers"), False))

def flatten(obj: Dict[str, Any], prefix: str = "", out: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    out = {} if out is None else out
    for key, value in obj.items():
        name = "{}.{}".format(prefix, key) if prefix else str(key)
        if isinstance(value, dict):
            flatten(value, name, out)
        elif isinstance(value, list):
            if value and isinstance(value[0], (dict, list)):
                out[name] = json.dumps(value, ensure_ascii=False)
            elif value:
                out[name] = ",".join(str(v) for v in value)
            else:
                out[name] = ""
        else:
            out[name] = value
    return out


def dedupe_key(row: Dict[str, Any], pk: Tuple[str, ...]) -> str:
    parts = []
    for field in pk:
        if field in row and row[field] is not None:
            parts.append("{}={}".format(field, row[field]))
    if not parts:
        parts.append(hashlib.md5(json.dumps(row, sort_keys=True, ensure_ascii=False).encode("utf-8")).hexdigest())
    return "|".join(parts)


def write_jsonl(path: Path, rows: List[Dict[str, Any]]) -> None:
    with open(path, "w", encoding="utf-8") as fh:
        for row in rows:
            fh.write(json.dumps(row, ensure_ascii=False) + "\n")


def write_csv(path: Path, rows: List[Dict[str, Any]], cn_headers: bool = False) -> None:
    import csv

    flat = [flatten(r) for r in rows]
    columns: List[str] = []
    seen = set()
    for row in flat:
        for key in row.keys():
            if key not in seen:
                seen.add(key)
                columns.append(key)
    header = [FIELD_LABELS.get(c, c) if cn_headers else c for c in columns]
    with open(path, "w", encoding="utf-8-sig", newline="") as fh:
        writer = csv.writer(fh)
        writer.writerow(header)
        for row in flat:
            writer.writerow([row.get(c, "") for c in columns])


def _sheet_title(name: str) -> str:
    """Excel sheet 名: 去掉非法字符, 最长 31 字。"""
    bad = set("[]:*?/") | {chr(92)}
    title = "".join("_" if ch in bad else ch for ch in str(name or "data"))
    return title[:31] or "data"


def _fill_sheet(ws: Any, rows: List[Dict[str, Any]], cn_headers: bool) -> None:
    """把一批记录写进一个 sheet: 中文表头 + 冻结首行 + 自动筛选 + 列宽自适应。"""
    from openpyxl.utils import get_column_letter

    ws.freeze_panes = "A2"  # 必须在写入第一行之前设置, write_only 模式之后设置不会落盘
    flat = [flatten(r) for r in rows]
    columns: List[str] = []
    seen = set()
    for row in flat:
        for key in row.keys():
            if key not in seen:
                seen.add(key)
                columns.append(key)
    if not columns:
        ws.append(["无数据"])
        return
    header = [FIELD_LABELS.get(c, c) if cn_headers else c for c in columns]
    ws.append(header)
    widths = [len(str(h)) for h in header]
    for row in flat:
        values = []
        for index, col in enumerate(columns):
            v = row.get(col, "")
            if isinstance(v, str) and len(v) > 32000:
                v = v[:32000]
            if index < 500 and v != "":
                width = len(str(v))
                if width > widths[index]:
                    widths[index] = width
            values.append(v)
        ws.append(values)
    for index, width in enumerate(widths, start=1):
        ws.column_dimensions[get_column_letter(index)].width = max(8, min(width + 2, 40))
    ws.auto_filter.ref = "A1:{}{}".format(get_column_letter(len(columns)), len(flat) + 1)


def write_xlsx(path: Path, rows: List[Dict[str, Any]], cn_headers: bool = False,
               sheet_name: str = "data") -> None:
    from openpyxl import Workbook

    wb = Workbook(write_only=True)
    _fill_sheet(wb.create_sheet(_sheet_title(sheet_name)), rows, cn_headers)
    wb.save(str(path))


def write_xlsx_multi(path: Path, sheets: List[Tuple[str, List[Dict[str, Any]]]],
                     cn_headers: bool = False) -> None:
    """多个数据集写进一个工作簿, 一个数据集一个 sheet。"""
    from openpyxl import Workbook

    wb = Workbook(write_only=True)
    for title, rows in sheets:
        _fill_sheet(wb.create_sheet(_sheet_title(title)), rows, cn_headers)
    wb.save(str(path))


def write_sqlite(path: Path, table: str, rows: List[Dict[str, Any]]) -> None:
    import sqlite3

    flat = [flatten(r) for r in rows]
    columns: List[str] = []
    seen = set()
    for row in flat:
        for key in row.keys():
            if key not in seen:
                seen.add(key)
                columns.append(key)
    def quote(name: str) -> str:
        return '"' + name.replace('"', '""') + '"'

    conn = sqlite3.connect(str(path))
    try:
        cur = conn.cursor()
        cur.execute("DROP TABLE IF EXISTS {}".format(quote(table)))
        if not columns:
            # 一条记录都没有(比如时间范围内没数据): 建一张占位表即可,
            # 否则 INSERT INTO "t" () VALUES () 会报 near ")": syntax error
            cur.execute("CREATE TABLE {} ({} TEXT)".format(quote(table), '"data"'))
            conn.commit()
            return
        column_sql = ", ".join("{} TEXT".format(quote(c)) for c in columns)
        cur.execute("CREATE TABLE {} ({})".format(quote(table), column_sql))
        placeholders = ", ".join("?" for _ in columns)
        insert_sql = "INSERT INTO {} ({}) VALUES ({})".format(
            quote(table), ", ".join(quote(c) for c in columns), placeholders
        )
        payload = []
        for row in flat:
            payload.append(tuple("" if row.get(c) is None else str(row.get(c)) for c in columns))
        cur.executemany(insert_sql, payload)
        conn.commit()
    finally:
        conn.close()

def export_result(result: Dict[str, Any], cfg: Config, args: argparse.Namespace) -> List[Path]:
    name = result["name"]
    rows = result["rows"]
    out_dir = resolve_out_dir(getattr(args, "out_dir", ""), cfg)
    stamp = time_stem()
    by_time = name_by_time(args, cfg)
    if by_time:
        stem = stamp
    else:
        stem = "{}_{}_{}".format(name, result["start"].strftime("%Y%m%d"), stamp)
    base = out_dir / unique_stem(out_dir, stem)
    formats = export_formats(args, cfg)
    cn_headers = use_cn_headers(args, cfg)
    written: List[Path] = []

    if not rows:
        log("没有数据, 跳过导出", "WARN")
        return written

    if "jsonl" in formats or "json" in formats:
        jsonl_path = base.with_suffix(".jsonl")
        write_jsonl(jsonl_path, rows)
        written.append(jsonl_path)
    for fmt in formats:
        if fmt in ("jsonl", "json"):
            continue
        if fmt == "csv":
            path = base.with_suffix(".csv")
            write_csv(path, rows, cn_headers)
            written.append(path)
        elif fmt in ("xlsx", "excel"):
            path = base.with_suffix(".xlsx")
            try:
                write_xlsx(path, rows, cn_headers, sheet_name=name)
                written.append(path)
            except ImportError:
                log("未安装 openpyxl, 无法导出 Excel; 已改为 CSV。执行 pip install openpyxl 可启用。", "WARN")
                path = base.with_suffix(".csv")
                write_csv(path, rows, cn_headers)
                written.append(path)
        elif fmt == "sqlite":
            path = out_dir / (cfg.get("output", "sqlite_file") or "jst.db")
            write_sqlite(path, name, rows)
            written.append(path)
        else:
            log("未知导出格式 {}，已忽略".format(fmt), "WARN")

    if args.explode:
        for field in [f.strip() for f in args.explode.split(",") if f.strip()]:
            children: List[Dict[str, Any]] = []
            for row in rows:
                value = row.get(field)
                if not isinstance(value, list):
                    continue
                parents = {k: v for k, v in row.items() if not isinstance(v, (dict, list))}
                for child in value:
                    if isinstance(child, dict):
                        merged = dict(parents)
                        merged.update({"parent_" + k: v for k, v in child.items()})
                        children.append(merged)
            if children:
                path = out_dir / "{}_{}_{}.csv".format(name, field, stamp)
                write_csv(path, children, cn_headers)
                written.append(path)
                log("明细展开字段 {} -> {} 条 -> {}".format(field, len(children), path))

    if not by_time:  # 文件名就是抓取时间时, 不再额外生成 manifest
        manifest = out_dir / "manifest_{}_{}.json".format(name, stamp)
        manifest.write_text(json.dumps({
            "endpoint": name,
            "method": result["method"],
            "range": [fmt_dt(result["start"]), fmt_dt(result["end"])],
            "rows": len(rows),
            "files": [str(p) for p in written],
            "generated_at": fmt_dt(datetime.now()),
            "version": VERSION,
        }, ensure_ascii=False, indent=2), encoding="utf-8")
    return written


def export_workbook(results: List[Dict[str, Any]], cfg: Config,
                    args: argparse.Namespace) -> List[Path]:
    """多个数据集 -> 一个 Excel 工作簿(一个数据集一个 sheet), 文件名用抓取时间。"""
    sheets = [(r["name"], r["rows"]) for r in results if r["rows"]]
    if not sheets:
        return []
    out_dir = resolve_out_dir(getattr(args, "out_dir", ""), cfg)
    stamp = time_stem()
    stem = stamp if name_by_time(args, cfg) else "jushuitan_{}".format(stamp)
    path = out_dir / (unique_stem(out_dir, stem) + ".xlsx")
    try:
        write_xlsx_multi(path, sheets, use_cn_headers(args, cfg))
    except ImportError:
        log("没有 openpyxl, 无法生成 Excel; 改为逐个数据集导出", "WARN")
        written: List[Path] = []
        for result in results:
            written.extend(export_result(result, cfg, args))
        return written
    return [path]
