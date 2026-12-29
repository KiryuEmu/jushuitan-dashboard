"""录制 profile 的读写与校验(只有带 request 段的 JSON 才是数据集)。"""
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

def _profile_dir(args: argparse.Namespace) -> Optional[Path]:
    value = getattr(args, "profile_dir", None)
    return Path(value) if value else None


def _replace_query(url: str, key: str, value: str) -> str:
    parts = urlsplit(url)
    query = dict(parse_qsl(parts.query, keep_blank_values=True))
    query[key] = value
    return urlunsplit((parts.scheme, parts.netloc, parts.path, urlencode(query), parts.fragment))


# ---------------------------------------------------------------------------
# profile 读写
# ---------------------------------------------------------------------------


def profile_path(name: str) -> Path:
    return webcfg.PROFILES_DIR / "{}.json".format(name)


def load_profile(name_or_path: str) -> Dict[str, Any]:
    path = Path(name_or_path)
    if not path.exists():
        path = profile_path(name_or_path)
    if not path.exists():
        raise WebError("找不到 profile: {} (先用 record 录制)".format(name_or_path))
    try:
        profile = json.loads(path.read_text(encoding="utf-8"))
    except ValueError as exc:
        raise WebError("{} 不是合法的 JSON, 不像录制结果: {}".format(path, exc))
    # 只认 record 录出来的文件; 登录态备份(_chrome.state.json)也放在这里, 别被当成数据集
    if not isinstance(profile, dict) or not isinstance(profile.get("request"), dict):
        raise WebError("{} 不是录制出来的数据集(缺少 request 段)。如果你选的是 _chrome.state, 那是登录态备份,"
                       " 请用 record 命令录制一个列表".format(path.name))
    return profile


def save_profile(profile: Dict[str, Any]) -> Path:
    webcfg.PROFILES_DIR.mkdir(parents=True, exist_ok=True)
    path = profile_path(profile["name"])
    path.write_text(json.dumps(profile, ensure_ascii=False, indent=2), encoding="utf-8")
    return path
