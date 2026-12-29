# -*- coding: utf-8 -*-
"""抓取前自检: 真正启动抓取前先检查运行环境、凭证/登录态、数据集并实测一次接口(只读)。"""
from __future__ import annotations

import json
import os
import shutil
import socket
import subprocess
import sys
import time
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Tuple

PREFLIGHT_MARK = "__PREFLIGHT__"
OPENAPI_HOST = "open.erp321.com"
OPENAPI_PORT = 443

_WIN_BROWSERS = (
    ("Chrome", "Google\\Chrome\\Application\\chrome.exe"),
    ("Chrome", "Google\\Chrome Beta\\Application\\chrome.exe"),
    ("Edge", "Microsoft\\Edge\\Application\\msedge.exe"),
)
_BROWSER_ROOTS = (
    "PROGRAMFILES",
    "PROGRAMFILES(X86)",
    "PROGRAMW6432",
    "LOCALAPPDATA",
    "LOCALAPPDATA\\Programs",
)


def _mk(cid: str, name: str, status: str, detail: str = "") -> Dict[str, Any]:
    return {"id": cid, "name": name, "status": status, "detail": detail}


def find_browser() -> Optional[Path]:
    """在系统常见位置找 Chrome / Edge 的可执行文件; 找不到返回 None。"""
    if os.name != "nt":
        for name in ("google-chrome", "google-chrome-stable", "chromium", "chromium-browser", "msedge", "microsoft-edge"):
            found = shutil.which(name)
            if found:
                return Path(found)
        return None
    for env_name in _BROWSER_ROOTS:
        base = os.environ.get(env_name)
        if not base:
            continue
        root = Path(base)
        for _label, rel in _WIN_BROWSERS:
            candidate = root / rel
            if candidate.is_file():
                return candidate
    # 注册表兜底(程序装在自定义目录时)
    try:
        import winreg  # type: ignore
        for hive, key in ((winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\Microsoft\Windows\CurrentVersion\App Paths\chrome.exe"),
                          (winreg.HKEY_CURRENT_USER, r"SOFTWARE\Microsoft\Windows\CurrentVersion\App Paths\chrome.exe"),
                          (winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\Microsoft\Windows\CurrentVersion\App Paths\msedge.exe"),
                          (winreg.HKEY_CURRENT_USER, r"SOFTWARE\Microsoft\Windows\CurrentVersion\App Paths\msedge.exe")):
            try:
                with winreg.OpenKey(hive, key) as handle:
                    value, _ = winreg.QueryValueEx(handle, "")
                candidate = Path(str(value).strip().strip(chr(34)))
                if candidate.is_file():
                    return candidate
            except OSError:
                continue
    except Exception:
        pass
    return None


def browser_name(path: Optional[Path]) -> str:
    if not path:
        return ""
    name = (path.name or "").lower()
    if "chrome" in name:
        return "Chrome"
    if "msedge" in name or "edge" in name:
        return "Edge"
    return path.name or str(path)


def check_connect(host: str, port: int, timeout: float = 5.0) -> Tuple[bool, str]:
    try:
        with socket.create_connection((host, int(port)), timeout=timeout):
            return True, "连接正常"
    except OSError as exc:
        return False, str(exc)


def parse_probe_output(text: str) -> Optional[Dict[str, Any]]:
    """从自检子进程输出里找最后一行 __PREFLIGHT__ {...} JSON。"""
    marker = None
    for line in str(text or "").splitlines():
        stripped = line.strip()
        if stripped.startswith(PREFLIGHT_MARK):
            marker = stripped[len(PREFLIGHT_MARK):].strip()
    if not marker:
        return None
    try:
        data = json.loads(marker)
    except ValueError:
        return None
    return data if isinstance(data, dict) else None


def run_probe(cmd: List[str], timeout: float = 120.0, cwd: Optional[Path] = None) -> Tuple[Optional[Dict[str, Any]], str, int]:
    """运行自检子进程(只读探测接口), 返回 (解析后的结果, 输出文本, 退出码)。"""
    env = os.environ.copy()
    env.setdefault("PYTHONIOENCODING", "utf-8")
    env.setdefault("PYTHONUTF8", "1")
    flags = 0
    if os.name == "nt":
        flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    try:
        proc = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                              stdin=subprocess.DEVNULL, timeout=timeout, cwd=str(cwd) if cwd else None,
                              env=env, creationflags=flags)
    except subprocess.TimeoutExpired:
        return None, "自检超过 {} 秒没有结果".format(int(timeout)), -1
    except OSError as exc:
        return None, "无法启动自检程序: {}".format(exc), -1
    output = (proc.stdout or b"").decode("utf-8", errors="replace") if isinstance(proc.stdout, bytes) else str(proc.stdout or "")
    return parse_probe_output(output), output, int(proc.returncode)


def _tail(text: str, limit: int = 300) -> str:
    text = " ".join(str(text or "").split())
    return text[-limit:]


# ---------------------------------------------------------------------------
# 自动修复(自检前先跑一遍: 能自己修的问题直接修好, 不用用户动手)
# ---------------------------------------------------------------------------

def repair_cookie_state(state_file: Any) -> Dict[str, Any]:
    """检查登录态备份文件并清理已过期/无效 Cookie; 文件损坏时备份后重置。"""
    item: Dict[str, Any] = {"id": "login_state", "name": "登录态备份", "status": "none",
                            "detail": "登录态备份正常"}
    try:
        path = Path(state_file)
    except Exception:
        item.update(status="failed", detail="登录态备份路径无效")
        return item
    if not path.exists():
        item["detail"] = "还没有登录态备份(首次登录后生成)"
        return item
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(raw, dict):
            raise ValueError("内容不是 JSON 对象")
        cookies = raw.get("cookies")
        if not isinstance(cookies, list):
            raise ValueError("缺少 cookies 列表")
    except Exception:
        backup = path.with_name(path.name + ".broken.bak")
        try:
            shutil.copyfile(str(path), str(backup))
            path.unlink()
        except Exception as exc:
            item.update(status="failed", detail="登录态备份损坏且无法重置: {}".format(exc))
            return item
        item.update(status="repaired",
                    detail="登录态备份损坏, 已备份为 {} 并重置, 需要重新登录一次".format(backup.name))
        return item
    now = time.time()
    kept: List[Any] = []
    expired = 0
    invalid = 0
    for cookie in cookies:
        if not isinstance(cookie, dict) or not cookie.get("name"):
            invalid += 1
            continue
        expires = cookie.get("expires")
        if isinstance(expires, (int, float)) and 0 < expires < now:
            expired += 1
            continue
        kept.append(cookie)
    if not expired and not invalid:
        if not kept:
            item["detail"] = "登录态备份为空"
        return item
    try:
        stat = path.stat()
        raw["cookies"] = kept
        path.write_text(json.dumps(raw, ensure_ascii=False), encoding="utf-8")
        # 保留原修改时间: saved_at/age_days 是按文件 mtime 算的, 清理过期 Cookie 不应该让登录态"变新"
        os.utime(str(path), (stat.st_atime, stat.st_mtime))
    except Exception as exc:
        item.update(status="failed", detail="清理登录态备份失败: {}".format(exc))
        return item
    parts: List[str] = []
    if expired:
        parts.append("移除 {} 个已过期 Cookie".format(expired))
    if invalid:
        parts.append("移除 {} 个无效 Cookie".format(invalid))
    detail = "已" + "、".join(parts) + "(剩余 {} 个)".format(len(kept))
    if not kept:
        detail += ", 登录态已失效, 需要重新登录一次"
    item.update(status="repaired", detail=detail)
    return item


def self_repair(data_dirs: Optional[List[Path]] = None, profile_dir: Optional[Path] = None,
                state_file: Optional[Path] = None) -> List[Dict[str, Any]]:
    """能自动修复的常见问题: 浏览器临时目录不可写 / 数据目录或登录目录缺失 / 登录态备份损坏或含过期 Cookie。

    返回修复记录 [{id, name, status: repaired|none|failed, detail}], 单独的检查项由 run() 汇总。
    """
    repairs: List[Dict[str, Any]] = []
    # 1) 浏览器/Playwright 临时目录: 受限环境下系统 %TEMP% 里 mkdtemp 会 EPERM
    try:
        from jushuitan.runtime import prepare_runtime_temp
        info = prepare_runtime_temp()
    except Exception as exc:
        info = {"error": str(exc)}
    if info.get("error"):
        repairs.append({"id": "runtime_tmp", "name": "临时目录", "status": "failed",
                        "detail": str(info.get("error"))})
    else:
        bits: List[str] = []
        if info.get("created"):
            bits.append("已创建应用可写临时目录")
        if info.get("changed"):
            bits.append("已把 TEMP/TMP 切换到应用目录")
        if info.get("cleaned"):
            bits.append("清理了 {} 个过期浏览器临时目录".format(info["cleaned"]))
        repairs.append({"id": "runtime_tmp", "name": "临时目录",
                        "status": "repaired" if bits else "none",
                        "detail": "{}: {}".format("; ".join(bits) if bits else "临时目录可写", info.get("dir", ""))})
    # 2) 数据目录 / 浏览器用户目录
    folders: List[Path] = [Path(d) for d in (data_dirs or [])]
    if profile_dir:
        folders.append(Path(profile_dir))
    created: List[str] = []
    failed: List[str] = []
    for folder in folders:
        try:
            if folder.is_dir():
                continue
            folder.mkdir(parents=True, exist_ok=True)
            created.append(str(folder))
        except Exception as exc:
            failed.append("{} ({})".format(folder, exc))
    if failed:
        repairs.append({"id": "dirs", "name": "数据目录", "status": "failed",
                        "detail": "无法创建目录: " + "; ".join(failed)})
    elif created:
        repairs.append({"id": "dirs", "name": "数据目录", "status": "repaired",
                        "detail": "已创建目录: " + "、".join(created)})
    else:
        repairs.append({"id": "dirs", "name": "数据目录", "status": "none", "detail": "数据目录与登录目录正常"})
    # 3) 登录态备份
    if state_file is not None:
        repairs.append(repair_cookie_state(state_file))
    return repairs


def format_repair_check(repairs: List[Dict[str, Any]]) -> Dict[str, Any]:
    repaired = [r for r in repairs if r.get("status") == "repaired"]
    failed = [r for r in repairs if r.get("status") == "failed"]
    if failed:
        return _mk("repair", "自动修复", "fail",
                   "；".join("{}: {}".format(r.get("name"), r.get("detail")) for r in failed))
    if repaired:
        return _mk("repair", "自动修复", "ok",
                   "已自动修复: " + "；".join("{} - {}".format(r.get("name"), r.get("detail")) for r in repaired))
    return _mk("repair", "自动修复", "ok", "检查未发现问题, 无需修复")


def run(payload: Dict[str, Any], *, engine: str, dataset: str, days: int,
        label: str = "", profiles: Optional[List[Dict[str, Any]]] = None,
        api_ready: bool = False, login: Optional[Dict[str, Any]] = None,
        endpoints: Optional[List[Dict[str, Any]]] = None,
        frozen: bool = False, root: Optional[Path] = None,
        worker_cmd: Optional[Callable[[str, List[str]], List[str]]] = None,
        browser_check: Optional[Callable[[], Optional[Path]]] = None,
        net_check: Optional[Callable[[str, int], Tuple[bool, str]]] = None,
        probe_cmd_override: Optional[List[str]] = None,
        probe_timeout: float = 120.0,
        repairs: Optional[List[Dict[str, Any]]] = None) -> Dict[str, Any]:
    """执行抓取前自检, 返回 {"ok", "engine", "dataset", "label", "days", "checks", "summary", "elapsed", "repairs"}。

    检查项: 运行环境 -> 自动修复 -> 凭证/登录态 -> 数据集 -> 浏览器(网页版) / 网络(开放平台) -> 接口实测(网页版)。
    任何一项 fail 则 ok=False; warn/skipped 不算失败。
    repairs 是 self_repair() 的修复记录(会汇总成「自动修复」检查项)。
    """
    started = time.time()
    root = Path(root) if root else Path.cwd()
    profiles = profiles or []
    endpoints = endpoints or []
    login = login or {}
    repairs = list(repairs or [])
    checks: List[Dict[str, Any]] = []
    probe_cmd: Optional[List[str]] = None
    probe_possible = True

    # 1) 抓取程序是否可用
    if worker_cmd is not None:
        try:
            checker = "jst_web" if engine == "web" else "jst"
            probe_cmd = worker_cmd(checker, ["check", dataset])
        except Exception as exc:
            probe_cmd = None
            checks.append(_mk("env", "运行环境", "fail", "找不到抓取程序: {}".format(exc)))
            probe_possible = False
        else:
            exe = Path(probe_cmd[0])
            if frozen:
                ok_env = exe.is_file()
                detail = "打包运行, 抓取程序: {}".format(exe.name) if ok_env else "找不到抓取程序: {}".format(exe)
            else:
                ok_env = exe.exists() or bool(shutil.which(str(exe)))
                script = root / ("jst_web.py" if engine == "web" else "jst.py")
                if ok_env and not script.exists():
                    ok_env = False
                detail = "源码运行, Python {}.{}.{} · {}".format(
                    sys.version_info.major, sys.version_info.minor, sys.version_info.micro,
                    script.name) if ok_env else "找不到抓取脚本: {}".format(script)
            checks.append(_mk("env", "运行环境", "ok" if ok_env else "fail", detail))
            if not ok_env:
                probe_possible = False
    else:
        checks.append(_mk("env", "运行环境", "ok", "源码运行" if not frozen else "打包运行"))

    # 1.5) 自动修复结果(在检查登录态/实测接口之前已经修好, 这里只汇总展示)
    checks.append(format_repair_check(repairs))

    # 2) 凭证 / 登录态
    pre_ok = True
    if engine == "web":
        logged_in = bool(login.get("logged_in"))
        cookies = login.get("cookies") or 0
        saved_at = login.get("saved_at") or ""
        age_days = login.get("age_days")
        if not logged_in or not cookies:
            checks.append(_mk("auth", "聚水潭登录态", "fail",
                              "还没有登录聚水潭: 先点「聚水潭官方登录」登录一次, 登录态会自动保存"))
            pre_ok = False
        elif isinstance(age_days, (int, float)) and age_days > 30:
            checks.append(_mk("auth", "聚水潭登录态", "warn",
                              "已保存 {} 个 Cookie, 但是 {} 天前保存的, 可能已过期; 如自检失败请重新登录".format(cookies, int(age_days))))
        else:
            checks.append(_mk("auth", "聚水潭登录态", "ok",
                              "已保存 {} 个 Cookie{}".format(cookies, "(保存于 {})".format(saved_at) if saved_at else "")))
        # 3) 数据集
        if dataset.startswith("@"):
            checks.append(_mk("dataset", "数据集", "ok", label or dataset))
        else:
            ids = {str(p.get("id")) for p in profiles}
            if dataset in ids:
                checks.append(_mk("dataset", "数据集", "ok", label or dataset))
            else:
                checks.append(_mk("dataset", "数据集", "fail",
                                  "找不到录制数据集「{}」: 请先录制, 或改用内置的「订单列表 / 商品成本价」".format(dataset)))
                pre_ok = False
        # 4) 浏览器
        browser_path = None
        if browser_check is not None:
            try:
                browser_path = browser_check()
            except Exception:
                browser_path = None
        else:
            browser_path = find_browser()
        if browser_path:
            checks.append(_mk("browser", "浏览器", "ok",
                              "已找到 {}: {}".format(browser_name(Path(browser_path)), browser_path)))
        else:
            checks.append(_mk("browser", "浏览器", "fail",
                              "没有找到 Chrome 或 Edge 浏览器: 请先安装 Google Chrome 或 Microsoft Edge 再抓取"))
            pre_ok = False
    else:
        if api_ready:
            checks.append(_mk("auth", "开放平台凭证", "ok", "config.ini 的 partnerid / partnerkey / token 已填写"))
        else:
            checks.append(_mk("auth", "开放平台凭证", "fail",
                              "还没有填写开放平台凭证: 在 config.ini 的 [auth] 填 partnerid / partnerkey / token"))
            pre_ok = False
        ids = {str(e.get("id")) for e in endpoints}
        if dataset in ids:
            checks.append(_mk("dataset", "数据集", "ok", label or dataset))
        else:
            checks.append(_mk("dataset", "数据集", "fail",
                              "开放平台的接口清单里没有「{}」".format(dataset)))
            pre_ok = False
        net_ok, net_detail = (True, "")
        try:
            fn = net_check or check_connect
            net_ok, net_detail = fn(OPENAPI_HOST, OPENAPI_PORT)
        except Exception as exc:
            net_ok, net_detail = False, str(exc)
        checks.append(_mk("network", "接口网络", "ok" if net_ok else "fail",
                          "{}:{} {}".format(OPENAPI_HOST, OPENAPI_PORT, "可连接" if net_ok else "连不上({})".format(net_detail))))
        if not net_ok:
            pre_ok = False

    # 5) 接口实测(网页版: 无头浏览器以只读方式真实调一次列表接口)
    if engine == "web":
        if not pre_ok:
            checks.append(_mk("probe", "接口实测", "skipped", "前面的检查未通过, 未实测接口"))
        elif probe_cmd_override is not None:
            result, output, rc = run_probe(list(probe_cmd_override), timeout=probe_timeout, cwd=root)
            _append_probe(checks, result, output, rc)
        elif probe_cmd is not None:
            result, output, rc = run_probe(probe_cmd, timeout=probe_timeout, cwd=root)
            _append_probe(checks, result, output, rc)
        else:
            checks.append(_mk("probe", "接口实测", "skipped", "没有可用的抓取程序, 未实测接口"))
    elif pre_ok:
        checks.append(_mk("probe", "接口连通", "ok", "网络可连接; 开放平台凭证会在抓取时由聚水潭接口校验"))

    failed = any(c["status"] == "fail" for c in checks)
    ok_count = sum(1 for c in checks if c["status"] in ("ok", "warn"))
    if failed:
        bad = [c["name"] for c in checks if c["status"] == "fail"]
        summary = "自检未通过: " + "、".join(bad)
    else:
        summary = "自检通过 ({} 项检查)".format(ok_count)
        repaired_count = sum(1 for r in repairs if r.get("status") == "repaired")
        if repaired_count:
            summary += " · 已自动修复 {} 项".format(repaired_count)
    return {"ok": not failed, "engine": engine, "dataset": dataset, "label": label, "days": days,
            "checks": checks, "summary": summary, "elapsed": round(time.time() - started, 2),
            "repairs": repairs}


def _append_probe(checks: List[Dict[str, Any]], result: Optional[Dict[str, Any]], output: str, rc: int) -> None:
    if result is None:
        detail = _tail(output) or "没有输出"
        checks.append(_mk("probe", "接口实测", "fail",
                          "自检程序没有返回结果(退出码 {}): {}".format(rc, detail)))
        return
    detail = str(result.get("detail") or "")
    if result.get("ok"):
        checks.append(_mk("probe", "接口实测", "ok", detail or "接口正常"))
    else:
        checks.append(_mk("probe", "接口实测", "fail", detail or "接口实测失败(退出码 {})".format(rc)))