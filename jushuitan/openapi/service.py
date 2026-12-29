"""开放平台抓取服务: 时间切片、翻页去重、增量断点。"""
from __future__ import annotations
import argparse
import json
import os
import time
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from ..common import log, parse_dt, fmt_dt, truthy
from ..config import Config
from ..errors import JstApiError
from ..export import flatten, dedupe_key, write_jsonl  # noqa: F401
from .client import JstClient, unwrap_payload, pick_rows, has_more, split_windows, build_body
from .endpoints import ENDPOINTS

class State(object):
    """记录每个接口的增量断点。"""

    def __init__(self, path: Path):
        self.path = path
        self.data: Dict[str, Any] = {}
        if path.exists():
            try:
                self.data = json.loads(path.read_text(encoding="utf-8"))
            except ValueError:
                self.data = {}

    def last_end(self, name: str) -> Optional[datetime]:
        value = (self.data.get(name) or {}).get("last_end")
        return parse_dt(value) if value else None

    def update(self, name: str, end: datetime, count: int) -> None:
        self.data[name] = {"last_end": fmt_dt(end), "rows": count, "updated": fmt_dt(datetime.now())}
        self.path.write_text(json.dumps(self.data, ensure_ascii=False, indent=2), encoding="utf-8")


def pull_endpoint(
    client: JstClient,
    cfg: Config,
    name: str,
    start: datetime,
    end: datetime,
    args: argparse.Namespace,
    state: State,
) -> Dict[str, Any]:
    ep = ENDPOINTS[name]
    method = ep["method"]
    window_days = max(1, int(args.window_days or cfg.getint("api", "window_days", 7)))
    page_size = int(args.page_size or ep.get("page_size") or 50)
    max_page_size = int(ep.get("max_page_size") or page_size)
    page_size = min(page_size, max_page_size)
    max_pages = int(args.max_pages or cfg.getint("api", "max_pages", 2000))

    extra: Dict[str, Any] = {}
    if args.extra:
        try:
            extra = json.loads(args.extra)
        except ValueError:
            raise SystemExit("--extra 必须是合法 JSON, 例如 '{\"shop_id\": 123}'")

    rows_all: List[Dict[str, Any]] = []
    seen = set()
    pages = 0
    windows = list(split_windows(start, end, window_days)) if ep["time_mode"] != "none" else [(start, end)]

    log("开始抓取 {} ({}) 时间范围 {} ~ {}，共 {} 个时间片".format(
        name, method, fmt_dt(start), fmt_dt(end), len(windows)))

    for idx, window in enumerate(windows, 1):
        page = 1
        while page <= max_pages:
            body = build_body(
                ep,
                window if ep["time_mode"] != "none" else None,
                page,
                page_size,
                args.date_type,
                args.status,
                extra,
                args.wms_co_id,
                args.shop_id,
            )
            resp = client.call(method, body)
            payload = unwrap_payload(resp)
            rows, payload = pick_rows(payload, ep.get("item_key"))
            pages += 1
            if args.verbose:
                log("  片 {} 第 {} 页 -> {} 条".format(idx, page, len(rows)))
            for row in rows:
                key = dedupe_key(row, tuple(ep.get("pk") or ()))
                if key in seen:
                    continue
                seen.add(key)
                rows_all.append(row)
                if args.max_rows and len(rows_all) >= args.max_rows:
                    log("已达 --max-rows 上限 {}".format(args.max_rows), "WARN")
                    break
            if args.max_rows and len(rows_all) >= args.max_rows:
                break
            if not rows or not has_more(payload, page, page_size, len(rows)):
                break
            page += 1
        if args.max_rows and len(rows_all) >= args.max_rows:
            break
        if idx % 5 == 0 or idx == len(windows):
            log("  进度 {}/{} 时间片, 累计 {} 条".format(idx, len(windows), len(rows_all)))

    log("抓取完成: {} 条, 共 {} 页请求".format(len(rows_all), pages))
    return {"name": name, "method": method, "rows": rows_all, "start": start, "end": end}
