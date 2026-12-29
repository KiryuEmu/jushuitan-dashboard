"""网页版命令入口: login / status / profiles / record / test / pull / dom / orders / costs / selftest。"""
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

from .commands import (cmd_dom, cmd_profiles, cmd_pull, cmd_record, cmd_test,
                       _interactive_wait)  # noqa: F401
from .check import cmd_check
from .costs import cmd_costs
from .login import LOGIN_MODES, cmd_login, cmd_status
from .orders import cmd_orders
from .session import Session  # noqa: F401

def cmd_selftest(args: argparse.Namespace, cfg: WebConfig) -> int:
    import subprocess
    if getattr(sys, "frozen", False):
        raise WebError("打包版不含离线自测脚本(web_test.py); 要自测请在源码目录运行 python jst_web.py selftest")
    script = HERE / "web_test.py"
    if not script.exists():
        raise WebError("缺少 web_test.py, 无法自测")
    return subprocess.call([sys.executable, str(script)])

def build_parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(
        prog="jst_web.py",
        description="直接抓取聚水潭 ERP 网页版数据(浏览器登录态 + 接口重放)",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="""例子:
  python jst_web.py login
  python jst_web.py record orders --start-url https://www.erp321.com/
  python jst_web.py test orders
  python jst_web.py pull orders --days 30 --format csv,xlsx,sqlite --cn-headers
  python jst_web.py pull orders --extra status=Sent --max-pages 5 --dry-run -v
  python jst_web.py orders --days 7            # 一键抓订单列表(不用录制, 需要已登录)
  python jst_web.py costs                      # 一键抓商品成本价(日报算利润用, 不用录制)
  python jst_web.py check @orders             # 抓取前自检(只读)
  python jst_web.py dom --url "https://..." --table "#grid" --next ".el-pagination .btn-next" --name orders
  python jst_web.py selftest
""")
    ap.add_argument("--config", default=str(HERE / "web_config.ini"))
    ap.add_argument("--profiles-dir", default=None, help="录制的数据集存放目录(默认 web_profiles)")
    ap.add_argument("-v", "--verbose", action="store_true")
    sub = ap.add_subparsers(dest="cmd")

    def base(p: argparse.ArgumentParser, headless_default: bool = False) -> None:
        p.add_argument("--channel", default=None, help="浏览器通道: chrome / msedge, 默认读配置")
        p.add_argument("--profile-dir", default=None, help="浏览器登录态目录")

    p_login = sub.add_parser("login", help="打开聚水潭官方登录页登录一次(保存登录态)")
    p_login.add_argument("--url", default=None)
    p_login.add_argument("--mode", default="manual", choices=list(LOGIN_MODES),
                         help="登录方式: password=账号密码 / qr=扫码 / sms=短信验证 / manual=手动")
    p_login.add_argument("--user", default=None, help="账号(邮箱/手机号), 也可用环境变量 JST_WEB_USER")
    p_login.add_argument("--password", default=None, help="密码, 也可用环境变量 JST_WEB_PASS(推荐, 不进命令行)")
    p_login.add_argument("--auto", action="store_true",
                         help="自动检测登录成功并保存(最多等 --wait-login 秒); 配合网页版「我已登录完成」使用")
    p_login.add_argument("--wait-login", type=int, default=300, help="--auto 时最多等多少秒")
    p_login.add_argument("--wait-seconds", type=int, default=0, help="老用法: 盲等 N 秒")
    base(p_login)
    p_login.set_defaults(func=cmd_login)

    p_status = sub.add_parser("status", help="查看登录态(本地 Cookie / 在线校验)")
    p_status.add_argument("--probe", action="store_true", help="打开无头浏览器真的访问一次 probe_url 校验")
    p_status.add_argument("--probe-url", default=None, help="受保护页面地址(默认读 [browser] probe_url)")
    p_status.add_argument("--json", action="store_true", help="输出 JSON(给看板用)")
    base(p_status)
    p_status.set_defaults(func=cmd_status)

    p_profiles = sub.add_parser("profiles", help="查看已录制的数据集")
    p_profiles.set_defaults(func=cmd_profiles)

    p_record = sub.add_parser("record", help="录制某个列表页的数据接口")
    p_record.add_argument("name", help="数据集名字, 例如 orders")
    p_record.add_argument("--start-url", default=None)
    p_record.add_argument("--seconds", type=int, default=0, help="自动录制 N 秒(不做交互, 测试用)")
    base(p_record)
    p_record.set_defaults(func=cmd_record)

    p_test = sub.add_parser("test", help="抓第一页看看字段")
    p_test.add_argument("profile")
    p_test.add_argument("--page", type=int, default=1)
    p_test.add_argument("--page-size", type=int, default=0)
    p_test.add_argument("--via-page", action="store_true", help="在页面里发请求(带页面上下文)")
    p_test.add_argument("--headless", action="store_true")
    p_test.add_argument("--dump", action="store_true")
    base(p_test)
    p_test.set_defaults(func=cmd_test)

    def output_args(p: argparse.ArgumentParser) -> None:
        p.add_argument("--format", default=None, help="csv,xlsx,jsonl,sqlite 组合, 默认读配置")
        p.add_argument("--cn-headers", action="store_true", help="中文表头")
        p.add_argument("--out-dir", default=None, help="输出目录(默认脚本目录下的 Daily IO)")
        p.add_argument("--name-by-time", dest="name_by_time", action="store_true", default=None,
                       help="文件名只用抓取时间(精确到秒), 默认读配置")
        p.add_argument("--keep-name", dest="name_by_time", action="store_false", default=None,
                       help="文件名带上数据集名")
        p.add_argument("--sqlite-file", default=None)
        p.add_argument("--dry-run", action="store_true", help="只抓不写文件")

    p_pull = sub.add_parser("pull", help="自动翻页抓完整数据集并导出")
    p_pull.add_argument("profile")
    p_pull.add_argument("--max-pages", type=int, default=0)
    p_pull.add_argument("--page-size", type=int, default=0)
    p_pull.add_argument("--days", type=int, default=0, help="自动填最近 N 天的 start_time/end_time")
    p_pull.add_argument("--extra", action="append", help="附加筛选参数 k=v(可多次, 支持 JSON 值)")
    p_pull.add_argument("--max-rows", type=int, default=0)
    p_pull.add_argument("--via-page", action="store_true")
    p_pull.add_argument("--show", action="store_true", help="显示浏览器窗口(默认无头)")
    output_args(p_pull)
    base(p_pull)
    p_pull.set_defaults(func=cmd_pull)

    p_dom = sub.add_parser("dom", help="直接扒页面表格(接口不是 JSON 时用)")
    p_dom.add_argument("--url", required=True)
    p_dom.add_argument("--table", default="table", help="表格 CSS 选择器")
    p_dom.add_argument("--next", default="", help="下一页按钮 CSS 选择器, 留空表示只抓当前屏")
    p_dom.add_argument("--name", default="dom_table")
    p_dom.add_argument("--max-pages", type=int, default=60)
    p_dom.add_argument("--wait-ms", type=int, default=1200)
    p_dom.add_argument("--show", action="store_true")
    output_args(p_dom)
    base(p_dom)
    p_dom.set_defaults(func=cmd_dom)

    p_orders = sub.add_parser("orders", help="一键抓订单列表(内置, 不用录制; 需要已登录)")
    p_orders.add_argument("--days", type=int, default=0, help="最近 N 天(含今天), 默认 7")
    p_orders.add_argument("--start", default="", help="开始日期 YYYY-MM-DD")
    p_orders.add_argument("--end", default="", help="结束日期 YYYY-MM-DD")
    p_orders.add_argument("--max-pages", type=int, default=0)
    p_orders.add_argument("--max-rows", type=int, default=0)
    p_orders.add_argument("--show", action="store_true", help="显示浏览器窗口(排查用)")
    output_args(p_orders)
    base(p_orders)
    p_orders.set_defaults(func=cmd_orders)

    p_costs = sub.add_parser("costs", help="一键抓商品成本价(内置, 不用录制; 需要已登录)")
    p_costs.add_argument("--max-pages", type=int, default=0)
    p_costs.add_argument("--max-rows", type=int, default=0)
    p_costs.add_argument("--show", action="store_true", help="显示浏览器窗口(排查用)")
    output_args(p_costs)
    base(p_costs)
    p_costs.set_defaults(func=cmd_costs)

    p_check = sub.add_parser("check", help="抓取前自检(只读探测登录态与接口是否可用, 给看板调用)")
    p_check.add_argument("dataset", help="@orders / @costs / 已录制的数据集名")
    base(p_check)
    p_check.set_defaults(func=cmd_check)

    p_self = sub.add_parser("selftest", help="离线自测(不需要真实账号)")
    p_self.set_defaults(func=cmd_selftest)
    return ap


def main(argv: Optional[List[str]] = None) -> int:
    ap = build_parser()
    args = ap.parse_args(argv)
    if getattr(args, "verbose", False):
        pass
    if getattr(args, "profiles_dir", None):
        webcfg.PROFILES_DIR = Path(args.profiles_dir)
        webcfg.PROFILES_DIR.mkdir(parents=True, exist_ok=True)
    cfg = WebConfig(Path(args.config) if args.config and Path(args.config).exists() else None)
    if not getattr(args, "cmd", None):
        ap.print_help()
        return 1
    try:
        return args.func(args, cfg)
    except WebError as exc:
        log(str(exc), "ERROR")
        return 2
    except KeyboardInterrupt:
        log("已中断", "WARN")
        return 130
