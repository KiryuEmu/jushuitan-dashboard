# -*- mode: python ; coding: utf-8 -*-
# 聚水潭数据看板 安装程序 PyInstaller 打包脚本(onefile, 内嵌应用发布 zip)
# 由 build_exe.py 调用, 也可手动: python -m PyInstaller --clean --noconfirm packaging\installer.spec
import re
import sys
from pathlib import Path

PROJECT = Path(SPECPATH).resolve().parent
if not (PROJECT / "packaging" / "installer.py").exists():
    PROJECT = PROJECT.parent
if str(PROJECT) not in sys.path:
    sys.path.insert(0, str(PROJECT))

init_text = (PROJECT / "jushuitan" / "__init__.py").read_text(encoding="utf-8")
m = re.search(r'__version__\s*=\s*["\']([^"\']+)["\']', init_text)
VERSION = m.group(1) if m else "0.0.0"
APP_NAME = "聚水潭数据看板"
payload = PROJECT / "dist" / (APP_NAME + "_v{}_win64.zip".format(VERSION))
if not payload.exists():
    raise SystemExit("找不到发布 zip: {} (请先打包应用)".format(payload))

# PyInstaller 6 的 datas 第二个元素是"目标目录", 原文件名保留 → 先复制成固定文件名再放到 _MEIPASS 根
stage = PROJECT / "build" / "installer_datas"
stage.mkdir(parents=True, exist_ok=True)
import shutil
shutil.copy2(str(payload), str(stage / "payload.zip"))
shutil.copy2(str(PROJECT / "packaging" / "icon.ico"), str(stage / "icon.ico"))
(stage / "_installer_version.txt").write_text(VERSION + "\n", encoding="utf-8")
datas = [(str(stage), ".")]

a = Analysis(
    [str(PROJECT / "packaging" / "installer.py")],
    pathex=[str(PROJECT)],
    binaries=[],
    datas=datas,
    hiddenimports=["tkinter", "tkinter.ttk", "tkinter.filedialog", "tkinter.messagebox"],
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=["numpy", "pandas", "matplotlib", "scipy", "PIL", "pytest", "IPython", "notebook", "jupyter",
              "PyQt5", "PySide6", "playwright", "openpyxl"],
    noarchive=False,
    optimize=0,
)

pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    a.binaries,
    a.datas,
    [],
    name=APP_NAME + "_安装程序",
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,
    console=False,
    icon=str(PROJECT / "packaging" / "icon.ico"),
    version=str(PROJECT / "packaging" / "version_info_installer.txt"),
)
