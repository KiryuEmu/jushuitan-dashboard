"""聚水潭官方登录: 账号密码/扫码/短信/手动, 登录态保存与状态查看。"""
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
from .profiles import _profile_dir
from .session import Session


LOGIN_MODES = ("password", "qr", "sms", "manual")


def _mask_name(name: str) -> str:
    if len(name) <= 3:
        return name[:1] + "**"
    return name[:3] + "***"


def _login_switch_tab(page, mode: str) -> None:
    """官方登录页默认是账号密码, 这里切到 扫码 / 短信。页面改版时给可读报错。"""
    if mode == "qr":
        # 页面右上角那个二维码图案(.login-switch)才是真正的切换按钮, 文字只是提示
        for selector in (".login-switch___LLIRO", "[class*='login-switch']", "img.toogle-img"):
            try:
                page.click(selector, timeout=4000)
                page.wait_for_timeout(1500)
                log("已切换到「扫码登录」: 用微信或钉钉扫码, 扫码成功会自动检测。")
                return
            except Exception:
                continue
        raise WebError("没找到扫码登录的切换按钮, 页面可能改版了; 可以改用 --mode manual 手动登录")
    if mode == "sms":
        for text in ("短信验证登录",):
            try:
                page.get_by_text(text, exact=False).first.click(timeout=4000)
                page.wait_for_timeout(800)
                log("已切换到「短信验证登录」: 请在窗口里填手机号并收验证码。")
                return
            except Exception:
                continue
        raise WebError("没找到「短信验证登录」入口, 页面可能改版了; 可以改用 --mode manual 手动登录")


def _login_fill_password(page, user: str, password: str) -> None:
    """按官方登录页的控件填账号密码并提交(控件 id: #login_id / #password)。"""
    try:
        page.wait_for_selector("#login_id", timeout=20000)
    except Exception:
        raise WebError("登录页没有出现账号输入框(#login_id), 页面可能改版或网络不通")
    page.fill("#login_id", user)
    page.fill("#password", password)
    try:
        box = page.locator("input.ant-checkbox-input").first
        if not box.is_checked():
            box.check()
    except Exception:
        try:
            page.get_by_text("我已阅读并同意").first.click(timeout=2000)
        except Exception:
            pass
    for selector in ("button:has-text('立即登录')", "button.login-btn___AGd4D"):
        try:
            page.click(selector, timeout=4000)
            log("已用账号 {} 提交登录。若弹出滑块/短信验证, 请在窗口里完成。".format(_mask_name(user)))
            return
        except Exception:
            continue
    raise WebError("没找到「立即登录」按钮, 页面可能改版了")


def _login_succeeded(page, baseline_cookies: int) -> bool:
    """登录成功的判定: URL 必须真的离开登录页, 并且 Cookie 比打开登录页时多。

    只看「登录表单消失」会误判: 切到扫码/短信页后 #login_id 本来就不在, 而登录页
    自己也会下发几个 Cookie(反爬/埋点), 所以必须两个条件同时满足。
    """
    try:
        url = (page.url or "").lower()
        cookies = len(page.context.cookies())
    except Exception:
        return False
    if any(hint in url for hint in LOGIN_URL_HINTS):
        return False
    if cookies <= baseline_cookies:
        return False
    try:
        if page.query_selector("#login_id") is not None:
            return False
    except Exception:
        pass
    return True

