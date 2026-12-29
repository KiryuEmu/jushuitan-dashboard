"""录制: 监听页面 XHR/fetch 响应, 自动识别列表数据接口并生成 profile。"""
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

class NetRecorder(object):
    """监听页面发出的 XHR/fetch, 把 JSON 响应收集起来。"""

    def __init__(self, page, max_entries: int = 200):
        self.entries: List[Dict[str, Any]] = []
        self.max_entries = max_entries
        page.on("response", self._on_response)

    def _on_response(self, response) -> None:
        try:
            request = response.request
            if request.resource_type not in ("xhr", "fetch"):
                return
            content_type = (response.headers or {}).get("content-type", "")
            if "json" not in content_type.lower():
                return
            body = response.text()
            if not body or len(body) > 8 * 1024 * 1024:
                return
            payload = json.loads(body)
        except Exception:
            return
        arrays = find_arrays(payload)
        if not arrays:
            return
        entry = {
            "url": request.url,
            "method": request.method,
            "post_data": request.post_data,
            "headers": self._clean_headers(request.headers),
            "status": response.status,
            "payload": payload,
            "arrays": [{"path": path, "count": len(rows), "keys": list(rows[0].keys())[:40]}
                       for path, rows in arrays],
            "rows_total": max(len(rows) for _, rows in arrays),
        }
        self.entries.append(entry)
        if len(self.entries) > self.max_entries:
            del self.entries[0]

    @staticmethod
    def _clean_headers(headers: Dict[str, str]) -> Dict[str, str]:
        keep = {}
        for key, value in (headers or {}).items():
            low = key.lower()
            if low in ("cookie", "authorization", "content-length", "host", "connection",
                       "accept-encoding", "user-agent", "referer", "origin", "sec-ch-ua"):
                continue
            keep[key] = value
        return keep

    # ---- 选优 ----
    def best(self) -> Optional[Dict[str, Any]]:
        scored = []
        for entry in self.entries:
            for arr in entry["arrays"]:
                path = arr["path"]
                score = arr["count"] * 2
                if any(hint in path.lower() for hint in LIST_NAME_HINTS):
                    score += 60
                if entry["method"] == "POST":
                    score += 10
                if arr["count"] >= 5:
                    score += 30
                scored.append((score, entry, arr))
        if not scored:
            return None
        scored.sort(key=lambda item: -item[0])
        return {"entry": scored[0][1], "array": scored[0][2]}


def detect_paging(entry: Dict[str, Any], list_path: str) -> Dict[str, Any]:
    """猜分页参数: 请求体里的页码/每页条数, 或 URL 查询参数。"""
    info: Dict[str, Any] = {
        "style": "none", "page_field": None, "size_field": None,
        "page_start": 1, "size": None, "body_path": None, "url_param": None,
    }
    post_data = entry.get("post_data")
    body = None
    if post_data:
        try:
            body = json.loads(post_data)
        except ValueError:
            body = None
    if isinstance(body, dict):
        page_path, page_val = find_key(body, PAGE_KEYS)
        size_path, size_val = find_key(body, SIZE_KEYS)
        if page_path:
            info.update({
                "style": "body", "page_field": page_path, "size_field": size_path,
                "page_start": to_int(page_val) or 1, "size": to_int(size_val),
            })
            return info
    query = dict(parse_qsl(urlsplit(entry["url"]).query, keep_blank_values=True))
    for name in PAGE_KEYS:
        if name in query:
            info.update({
                "style": "url", "url_param": name,
                "page_start": to_int(query[name]) or 1,
                "size": to_int(query.get("page_size") or query.get("pageSize") or query.get("limit")),
            })
            return info
    payload = entry.get("payload")
    total_path, _ = find_key(payload, TOTAL_KEYS)
    if total_path:
        info["style"] = "single"
        info["size"] = None
    return info


def build_profile(name: str, choice: Dict[str, Any], source_page: str) -> Dict[str, Any]:
    entry = choice["entry"]
    array = choice["array"]
    payload = entry.get("payload")
    list_path = array["path"]
    total_path, _ = find_key(payload, TOTAL_KEYS)
    code_path, code_val = find_key(payload, CODE_KEYS)
    msg_path, _ = find_key(payload, MSG_KEYS)
    rows = get_path(payload, list_path) or []
    sample = rows[0] if rows else {}
    dedupe_keys = [k for k in ("o_id", "so_id", "i_id", "sku_id", "id", "order_id")
                   if isinstance(sample, dict) and k in sample]
    body = None
    if entry.get("post_data"):
        try:
            body = json.loads(entry["post_data"])
        except ValueError:
            body = entry["post_data"]
    return {
        "name": name,
        "created": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        "source_page": source_page,
        "request": {
            "url": entry["url"],
            "method": entry["method"],
            "headers": entry["headers"],
            "body": body,
            "body_is_json": isinstance(body, (dict, list)),
        },
        "list_path": list_path,
        "total_path": total_path,
        "code_path": None if code_path is None or code_path == list_path else code_path,
        "msg_path": msg_path,
        "paging": detect_paging(entry, list_path),
        "dedupe_keys": dedupe_keys,
        "sample_keys": list(sample.keys())[:60] if isinstance(sample, dict) else [],
        "note": "",
    }
