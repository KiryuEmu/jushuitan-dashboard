# -*- coding: utf-8 -*-
"""抓取选项 / 抓取命令拼装 / 后台抓取任务管理。"""
from __future__ import annotations

import os
import subprocess
import sys
import threading
import time
import uuid
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Tuple

from .common import log


def build_options(*, profiles: List[Dict[str, Any]], api_ready: bool,
                  login: Dict[str, Any], endpoints: List[Dict[str, Any]],
                  frozen: bool, root: Path, worker_python: str,
                  builtin_orders: Dict[str, Any], builtin_costs: Dict[str, Any]) -> Dict[str, Any]:
    if login["logged_in"] and profiles:
        web_hint = ("已登录: 选「订单列表」或「商品成本价」一键抓取; 已录制 {} 个列表也可用"
                    .format(len(profiles)))
    elif login["logged_in"]:
        web_hint = "已登录: 选「订单列表」抓当天订单, 或选「商品成本价」抓成本价(日报算利润用)"
    elif profiles:
        web_hint = "登录态可能已失效: 点「聚水潭官方登录」重新登录(已录制 {} 个列表会保留)".format(len(profiles))
    else:
        web_hint = "先点「聚水潭官方登录」登录, 登录后可直接一键抓订单列表和商品成本价"
    # 网页版引擎: 内置「订单列表」「商品成本价」一键抓取(不再要求先录制), 录制出来的其它列表作为补充
    web_datasets = [dict(builtin_orders), dict(builtin_costs)] + profiles
    return {
        "engines": [
            {"id": "api", "name": "开放平台接口 (jst.py)",
             "hint": "用 config.ini 里的 partnerid/partnerkey/token 直连, 适合定时同步",
             "ready": api_ready,
             "state": "凭证已填" if api_ready else "未填凭证",
             "ready_hint": "已填写凭证" if api_ready else "config.ini 里的凭证还是空的, 需要先填",
             "supports_incremental": True,
             "datasets": endpoints},
            {"id": "web", "name": "网页版接口 (jst_web.py)",
             "hint": "复用浏览器登录态直接抓 ERP 页面数据",
             "ready": bool(login["logged_in"]),
             "state": "已登录" if login["logged_in"] else "未登录",
             "ready_hint": web_hint,
             "supports_incremental": False,
             "login": login,
             "datasets": web_datasets},
        ],
        "defaults": {"days": 7, "max_pages": 200, "out_dir": "Daily IO"},
        "python": str(root / "jushuitan-worker.exe") if frozen else worker_python,
    }


def build_cmd(payload: Dict[str, Any], *, endpoints: List[Dict[str, Any]],
              profiles: List[Dict[str, Any]], worker_cmd: Callable[[str, List[str]], List[str]],
              data_dirs: List[Path], root: Path,
              builtin_orders: Dict[str, Any], builtin_costs: Dict[str, Any],
              override: Optional[List[str]] = None) -> Tuple[List[str], Dict[str, Any]]:
    if override:
        return list(override), {"engine": "test", "dataset": "test"}

    engine = (payload.get("engine") or "api").strip()
    dataset = (payload.get("dataset") or "").strip()
    if engine not in ("api", "web"):
        raise ValueError("未知抓取引擎: {}".format(engine))
    if not dataset:
        raise ValueError("请选择要抓取的数据集")

    days = max(1, int(payload.get("days") or 7))
    max_pages = max(1, int(payload.get("max_pages") or 200))
    # 默认写到第一个数据目录(通常是 Daily IO); 用绝对路径, 这样 --data-dir 换目录时抓取产物也跟着走
    default_out = str(data_dirs[0]) if data_dirs else str(root / "Daily IO")
    out_dir = (payload.get("out_dir") or default_out).strip() or default_out

    if engine == "api":
        if str(dataset) not in {d["id"] for d in endpoints}:
            raise ValueError("jst.py 里没有这个数据集: {}".format(dataset))
        cmd = worker_cmd("jst", ["pull", dataset,
                                 "--days", str(days), "--format", "xlsx,sqlite", "--out-dir", out_dir,
                                 "--page-size", "50", "--max-pages", str(max_pages)])
        if payload.get("incremental"):
            cmd.append("--incremental")
        if payload.get("since"):
            cmd += ["--since", str(payload["since"])]
        if payload.get("until"):
            cmd += ["--until", str(payload["until"])]
        if payload.get("status"):
            cmd += ["--status", str(payload["status"])]
        if payload.get("shop_id"):
            cmd += ["--shop-id", str(payload["shop_id"])]
        label = "开放平台 · {}".format(dataset)
    else:
        if str(dataset) == builtin_orders["id"]:
            # 内置订单列表: 用 ERP 页面自带的 jTable 分页接口, 无需录制
            cmd = worker_cmd("jst_web", ["orders",
                                         "--days", str(days), "--format", "xlsx,sqlite",
                                         "--out-dir", out_dir, "--max-pages", str(max_pages)])
            label = "网页版 · 订单列表"
        elif str(dataset) == builtin_costs["id"]:
            # 内置商品成本价: 商品资料页的「成本价」列, 日报用它算利润/毛利率
            cmd = worker_cmd("jst_web", ["costs",
                                         "--format", "xlsx,sqlite", "--out-dir", out_dir,
                                         "--max-pages", str(max_pages)])
            label = "网页版 · 商品成本价"
        else:
            if str(dataset) not in {d["id"] for d in profiles}:
                raise ValueError("没有找到录制好的列表: {}".format(dataset))
            cmd = worker_cmd("jst_web", ["pull", dataset,
                                         "--days", str(days), "--format", "xlsx,sqlite",
                                         "--out-dir", out_dir, "--max-pages", str(max_pages)])
            label = "网页版 · {}".format(dataset)
    return cmd, {"engine": engine, "dataset": dataset, "label": label, "out_dir": out_dir}


