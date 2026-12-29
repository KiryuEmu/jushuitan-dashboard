#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
打包入口(源码运行时也可用: python launcher.py [看板参数])。

同一个入口按 exe 名字分两种身份:
  - 聚水潭数据看板.exe    -> 启动看板服务并打开浏览器(窗口程序, 无控制台)
  - jushuitan-worker.exe  -> 后台工作进程: jushuitan-worker.exe <jst|jst_web|daily_report> [参数...]
    看板用它来跑抓取/登录/录制/日报, 这样窗口程序本身不依赖控制台, 日志也能通过管道读回来。
"""
from __future__ import annotations

import importlib
import json
import shutil
import sys
import urllib.request
from pathlib import Path

SCRIPTS = ("jst", "jst_web", "daily_report")
APP_ID = "jushuitan-dashboard"
DEFAULT_PORT = 8765


def _exe_dir() -> Path:
    if getattr(sys, "frozen", False):
        return Path(sys.executable).resolve().parent
    return Path(__file__).resolve().parent


def _res_dir(app_dir: Path) -> Path:
    if getattr(sys, "frozen", False):
        return Path(getattr(sys, "_MEIPASS", str(app_dir)))
    return app_dir


def _is_worker() -> bool:
    return Path(sys.argv[0]).stem.lower().startswith("jushuitan-worker")


def _run_worker(args):
    if not args:
        print("用法: jushuitan-worker.exe <jst|jst_web|daily_report> [参数...]")
        return 2
    name = args[0]
    if name not in SCRIPTS:
        print("未知脚本: {} (可用: {})".format(name, ", ".join(SCRIPTS)))
        return 2
    module = importlib.import_module(name)
    result = module.main(args[1:])
    return int(result) if isinstance(result, int) else 0


def _ensure_configs(app_dir: Path, res_dir: Path) -> None:
    """首次运行: 把打包里的模板配置复制到 exe 旁边, 用户可以直接改。"""
    pairs = (
        (res_dir / "config.example.ini", app_dir / "config.ini"),
        (res_dir / "web_config.ini", app_dir / "web_config.ini"),
    )
    for src, dst in pairs:
        if dst.exists() or not src.exists():
            continue
        try:
            shutil.copyfile(str(src), str(dst))
        except Exception as exc:
            print("初始化配置失败 {}: {}".format(dst, exc))


def _redirect_output(app_dir: Path) -> None:
    """窗口程序没有控制台, sys.stdout/stderr 为 None, 重定向到日志文件, 免得 print 报错。"""
    if sys.stdout is not None and sys.stderr is not None:
        return
    try:
        stream = open(str(app_dir / "dashboard.log"), "a", encoding="utf-8", buffering=1)
        if sys.stdout is None:
            sys.stdout = stream
        if sys.stderr is None:
            sys.stderr = stream
    except Exception:
        pass


def _existing_dashboard(port: int) -> str:
    url = "http://127.0.0.1:{}/api/health".format(port)
    try:
        req = urllib.request.Request(url, headers={"User-Agent": "jst-launcher"})
        with urllib.request.urlopen(req, timeout=1.0) as resp:
            data = json.loads(resp.read().decode("utf-8", "replace"))
        if isinstance(data, dict) and data.get("app") == APP_ID:
            return "http://127.0.0.1:{}/".format(port)
    except Exception:
        return ""
    return ""


def _run_dashboard(args):
    app_dir = _exe_dir()
    res_dir = _res_dir(app_dir)
    if getattr(sys, "frozen", False):
        _redirect_output(app_dir)
        _ensure_configs(app_dir, res_dir)
        # 双击(不带参数)且 8765 上已经有一个看板在跑: 直接打开已有页面, 不再起第二个
        if not args:
            alive = _existing_dashboard(DEFAULT_PORT)
            if alive:
                try:
                    import webbrowser
                    webbrowser.open(alive)
                except Exception:
                    pass
                return 0
    if str(res_dir) not in sys.path:
        sys.path.insert(0, str(res_dir))
    from dashboard import app as dash_app
    return dash_app.main(args)


def main(argv=None) -> int:
    args = list(sys.argv[1:] if argv is None else argv)
    if _is_worker():
        return _run_worker(args)
    return _run_dashboard(args)


if __name__ == "__main__":
    sys.exit(main())
