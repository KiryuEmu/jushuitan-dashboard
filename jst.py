#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""兼容入口: 聚水潭开放平台抓取脚本。功能已重构进 jushuitan 包, 命令用法不变。

    python jst.py init / selftest / test / pull orders --days 7 / endpoints / raw
"""
import sys
from pathlib import Path

_ROOT = Path(__file__).resolve().parent
if str(_ROOT) not in sys.path:
    sys.path.append(str(_ROOT))

from jushuitan.common import *  # noqa: E402,F401,F403
from jushuitan.common import _setup_console  # noqa: E402,F401
from jushuitan.config import *  # noqa: E402,F401,F403
from jushuitan.errors import *  # noqa: E402,F401,F403
from jushuitan.export import *  # noqa: E402,F401,F403
from jushuitan.export import _fill_sheet, _sheet_title  # noqa: E402,F401
from jushuitan.fields import *  # noqa: E402,F401,F403
from jushuitan.openapi.client import *  # noqa: E402,F401,F403
from jushuitan.openapi.endpoints import *  # noqa: E402,F401,F403
from jushuitan.openapi.service import *  # noqa: E402,F401,F403
from jushuitan.openapi.cli import *  # noqa: E402,F401,F403

if __name__ == "__main__":
    sys.exit(main())
