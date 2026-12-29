# -*- mode: python ; coding: utf-8 -*-
# 聚水潭数据看板 PyInstaller 打包脚本(onedir, 两个 exe 共享同一套 _internal 依赖)
# 构建: python build_exe.py   或: python -m PyInstaller --clean --noconfirm packaging\dashboard.spec
import sys
from pathlib import Path

from PyInstaller.utils.hooks import collect_all, collect_submodules

PROJECT = Path(SPECPATH).resolve().parent
if not (PROJECT / "launcher.py").exists():
    PROJECT = PROJECT.parent
if str(PROJECT) not in sys.path:
    sys.path.insert(0, str(PROJECT))

datas = [
    (str(PROJECT / "dashboard" / "static"), "dashboard/static"),
    (str(PROJECT / "config.example.ini"), "."),
    (str(PROJECT / "web_config.ini"), "."),
]
pw_datas, pw_binaries, pw_hidden = collect_all("playwright")
datas += pw_datas

# jushuitan 包用 collect_submodules 自动收全(以后新增模块不用改 spec); dashboard 手写清单,
# 不把 test_dashboard / make_demo 带进包里
hiddenimports = list(pw_hidden) + collect_submodules("jushuitan") + [
    "jst", "jst_web", "daily_report", "dashboard", "dashboard.app",
    "dashboard.common", "dashboard.store", "dashboard.webctl", "dashboard.scrape",
    "dashboard.reports", "dashboard.server", "playwright.sync_api",
]

a = Analysis(
    [str(PROJECT / "launcher.py")],
    pathex=[str(PROJECT)],
    binaries=list(pw_binaries),
    datas=datas,
    hiddenimports=hiddenimports,
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=["tkinter", "numpy", "pandas", "matplotlib", "scipy", "PIL",
              "pytest", "IPython", "notebook", "jupyter", "PyQt5", "PySide6"],
    noarchive=False,
    optimize=0,
)

pyz = PYZ(a.pure)

common = dict(
    exclude_binaries=True,
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,
    icon=str(PROJECT / "packaging" / "icon.ico"),
    version=str(PROJECT / "packaging" / "version_info.txt"),
)

# 主程序: 窗口程序(无控制台), 双击启动看板并打开浏览器
exe_main = EXE(pyz, a.scripts, [], name="聚水潭数据看板", console=False, **common)
# 后台 worker: 控制台程序, 由看板用 CREATE_NO_WINDOW 调起运行抓取/登录/录制/日报
exe_worker = EXE(pyz, a.scripts, [], name="jushuitan-worker", console=True, **common)

coll = COLLECT(
    exe_main,
    exe_worker,
    a.binaries,
    a.datas,
    strip=False,
    upx=False,
    upx_exclude=[],
    name="聚水潭数据看板",
)
