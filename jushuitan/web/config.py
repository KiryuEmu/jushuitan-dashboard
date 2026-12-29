"""网页版配置与常量: WebConfig、JSON 路径工具、登录态目录。"""
from __future__ import annotations
import json
import re
import sys
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from ..common import HERE, log, truthy
from ..config import Config

PROFILES_DIR = HERE / "web_profiles"
DEFAULT_LOGIN_URL = "https://www.erp321.com/login.aspx"
DEFAULT_PROFILE_DIR = PROFILES_DIR / "_chrome"

PAGE_KEYS = ["page_index", "pageIndex", "pageNo", "page_no", "pageNum", "page_num",
             "currentPage", "current_page", "current", "page", "pageIndexNum"]
SIZE_KEYS = ["page_size", "pageSize", "page_size_num", "pageSizeNum", "limit", "size", "rows", "num"]
TOTAL_KEYS = ["total", "total_count", "totalCount", "data_count", "dataCount", "count",
              "recordsTotal", "recordsFiltered", "records_count", "totalNum", "total_num"]
CODE_KEYS = ["code", "errno", "errcode", "status", "ret", "result"]
MSG_KEYS = ["msg", "message", "error", "errmsg", "err_msg"]
LIST_NAME_HINTS = ("rows", "list", "data", "items", "records", "datas", "result", "content")
LOGIN_URL_HINTS = ("login", "passport", "signin", "sso")

class WebConfig(object):
    def __init__(self, path: Optional[Path]):
        self.cfg = Config(path)  # 复用 jst.Config(它按 [section] key 读取)
        self.path = path

    def get(self, section: str, key: str, default: str = "") -> str:
        try:
            return self.cfg.get(section, key) or default
        except Exception:
            return default

    def getint(self, section: str, key: str, default: int = 0) -> int:
        raw = self.get(section, key, "")
        try:
            return int(raw) if raw != "" else default
        except ValueError:
            return default

def set_path(obj: Any, path: str, value: Any) -> Any:
    """按 'a.b.0.c' 这样的路径写值(数字段当作列表下标)。"""
    parts = path.split(".")
    cur = obj
    for i, part in enumerate(parts[:-1]):
        nxt = parts[i + 1]
        if isinstance(cur, list):
            idx = int(part)
            cur = cur[idx]
        else:
            if part not in cur or cur[part] is None:
                cur[part] = [] if nxt.isdigit() else {}
            cur = cur[part]
    last = parts[-1]
    if isinstance(cur, list):
        cur[int(last)] = value
    else:
        cur[last] = value
    return obj


def get_path(obj: Any, path: str) -> Any:
    if not path:
        return obj
    cur = obj
    for part in path.split("."):
        if isinstance(cur, list):
            cur = cur[int(part)]
        elif isinstance(cur, dict):
            if part not in cur:
                return None
            cur = cur[part]
        else:
            return None
    return cur


def find_arrays(obj: Any, path: str = "", depth: int = 0, out: Optional[List[Tuple[str, List[Any]]]] = None) -> List[Tuple[str, List[Any]]]:
    """找出 JSON 里所有"元素是对象的数组", 返回 [(路径, 数组)]。"""
    out = [] if out is None else out
    if depth > 6:
        return out
    if isinstance(obj, dict):
        for key, value in obj.items():
            find_arrays(value, "{}.{}".format(path, key) if path else str(key), depth + 1, out)
    elif isinstance(obj, list):
        if obj and all(isinstance(x, dict) for x in obj):
            out.append((path or "(root)", obj))
        elif obj and all(isinstance(x, list) for x in obj):
            find_arrays(obj[0], path + ".0" if path else "0", depth + 1, out)
    return out


def find_key(obj: Any, keys: List[str], depth: int = 0) -> Tuple[Optional[str], Any]:
    """在 JSON 里找第一个命中的键(浅层优先), 返回 (路径, 值)。"""
    if depth > 4:
        return None, None
    if isinstance(obj, dict):
        for want in keys:  # 优先精确匹配
            for key, value in obj.items():
                if str(key).lower() == want.lower() and not isinstance(value, (dict, list)):
                    return key, value
        for key, value in obj.items():
            found_path, found_val = find_key(value, keys, depth + 1)
            if found_path:
                return "{}.{}".format(key, found_path), found_val
    elif isinstance(obj, list) and obj:
        return find_key(obj[0], keys, depth + 1)
    return None, None


def to_int(value: Any) -> Optional[int]:
    try:
        if isinstance(value, bool):
            return None
        return int(str(value))
    except (TypeError, ValueError):
        return None
