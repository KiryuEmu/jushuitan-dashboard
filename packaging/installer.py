#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
聚水潭数据看板 安装程序(Windows, 当前用户安装, 无需管理员权限)。

    python build_exe.py                     # 由打包脚本自动构建 安装程序 exe
    python packaging/installer.py --silent --dir D:/Tools/JST   # 静默安装
    python packaging/installer.py --uninstall --silent [--remove-data]  # 静默卸载

安装包把应用发布 zip(聚水潭数据看板_v<版本>_win64.zip)内嵌为 payload.zip,
解压到安装目录; 升级时保留用户的 Daily IO 数据 / web_profiles 登录态 / config.ini / web_config.ini。
"""
from __future__ import annotations

import argparse
import os
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import traceback
import time
import winreg
import zipfile
from datetime import datetime
from pathlib import Path

APP_NAME = "聚水潭数据看板"
APP_EXE = APP_NAME + ".exe"
WORKER_EXE = "jushuitan-worker.exe"
UNINSTALLER_NAME = "卸载.exe"
UNINSTALLER_EXE = APP_NAME + "_卸载.exe"
REG_KEY = r"Software\Microsoft\Windows\CurrentVersion\Uninstall\JushuitanDashboard"
SHORTCUT_NAME = APP_NAME + ".lnk"
UNINSTALL_SHORTCUT = "卸载 " + APP_NAME + ".lnk"
# 升级/卸载时视为用户数据的顶层条目
USER_DATA = ("Daily IO", "out", "web_profiles", "config.ini", "web_config.ini", "dashboard.log")
KEEP_ON_UPGRADE = ("config.ini", "web_config.ini", "Daily IO", "out", "web_profiles", "dashboard.log")
# 卸载时「保留数据」模式保留的顶层条目; 其余(程序文件、日志、临时目录等)一律删除
USER_KEEP = ("Daily IO", "out", "web_profiles", "config.ini", "web_config.ini")
# 升级/卸载前要清理的旧程序条目(用户数据除外)
PROGRAM_ENTRIES = ("_internal", APP_EXE, WORKER_EXE, "使用说明.txt", "runtime_tmp", "dashboard.log")
FROZEN = getattr(sys, "frozen", False)
MEIPASS = Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parent))
HERE = Path(__file__).resolve().parent


# ---------------------------------------------------------------- 基础信息
def default_install_dir() -> Path:
    base = os.environ.get("LOCALAPPDATA") or str(Path.home() / "AppData" / "Local")
    return Path(base) / "Programs" / APP_NAME


def app_version() -> str:
    candidates = [MEIPASS / "_installer_version.txt", HERE / "_installer_version.txt"]
    for path in candidates:
        try:
            text = path.read_text(encoding="utf-8").strip()
            if text:
                return text.splitlines()[0].strip()
        except OSError:
            pass
    for init in (HERE.parent / "jushuitan" / "__init__.py",):
        try:
            m = re.search(r'__version__\s*=\s*["\']([^"\']+)["\']', init.read_text(encoding="utf-8"))
            if m:
                return m.group(1)
        except OSError:
            pass
    return "1.1.8"


def payload_path(override: str = "") -> Path:
    if override:
        return Path(override)
    for cand in (MEIPASS / "payload.zip", HERE / "payload.zip"):
        if cand.exists():
            return cand
    # 源码直接运行: 用 dist 下的发布 zip
    ver = app_version()
    cand = HERE.parent / "dist" / (APP_NAME + "_v{}_win64.zip".format(ver))
    return cand


def _log_file() -> Path:
    return Path(tempfile.gettempdir()) / "jushuitan_installer.log"


def _log(message: str) -> None:
    line = "[{}] {}".format(datetime.now().strftime("%Y-%m-%d %H:%M:%S"), message)
    try:
        with open(str(_log_file()), "a", encoding="utf-8") as f:
            f.write(line + "\n")
    except OSError:
        pass
    try:
        if sys.stdout is not None:
            print(message, flush=True)
    except OSError:
        pass


# ---------------------------------------------------------------- 进程/快捷方式/注册表
def _creationflags() -> int:
    return getattr(subprocess, "CREATE_NO_WINDOW", 0)


def _run_ps(script: str, env_extra: dict | None = None, timeout: int = 120) -> subprocess.CompletedProcess:
    env = os.environ.copy()
    if env_extra:
        env.update({k: str(v) for k, v in env_extra.items()})
    return subprocess.run(["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-Command", script],
                          env=env, capture_output=True, text=True, timeout=timeout, creationflags=_creationflags())


def _stop_processes(app_dir: Path) -> None:
    """停掉正从该安装目录运行的看板 / worker 进程(升级或卸载前调用)。"""
    ps = (
        "$self = [int]$env:JST_SELF_PID; $parent = [int]$env:JST_PARENT_PID; "
        "$d = $env:JST_INSTALL_DIR.ToLower(); "
        "Get-CimInstance Win32_Process -ErrorAction SilentlyContinue | "
        "Where-Object { $_.ProcessId -ne $self -and $_.ProcessId -ne $parent -and $_.ExecutablePath -and $_.ExecutablePath.ToLower().StartsWith($d) } | "
        "ForEach-Object { Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue }"
    )
    try:
        # 排除自己和父进程: 卸载程序(onefile)自身就运行在安装目录里, 由父 stub 进程 + 子进程组成,
        # 两者都匹配安装目录, 不能杀掉(否则卸载进程退出码异常且 _MEI 临时目录无法清理)
        ppid = os.getppid() if hasattr(os, "getppid") else 0
        _run_ps(ps, {"JST_INSTALL_DIR": str(app_dir), "JST_SELF_PID": str(os.getpid()),
                     "JST_PARENT_PID": str(ppid)}, timeout=30)
    except Exception as exc:
        _log("停止旧进程失败(忽略): {}".format(exc))


def shortcut_paths() -> dict:
    ps = (
        "$d = [Environment]::GetFolderPath('Desktop'); "
        "$p = [Environment]::GetFolderPath('Programs'); "
        "Write-Output (Join-Path $d '" + SHORTCUT_NAME + "'); "
        "Write-Output (Join-Path $p '" + SHORTCUT_NAME + "'); "
        "Write-Output (Join-Path $p '" + UNINSTALL_SHORTCUT + "')"
    )
    try:
        r = _run_ps(ps, timeout=30)
        lines = [ln.strip() for ln in (r.stdout or "").splitlines() if ln.strip()]
        if len(lines) >= 3:
            return {"desktop": Path(lines[0]), "start": Path(lines[1]), "uninstall": Path(lines[2])}
    except Exception as exc:
        _log("获取快捷方式路径失败(忽略): {}".format(exc))
    desktop = Path(os.path.expandvars(r"%USERPROFILE%\Desktop"))
    programs = Path(os.environ.get("APPDATA", str(Path.home()))) / "Microsoft" / "Windows" / "Start Menu" / "Programs"
    return {"desktop": desktop / SHORTCUT_NAME, "start": programs / SHORTCUT_NAME, "uninstall": programs / UNINSTALL_SHORTCUT}


def _create_shortcut(lnk: Path, target: Path, workdir: Path, icon: Path, description: str) -> bool:
    script = (
        "$ws = New-Object -ComObject WScript.Shell; "
        "$sc = $ws.CreateShortcut($env:JST_LNK); "
        "$sc.TargetPath = $env:JST_TARGET; "
        "$sc.WorkingDirectory = $env:JST_WORKDIR; "
        "$sc.IconLocation = ($env:JST_ICON + ',0'); "
        "$sc.Description = $env:JST_DESC; "
        "$sc.Save()"
    )
    try:
        lnk.parent.mkdir(parents=True, exist_ok=True)
        r = _run_ps(script, {"JST_LNK": str(lnk), "JST_TARGET": str(target),
                             "JST_WORKDIR": str(workdir), "JST_ICON": str(icon),
                             "JST_DESC": description}, timeout=30)
        ok = r.returncode == 0 and lnk.exists()
        if not ok:
            _log("创建快捷方式失败 {}: {}".format(lnk, (r.stderr or "").strip()[:200]))
        return ok
    except Exception as exc:
        _log("创建快捷方式异常 {}: {}".format(lnk, exc))
        return False


def create_shortcuts(app_dir: Path, with_shortcuts: bool = True) -> list:
    if not with_shortcuts:
        return []
    paths = shortcut_paths()
    exe = app_dir / APP_EXE
    created = []
    if _create_shortcut(paths["desktop"], exe, app_dir, exe, APP_NAME):
        created.append(str(paths["desktop"]))
    if _create_shortcut(paths["start"], exe, app_dir, exe, APP_NAME):
        created.append(str(paths["start"]))
    un = app_dir / UNINSTALLER_NAME
    if un.exists() and _create_shortcut(paths["uninstall"], un, app_dir, exe, "卸载 " + APP_NAME):
        created.append(str(paths["uninstall"]))
    return created


def remove_shortcuts() -> None:
    for path in shortcut_paths().values():
        try:
            if path.exists():
                path.unlink()
        except OSError:
            pass


def write_registry(app_dir: Path, version: str) -> None:
    if os.environ.get("JST_INSTALLER_SKIP_REGISTRY") == "1":
        # 仅供自动化测试/受限环境使用: 不写注册表卸载信息
        _log("已跳过写入注册表 (JST_INSTALLER_SKIP_REGISTRY=1)")
        return
    uninstaller = app_dir / UNINSTALLER_NAME
    exe = app_dir / APP_EXE
    size_kb = 0
    try:
        size_kb = int(sum(p.stat().st_size for p in app_dir.rglob("*") if p.is_file()) / 1024)
    except OSError:
        pass
    with winreg.CreateKey(winreg.HKEY_CURRENT_USER, REG_KEY) as key:
        values = [
            ("DisplayName", winreg.REG_SZ, APP_NAME),
            ("DisplayVersion", winreg.REG_SZ, version),
            ("Publisher", winreg.REG_SZ, APP_NAME),
            ("InstallLocation", winreg.REG_SZ, str(app_dir)),
            ("DisplayIcon", winreg.REG_SZ, str(exe)),
            ("UninstallString", winreg.REG_SZ, '"{}" --uninstall'.format(uninstaller)),
            ("QuietUninstallString", winreg.REG_SZ, '"{}" --uninstall --silent'.format(uninstaller)),
            ("InstallDate", winreg.REG_SZ, datetime.now().strftime("%Y%m%d")),
            ("EstimatedSize", winreg.REG_DWORD, size_kb),
            ("NoModify", winreg.REG_DWORD, 1),
            ("NoRepair", winreg.REG_DWORD, 1),
            ("VersionMajor", winreg.REG_DWORD, int(version.split(".")[0]) if version.split(".")[0].isdigit() else 1),
        ]
        for name, kind, value in values:
            try:
                winreg.SetValueEx(key, name, 0, kind, value)
            except OSError as exc:
                _log("写入注册表项失败: {} (kind={}): {}".format(name, kind, exc))
                raise


def read_registry() -> dict:
    out = {}
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, REG_KEY) as key:
            idx = 0
            while True:
                try:
                    name, value, _kind = winreg.EnumValue(key, idx)
                    out[name] = value
                    idx += 1
                except OSError:
                    break
    except OSError:
        return {}
    return out


def remove_registry() -> None:
    if os.environ.get("JST_INSTALLER_SKIP_REGISTRY") == "1":
        return
    try:
        winreg.DeleteKey(winreg.HKEY_CURRENT_USER, REG_KEY)
    except OSError:
        pass


def _invoked_as_uninstaller(exe_name: str | None = None) -> bool:
    """双击 卸载.exe / 开始菜单卸载快捷方式(无参数启动)时如何识别为卸载模式。

    以前只认 --uninstall 参数, 从资源管理器或快捷方式直接打开「卸载.exe」会落进安装界面。
    """
    if exe_name is None:
        exe_name = Path(sys.executable).name if FROZEN else (sys.argv[0] if sys.argv else "")
    name = Path(str(exe_name)).name.lower()
    return name == UNINSTALLER_NAME.lower() or name == UNINSTALLER_EXE.lower() or name.endswith("卸载.exe")


def detect_install_dir() -> Path:
    if FROZEN:
        exe = Path(sys.executable).resolve()
        if _invoked_as_uninstaller(exe.name):
            return exe.parent
    reg = read_registry()
    loc = reg.get("InstallLocation")
    if loc and Path(loc).exists():
        return Path(loc)
    if loc:
        return Path(loc)
    return default_install_dir()


def _app_installed_version(app_dir: Path) -> str:
    """判断某目录里是否已有可覆盖升级的旧版本, 返回旧版本号(未知时返回 '?'), 没有则返回 ''。"""
    try:
        target = Path(app_dir).expanduser().resolve()
    except OSError:
        return ""
    reg = read_registry()
    loc = reg.get("InstallLocation")
    ver = ""
    if loc:
        try:
            if Path(loc).expanduser().resolve() == target:
                ver = str(reg.get("DisplayVersion") or "")
        except OSError:
            pass
    if (target / APP_EXE).exists():
        return ver or "?"
    return ""


# ---------------------------------------------------------------- 文件清理辅助
def _remove_entry(path: Path, retries: int = 4, delay: float = 0.3) -> bool:
    """删除文件/目录(带重试); 返回是否已不存在。"""
    path = Path(path)
    if not path.exists() and not path.is_symlink():
        return True
    last_exc = None
    for i in range(retries):
        try:
            if path.is_dir() and not path.is_symlink():
                shutil.rmtree(str(path))
            else:
                path.unlink()
            return True
        except FileNotFoundError:
            return True
        except OSError as exc:
            last_exc = exc
            if i + 1 < retries:
                time.sleep(delay)
    _log("删除失败(仍被占用?) {}: {}".format(path, last_exc))
    return False


def _clean_app_dir(app_dir: Path, keep_user_data: bool = True, skip=()) -> tuple:
    """删除安装目录下的程序文件。

    keep_user_data=True 时只保留 USER_KEEP 里的用户数据条目;
    skip 里列出的路径(通常是正在运行的卸载程序自身)先跳过, 退出后由后台脚本清理。
    """
    removed, failed = [], []
    app_dir = Path(app_dir)
    if not app_dir.exists():
        return removed, failed
    skip_set = set()
    for s in skip or ():
        try:
            skip_set.add(str(Path(s).resolve()).lower())
        except OSError:
            pass
    for child in list(app_dir.iterdir()):
        try:
            key = str(child.resolve()).lower()
        except OSError:
            key = str(child).lower()
        if key in skip_set:
            continue
        if keep_user_data and child.name in USER_KEEP:
            continue
        if _remove_entry(child):
            removed.append(child.name)
        else:
            failed.append(child.name)
    return removed, failed


# ---------------------------------------------------------------- 安装
def _clean_extract_target(app_dir: Path, rel_parts: tuple) -> None:
    """升级时清理旧的程序目录(_internal), 用户数据保留原样。"""
    if not rel_parts:
        return
    first = rel_parts[0]
    if first in KEEP_ON_UPGRADE and len(rel_parts) >= 1:
        return


def extract_payload(payload: Path, app_dir: Path, progress=None) -> None:
    """把发布 zip 解压到 app_dir(去掉顶层 聚水潭数据看板/ 目录), 保留用户数据。"""
    if not payload.exists():
        raise RuntimeError("找不到安装数据包: {}".format(payload))
    app_dir.mkdir(parents=True, exist_ok=True)
    # 升级: 先移除旧程序文件(_internal / 旧 exe / 说明 / 运行临时目录), 用户数据不动
    for name in ("_internal", APP_EXE, WORKER_EXE, "使用说明.txt", "runtime_tmp"):
        target = app_dir / name
        if target.exists():
            if not _remove_entry(target):
                raise RuntimeError("无法替换旧程序文件 {}: 请先关闭正在运行的 {} 再重试".format(target, APP_NAME))
    total = 0
    with zipfile.ZipFile(str(payload)) as zf:
        infos = zf.infolist()
        total = sum(i.file_size for i in infos) or 1
        done = 0
        last_report = 0.0
        for info in infos:
            parts = tuple(p for p in info.filename.replace("\\", "/").split("/") if p and p != ".")
            if not parts:
                continue
            if parts[0] == APP_NAME:
                parts = parts[1:]
            if not parts:
                continue
            if ".." in parts:
                continue
            rel = Path(*parts)
            target = app_dir / rel
            if info.is_dir():
                target.mkdir(parents=True, exist_ok=True)
                continue
            # 用户数据文件在升级时保留
            if parts[0] in KEEP_ON_UPGRADE and len(parts) == 1 and target.exists():
                done += info.file_size
                continue
            target.parent.mkdir(parents=True, exist_ok=True)
            with zf.open(info) as src, open(str(target), "wb") as dst:
                shutil.copyfileobj(src, dst, length=1024 * 1024)
            try:
                ts = time.mktime(info.date_time + (0, 0, -1))
                os.utime(str(target), (ts, ts))
            except (OverflowError, ValueError, OSError):
                pass
            done += info.file_size
            if progress and time.time() - last_report > 0.15:
                last_report = time.time()
                try:
                    progress(min(done / total, 1.0), "正在解压 {}...".format(info.filename.split("/")[-1][:40]))
                except Exception:
                    pass
    if progress:
        try:
            progress(1.0, "文件解压完成")
        except Exception:
            pass


def _replace_uninstaller(app_dir: Path, dst: Path) -> None:
    """把当前安装程序复制成安装目录里的 卸载.exe; 覆盖升级时旧卸载器可能被占用, 先改名再替换。"""
    src = Path(sys.executable).resolve()
    if src == dst:
        _log("提示: 当前正以 {} 运行, 无法覆盖卸载程序自身; 请用新版安装程序 exe 覆盖安装".format(dst))
        return
    stale = None
    if dst.exists():
        if not _remove_entry(dst, retries=4, delay=0.4):
            stale = dst.with_name(dst.name + ".old_" + str(int(time.time())))
            try:
                dst.replace(stale)
                _log("旧卸载程序被占用, 已改名: {}".format(stale.name))
            except OSError as exc:
                raise RuntimeError("无法替换旧卸载程序 {}: {} (请先关闭正在运行的卸载程序)".format(dst, exc))
    shutil.copy2(str(src), str(dst))
    _log("已复制卸载程序: {}".format(dst))
    if stale is not None:
        # 退出后被改名的旧文件由后台命令清理
        tmp = Path(tempfile.gettempdir()) / ("jst_old_cleanup_{}.cmd".format(os.getpid()))
        cmd = '@echo off\r\nping -n 4 127.0.0.1 >nul\r\ndel /f /q "{}" >nul 2>&1\r\ndel /f /q "%~f0" >nul 2>&1\r\n'.format(stale)
        try:
            flags = _creationflags() | getattr(subprocess, "DETACHED_PROCESS", 0)
            try:
                data = cmd.encode("mbcs")
            except (UnicodeEncodeError, LookupError):
                data = ("@echo off\r\nchcp 65001 >nul\r\n" + cmd.split("\r\n", 1)[1]).encode("utf-8")
            tmp.write_bytes(data)
            subprocess.Popen(["cmd", "/c", str(tmp)], creationflags=flags, close_fds=True,
                             cwd=tempfile.gettempdir())
        except Exception as exc:
            _log("安排清理旧卸载程序失败(忽略): {}".format(exc))


def install(app_dir: Path, payload: Path, *, shortcuts: bool = True, progress=None) -> dict:
    app_dir = Path(app_dir).expanduser().resolve()
    previous = _app_installed_version(app_dir)
    if previous:
        _log("检测到已安装 v{}: 覆盖升级 {} v{} -> v{} (保留用户数据)".format(previous, APP_NAME, previous, app_version()))
    else:
        _log("开始安装 {} v{} -> {}".format(APP_NAME, app_version(), app_dir))
    if progress: progress(0.02, "检测已有安装...")
    if progress: progress(0.04, "停止正在运行的程序...")
    _stop_processes(app_dir)
    app_dir.mkdir(parents=True, exist_ok=True)
    extract_payload(payload, app_dir, progress)
    # 复制自身为卸载程序(覆盖升级时替换旧 卸载.exe)
    if FROZEN:
        _replace_uninstaller(app_dir, app_dir / UNINSTALLER_NAME)
    exe = app_dir / APP_EXE
    if not exe.exists():
        raise RuntimeError("安装包不完整: 缺少 {}".format(APP_EXE))
    if progress: progress(0.94, "写入卸载信息...")
    write_registry(app_dir, app_version())
    if progress: progress(0.96, "创建快捷方式...")
    created = create_shortcuts(app_dir, with_shortcuts=shortcuts)
    if progress: progress(1.0, "升级完成" if previous else "安装完成")
    _log("{}: 快捷方式 {} 个, 版本 {}".format("覆盖升级完成" if previous else "安装完成", len(created), app_version()))
    return {"ok": True, "app_dir": str(app_dir), "version": app_version(), "shortcuts": created,
            "upgrade": bool(previous), "previous_version": previous}


# ---------------------------------------------------------------- 卸载
def _schedule_self_delete(app_dir: Path, uninstaller: Path, delete_all: bool) -> None:
    """卸载程序自身在运行中无法删除, 交后台 cmd 延时清理。

    onefile 冻结程序退出后 bootloader 还要删除 _MEI 解包目录(内嵌 60MB payload, 需几秒),
    这段时间 exe 仍被占用, 一次性的 rmdir 会失败 → 写成循环脚本, 每秒重试最多 60 秒。
    """
    if not FROZEN:
        return
    try:
        tmp = Path(tempfile.gettempdir()) / ("jst_uninstall_cleanup_{}.cmd".format(os.getpid()))
        exe = str(uninstaller)
        d = str(app_dir)
        body = ["@echo off", "ping -n 3 127.0.0.1 >nul"]
        for _ in range(90):
            body.append('del /f /q "' + exe + '" >nul 2>&1')
            if delete_all:
                body.append('rmdir /s /q "' + d + '" >nul 2>&1')
                body.append('if not exist "' + d + '" goto done')
            else:
                body.append('rmdir "' + d + '" >nul 2>&1')
                body.append('if not exist "' + exe + '" goto done')
            body.append("ping -n 2 127.0.0.1 >nul")
        body.append(":done")
        body.append('del /f /q "%~f0" >nul 2>&1')
        text = "\r\n".join(body) + "\r\n"
        # 路径可能含中文(卸载.exe / 安装目录 聚水潭数据看板): 优先用系统 ANSI 代码页(mbcs)写批处理,
        # 这样 cmd 不切换代码页也能正确识别; 若当前系统代码页无法表示, 退回 UTF-8 + chcp 65001。
        try:
            data = text.encode("mbcs")
        except (UnicodeEncodeError, LookupError):
            data = ("@echo off\r\nchcp 65001 >nul\r\n" + text.split("\r\n", 1)[1]).encode("utf-8")
        tmp.write_bytes(data)
        flags = _creationflags() | getattr(subprocess, "DETACHED_PROCESS", 0)
        subprocess.Popen(["cmd", "/c", str(tmp)], creationflags=flags, close_fds=True,
                         cwd=tempfile.gettempdir())
    except Exception as exc:
        _log("安排自删除失败(忽略): {}".format(exc))


def uninstall(app_dir: Path | None = None, *, remove_data: bool = False, progress=None) -> dict:
    app_dir = Path(app_dir or detect_install_dir()).expanduser().resolve()
    _log("开始卸载: {} (删除数据={})".format(app_dir, remove_data))
    if progress: progress(0.05, "停止正在运行的程序...")
    _stop_processes(app_dir)
    if progress: progress(0.2, "移除快捷方式与卸载信息...")
    remove_shortcuts()
    remove_registry()
    if progress: progress(0.4, "删除程序文件...")
    # 正在运行的卸载程序自身无法当场删除, 跳过它, 退出后由后台命令清理
    uninstaller = app_dir / UNINSTALLER_NAME
    removed, failed = _clean_app_dir(app_dir, keep_user_data=not remove_data, skip=(uninstaller,))
    if failed:
        _log("警告: 以下条目未能删除(可能仍被占用): {}".format(", ".join(failed)))
    if progress: progress(0.75, "清理卸载程序...")
    _schedule_self_delete(app_dir, uninstaller, remove_data)
    if progress: progress(1.0, "卸载完成")
    _log("卸载完成: 已删除 {} 项{}".format(len(removed), "" if not failed else ", 失败 {} 项".format(len(failed))))
    return {"ok": True, "app_dir": str(app_dir), "remove_data": remove_data, "removed": removed, "failed": failed}


# ---------------------------------------------------------------- 启动
def launch_app(app_dir: Path) -> None:
    exe = Path(app_dir) / APP_EXE
    if not exe.exists():
        raise RuntimeError("找不到 {}".format(exe))
    flags = getattr(subprocess, "DETACHED_PROCESS", 0) | getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
    subprocess.Popen([str(exe)], cwd=str(app_dir), creationflags=flags, close_fds=True)


# ---------------------------------------------------------------- 图形界面
def _enable_dpi() -> None:
    try:
        import ctypes
        ctypes.windll.shcore.SetProcessDpiAwareness(1)
    except Exception:
        pass


def _fit_window(root, min_w: int, min_h: int) -> None:
    """按内容实际需要定尺寸并居中，保证高 DPI 字体放大后底部操作按钮仍可见。"""
    root.update_idletasks()
    sw = max(1, int(root.winfo_screenwidth()))
    sh = max(1, int(root.winfo_screenheight()))
    need_w = max(min_w, int(root.winfo_reqwidth()))
    need_h = max(min_h, int(root.winfo_reqheight()))
    # 预留窗口边框与任务栏空间；仅当内容超过屏幕可用区域时才限制高度。
    max_w = max(320, sw - 40)
    max_h = max(240, sh - 96)
    w = min(need_w, max_w)
    h = min(need_h, max_h)
    x = max(0, (sw - w) // 2)
    y = max(0, (sh - h) // 2 - 24)
    y = min(y, max(0, sh - h))
    root.geometry("{}x{}+{}+{}".format(w, h, x, y))
    # 正常情况固定窗口；极端小屏幕上允许用户最大化以看到被限制的内容。
    fits = need_w <= max_w and need_h <= max_h
    root.resizable(not fits, not fits)


def run_gui_uninstall(version: str, app_dir: Path | None = None) -> int:
    import tkinter as tk
    from tkinter import messagebox, ttk
    _enable_dpi()
    app_dir = Path(app_dir).expanduser().resolve() if app_dir else detect_install_dir()
    root = tk.Tk()
    root.title("卸载 " + APP_NAME)
    style = ttk.Style()
    try:
        style.theme_use("vista")
    except Exception:
        pass
    # 先固定底部按钮栏，再填充上方内容：即使系统字体放大、内容变高，按钮也不会被挤出窗口。
    footer = ttk.Frame(root, padding=(18, 0, 18, 18))
    footer.pack(fill="x", side="bottom")
    btns = ttk.Frame(footer)
    btns.pack(fill="x")
    frm = ttk.Frame(root, padding=(18, 18, 18, 8))
    frm.pack(fill="both", expand=True)
    ttk.Label(frm, text="卸载 " + APP_NAME + " v" + version, font=("Microsoft YaHei UI", 14, "bold")).pack(anchor="w")
    ttk.Label(frm, text="安装目录: " + str(app_dir), wraplength=470).pack(anchor="w", pady=(8, 2))
    keep_var = tk.BooleanVar(value=True)
    ttk.Checkbutton(frm, text="卸载时保留我的业务数据（Daily IO、out、登录态与配置）", variable=keep_var).pack(anchor="w", pady=(12, 2))
    status = ttk.Label(frm, text="默认只移除程序本体; 取消勾选则连同 Daily IO、out、web_profiles、config.ini / web_config.ini 一起删除, 不可恢复。", wraplength=470)
    status.pack(anchor="w", pady=(6, 2))
    bar = ttk.Progressbar(frm, mode="determinate", maximum=100)
    bar.pack(fill="x", pady=(10, 8))
    def do_close():
        root.destroy()
    def finish(ok: bool, state: dict):
        bar["value"] = 100
        if ok:
            removed_data = state.get("remove_data")
            failed = state.get("failed") or []
            extra = "\n\n数据已保留在: " + str(app_dir) if not removed_data else ""
            if failed:
                extra += "\n\n以下条目未能删除(可能仍被占用, 请关闭后手动删除): " + ", ".join(failed)
            messagebox.showinfo("卸载完成", "已卸载 " + APP_NAME + extra, parent=root)
        else:
            messagebox.showerror("卸载失败", state.get("error", "未知错误"), parent=root)
        root.destroy()
    def worker(remove_data: bool):
        def progress(frac, msg):
            root.after(0, lambda: (bar.configure(value=frac * 100), status.configure(text=msg)))
        try:
            res = uninstall(app_dir, remove_data=remove_data, progress=progress)
            root.after(0, lambda: finish(True, res))
        except Exception as exc:
            _log("卸载失败: {}".format(exc))
            root.after(0, lambda: finish(False, {"error": str(exc)}))
    def start():
        if not messagebox.askyesno("确认卸载", "确定要卸载 " + APP_NAME + " 吗？", parent=root):
            return
        b1.configure(state="disabled"); b2.configure(state="disabled")
        threading.Thread(target=worker, args=(not keep_var.get(),), daemon=True).start()
    b2 = ttk.Button(btns, text="取消", command=do_close)
    b2.pack(side="right", padx=(8, 0))
    b1 = ttk.Button(btns, text="卸载", command=start)
    b1.pack(side="right")
    _fit_window(root, 520, 300)
    root.mainloop()
    return 0


def run_gui_install(version: str, payload: Path, initial_dir: Path, existing_version: str = "") -> int:
    import tkinter as tk
    from tkinter import filedialog, messagebox, ttk
    _enable_dpi()
    root = tk.Tk()
    root.title(APP_NAME + " 安装程序 v" + version)
    if FROZEN and (MEIPASS / "icon.ico").exists():
        try:
            root.iconbitmap(str(MEIPASS / "icon.ico"))
        except Exception:
            pass
    style = ttk.Style()
    try:
        style.theme_use("vista")
    except Exception:
        pass
    # 先固定底部按钮栏，再填充上方内容：即使系统字体放大、内容变高，按钮也不会被挤出窗口。
    footer = ttk.Frame(root, padding=(20, 0, 20, 20))
    footer.pack(fill="x", side="bottom")
    btns = ttk.Frame(footer)
    btns.pack(fill="x")
    frm = ttk.Frame(root, padding=(20, 20, 20, 8))
    frm.pack(fill="both", expand=True)
    ttk.Label(frm, text=APP_NAME + " v" + version, font=("Microsoft YaHei UI", 18, "bold")).pack(anchor="w")
    ttk.Label(frm, text="聚水潭 ERP 数据抓取、可视化看板与销售日报", font=("Microsoft YaHei UI", 10)).pack(anchor="w", pady=(2, 12))
    ttk.Label(frm, text="抓取订单 / 商品成本价 → 汇总每日销售、利润、毛利率 → 看板看趋势、店铺与收货地分布。",
              wraplength=570).pack(anchor="w")
    ttk.Label(frm, text="运行需要本机已安装 Google Chrome 或 Microsoft Edge（Windows 10 / 11 一般自带 Edge）。",
              foreground="#555", wraplength=570).pack(anchor="w", pady=(6, 6))
    up_text = ("检测到已安装 v{}：直接点「开始安装」即覆盖升级 —— 替换程序文件，保留 Daily IO 数据、登录态与配置。".format(existing_version)
               if existing_version else "未检测到已安装版本，将全新安装。")
    ttk.Label(frm, text=up_text, foreground=("#1f5fd6" if existing_version else "#555"),
              wraplength=570).pack(anchor="w", pady=(0, 10))
    dir_var = tk.StringVar(value=str(initial_dir))
    ttk.Label(frm, text="安装目录（默认装到当前用户目录, 不需要管理员权限）:").pack(anchor="w")
    row = ttk.Frame(frm)
    row.pack(fill="x", pady=(4, 10))
    entry = ttk.Entry(row, textvariable=dir_var)
    entry.pack(side="left", fill="x", expand=True)
    def browse():
        chosen = filedialog.askdirectory(initialdir=dir_var.get() or str(Path.home()), title="选择安装目录")
        if chosen:
            dir_var.set(str(Path(chosen) / APP_NAME) if Path(chosen).name != APP_NAME else chosen)
    ttk.Button(row, text="浏览...", command=browse).pack(side="left", padx=(8, 0))
    shortcut_var = tk.BooleanVar(value=True)
    launch_var = tk.BooleanVar(value=True)
    ttk.Checkbutton(frm, text="在桌面和开始菜单创建快捷方式", variable=shortcut_var).pack(anchor="w")
    ttk.Checkbutton(frm, text="安装完成后启动 " + APP_NAME, variable=launch_var).pack(anchor="w", pady=(2, 10))
    status = ttk.Label(frm, text="准备安装。升级安装会保留你的 Daily IO 数据、登录态与配置。")
    status.pack(anchor="w", pady=(4, 4))
    bar = ttk.Progressbar(frm, mode="determinate", maximum=100)
    bar.pack(fill="x", pady=(2, 12))
    result = {"ok": False, "app_dir": None}
    def finish(ok: bool, state: dict, launch: bool):
        if ok:
            result["ok"] = True
            result["app_dir"] = state.get("app_dir")
            messagebox.showinfo("安装完成", "已安装 {} v{}\n\n安装目录: {}\n\n双击桌面快捷方式（或开始菜单里的「{}」）即可启动。".format(
                                APP_NAME, version, state.get("app_dir"), APP_NAME), parent=root)
            if launch:
                try:
                    launch_app(Path(state["app_dir"]))
                except Exception as exc:
                    messagebox.showwarning("启动失败", "程序已安装, 但自动启动失败: {}\n请手动双击桌面快捷方式。".format(exc), parent=root)
        else:
            messagebox.showerror("安装失败", state.get("error", "未知错误"), parent=root)
        root.destroy()
    def worker(target: Path, shortcuts: bool, launch: bool):
        def progress(frac, msg):
            root.after(0, lambda: (bar.configure(value=frac * 100), status.configure(text=msg)))
        try:
            res = install(target, payload, shortcuts=shortcuts, progress=progress)
            root.after(0, lambda: finish(True, res, launch))
        except Exception as exc:
            _log("安装失败: {}".format(exc))
            root.after(0, lambda: finish(False, {"error": str(exc)}, launch))
    def start():
        target_text = dir_var.get().strip()
        if not target_text:
            messagebox.showwarning("提示", "请填写安装目录", parent=root)
            return
        try:
            target = Path(target_text).expanduser().resolve()
        except Exception:
            messagebox.showwarning("提示", "安装目录不合法", parent=root)
            return
        # 防误装到盘符根目录等敏感位置
        if len(target.parts) <= 1 or target == Path.home():
            messagebox.showwarning("提示", "请不要直接装到盘符根目录或用户主目录, 换一个子目录。", parent=root)
            return
        existing = _app_installed_version(target)
        if existing and not messagebox.askyesno(
                "覆盖升级",
                "检测到 {} v{} 已安装在:\n{}\n\n是否覆盖升级？\n程序文件将替换为新版，Daily IO 数据、登录态与配置会保留。".format(
                    APP_NAME, existing, target), parent=root):
            return
        b1.configure(state="disabled"); b2.configure(state="disabled"); entry.configure(state="disabled")
        status.configure(text="正在安装...")
        threading.Thread(target=worker, args=(target, shortcut_var.get(), launch_var.get()), daemon=True).start()
    b2 = ttk.Button(btns, text="退出", command=root.destroy)
    b2.pack(side="right", padx=(8, 0))
    b1 = ttk.Button(btns, text="开始安装", command=start)
    b1.pack(side="right")
    _fit_window(root, 620, 480)
    root.mainloop()
    return 0 if result["ok"] else 1


# ---------------------------------------------------------------- 命令行入口
def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=APP_NAME + " 安装程序")
    parser.add_argument("--version", action="version", version=app_version())
    parser.add_argument("--silent", action="store_true", help="静默模式, 不显示界面")
    parser.add_argument("--dir", default="", help="安装目录(静默安装时使用)")
    parser.add_argument("--payload", default="", help="(开发用) 指定发布 zip 路径")
    parser.add_argument("--no-shortcuts", action="store_true", help="不创建桌面/开始菜单快捷方式")
    parser.add_argument("--no-launch", action="store_true", help="安装完成后不自动启动程序")
    parser.add_argument("--uninstall", action="store_true", help="卸载")
    parser.add_argument("--install", action="store_true", help="(开发用) 即使文件名为卸载.exe也强制进入安装")
    parser.add_argument("--remove-data", action="store_true", help="卸载时连同数据一起删除")
    args = parser.parse_args(argv)
    version = app_version()
    # 双击 卸载.exe / 开始菜单卸载快捷方式不会带 --uninstall, 按文件名自动进入卸载模式
    auto_uninstall = _invoked_as_uninstaller() and not args.install
    if args.uninstall or auto_uninstall:
        app_dir = Path(args.dir).expanduser().resolve() if args.dir else detect_install_dir()
        if args.silent:
            try:
                uninstall(app_dir, remove_data=args.remove_data)
                return 0
            except Exception as exc:
                _log("静默卸载失败: {}".format(exc))
                _log(traceback.format_exc())
                return 1
        return run_gui_uninstall(version, app_dir)
    payload = payload_path(args.payload)
    if not payload.exists():
        msg = "找不到安装数据包: {}".format(payload)
        _log(msg)
        if args.silent:
            return 1
        import tkinter as tk
        from tkinter import messagebox
        r = tk.Tk(); r.withdraw()
        messagebox.showerror(APP_NAME + " 安装程序", msg)
        return 1
    if args.silent:
        # 没有 --dir 时: 已安装过就升级到原安装目录, 否则装到默认目录
        target = Path(args.dir).expanduser().resolve() if args.dir else detect_install_dir()
        try:
            res = install(target, payload, shortcuts=not args.no_shortcuts)
            if not args.no_launch and res.get("ok"):
                launch_app(Path(res["app_dir"]))
            return 0
        except Exception as exc:
            _log("静默安装失败: {}".format(exc))
            _log(traceback.format_exc())
            return 1
    initial = Path(args.dir).expanduser().resolve() if args.dir else detect_install_dir()
    return run_gui_install(version, payload, initial, _app_installed_version(initial))


if __name__ == "__main__":
    raise SystemExit(main())
