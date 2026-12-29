# -*- coding: utf-8 -*-
"""看板 HTTP 接口: 由 make_handler(api) 生成 DashboardHandler。"""
from __future__ import annotations

import csv
import io
import json
import mimetypes
import re
from datetime import datetime
from http.server import BaseHTTPRequestHandler
from pathlib import Path
from typing import Any, Dict, Optional
from urllib.parse import parse_qs, quote, urlparse

from .common import SKIP_COLUMNS, cell_text, log


def make_handler(api: Any, static_dir: Path, version: str) -> type:
    class DashboardHandler(BaseHTTPRequestHandler):
        server_version = "JstDashboard/" + version
        protocol_version = "HTTP/1.1"
        _api = api
        _static = static_dir
        _version = version

        # -- 基础输出 ------------------------------------------------------
        def _send_bytes(self, body: bytes, content_type: str, status: int = 200,
                        extra: Optional[Dict[str, str]] = None) -> None:
            self.send_response(status)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            for key, value in (extra or {}).items():
                self.send_header(key, value)
            self.end_headers()
            try:
                self.wfile.write(body)
            except (BrokenPipeError, ConnectionResetError):
                pass

        def _send_json(self, payload: Any, status: int = 200) -> None:
            body = json.dumps(payload, ensure_ascii=False, default=str).encode("utf-8")
            self._send_bytes(body, "application/json; charset=utf-8", status)

        def _send_error_json(self, message: str, status: int = 400) -> None:
            self._send_json({"error": message}, status)

        def log_message(self, fmt: str, *args: Any) -> None:  # 安静一点, 只记错误
            if args and str(args[0]).startswith(("4", "5")):
                log("HTTP {} {}".format(self.address_string(), fmt % args))

        # -- 路由 ----------------------------------------------------------
        def do_GET(self) -> None:
            parsed = urlparse(self.path)
            path = parsed.path
            params = {k: v[0] for k, v in parse_qs(parsed.query).items()}
            api = self._api
            try:
                if path == "/api/health":
                    self._send_json({"ok": True, "version": self._version, "app": api.app_id})
                    return
                if path == "/api/sources":
                    self._send_json(self._sources_payload(force=params.get("refresh") == "1"))
                    return
                if path == "/api/overview":
                    desc, label = api.resolve_source(params)
                    data = api.build_overview(desc, params)
                    data["label"] = label
                    self._send_json(data)
                    return
                if path == "/api/rows":
                    desc, _ = api.resolve_source(params)
                    self._send_json(api.build_page(desc, params))
                    return
                if path == "/api/export":
                    desc, label = api.resolve_source(params)
                    self._export_csv(desc, params, label)
                    return
                if path == "/api/scrape/options":
                    self._send_json(api.build_scrape_options())
                    return
                if path == "/api/web/status":
                    self._send_json(api.web_login_status())
                    return
                if path == "/api/web/record":
                    self._send_json(api.web_record_status())
                    return
                if path == "/api/jobs":
                    self._send_json({"jobs": api.jobs_list()})
                    return
                if path.startswith("/api/jobs/"):
                    job_id = path.rsplit("/", 1)[-1]
                    job = api.job_get(job_id)
                    if job is None:
                        self._send_error_json("任务不存在", 404)
                        return
                    self._send_json(job)
                    return
                self._serve_static(path)
            except LookupError as exc:
                self._send_error_json(str(exc), 404)
            except ValueError as exc:
                self._send_error_json(str(exc), 400)
            except Exception as exc:
                log("GET {} 出错: {!r}".format(path, exc))
                self._send_error_json("服务端错误: {}".format(exc), 500)

        def do_POST(self) -> None:
            parsed = urlparse(self.path)
            length = int(self.headers.get("Content-Length") or 0)
            raw = self.rfile.read(length) if length else b"{}"
            try:
                payload = json.loads(raw.decode("utf-8") or "{}")
                if not isinstance(payload, dict):
                    raise ValueError("请求体必须是 JSON 对象")
            except Exception as exc:
                self._send_error_json("请求体解析失败: {}".format(exc), 400)
                return

            api = self._api
            try:
                if parsed.path == "/api/scrape/preflight":
                    self._send_json(api.scrape_preflight(payload))
                    return
                if parsed.path == "/api/open-path":
                    self._send_json(api.open_source_path(payload))
                    return
                if parsed.path == "/api/open-dir":
                    self._send_json(api.open_data_dir(payload))
                    return
                if parsed.path == "/api/scrape":
                    job = api.start_scrape(payload)
                    self._send_json({"job": job}, 202)
                    return
                if parsed.path == "/api/web/login":
                    self._send_json({"login": api.start_web_login(payload)}, 202)
                    return
                if parsed.path == "/api/web/login/confirm":
                    self._send_json({"login": api.confirm_web_login()})
                    return
                if parsed.path == "/api/web/login/cancel":
                    self._send_json({"login": api.cancel_web_login()})
                    return
                if parsed.path == "/api/web/record":
                    self._send_json({"record": api.start_web_record(payload)}, 202)
                    return
                if parsed.path == "/api/web/record/confirm":
                    self._send_json({"record": api.confirm_web_record()})
                    return
                if parsed.path == "/api/web/record/cancel":
                    self._send_json({"record": api.cancel_web_record()})
                    return
                if parsed.path == "/api/report":
                    self._send_json({"report": api.generate_daily_report(payload)})
                    return
                if parsed.path.startswith("/api/jobs/") and parsed.path.endswith("/cancel"):
                    job_id = parsed.path.split("/")[-2]
                    job = api.job_cancel(job_id)
                    if job is None:
                        self._send_error_json("任务不存在", 404)
                        return
                    self._send_json({"job": job})
                    return
                self._send_error_json("未知接口: {}".format(parsed.path), 404)
            except LookupError as exc:
                self._send_error_json(str(exc), 404)
            except ValueError as exc:
                self._send_error_json(str(exc), 400)
            except Exception as exc:
                log("POST {} 出错: {!r}".format(parsed.path, exc))
                self._send_error_json("服务端错误: {}".format(exc), 500)

        # -- 各接口实现 ----------------------------------------------------
        def _sources_payload(self, force: bool = False) -> Dict[str, Any]:
            api = self._api
            sources = api.scan_sources(force=force)
            return {"items": sources["items"],
                    "dirs": [{"path": api.display_path(d), "exists": d.exists()}
                             for d in api.data_dirs()],
                    "running": api.running_labels(),
                    "server_time": datetime.now().strftime("%Y-%m-%d %H:%M:%S")}

        def _export_csv(self, desc: Dict[str, Any], params: Dict[str, str], label: str) -> None:
            api = self._api
            columns, _ = api.load_dataset(desc)
            rows = api.query_rows(desc, params)
            columns_out = [c for c in columns if c not in SKIP_COLUMNS]
            buffer = io.StringIO()
            writer = csv.writer(buffer, lineterminator="\r\n")
            writer.writerow(columns_out)
            for row in rows:
                writer.writerow([cell_text(row.get(c)) for c in columns_out])
            body = buffer.getvalue().encode("utf-8-sig")
            stem = re.sub(r"[^\w\u4e00-\u9fff.-]+", "_", label or "export").strip("_") or "export"
            filename = "{}_{}.csv".format(stem, datetime.now().strftime("%Y%m%d_%H%M%S"))
            fallback = "jst_export_{}.csv".format(datetime.now().strftime("%Y%m%d_%H%M%S"))
            # HTTP 头只能是 latin-1: 中文名按 RFC 5987 百分号编码, 另给一个纯 ASCII 回退名
            disposition = 'attachment; filename="{}"; filename*=UTF-8\'\'{}'.format(
                fallback, quote(filename))
            self._send_bytes(body, "text/csv; charset=utf-8",
                             extra={"Content-Disposition": disposition})

        def _serve_static(self, path: str) -> None:
            static = self._static
            if path in ("/", "/index.html"):
                target = static / "index.html"
            elif path.startswith("/static/"):
                target = static / path[len("/static/"):]
            else:
                target = static / path.lstrip("/")
            try:
                resolved = target.resolve()
            except OSError:
                self._send_error_json("页面不存在", 404)
                return
            try:
                base = static.resolve()
            except OSError:
                self._send_error_json("页面不存在", 404)
                return
            if base not in resolved.parents and resolved != base:
                self._send_error_json("页面不存在", 404)
                return
            if not resolved.is_file():
                self._send_error_json("页面不存在: {}".format(path), 404)
                return
            ctype = mimetypes.guess_type(resolved.name)[0] or "application/octet-stream"
            if ctype.startswith("text/") or ctype.endswith(("javascript", "json")):
                ctype += "; charset=utf-8"
            self._send_bytes(resolved.read_bytes(), ctype)

    return DashboardHandler
