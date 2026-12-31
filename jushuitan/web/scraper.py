"""通用网页抓取器: 重放录制请求并翻页 + DOM 表格兜底 + 导出。"""
from __future__ import annotations
import argparse
import copy
import json
import os
import re
import sys
import threading
import time
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

from ..common import *  # noqa: F401,F403
from ..config import *  # noqa: F401,F403
from ..errors import WebError
from ..export import *  # noqa: F401,F403
from ..fields import FIELD_LABELS  # noqa: F401
from . import config as webcfg
from .config import *  # noqa: F401,F403

try:
    from playwright.sync_api import Error as PWError
    from playwright.sync_api import TimeoutError as PWTimeout
    from playwright.sync_api import sync_playwright
except Exception:  # pragma: no cover
    sync_playwright = None  # type: ignore[assignment]
    PWError = Exception  # type: ignore[assignment,misc]
    PWTimeout = Exception  # type: ignore[assignment,misc]

from .profiles import load_profile, profile_path, _replace_query
from .session import Session

class WebScraper(object):
    def __init__(self, session: Session):
        self.session = session
        self.context = session.context

    # ---- 单页请求 ----
    def fetch_page(self, profile: Dict[str, Any], page_no: int = 1,
                   page_size: Optional[int] = None,
                   extra: Optional[Dict[str, Any]] = None,
                   via_page: bool = False) -> Dict[str, Any]:
        req = profile["request"]
        paging = profile.get("paging") or {}
        method = req["method"]
        url = req["url"]
        headers = dict(req.get("headers") or {})
        body = copy.deepcopy(req.get("body"))

        # 1) 页码 / 每页条数: 按录制时识别出的位置改写
        start = int(paging.get("page_start") or 1)
        value = start + page_no - 1
        if paging.get("style") == "body" and isinstance(body, dict) and paging.get("page_field"):
            set_path(body, paging["page_field"], value)
            if page_size and paging.get("size_field"):
                set_path(body, paging["size_field"], page_size)
            elif page_size and not paging.get("size_field"):
                paging["size_field"] = None  # 录制时没找到每页条数字段, 不改
        elif paging.get("style") == "url" and paging.get("url_param"):
            url = _replace_query(url, paging["url_param"], str(value))
            if page_size:
                for name in ("page_size", "pageSize", "limit"):
                    if name in dict(parse_qsl(urlsplit(url).query)):
                        url = _replace_query(url, name, str(page_size))
                        break
        # 2) 附加筛选参数
        if extra:
            if isinstance(body, dict):
                for key, val in extra.items():
                    set_path(body, key, val)
            elif paging.get("style") == "url":
                for key, val in extra.items():
                    url = _replace_query(url, key, str(val))

        payload_text = None
        if isinstance(body, (dict, list)) and req.get("body_is_json"):
            payload_text = json.dumps(body, ensure_ascii=False)
            headers.setdefault("Content-Type", "application/json")
        elif isinstance(body, str):
            payload_text = body

        if via_page:
            payload = self._fetch_via_page(url, method, headers, payload_text)
        else:
            payload = self._fetch_via_request(url, method, headers, payload_text)

        self._check_payload(profile, payload)
        return payload

    def _fetch_via_request(self, url: str, method: str, headers: Dict[str, str],
                           payload_text: Optional[str]) -> Dict[str, Any]:
        kwargs: Dict[str, Any] = {"method": method, "headers": headers, "timeout": self.session.timeout_ms}
        if payload_text is not None:
            kwargs["data"] = payload_text
        response = self.context.request.fetch(url, **kwargs)
        if response.status in (401, 403):
            raise WebError("HTTP {} —— 登录态失效或没有权限。请重新运行: python jst_web.py login"
                           .format(response.status))
        if response.status >= 400:
            raise WebError("HTTP {} 请求失败: {}".format(response.status, url))
        text = response.text()
        try:
            return json.loads(text)
        except ValueError:
            raise WebError("返回的不是 JSON, 可能被重定向到了登录页或验证码页:\n" + text[:300])

    def _fetch_via_page(self, url: str, method: str, headers: Dict[str, str],
                        payload_text: Optional[str]) -> Dict[str, Any]:
        page = self.session.page()
        script = """async ({url, method, headers, body}) => {
            const opt = {method: method, headers: headers, credentials: 'include'};
            if (body !== null && body !== undefined) opt.body = body;
            const resp = await fetch(url, opt);
            const text = await resp.text();
            return {status: resp.status, text: text};
        }"""
        result = page.evaluate(script, {"url": url, "method": method, "headers": headers, "body": payload_text})
        if result["status"] in (401, 403):
            raise WebError("HTTP {} —— 登录态失效或没有权限。请重新运行: python jst_web.py login"
                           .format(result["status"]))
        try:
            return json.loads(result["text"])
        except ValueError:
            raise WebError("返回的不是 JSON:\n" + result["text"][:300])

    @staticmethod
    def _check_payload(profile: Dict[str, Any], payload: Any) -> None:
        code_path = profile.get("code_path")
        if not code_path:
            return
        code = get_path(payload, code_path)
        code_int = to_int(code)
        if code_int is None or code_int in (0, 200):
            return
        msg_path = profile.get("msg_path")
        message = get_path(payload, msg_path) if msg_path else None
        raise WebError("接口返回错误 code={}: {}".format(code, message or json.dumps(payload, ensure_ascii=False)[:200]))

    # ---- 列表提取 ----
    @staticmethod
    def extract_rows(profile: Dict[str, Any], payload: Any) -> List[Dict[str, Any]]:
        rows = get_path(payload, profile.get("list_path") or "")
        if rows is None:
            arrays = find_arrays(payload)
            if not arrays:
                return []
            rows = arrays[0][1]
        if not isinstance(rows, list):
            return []
        out: List[Dict[str, Any]] = []
        for row in rows:
            if isinstance(row, dict):
                out.append(row)
            else:
                out.append({"value": row})
        return out

    def pull(self, profile: Dict[str, Any], max_pages: int = 200,
             page_size: Optional[int] = None,
             extra: Optional[Dict[str, Any]] = None,
             via_page: bool = False,
             max_rows: int = 0,
             progress_every: int = 5) -> Dict[str, Any]:
        rows: List[Dict[str, Any]] = []
        seen = set()
        duplicates = 0
        page = 1
        total: Optional[int] = None
        stop_reason = ""
        previous_first: Optional[int] = None
        while page <= max_pages:
            payload = self.fetch_page(profile, page, page_size, extra, via_page)
            batch = self.extract_rows(profile, payload)
            total_path = profile.get("total_path")
            if total_path:
                total = to_int(get_path(payload, total_path)) or total
            if not batch:
                stop_reason = "空页"
                break
            first_id = id(batch[0])
            if previous_first == first_id and page > 1:
                raise WebError("第 {} 页返回了和第 {} 页完全相同的数据: 分页参数没生效。"
                               "请检查 profile 里的 paging 字段, 或重新录制。".format(page, page - 1))
            previous_first = first_id
            keys = profile.get("dedupe_keys") or []
            fresh = 0
            for row in batch:
                key = dedupe_key(row, tuple(keys)) if keys else json.dumps(row, sort_keys=True, ensure_ascii=False)
                if key in seen:
                    duplicates += 1
                    continue
                seen.add(key)
                rows.append(row)
                fresh += 1
            log("第 {} 页: {} 条(新增 {})".format(page, len(batch), fresh))
            if max_rows and len(rows) >= max_rows:
                rows = rows[:max_rows]
                stop_reason = "达到 max_rows"
                break
            if total is not None and len(rows) >= total:
                stop_reason = "已抓满 total"
                break
            size = page_size or (profile.get("paging") or {}).get("size")
            if size and len(batch) < int(size):
                stop_reason = "本页不足一页"
                break
            page += 1
        else:
            stop_reason = "达到 max_pages"
        return {"rows": rows, "pages": page if stop_reason != "达到 max_pages" else max_pages,
                "total": total, "duplicates": duplicates, "stop_reason": stop_reason}

    # ---- 纯页面表格(兜底) ----
    @staticmethod
    def _take_table_rows(rows: List[Dict[str, Any]], seen: set, rows_out: List[Dict[str, Any]]) -> int:
        """把一屏表格行按内容去重后追加, 返回本屏新增行数。"""
        fresh = 0
        for row in rows:
            key = json.dumps(row, sort_keys=True, ensure_ascii=False)
            if key in seen:
                continue
            seen.add(key)
            rows_out.append(row)
            fresh += 1
        return fresh

    def dom_pull(self, url: str, table_selector: str = "table",
                 next_selector: str = "", max_pages: int = 60,
                 page_wait_ms: int = 1200,
                 ready_timeout_ms: int = 8000) -> Dict[str, Any]:
        """抓取页面表格, 支持异步渲染和翻页。

        页面/表格常由前端在 DOMContentLoaded 之后异步填充, 固定 sleep 在机器繁忙时
        可能早于首屏数据到达(得到 0 行)或早于下一页到达(重复读到旧页)。这里先轮询
        表格, 等首屏非空; 点击下一页后等表格内容真正变化, 再留 page_wait_ms 让新页
        渲染稳定。若等待超时仍无新行则停止, 不会反复点击或把旧页重复计入。
        """
        page = self.session.goto(url)
        rows: List[Dict[str, Any]] = []
        seen: set = set()
        pages = 0
        previous_sig: Optional[str] = None
        timeout_ms = max(int(ready_timeout_ms), int(page_wait_ms), 1)
        for _ in range(max_pages):
            pages += 1
            current: List[Dict[str, Any]] = []
            sig = ""
            deadline = time.monotonic() + timeout_ms / 1000.0
            while True:
                data = page.evaluate(DOM_EXTRACT_JS, table_selector)
                current = data.get("rows", []) or []
                sig = json.dumps(current, sort_keys=True, ensure_ascii=False)
                if current and sig != previous_sig:
                    break
                if time.monotonic() >= deadline:
                    break
                page.wait_for_timeout(80)
            if current and sig != previous_sig:
                # 内容已变化, 给异步组件留出渲染稳定的时间后取最终快照。
                page.wait_for_timeout(page_wait_ms)
                data = page.evaluate(DOM_EXTRACT_JS, table_selector)
                current = data.get("rows", []) or []
            fresh = self._take_table_rows(current, seen, rows)
            log("表格第 {} 屏: {} 行(新增 {})".format(pages, len(current), fresh))
            if not current:
                break  # 翻到空屏说明没有下一页了
            if not fresh:
                break  # 等待超时后仍读到与上屏相同的数据(或全部重复), 不空转点击
            if not next_selector:
                break
            previous_sig = json.dumps(current, sort_keys=True, ensure_ascii=False)
            clicked = page.evaluate(DOM_NEXT_JS, next_selector)
            if not clicked:
                break
        return {"rows": rows, "pages": pages, "total": len(rows), "duplicates": 0, "stop_reason": ""}


