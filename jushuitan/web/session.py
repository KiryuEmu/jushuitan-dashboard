"""浏览器会话: 持久化用户目录 + Cookie 备份/恢复 + 有头/无头模式。"""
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
from ..runtime import prepare_runtime_temp
from . import config as webcfg
from .config import *  # noqa: F401,F403

try:
    from playwright.sync_api import Error as PWError
    from playwright.sync_api import TimeoutError as PWTimeout
    from playwright.sync_api import sync_playwright
except Exception:  # pragma: no cover - 没装 playwright 时的友好提示
    sync_playwright = None  # type: ignore[assignment]
    PWError = Exception  # type: ignore[assignment,misc]
    PWTimeout = Exception  # type: ignore[assignment,misc]

class Session(object):
    """一个持久化的浏览器会话: 登录态存在 user_data_dir 里, 下次直接复用。"""

    def __init__(self, cfg: WebConfig, headless: Optional[bool] = None, channel: Optional[str] = None,
                 profile_dir: Optional[Path] = None, slow_mo: int = 0):
        self.cfg = cfg
        self.headless = bool(cfg.getint("browser", "headless", 0)) if headless is None else headless
        self.channel = channel if channel is not None else (cfg.get("browser", "channel", "chrome") or None)
        raw_profile = Path(profile_dir) if profile_dir else Path(
            cfg.get("browser", "profile_dir", str(webcfg.DEFAULT_PROFILE_DIR)))
        # 配置里写的是相对路径(如 web_profiles/_chrome)时, 按脚本/exe 所在目录解析, 不受启动目录影响
        if not raw_profile.is_absolute():
            raw_profile = HERE / raw_profile
        self.profile_dir = raw_profile
        self.timeout_ms = cfg.getint("browser", "timeout", 45) * 1000
        self.slow_mo = slow_mo
        self._pw = None
        self.context = None
        self.channel_used: Optional[str] = None

    # ---- 生命周期 ----
    def start(self) -> "Session":
        if sync_playwright is None:
            raise WebError(
                "没有找到 playwright。请先安装:\n"
                "    python -m pip install playwright\n"
                "浏览器用本机已安装的 Chrome 即可(不需要 playwright install)。"
            )
        self.profile_dir.mkdir(parents=True, exist_ok=True)
        # 先把 TEMP/TMP 指到应用自己的可写临时目录, 避免打包版/受限环境下 Playwright 的
        # node 驱动在系统 %TEMP% 里 mkdtemp 报 EPERM(表现为"无法启动浏览器")。
        try:
            runtime_tmp = prepare_runtime_temp()
            if runtime_tmp.get("error"):
                log("警告: " + runtime_tmp["error"], "WARN")
        except Exception as exc:  # 自修复绝不能反过来阻止启动
            log("警告: 准备浏览器临时目录失败: {}".format(exc), "WARN")
        self._pw = sync_playwright().start()
        args = ["--disable-blink-features=AutomationControlled", "--no-first-run",
                "--no-default-browser-check"]
        base = dict(
            user_data_dir=str(self.profile_dir),
            headless=self.headless,
            locale="zh-CN",
            timezone_id="Asia/Shanghai",
            slow_mo=self.slow_mo,
            args=args,
        )
        if self.headless:
            base["viewport"] = {"width": 1440, "height": 900}
        else:
            # 有头窗口(登录/录制): 不要固定 1440x900 的视口。屏幕缩放 125%/150% 时
            # 这个视口会把窗口底边顶出屏幕, 而聚水潭页面 body 是 overflow:hidden,
            # 导致最底下的翻页条永远滚不到; 改为跟随真实窗口并最大化。
            base["no_viewport"] = True
            args.append("--start-maximized")
        errors = []
        # 依次尝试: 配置的通道 -> Chrome -> Edge -> Playwright 自带 Chromium。
        # 别的电脑上可能只有 Edge(没装 Chrome), 这样也能正常跑, 不会一上来就失败。
        channels: List[Optional[str]] = []
        for ch in [self.channel, "chrome", "msedge", None]:
            if ch not in channels:
                channels.append(ch)
        for channel in channels:
            try:
                self.context = self._pw.chromium.launch_persistent_context(channel=channel, **base)
                self.channel_used = channel or "chromium"
                break
            except Exception as exc:  # 换下一个通道再试
                errors.append("{}: {}".format(channel or "自带 chromium", str(exc).splitlines()[0]))
        if self.context is None:
            self._pw.stop()
            raise WebError(
                "无法启动浏览器, 试过:\n  " + "\n  ".join(errors) +
                "\n建议: 确认本机装有 Google Chrome 或 Microsoft Edge, 或执行 python -m playwright install chromium"
            )
        self.context.set_default_timeout(self.timeout_ms)
        # 会话型 Cookie(没有过期时间的)在关浏览器时不会写进 user_data_dir,
        # 这里额外存一份再补回来, 免得每次 pull 都要重新登录。
        self.restored_cookies = self.load_cookies()
        if self.restored_cookies:
            log("已恢复上次登录的 {} 个 Cookie(会话型 Cookie 已补回)".format(self.restored_cookies))
        return self

    # ---- Cookie 兜底持久化 ----
    @property
    def state_file(self) -> Path:
        return self.profile_dir.parent / (self.profile_dir.name + ".state.json")

    def save_cookies(self) -> None:
        if self.context is None:
            return
        try:
            cookies = self.context.cookies()
        except Exception:  # 浏览器已经被关掉/崩溃
            return
        if not cookies:
            return
        try:
            self.state_file.parent.mkdir(parents=True, exist_ok=True)
            self.state_file.write_text(json.dumps({"cookies": cookies}, ensure_ascii=False),
                                       encoding="utf-8")
        except OSError:
            pass

    def load_cookies(self) -> int:
        path = self.state_file
        if self.context is None or not path.exists():
            return 0
        try:
            cookies = (json.loads(path.read_text(encoding="utf-8")) or {}).get("cookies") or []
        except (ValueError, OSError):
            return 0
        if not cookies:
            return 0
        # 只在浏览器资料里没有这个 Cookie 时才补: 浏览器目录里的 Cookie 往往比 state 备份新,
        # 老备份覆盖新 Cookie 会导致本来有效的登录态变成 token 失效; 已过期的也不补。
        try:
            existing = {(c.get("name"), c.get("domain"), c.get("path") or "/")
                        for c in self.context.cookies()}
        except Exception:
            existing = set()
        now = time.time()
        todo = []
        for c in cookies:
            if not isinstance(c, dict) or not c.get("name"):
                continue
            key = (c.get("name"), c.get("domain"), c.get("path") or "/")
            if key in existing:
                continue
            exp = c.get("expires")
            if isinstance(exp, (int, float)) and 0 < exp < now:
                continue
            todo.append(c)
        if not todo:
            return 0
        try:
            self.context.add_cookies(todo)
        except Exception:
            return 0
        return len(todo)

    def close(self) -> None:
        try:
            if self.context is not None:
                self.save_cookies()
                self.context.close()
        finally:
            if self._pw is not None:
                self._pw.stop()
            self.context = None
            self._pw = None

    def __enter__(self) -> "Session":
        return self.start()

    def __exit__(self, exc_type, exc, tb) -> None:
        self.close()

    # ---- 页面 ----
    def page(self):
        if not self.context.pages:
            return self.context.new_page()
        return self.context.pages[0]

    def goto(self, url: str):
        page = self.page()
        page.goto(url, wait_until="domcontentloaded", timeout=self.timeout_ms)
        return page

    # ---- 登录态检查 ----
    def cookie_summary(self) -> Dict[str, int]:
        counts: Dict[str, int] = {}
        for cookie in self.context.cookies():
            domain = cookie.get("domain", "")
            counts[domain] = counts.get(domain, 0) + 1
        return counts

    def looks_logged_in(self, probe_url: Optional[str] = None) -> bool:
        page = self.page()
        current = page.url or ""
        if any(hint in current.lower() for hint in LOGIN_URL_HINTS):
            return False
        if probe_url:
            try:
                page.goto(probe_url, wait_until="domcontentloaded", timeout=self.timeout_ms)
            except PWError:
                pass
            current = page.url or ""
            if any(hint in current.lower() for hint in LOGIN_URL_HINTS):
                return False
        return bool(self.cookie_summary())
