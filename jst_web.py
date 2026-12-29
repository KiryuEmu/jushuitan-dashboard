#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""兼容入口: 聚水潭网页版抓取脚本。功能已重构进 jushuitan.web 包, 命令用法不变。

    python jst_web.py login / record orders / test orders / pull orders / profiles
                      / orders --days 7 / costs / dom / selftest
"""
import sys
from pathlib import Path

_ROOT = Path(__file__).resolve().parent
if str(_ROOT) not in sys.path:
    sys.path.append(str(_ROOT))

from jushuitan.common import *  # noqa: E402,F401,F403
from jushuitan.common import _setup_console  # noqa: E402,F401
from jushuitan.errors import *  # noqa: E402,F401,F403
from jushuitan.export import *  # noqa: E402,F401,F403
from jushuitan.web.config import *  # noqa: E402,F401,F403
from jushuitan.web.config import (  # noqa: E402,F401
    DEFAULT_LOGIN_URL, DEFAULT_PROFILE_DIR, PROFILES_DIR, LOGIN_URL_HINTS, PAGE_KEYS,
    SIZE_KEYS, TOTAL_KEYS, CODE_KEYS, MSG_KEYS, LIST_NAME_HINTS, WebConfig,
    set_path, get_path, find_arrays, find_key, to_int,
)
from jushuitan.web.session import *  # noqa: E402,F401,F403
from jushuitan.web.session import sync_playwright  # noqa: E402,F401
from jushuitan.web.recorder import *  # noqa: E402,F401,F403
from jushuitan.web.profiles import *  # noqa: E402,F401,F403
from jushuitan.web.profiles import _profile_dir, _replace_query, profile_path, load_profile, save_profile  # noqa: E402,F401
from jushuitan.web.scraper import *  # noqa: E402,F401,F403
from jushuitan.web.scraper import DOM_EXTRACT_JS, DOM_NEXT_JS, export_rows, print_summary  # noqa: E402,F401
from jushuitan.web.login import *  # noqa: E402,F401,F403
from jushuitan.web.login import LOGIN_MODES  # noqa: E402,F401
from jushuitan.web.commands import *  # noqa: E402,F401,F403
from jushuitan.web.commands import _interactive_wait  # noqa: E402,F401
from jushuitan.web.orders import *  # noqa: E402,F401,F403
from jushuitan.web.orders import _order_dt, _orders_parse, _parse_date_arg  # noqa: E402,F401
from jushuitan.web.costs import *  # noqa: E402,F401,F403
from jushuitan.web.costs import _costs_call, _costs_clean, _costs_parse, _costs_request  # noqa: E402,F401
from jushuitan.web.check import *  # noqa: E402,F401,F403
from jushuitan.web.check import PREFLIGHT_MARK, cmd_check  # noqa: E402,F401
from jushuitan.web.login import (  # noqa: E402,F401
    _login_fill_password, _login_succeeded, _login_switch_tab, _mask_name,
)
from jushuitan.web.registry import BUILTIN_COSTS, BUILTIN_ORDERS, BUILTIN_DATASETS  # noqa: E402,F401
from jushuitan.web.cli import *  # noqa: E402,F401,F403
from jushuitan.web.cli import build_parser, main  # noqa: E402,F401

if __name__ == "__main__":
    raise SystemExit(main())
