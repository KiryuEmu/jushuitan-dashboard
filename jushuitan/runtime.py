# -*- coding: utf-8 -*-
"""运行环境自修复: 给 Playwright / Chromium 准备一个确实可写的临时目录。

背景: Windows 下从某些目录(例如工作区、打包后的应用目录)启动时, Playwright 的
node 驱动在系统 %TEMP% 里创建 playwright-artifacts-* 目录可能被拒绝(EPERM),
表现为「无法启动浏览器」。把 TEMP/TMP/TMPDIR 指向应用自己的可写目录即可恢复,
且不影响系统环境(只在当前进程和子进程内生效)。
"""
from __future__ import annotations

import os
import shutil
import tempfile
import time
from pathlib import Path
from typing import Any, Dict, List, Optional

from .common import HERE

RUNTIME_TMP_NAME = "runtime_tmp"
ARTIFACT_PREFIX = "playwright-artifacts-"
ARTIFACT_MAX_AGE = 24 * 3600        # 超过一天的旧浏览器临时目录/文件才清理


def candidate_dirs() -> List[Path]:
    """按优先级列出可尝试的临时目录: 显式指定 > 应用目录 > 用户目录 > 系统临时目录。"""
    out: List[Path] = []
    seen = set()

    def add(path: Any) -> None:
        try:
            p = Path(str(path))
        except Exception:
            return
        key = str(p).lower()
        if key not in seen:
            seen.add(key)
            out.append(p)

    env_tmp = (os.environ.get("JST_RUNTIME_TMP") or "").strip()
    if env_tmp:
        add(env_tmp)
    add(HERE / RUNTIME_TMP_NAME)
    local = (os.environ.get("LOCALAPPDATA") or "").strip()
    if local:
        add(Path(local) / "JushuitanDashboard" / "tmp")
    try:
        add(Path.home() / ".jushuitan" / "tmp")
    except Exception:
        pass
    add(Path(tempfile.gettempdir()) / "jushuitan-runtime")
    return out


def _is_writable(folder: Path) -> bool:
    try:
        folder.mkdir(parents=True, exist_ok=True)
        fd, name = tempfile.mkstemp(prefix=".jst-write-test-", dir=str(folder))
        os.close(fd)
        os.unlink(name)
        return True
    except Exception:
        return False


def cleanup_old_artifacts(folder: Path, max_age: float = ARTIFACT_MAX_AGE) -> int:
    """清理 folder 下过期的 playwright-artifacts-* 目录/文件, 返回清理个数。"""
    removed = 0
    now = time.time()
    try:
        entries = list(folder.iterdir())
    except Exception:
        return 0
    for entry in entries:
        if not entry.name.startswith(ARTIFACT_PREFIX):
            continue
        try:
            age = now - entry.stat().st_mtime
            if age < max_age:
                continue
            if entry.is_dir():
                shutil.rmtree(entry, ignore_errors=True)
            else:
                entry.unlink()
            removed += 1
        except Exception:
            pass
    return removed


def prepare_runtime_temp() -> Dict[str, Any]:
    """确保浏览器驱动有可写临时目录, 并把 TEMP/TMP/TMPDIR 指过去(仅当前进程)。

    返回 {dir, changed, created, cleaned, error}: changed 表示环境变量被改过,
    created 表示新创建了目录, cleaned 表示清理了几个过期临时目录。
    """
    old_values = {key: os.environ.get(key) for key in ("TEMP", "TMP", "TMPDIR")}
    result: Dict[str, Any] = {"dir": old_values.get("TEMP") or old_values.get("TMP") or "",
                              "changed": False, "created": False, "cleaned": 0, "error": ""}
    errors: List[str] = []
    chosen: Optional[Path] = None
    existed = False
    for cand in candidate_dirs():
        try:
            had_dir = cand.is_dir()
            if _is_writable(cand):
                existed = had_dir
                chosen = cand
                break
            errors.append("{}: 不可写".format(cand))
        except Exception as exc:
            errors.append("{}: {}".format(cand, exc))
    if chosen is None:
        result["error"] = "找不到可写的临时目录: " + "; ".join(errors)
        return result
    try:
        chosen_res = chosen.resolve()
    except Exception:
        chosen_res = chosen
    dir_text = str(chosen_res)
    result["dir"] = dir_text
    result["created"] = not existed
    result["cleaned"] = cleanup_old_artifacts(chosen_res)
    changed = False
    for key in ("TEMP", "TMP", "TMPDIR"):
        if os.environ.get(key) != dir_text:
            os.environ[key] = dir_text
            changed = True
    result["changed"] = changed
    return result


def runtime_env(base: Optional[Dict[str, str]] = None) -> Dict[str, str]:
    """返回一份给子进程用的环境变量: 复制 base(默认 os.environ)并把 TEMP/TMP 指到可写目录。"""
    env = dict(os.environ if base is None else base)
    info = prepare_runtime_temp()
    if info.get("dir") and not info.get("error"):
        env["TEMP"] = env["TMP"] = env["TMPDIR"] = info["dir"]
    return env

