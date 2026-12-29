"""网页版命令: profiles / record / test / pull / dom。"""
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

from .login import cmd_status  # noqa: F401
from .session import Session
from .profiles import _profile_dir, _replace_query, load_profile, profile_path, save_profile
from .recorder import NetRecorder, build_profile
from .scraper import DOM_EXTRACT_JS, DOM_NEXT_JS, WebScraper, export_rows, print_summary

def cmd_profiles(args: argparse.Namespace, cfg: WebConfig) -> int:
    webcfg.PROFILES_DIR.mkdir(parents=True, exist_ok=True)
    files = sorted(webcfg.PROFILES_DIR.glob("*.json"))
    if not files:
        log("还没有录制的数据集。先运行: python jst_web.py record orders --start-url {}".format(
            cfg.get("browser", "login_url", webcfg.DEFAULT_LOGIN_URL)))
        return 0
    print()
    print("{:<14} {:<12} {:<9} {:<8} {}".format("名称", "创建时间", "分页方式", "去重字段", "列表字段"))
    for path in files:
        try:
            profile = json.loads(path.read_text(encoding="utf-8"))
        except ValueError:
            continue
        if not isinstance(profile, dict) or not isinstance(profile.get("request"), dict):
            continue  # 登录态备份(_chrome.state.json)之类, 不是数据集
        paging = (profile.get("paging") or {}).get("style", "-")
        print("{:<14} {:<12} {:<9} {:<8} {}".format(
            profile.get("name", path.stem), (profile.get("created") or "")[5:16], paging,
            ",".join(profile.get("dedupe_keys") or []) or "-", ", ".join(profile.get("sample_keys", [])[:4])))
    print()
    return 0

def _interactive_wait(args: argparse.Namespace, message: str) -> None:
    if args.seconds:
        log("{} 秒后自动停止...".format(args.seconds))
        try:
            input(message + " (或等待 {} 秒) > ".format(args.seconds))
        except (EOFError, KeyboardInterrupt):
            pass
    else:
        try:
            input(message)
        except (EOFError, KeyboardInterrupt):
            pass


def cmd_record(args: argparse.Namespace, cfg: WebConfig) -> int:
    start_url = args.start_url or cfg.get("browser", "login_url", webcfg.DEFAULT_LOGIN_URL)
    with Session(cfg, headless=False, channel=args.channel,
                 profile_dir=_profile_dir(args)) as session:
        page = session.page()
        recorder = NetRecorder(page)
        # 登录后系统可能开新标签页, 新页面上的接口也要录
        session.context.on("page", lambda pg: pg.on("response", recorder._on_response))
        log("浏览器已打开: {}".format(start_url))
        session.goto(start_url)
        log("请在浏览器里: 1) 登录(如果还没登录)  2) 打开你要抓的那个列表页  3) 选好条件点查询")
        log("等数据出现在页面上、翻一两页确认能翻页, 然后回到看板点「完成录制」(命令行里是按回车)。")
        if args.seconds:
            log("{} 秒后自动结束录制...".format(args.seconds))
            # 用 playwright 自己的等待: time.sleep 会卡住事件循环, page.on("response") 回调就收不到了
            page.wait_for_timeout(int(args.seconds * 1000))
        else:
            _interactive_wait(args, "数据出来后按回车结束录制")
        # 再空转一小会儿, 把还在管道里的响应事件派发完
        page.wait_for_timeout(300)
        choice = recorder.best()
        if not choice:
            log("没有捕捉到任何 JSON 列表请求。可能原因: 页面数据是服务端渲染(HTML), "
                "或你还没点查询, 或接口不是 JSON。可改用 dom 命令直接扒表格。", "ERROR")
            return 2
        profile = build_profile(args.name, choice, page.url)
        path = save_profile(profile)
        entry = choice["entry"]
        log("已保存: {}".format(path))
        log("识别为列表请求: {} {}".format(entry["method"], entry["url"].split("?")[0]))
        log("数据字段在: {} ({} 条)".format(profile["list_path"], choice["array"]["count"]))
        log("分页方式: {} 页码字段={} 每页字段={}".format(
            profile["paging"]["style"], profile["paging"]["page_field"] or profile["paging"]["url_param"],
            profile["paging"]["size_field"]))
        if profile["paging"]["style"] == "none":
            log("没识别出分页参数, pull 时可能只能拿到第一页, 可以手动改 {} 里的 paging 段。".format(path), "WARN")
        log("下一步: python jst_web.py test {}".format(args.name))
    return 0


def cmd_test(args: argparse.Namespace, cfg: WebConfig) -> int:
    profile = load_profile(args.profile)
    with Session(cfg, headless=args.headless, channel=args.channel,
                 profile_dir=_profile_dir(args)) as session:
        scraper = WebScraper(session)
        payload = scraper.fetch_page(profile, args.page, args.page_size, via_page=args.via_page)
        rows = scraper.extract_rows(profile, payload)
        log("第 {} 页取到 {} 条".format(args.page, len(rows)))
        if rows:
            print(json.dumps(rows[0], ensure_ascii=False, indent=2)[:1500])
        if args.dump:
            print(json.dumps(payload, ensure_ascii=False)[:4000])
    return 0


def cmd_pull(args: argparse.Namespace, cfg: WebConfig) -> int:
    profile = load_profile(args.profile)
    max_pages = args.max_pages or cfg.getint("pull", "max_pages", 200)
    page_size = args.page_size or None
    extra: Dict[str, Any] = {}
    for item in args.extra or []:
        if "=" not in item:
            raise WebError("--extra 需要 k=v 形式: {}".format(item))
        key, _, value = item.partition("=")
        try:
            extra[key] = json.loads(value)
        except ValueError:
            extra[key] = value
    if args.days:
        now = datetime.now()
        start = now - timedelta(days=args.days)
        extra.setdefault("start_time", start.strftime("%Y-%m-%d %H:%M:%S"))
        extra.setdefault("end_time", now.strftime("%Y-%m-%d %H:%M:%S"))
    with Session(cfg, headless=not args.show, channel=args.channel,
                 profile_dir=_profile_dir(args)) as session:
        scraper = WebScraper(session)
        result = scraper.pull(profile, max_pages=max_pages, page_size=page_size,
                              extra=extra or None, via_page=args.via_page,
                              max_rows=args.max_rows)
        if args.dry_run:
            log("--dry-run: 不写文件, 只统计")
            print_summary(result, [])
            return 0
        paths = export_rows(result, cfg, args, profile["name"])
        print_summary(result, paths)
    return 0


def cmd_dom(args: argparse.Namespace, cfg: WebConfig) -> int:
    with Session(cfg, headless=not args.show, channel=args.channel,
                 profile_dir=_profile_dir(args)) as session:
        scraper = WebScraper(session)
        result = scraper.dom_pull(args.url, args.table, args.next or "",
                                  max_pages=args.max_pages, page_wait_ms=args.wait_ms)
        paths = export_rows(result, cfg, args, args.name)
        print_summary(result, paths)
    return 0