def cmd_login(args: argparse.Namespace, cfg: WebConfig) -> int:
    login_url = args.url or cfg.get("browser", "login_url", webcfg.DEFAULT_LOGIN_URL)
    mode = (args.mode or "manual").strip().lower()
    if mode not in LOGIN_MODES:
        raise WebError("未知登录方式: {} (可选: {})".format(mode, ", ".join(LOGIN_MODES)))
    user = (args.user or os.environ.get("JST_WEB_USER")
            or cfg.get("browser", "login_user", "") or "").strip()
    password = (args.password or os.environ.get("JST_WEB_PASS")
                or cfg.get("browser", "login_password", "") or "")
    auto = bool(args.auto)
    wait_limit = max(1, int(args.wait_login or 300))
    session = Session(cfg, headless=False, channel=args.channel,
                      profile_dir=_profile_dir(args))
    cookies: Dict[str, int] = {}
    try:
        session.start()
        session.goto(login_url)
        page = session.page()
        page.wait_for_timeout(1200)  # 等登录页自己的 Cookie(反爬/埋点)下发完, 再记基线
        baseline = len(session.context.cookies())
        log("已打开聚水潭官方登录页: {}".format(login_url))
        if mode == "password":
            if not user or not password:
                raise WebError(
                    "账号密码登录需要账号和密码: 用 --user/--password, "
                    "或环境变量 JST_WEB_USER / JST_WEB_PASS")
            _login_fill_password(page, user, password)
        elif mode in ("qr", "sms"):
            _login_switch_tab(page, mode)
        else:
            log("请在这个窗口里用官方方式登录(账号密码 / 扫码 / 短信验证码都可以)。")

        if auto:
            log("登录成功后会自动检测并保存(最多等 {} 秒); 也可以在面板里随时点「我已登录完成」。".format(wait_limit))
            confirmed = {"done": False}

            def _watch_stdin() -> None:
                try:
                    if sys.stdin.readline():
                        confirmed["done"] = True
                except Exception:
                    pass

            threading.Thread(target=_watch_stdin, name="login-confirm", daemon=True).start()
            deadline = time.time() + wait_limit
            while time.time() < deadline:
                if confirmed["done"]:
                    log("收到「已完成登录」确认")
                    break
                if _login_succeeded(page, baseline):
                    log("检测到登录成功")
                    break
                try:
                    page.wait_for_timeout(1000)
                except Exception:
                    log("浏览器窗口已关闭, 按当前状态保存", "WARN")
                    break
            else:
                log("等待超时, 按当前状态保存", "WARN")
        elif args.wait_seconds:
            log("{} 秒后自动继续...".format(args.wait_seconds))
            page.wait_for_timeout(int(args.wait_seconds * 1000))
        else:
            try:
                input("登录完成后按回车 > ")
            except (EOFError, KeyboardInterrupt):
                pass
        try:
            cookies = session.cookie_summary()
        except Exception:
            cookies = {}
    finally:
        try:
            session.save_cookies()
        except Exception:
            pass
        session.close()

    if not cookies:
        log("没有拿到任何 Cookie, 登录可能没成功。可以重试, 或检查浏览器是否被拦截。", "WARN")
        return 2
    log("登录态已保存到: {} (共 {} 个域名、{} 个 Cookie)".format(
        session.profile_dir, len(cookies), sum(cookies.values())))
    log("后续 pull 会自动复用, 不需要再登录。")
    return 0


def cmd_status(args: argparse.Namespace, cfg: WebConfig) -> int:
    """查看登录态(本地 Cookie 是否还在); --probe 会真的打开无头浏览器校验。"""
    profile_dir = _profile_dir(args) or Path(
        cfg.get("browser", "profile_dir", str(webcfg.DEFAULT_PROFILE_DIR)))
    state_file = profile_dir.parent / (profile_dir.name + ".state.json")
    info: Dict[str, Any] = {
        "logged_in": False,
        "cookies": 0,
        "saved_at": None,
        "age_days": None,
        "profile_dir": str(profile_dir),
        "state_file": str(state_file),
        "login_url": cfg.get("browser", "login_url", webcfg.DEFAULT_LOGIN_URL),
    }
    if state_file.exists():
        try:
            data = json.loads(state_file.read_text(encoding="utf-8")) or {}
            cookies = data.get("cookies") or []
        except (ValueError, OSError):
            cookies = []
        info["cookies"] = len(cookies)
        info["logged_in"] = bool(cookies)
        mtime = datetime.fromtimestamp(state_file.stat().st_mtime)
        info["saved_at"] = mtime.strftime("%Y-%m-%d %H:%M:%S")
        info["age_days"] = round((datetime.now() - mtime).total_seconds() / 86400.0, 1)
    if args.probe:
        probe_url = args.probe_url or cfg.get("browser", "probe_url", "")
        if not probe_url:
            info["probe"] = "skipped"
            info["probe_hint"] = "web_config.ini 里没配 [browser] probe_url, 无法在线校验"
        else:
            try:
                with Session(cfg, headless=True, channel=args.channel,
                             profile_dir=profile_dir) as session:
                    session.goto(probe_url)
                    good = session.looks_logged_in()
                    info["probe"] = "ok" if good else "login"
                    info["probe_url"] = session.page().url
                    info["logged_in"] = bool(info["logged_in"]) and good
            except Exception as exc:
                info["probe"] = "error"
                info["probe_error"] = str(exc).splitlines()[0]
    if args.json:
        print(json.dumps(info, ensure_ascii=False))
    else:
        log("登录态: {}".format("已登录" if info["logged_in"] else "未登录"))
        log("Cookie: {} 个, 保存时间: {}".format(info["cookies"], info["saved_at"] or "-"))
        log("浏览器数据目录: {}".format(info["profile_dir"]))
        if info.get("probe"):
            log("在线校验: {} {}".format(info["probe"], info.get("probe_hint") or info.get("probe_error") or ""))
    return 0  # 是否登录看 JSON 里的 logged_in, 不靠退出码
