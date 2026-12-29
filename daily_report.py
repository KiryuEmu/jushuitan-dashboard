#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""兼容入口: 销售日报脚本。功能已重构进 jushuitan.report 包, 命令用法不变。

    python daily_report.py --input "Daily IO/订单.xlsx" [--cost "Daily IO/商品成本价.xlsx"] [--all-dates]
"""
import sys
from pathlib import Path

_ROOT = Path(__file__).resolve().parent
if str(_ROOT) not in sys.path:
    sys.path.append(str(_ROOT))

from jushuitan.report.daily import *  # noqa: E402,F401,F403
from jushuitan.report.daily import _setup_console  # noqa: E402,F401

if __name__ == "__main__":
    sys.exit(main())
