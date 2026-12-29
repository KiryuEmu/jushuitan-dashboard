# -*- coding: utf-8 -*-
"""网页版子进程控制: 官方登录窗口 / 录制窗口 / 登录态状态 / 录制 profile 列表。"""
from __future__ import annotations

import configparser
import json
import os
import subprocess
import sys
import threading
import time
from datetime import datetime
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional

from .common import log

_BAD_NAME_CHARS = set('\\/:*?"<>|')
DEFAULT_LOGIN_URL = "https://www.erp321.com/login.aspx"


def looks_like_profile(path: Path) -> bool:
    """web_profiles 里除了数据集, 还放着登录态备份(_chrome.state.json); 只有带 request 段的才是录制结果。"""
    if path.name.startswith("_") or path.name.endswith(".state.json"):
        return False
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return False
    return isinstance(data, dict) and isinstance(data.get("request"), dict)


class WebControl:
    def __init__(self, root: Callable[[], Path], res_dir: Callable[[], Path],
                 frozen: Callable[[], bool], profiles_dir: Callable[[], Optional[Path]],
                 display_path: Callable[[Path], str]):
        self._root = root
        self._res_dir = res_dir
        self._frozen = frozen
        self._profiles_dir = profiles_dir
        self._display_path = display_path
        self.login: Dict[str, Any] = {"status": "idle", "log": [], "started": None,
                                      "ended": None, "exit": None, "mode": "", "proc": None}
        self.login_lock = threading.Lock()
        self.record: Dict[str, Any] = {"status": "idle", "log": [], "started": None,
                                       "ended": None, "exit": None, "name": "", "proc": None}
        self.record_lock = threading.Lock()

    # ------------------------------------------------------------------
    # 路径与状态
    # ------------------------------------------------------------------
    def web_config_path(self) -> Path:
        root = self._root()
        for base in (root, self._res_dir()):
            for name in ("web_config.ini", "web_config.example.ini"):
                path = base / name
                if path.exists():
                    return path
        return root / "web_config.ini"

    def _read_browser_config(self, key: str, fallback: str = "") -> str:
        try:
            parser = configparser.ConfigParser()
            parser.read(str(self.web_config_path()), encoding="utf-8-sig")
            return parser.get("browser", key, fallback=fallback) or ""
        except Exception:
            return fallback

    def web_profile_dir(self) -> Path:
        """网页版浏览器的用户数据目录(登录态就存在这里), 读 web_config.ini 的 [browser] profile_dir。"""
        root = self._root()
        profiles_dir = self._profiles_dir()
        if profiles_dir is not None:      # 测试/自定义: 直接指定录制目录时, 登录态也放在它下面
            return profiles_dir / "_chrome"
        raw = self._read_browser_config("profile_dir", "")
        if raw:
            path = Path(raw)
            return path if path.is_absolute() else (root / path)
        return (profiles_dir or (root / "web_profiles")) / "_chrome"

    def web_login_state(self) -> Dict[str, Any]:
        """本地已保存的登录态(Cookie 文件), 不打开浏览器, 所以很快。"""
        profile_dir = self.web_profile_dir()
        state_file = profile_dir.parent / (profile_dir.name + ".state.json")
        info: Dict[str, Any] = {"logged_in": False, "cookies": 0, "saved_at": None, "age_days": None,
                                "profile_dir": self._display_path(profile_dir),
                                "state_file": self._display_path(state_file)}
        if state_file.exists():
            try:
                data = json.loads(state_file.read_text(encoding="utf-8")) or {}
                cookies = data.get("cookies") or []
            except Exception:
                cookies = []
            info["cookies"] = len(cookies)
            info["logged_in"] = bool(cookies)
            mtime = datetime.fromtimestamp(state_file.stat().st_mtime)
            info["saved_at"] = mtime.strftime("%Y-%m-%d %H:%M:%S")
            info["age_days"] = round((datetime.now() - mtime).total_seconds() / 86400.0, 1)
        return info

    def web_login_status(self) -> Dict[str, Any]:
        info = self.web_login_state()
        with self.login_lock:
            info.update({"running": self.login["status"] == "running",
                         "status": self.login["status"],
                         "mode": self.login["mode"],
                         "exit": self.login["exit"],
                         "log": list(self.login["log"])[-80:]})
        info["login_url"] = self._read_browser_config("login_url", DEFAULT_LOGIN_URL)
        return info

    def worker_cmd(self, script: str, args: List[str]) -> List[str]:
        """抓取/登录/录制子进程: 打包版调同目录的 jushuitan-worker.exe, 源码版调当前 Python 解释器。"""
        if self._frozen():
            return [str(self._root() / "jushuitan-worker.exe"), script] + list(args)
        return [sys.executable, str(self._res_dir() / (script + ".py"))] + list(args)

    # ------------------------------------------------------------------
    # 子进程运行器
    # ------------------------------------------------------------------
    def run_child(self, cmd: List[str], env_extra: Dict[str, str], state: Dict[str, Any],
                  lock: threading.Lock, label: str) -> None:
        """跑一个会弹出浏览器窗口的子进程(登录/录制), 输出逐行写进 state["log"]。"""
        root = self._root()
        env = dict(os.environ)
        env["PYTHONIOENCODING"] = "utf-8"
        env["PYTHONUTF8"] = "1"
        try:
            from jushuitan.runtime import runtime_env
            env = runtime_env(env)
        except Exception:
            pass
        for key, value in env_extra.items():
            if value:
                env[key] = value
        log("{}开始: {}".format(label, " ".join(cmd)))
        try:
            # 打包版 worker 是控制台程序, 用 CREATE_NO_WINDOW 避免每次闪一个黑窗口(Chrome 窗口不受影响)
            flags = getattr(subprocess, "CREATE_NO_WINDOW", 0) if self._frozen() else 0
            proc = subprocess.Popen(cmd, cwd=str(root), env=env, stdin=subprocess.PIPE,
                                    stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                                    creationflags=flags,
                                    text=True, encoding="utf-8", errors="replace", bufsize=1)
        except Exception as exc:
            with lock:
                state["status"] = "failed"
                state["log"].append("无法启动{}进程: {}".format(label, exc))
                state["ended"] = time.time()
            return
        with lock:
            state["proc"] = proc
        try:
            assert proc.stdout is not None
            for line in proc.stdout:
                with lock:
                    state["log"].append(line.rstrip())
                    if len(state["log"]) > 400:
                        del state["log"][:100]
            code = proc.wait()
        except Exception as exc:
            code = -1
            with lock:
                state["log"].append("读取{}日志失败: {}".format(label, exc))
        with lock:
            state["exit"] = code
            state["ended"] = time.time()
            state["proc"] = None
            if state["status"] != "cancelled":
                state["status"] = "ok" if code == 0 else "failed"
            status = state["status"]
        log("{}结束: exit={} {}".format(label, code, status))

    # ------------------------------------------------------------------
    # 官方登录
    # ------------------------------------------------------------------
    def _send_confirm(self, state: Dict[str, Any], lock: threading.Lock,
                      what: str, status_fn: Callable[[], Dict[str, Any]]) -> Dict[str, Any]:
        with lock:
            proc = state["proc"]
            if state["status"] != "running" or proc is None:
                raise ValueError("现在没有正在进行的{}".format(what))
            if proc.stdin is None:
                raise ValueError("{}进程已经结束, 看看日志里的结果".format(what))
            try:
                proc.stdin.write("\n")
                proc.stdin.flush()
            except Exception as exc:
                raise ValueError("发送确认失败: {}".format(exc))
        return status_fn()

    def _cancel(self, state: Dict[str, Any], lock: threading.Lock,
                status_fn: Callable[[], Dict[str, Any]]) -> Dict[str, Any]:
        with lock:
            if state["status"] != "running":
                return status_fn()
            proc = state["proc"]
            state["status"] = "cancelled"
        if proc is not None:
            try:
                proc.terminate()
            except Exception:
                pass
        return status_fn()

    def start_web_login(self, payload: Dict[str, Any],
                        override: Optional[List[str]] = None) -> Dict[str, Any]:
        """启动 jst_web.py login 子进程(会弹出 Chrome 窗口), 账号密码用环境变量传, 不进命令行。"""
        mode = str(payload.get("mode") or "password").strip().lower()
        if mode not in ("password", "qr", "sms", "manual"):
            raise ValueError("未知登录方式: {}".format(mode))
        user = str(payload.get("user") or "").strip()
        password = str(payload.get("password") or "")
        if mode == "password" and not (user and password):
            raise ValueError("账号密码登录需要填写账号和密码")
        with self.login_lock:
            if self.login["status"] == "running":
                raise ValueError("登录窗口还开着: 先在窗口里完成登录, 或点「取消」")
            if override:
                cmd = list(override)
            else:
                cmd = self.worker_cmd("jst_web", ["login", "--mode", mode,
                                                  "--auto", "--wait-login",
                                                  str(max(30, int(payload.get("timeout") or 300)))])
            self.login.update({"status": "running", "log": [], "started": time.time(),
                               "ended": None, "exit": None, "mode": mode, "proc": None})
            env_extra = {"JST_WEB_USER": user, "JST_WEB_PASS": password}
        thread = threading.Thread(target=self.run_child,
                                  args=(cmd, env_extra, self.login, self.login_lock, "官方登录"),
                                  name="web-login", daemon=True)
        thread.start()
        return self.web_login_status()

    def confirm_web_login(self) -> Dict[str, Any]:
        """告诉登录子进程「我已经登录好了」, 它会立刻保存 Cookie 并关窗口。"""
        return self._send_confirm(self.login, self.login_lock, "登录", self.web_login_status)

    def cancel_web_login(self) -> Dict[str, Any]:
        return self._cancel(self.login, self.login_lock, self.web_login_status)

    # ------------------------------------------------------------------
    # 录制列表
    # ------------------------------------------------------------------
    @staticmethod
    def check_record_name(name: str) -> None:
        if not name:
            raise ValueError("给要录制的列表起个名字(例如 orders)")
        if len(name) > 40:
            raise ValueError("名字太长, 最多 40 个字符")
        if name.startswith("_") or name.endswith("."):
            raise ValueError("名字不能以下划线开头, 也不能以点结尾")
        if any(ch in _BAD_NAME_CHARS or ch.isspace() for ch in name):
            raise ValueError('名字里不能有空格或 \\ / : * ? " < > | 这些字符')

    def web_profiles(self) -> List[Dict[str, Any]]:
        folder = self._profiles_dir() or (self._root() / "web_profiles")
        out = []
        if not folder.exists():
            return out
        for path in sorted(folder.glob("*.json")):
            if not looks_like_profile(path):
                continue
            label = path.stem
            try:
                meta = json.loads(path.read_text(encoding="utf-8"))
                label = meta.get("label") or meta.get("name") or meta.get("page_url") or path.stem
            except Exception:
                pass
            out.append({"id": path.stem, "label": label})
        return out

    def web_record_status(self) -> Dict[str, Any]:
        folder = self._profiles_dir() or (self._root() / "web_profiles")
        with self.record_lock:
            info: Dict[str, Any] = {"running": self.record["status"] == "running",
                                    "status": self.record["status"],
                                    "name": self.record["name"],
                                    "exit": self.record["exit"],
                                    "log": list(self.record["log"])[-80:],
                                    "profiles": self.web_profiles()}
        info["profile_dir"] = self._display_path(folder)
        info["login_url"] = self.web_login_status()["login_url"]
        return info

    def start_web_record(self, payload: Dict[str, Any],
                         override: Optional[List[str]] = None) -> Dict[str, Any]:
        """启动 jst_web.py record 子进程(会弹出 Chrome), 用户点开列表后点「完成录制」结束。"""
        name = str(payload.get("name") or "").strip()
        self.check_record_name(name)
        start_url = str(payload.get("start_url") or "").strip() or self.web_login_status()["login_url"]
        with self.record_lock:
            if self.record["status"] == "running":
                raise ValueError("录制窗口还开着: 在窗口里打开要抓的列表, 或点「取消」")
            if override:
                cmd = list(override)
            else:
                cmd = self.worker_cmd("jst_web", ["record", name, "--start-url", start_url])
            self.record.update({"status": "running", "log": [], "started": time.time(),
                                "ended": None, "exit": None, "name": name, "proc": None})
        thread = threading.Thread(target=self.run_child,
                                  args=(cmd, {}, self.record, self.record_lock, "录制列表"),
                                  name="web-record", daemon=True)
        thread.start()
        return self.web_record_status()

    def confirm_web_record(self) -> Dict[str, Any]:
        """告诉录制子进程「列表已经打开过了」, 它会保存 profile 并关窗口。"""
        return self._send_confirm(self.record, self.record_lock, "录制", self.web_record_status)

    def cancel_web_record(self) -> Dict[str, Any]:
        return self._cancel(self.record, self.record_lock, self.web_record_status)