DOM_EXTRACT_JS = """(selector) => {
    const table = document.querySelector(selector);
    if (!table) return {rows: []};
    const headCells = Array.from(table.querySelectorAll('thead th')).map(th => th.innerText.trim());
    const bodyRows = Array.from(table.querySelectorAll('tbody tr'));
    const rows = bodyRows.map(tr => {
        const cells = Array.from(tr.querySelectorAll('td')).map(td => td.innerText.trim());
        if (headCells.length && cells.length === headCells.length) {
            const obj = {};
            headCells.forEach((h, i) => { obj[h || ('col' + i)] = cells[i]; });
            return obj;
        }
        return cells.reduce((acc, v, i) => (acc['col' + i] = v, acc), {});
    }).filter(o => Object.keys(o).length);
    return {rows: rows};
}"""

DOM_NEXT_JS = """(selector) => {
    const el = document.querySelector(selector);
    if (!el) return false;
    const cls = (el.className || '') + ' ' + (el.parentElement ? el.parentElement.className : '');
    if (el.disabled || el.getAttribute('aria-disabled') === 'true' || /disabled|is-disabled|ant-pagination-disabled/.test(cls)) return false;
    el.click();
    return true;
}"""

_LEGACY_COST_RE = re.compile(
    r"^商品成本价_\d{4}-\d{2}-\d{2}_\d{2}-\d{2}-\d{2}(?:_\d+)?\.(?:xlsx|csv|jsonl)$", re.I)


