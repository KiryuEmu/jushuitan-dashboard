#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
把看板打包成可双击运行的 Windows 软件(目录 + zip)。

    python build_exe.py            # 完整构建 dist/聚水潭数据看板/ 并打 zip
    python build_exe.py --no-zip   # 只构建目录, 不打 zip

需要: PyInstaller(6.x) + Pillow(生成图标, 仅构建时用)。打包产物依赖本机已安装的 Chrome(或 Edge),
不需要目标机器装 Python/Playwright。
"""
from __future__ import annotations

import argparse
import re
import shutil
import subprocess
import sys
import zipfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
PACKAGING = HERE / "packaging"
DIST = HERE / "dist"
BUILD = HERE / "build"
STAGE_DIST = BUILD / "dist"            # 先构建到临时目录, 不碰已安装目录里的用户数据
STAGE_APP = STAGE_DIST / "聚水潭数据看板"
APP_NAME = "聚水潭数据看板"
APP_DIR = DIST / APP_NAME


def app_version() -> str:
    """版本号唯一来源: jushuitan/__init__.py 的 __version__。"""
    try:
        text = (HERE / "jushuitan" / "__init__.py").read_text(encoding="utf-8")
        match = re.search(r'__version__\s*=\s*["\']([^"\']+)["\']', text)
        if match:
            return match.group(1)
    except OSError:
        pass
    return "0.0.0"


VERSION = app_version()
ZIP_PATH = DIST / (APP_NAME + "_v{}_win64.zip".format(VERSION))
INSTALLER_PATH = DIST / (APP_NAME + "_安装程序_v{}.exe".format(VERSION))

# 发布包内保留的用户配置文件: 安装目录里已有就保留用户的, 不覆盖
KEEP_USER_FILES = ("config.ini", "web_config.ini")


def _run(cmd, cwd=HERE):
    print("$ " + " ".join(str(c) for c in cmd), flush=True)
    subprocess.run([str(c) for c in cmd], cwd=str(cwd), check=True)


def _build_installer() -> Path:
    """用 PyInstaller onefile 把 installer.py 打成安装程序(内嵌发布 zip)。"""
    print("构建安装程序: {}".format(INSTALLER_PATH.name), flush=True)
    _run([sys.executable, "-m", "PyInstaller", "--noconfirm", "--clean",
          "--distpath", str(STAGE_DIST), "--workpath", str(BUILD / "work_installer"),
          str(PACKAGING / "installer.spec")])
    built = STAGE_DIST / (APP_NAME + "_安装程序.exe")
    if not built.exists():
        raise SystemExit("构建失败: 没有找到安装程序 {}".format(built))
    INSTALLER_PATH.parent.mkdir(parents=True, exist_ok=True)
    for old in INSTALLER_PATH.parent.glob(APP_NAME + "_安装程序*.exe"):
        if old.resolve() != INSTALLER_PATH.resolve():
            try:
                old.unlink()
            except OSError:
                pass
    shutil.copy2(str(built), str(INSTALLER_PATH))
    version_txt = PACKAGING / "_installer_version.txt"
    if version_txt.exists():
        try:
            version_txt.unlink()
        except OSError:
            pass
    return INSTALLER_PATH


def _make_zip() -> Path:
    if ZIP_PATH.exists():
        ZIP_PATH.unlink()
    print("打包 zip: {}".format(ZIP_PATH.name), flush=True)
    with zipfile.ZipFile(str(ZIP_PATH), "w", compression=zipfile.ZIP_DEFLATED, compresslevel=6) as zf:
        for path in sorted(STAGE_APP.rglob("*")):
            if not path.is_file():
                continue
            rel = path.relative_to(STAGE_APP)
            zf.write(str(path), str(Path(APP_NAME) / rel))
    return ZIP_PATH


def _merge_into_app_dir() -> None:
    """只替换程序文件(_internal/exe/说明), 用户数据目录/配置原样保留。

    这样构建时即使目标目录里有 Daily IO、web_profiles、config.ini 等也不会被删除,
    发布 zip 只从 STAGE_APP(不含用户数据)打包。
    """
    APP_DIR.mkdir(parents=True, exist_ok=True)
    for entry in sorted(STAGE_APP.iterdir()):
        dst = APP_DIR / entry.name
        if entry.name in KEEP_USER_FILES and dst.exists():
            print("保留用户配置: {}".format(entry.name), flush=True)
            continue
        if entry.is_dir():
            if dst.exists():
                shutil.rmtree(str(dst))
            shutil.copytree(str(entry), str(dst))
        else:
            shutil.copy2(str(entry), str(dst))


def main() -> int:
    parser = argparse.ArgumentParser(description="打包聚水潭数据看板")
    parser.add_argument("--no-zip", action="store_true", help="只生成目录, 不打 zip")
    parser.add_argument("--skip-tests", action="store_true", help="跳过打包前自测(默认会跑) ")
    args = parser.parse_args()

    icon = PACKAGING / "icon.ico"
    if not icon.exists():
        print("生成图标...", flush=True)
        _run([sys.executable, "-X", "utf8", str(PACKAGING / "make_icon.py")])

    if not args.skip_tests:
        print("打包前自测: 看板 549 项 + 网页版 51 项 + 安装界面 13 项...", flush=True)
        _run([sys.executable, "-X", "utf8", str(HERE / "dashboard" / "test_dashboard.py")])
        _run([sys.executable, "-X", "utf8", str(HERE / "jst_web.py"), "selftest"])
        _run([sys.executable, "-X", "utf8", str(HERE / "packaging" / "test_installer_gui.py")])

    # 每次从干净的临时构建目录出包, 与 dist/聚水潭数据看板 是否已存在无关
    if STAGE_DIST.exists():
        shutil.rmtree(str(STAGE_DIST))
    _run([sys.executable, "-m", "PyInstaller", "--noconfirm", "--clean",
          "--distpath", str(STAGE_DIST), "--workpath", str(BUILD / "work"),
          str(PACKAGING / "dashboard.spec")])

    usage = PACKAGING / "使用说明.txt"
    if usage.exists():
        shutil.copy2(str(usage), str(STAGE_APP / "使用说明.txt"))
    # 发布包里放空白配置模板(首次启动时 launcher 也会自动补)
    for src_name, dst_name in (("config.example.ini", "config.ini"), ("web_config.ini", "web_config.ini")):
        src = HERE / src_name
        dst = STAGE_APP / dst_name
        if src.exists() and not dst.exists():
            shutil.copy2(str(src), str(dst))

    exe_main = STAGE_APP / (APP_NAME + ".exe")
    worker = STAGE_APP / "jushuitan-worker.exe"
    if not exe_main.exists() or not worker.exists():
        print("构建失败: 没有找到 {} 或 {}".format(exe_main, worker))
        return 1
    if not args.no_zip:
        zp = _make_zip()
        print("压缩包: {} ({:.1f} MB)".format(zp, zp.stat().st_size / 1024 / 1024))
        installer = _build_installer()
        print("安装程序: {} ({:.1f} MB)".format(installer, installer.stat().st_size / 1024 / 1024))

    _merge_into_app_dir()
    shutil.rmtree(str(BUILD), ignore_errors=True)
    size_mb = sum(p.stat().st_size for p in APP_DIR.rglob("*") if p.is_file()) / 1024 / 1024
    print("目录产物: {} ({:.1f} MB)".format(APP_DIR, size_mb))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())