def _snapshot(job: Dict[str, Any]) -> Dict[str, Any]:
    return {"id": job["id"], "status": job["status"], "label": job["label"],
            "engine": job["engine"], "dataset": job["dataset"],
            "started": job["started"], "ended": job["ended"], "exit": job["exit"],
            "lines": len(job["log"]), "log": list(job["log"])}


class JobManager:
    def __init__(self, root: Callable[[], Path], frozen: Callable[[], bool],
                 on_success: Callable[[], Any], limit: int = 20):
        self._root = root
        self._frozen = frozen
        self._on_success = on_success
        self.limit = limit
        self.jobs: Dict[str, Dict[str, Any]] = {}
        self.lock = threading.Lock()

    def _prune(self) -> None:
        if len(self.jobs) <= self.limit:
            return
        finished = [jid for jid, job in self.jobs.items() if job["status"] != "running"]
        finished.sort(key=lambda jid: self.jobs[jid]["started"])
        for jid in finished[:max(0, len(self.jobs) - self.limit)]:
            self.jobs.pop(jid, None)

    def start(self, cmd: List[str], meta: Dict[str, Any]) -> Dict[str, Any]:
        job_id = uuid.uuid4().hex[:8]
        job = {"id": job_id, "cmd": cmd, "status": "running", "log": [],
               "started": time.time(), "ended": None, "exit": None,
               "engine": meta.get("engine", ""), "dataset": meta.get("dataset", ""),
               "label": meta.get("label") or meta.get("dataset", ""),
               "proc": None}
        with self.lock:
            self.jobs[job_id] = job
            self._prune()
        thread = threading.Thread(target=self._run, args=(job,), name="scrape-" + job_id, daemon=True)
        thread.start()
        return _snapshot(job)

    def _run(self, job: Dict[str, Any]) -> None:
        env = dict(os.environ)
        env["PYTHONIOENCODING"] = "utf-8"
        env["PYTHONUTF8"] = "1"
        try:
            from jushuitan.runtime import runtime_env
            env = runtime_env(env)
        except Exception:
            pass
        log("抓取开始 {}: {}".format(job["id"], " ".join(job["cmd"])))
        try:
            flags = getattr(subprocess, "CREATE_NO_WINDOW", 0) if self._frozen() else 0
            proc = subprocess.Popen(job["cmd"], cwd=str(self._root()), env=env,
                                    creationflags=flags,
                                    stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                                    text=True, encoding="utf-8", errors="replace", bufsize=1)
        except Exception as exc:
            with self.lock:
                job["status"] = "failed"
                job["log"].append("无法启动抓取进程: {}".format(exc))
                job["ended"] = time.time()
            return
        job["proc"] = proc
        try:
            assert proc.stdout is not None
            for line in proc.stdout:
                with self.lock:
                    job["log"].append(line.rstrip())
                    if len(job["log"]) > 800:
                        del job["log"][:200]
            code = proc.wait()
        except Exception as exc:
            code = -1
            with self.lock:
                job["log"].append("读取日志失败: {}".format(exc))
        with self.lock:
            job["exit"] = code
            job["ended"] = time.time()
            job["proc"] = None
            if job["status"] == "cancelled":
                pass
            elif code == 0:
                job["status"] = "ok"
            elif code == 130:
                job["status"] = "cancelled"
            else:
                job["status"] = "failed"
        log("抓取结束 {}: exit={} {}".format(job["id"], code, job["status"]))
        if code == 0:
            try:
                self._on_success()
            except Exception as exc:
                log("刷新数据源失败: {}".format(exc))

    def snapshot(self, job: Dict[str, Any]) -> Dict[str, Any]:
        with self.lock:
            return _snapshot(job)

    def list_jobs(self) -> List[Dict[str, Any]]:
        with self.lock:
            jobs = [_snapshot(j) for j in self.jobs.values()]
        jobs.sort(key=lambda j: j["started"], reverse=True)
        return jobs

    def get(self, job_id: str) -> Optional[Dict[str, Any]]:
        with self.lock:
            job = self.jobs.get(job_id)
            return _snapshot(job) if job is not None else None

    def running_labels(self) -> List[str]:
        with self.lock:
            return [j["label"] for j in self.jobs.values() if j["status"] == "running"]

    def running_job(self) -> Optional[Dict[str, Any]]:
        with self.lock:
            for job in self.jobs.values():
                if job["status"] == "running":
                    return _snapshot(job)
        return None

    def cancel(self, job_id: str) -> Optional[Dict[str, Any]]:
        with self.lock:
            job = self.jobs.get(job_id)
            if job is None:
                return None
            if job["status"] != "running":
                return _snapshot(job)
            job["status"] = "cancelled"
            proc = job.get("proc")
        if proc is not None:
            try:
                proc.terminate()
            except Exception:
                pass
        with self.lock:
            return _snapshot(job)