def cleanup_legacy_cost_files(out_dir: Path) -> List[Path]:
    """删除旧版按抓取日期命名的成本表(仅旧抓取器生成的文件名格式, 不碰用户其它文件)."""
    removed: List[Path] = []
    try:
        entries = list(out_dir.iterdir())
    except OSError:
        return removed
    for path in entries:
        if path.is_file() and _LEGACY_COST_RE.match(path.name):
            try:
                path.unlink()
                removed.append(path)
            except OSError as exc:
                log("清理旧成本表失败 {}: {}".format(path.name, exc), "WARN")
    return removed


def _write_fixed_atomic(path: Path, writer) -> None:
    """固定文件名导出: 先写同目录临时文件, 成功后再原子替换, 失败不会损坏已有成本表."""
    tmp = path.with_name(".{}.{}.{}.tmp{}".format(path.stem, os.getpid(), time.time_ns(), path.suffix))
    try:
        writer(tmp)
        os.replace(str(tmp), str(path))
    finally:
        try:
            if tmp.exists():
                tmp.unlink()
        except OSError:
            pass


def export_rows(result: Dict[str, Any], cfg: WebConfig, args: argparse.Namespace,
                name: str, fixed_filename: Optional[str] = None) -> List[Path]:
    rows = result["rows"]
    out_dir = resolve_out_dir(getattr(args, "out_dir", ""), cfg)
    formats = [f.strip().lower() for f in (getattr(args, "format", "") or cfg.get("output", "format", "xlsx")).split(",") if f.strip()]
    cn_headers = bool(getattr(args, "cn_headers", False)
                      or truthy(cfg.get("output", "cn_headers"), True))
    stamp = time_stem()
    by_time = name_by_time(args, cfg)
    if fixed_filename:
        # 成本表: 固定文件名(如 商品成本价.xlsx), 同目录覆盖替换, 不再加时间或 _2 后缀
        base = out_dir / Path(fixed_filename).stem
    else:
        stem = stamp if by_time else "{}_{}".format(name, stamp)
        base = out_dir / unique_stem(out_dir, stem)
    paths: List[Path] = []
    if "jsonl" in formats or "json" in formats:
        path = base.with_suffix(".jsonl")
        if fixed_filename:
            _write_fixed_atomic(path, lambda p: write_jsonl(p, rows))
        else:
            write_jsonl(path, rows)
        paths.append(path)
    if "csv" in formats:
        path = base.with_suffix(".csv")
        if fixed_filename:
            _write_fixed_atomic(path, lambda p: write_csv(p, rows, cn_headers))
        else:
            write_csv(path, rows, cn_headers)
        paths.append(path)
    if "xlsx" in formats or "excel" in formats:
        path = base.with_suffix(".xlsx")
        try:
            if fixed_filename:
                _write_fixed_atomic(path, lambda p: write_xlsx(p, rows, cn_headers, sheet_name=name))
            else:
                write_xlsx(path, rows, cn_headers, sheet_name=name)
            paths.append(path)
        except ImportError:
            log("没有 openpyxl, 跳过 xlsx(可 pip install openpyxl)", "WARN")
    if "sqlite" in formats or "db" in formats:
        sqlite_raw = Path(getattr(args, "sqlite_file", "")
                          or cfg.get("output", "sqlite_file", "") or "jst_web.db")
        # 相对路径(如配置里的 jst.db)跟导出目录走, 和 jst.py 一致, 别写到启动目录去
        path = sqlite_raw if sqlite_raw.is_absolute() else (out_dir / sqlite_raw)
        write_sqlite(path, name, rows)
        paths.append(path)
    if fixed_filename and any(p.suffix.lower() in (".xlsx", ".csv", ".jsonl") for p in paths):
        for old in cleanup_legacy_cost_files(out_dir):
            log("已清理旧版按日期命名的成本表: {}".format(old.name))
    return paths


def print_summary(result: Dict[str, Any], paths: List[Path]) -> None:
    log("抓取完成: {} 条, 翻了 {} 页, 去重 {} 条, 停止原因: {}".format(
        len(result["rows"]), result["pages"], result["duplicates"], result["stop_reason"] or "-"))
    if result.get("total") is not None:
        log("服务端报告总数: {}".format(result["total"]))
    for path in paths:
        log("已导出: {} ({:.1f} KB)".format(path, path.stat().st_size / 1024.0))
