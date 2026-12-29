#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""fake_erp.py —— 本地模拟"聚水潭网页版"的服务端, 用于 jst_web.py 的离线自测。

它模仿真实 ERP 网页的行为:
  1. GET /login            登录页(账号/密码表单)
  2. POST /login           校验账号密码, 下发会话 Cookie, 302 跳到业务页
  3. GET /app/orders       业务页(HTML + 内嵌 JS, 页面加载后自动用 XHR 拉列表)
  4. POST /api/order/list  列表接口: 校验 Cookie, 支持分页/状态/店铺/日期过滤
  5. GET /api/_truth       标准答案(仅供自测比对, 真实 ERP 没有这个接口)

真实 ERP 的接口名/参数名当然不是这些, 那正是 jst_web.py「录制」功能存在的原因:
录制时不用管叫什么, 脚本会自己记住。

用法:
    python fake_erp.py --port 18766
    python fake_erp.py --port 18766 --orders 1205
"""
from __future__ import annotations

import argparse
import json
import random
import sys
import threading
import time
import urllib.parse
from datetime import datetime, timedelta, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any, Dict, List, Optional

if not sys.stdout.isatty():
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
        sys.stderr.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass

TZ = timezone(timedelta(hours=8))
USERS = {"demo": "demo123"}
TRUTH_TOKEN = "truth-2026"
COOKIE_NAME = "erpsid"

STATUSES = ["WaitPay", "WaitConfirm", "Delivering", "Sent", "Cancelled", "Question"]
SHOPS = [{"shop_id": 101, "shop_name": "天猫旗舰店"},
         {"shop_id": 102, "shop_name": "京东自营店"},
         {"shop_id": 103, "shop_name": "抖音小店"}]
SKUS = [{"sku_id": "SKU-%04d" % i, "name": "商品%d号" % i, "price": round(9.9 + i * 3.7, 2)} for i in range(1, 25)]


def build_orders(count: int = 1205, seed: int = 42) -> List[Dict[str, Any]]:
    rng = random.Random(seed)
    base = datetime(2026, 11, 1, 0, 0, 0, tzinfo=TZ)
    orders: List[Dict[str, Any]] = []
    for i in range(count):
        # 约 40% 落在 11 月, 60% 落在 12 月上旬, 跨度足够测分页与过滤
        if i % 5 < 2:
            created = base + timedelta(minutes=i * 17)
        else:
            created = datetime(2026, 12, 1, 0, 0, 0, tzinfo=TZ) + timedelta(minutes=i * 13)
        shop = SHOPS[i % len(SHOPS)]
        n_items = 1 + (i % 3)
        items = []
        amount = 0.0
        for k in range(n_items):
            sku = SKUS[(i * 7 + k) % len(SKUS)]
            qty = 1 + ((i + k) % 3)
            items.append({
                "sku_id": sku["sku_id"], "i_id": sku["sku_id"],
                "name": sku["name"], "qty": qty,
                "price": sku["price"], "amount": round(sku["price"] * qty, 2),
            })
            amount += sku["price"] * qty
        orders.append({
            "o_id": 900000 + i,
            "so_id": "SO2026%05d" % i,
            "shop_id": shop["shop_id"],
            "shop_name": shop["shop_name"],
            "status": STATUSES[i % len(STATUSES)],
            "order_date": created.strftime("%Y-%m-%d %H:%M:%S"),
            "pay_amount": round(amount, 2),
            "buyer_nick": "买家%04d" % (i % 977),
            "receiver_state": ["浙江省", "广东省", "江苏省", "上海市"][i % 4],
            "items": items,
        })
    return orders


class Store(object):
    def __init__(self, count: int):
        self.orders = build_orders(count)
        self.sessions: Dict[str, str] = {}
        self.lock = threading.Lock()

    def add(self, n: int = 1) -> None:
        with self.lock:
            start = len(self.orders)
            for i in range(start, start + n):
                created = datetime(2026, 12, 12, 10, 0, 0, tzinfo=TZ) + timedelta(minutes=i)
                self.orders.append({
                    "o_id": 900000 + i, "so_id": "SO2026%05d" % i,
                    "shop_id": SHOPS[i % 3]["shop_id"], "shop_name": SHOPS[i % 3]["shop_name"],
                    "status": "Delivering", "order_date": created.strftime("%Y-%m-%d %H:%M:%S"),
                    "pay_amount": 66.6, "buyer_nick": "新买家%03d" % i,
                    "receiver_state": "浙江省",
                    "items": [{"sku_id": "SKU-0001", "i_id": "SKU-0001", "name": "商品1号",
                               "qty": 1, "price": 66.6, "amount": 66.6}],
                })


def _parse_day(text: Optional[str], end: bool = False) -> Optional[datetime]:
    if not text:
        return None
    text = text.strip()
    for fmt in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%d"):
        try:
            dt = datetime.strptime(text, fmt).replace(tzinfo=TZ)
            if end and fmt == "%Y-%m-%d":
                dt = dt + timedelta(days=1) - timedelta(seconds=1)
            return dt
        except ValueError:
            continue
    raise ValueError("时间格式应为 YYYY-MM-DD 或 YYYY-MM-DD HH:MM:SS: %s" % text)


LOGIN_HTML = """<!doctype html>
<html lang="zh-CN"><head><meta charset="utf-8"><title>模拟聚水潭 ERP - 登录</title>
<style>body{font-family:"Microsoft YaHei";background:#f5f6fa;display:flex;align-items:center;justify-content:center;height:100vh;margin:0}
.box{background:#fff;padding:32px 36px;border-radius:10px;box-shadow:0 6px 24px rgba(0,0,0,.08);width:320px}
h2{margin:0 0 18px;font-size:18px;color:#333}input{width:100%;box-sizing:border-box;margin:8px 0;padding:9px 10px;border:1px solid #dcdfe6;border-radius:6px}
button{width:100%;margin-top:14px;padding:10px;border:0;border-radius:6px;background:#2f6fed;color:#fff;font-size:15px;cursor:pointer}
p.tip{color:#909399;font-size:12px;margin-top:12px}</style></head>
<body><form class="box" method="post" action="/login">
<h2>聚水潭 ERP（模拟）</h2>
<input name="username" id="username" placeholder="账号" value="demo">
<input name="password" id="password" type="password" placeholder="密码" value="demo123">
<button type="submit" id="submit">登 录</button>
<p class="tip">演示账号 demo / demo123</p>
</form></body></html>"""

APP_HTML = """<!doctype html>
<html lang="zh-CN"><head><meta charset="utf-8"><title>模拟聚水潭 ERP - 销售订单</title>
<style>body{font-family:"Microsoft YaHei";margin:0;background:#f5f6fa;color:#303133}
.top{background:#fff;padding:12px 20px;border-bottom:1px solid #e4e7ed;display:flex;gap:14px;align-items:center}
.top b{color:#2f6fed}select,input,button{padding:6px 8px;border:1px solid #dcdfe6;border-radius:5px}
main{padding:16px 20px}table{width:100%;border-collapse:collapse;background:#fff;font-size:13px}
th,td{border-bottom:1px solid #ebeef5;padding:8px;text-align:left}th{background:#fafafa;color:#606266}
.pager{margin-top:12px;display:flex;gap:10px;align-items:center;color:#606266;font-size:13px}
</style></head><body>
<div class="top"><b>销售订单</b>
<select id="status"><option value="">全部状态</option><option>WaitPay</option><option>WaitConfirm</option>
<option>Delivering</option><option>Sent</option><option>Cancelled</option><option>Question</option></select>
<button id="search">查询</button><span id="hint" style="color:#909399;font-size:12px"></span></div>
<main><table id="grid"><thead><tr><th>订单号</th><th>店铺</th><th>状态</th><th>下单时间</th><th>金额</th><th>买家</th></tr></thead>
<tbody id="tbody"></tbody></table>
<div class="pager"><button id="prev">上一页</button><span id="pinfo">-</span><button id="next">下一页</button></div></main>
<script>
var state = {page: 1, size: 50, total: 0};
function esc(s){return String(s==null?'':s).replace(/[&<>]/g,function(c){return {'&':'&amp;','<':'&lt;','>':'&gt;'}[c]})}
async function load(){
  var status = document.getElementById('status').value;
  var resp = await fetch('/api/order/list', {method:'POST', headers:{'Content-Type':'application/json'},
    body: JSON.stringify({page_index: state.page, page_size: state.size, status: status})});
  var js = await resp.json();
  if (js.code !== 0) { document.getElementById('hint').textContent = '接口错误: ' + js.msg; return; }
  state.total = js.data.total;
  var rows = js.data.rows, html = '';
  for (var i = 0; i < rows.length; i++) {
    var r = rows[i];
    html += '<tr><td>' + esc(r.so_id) + '</td><td>' + esc(r.shop_name) + '</td><td>' + esc(r.status) +
            '</td><td>' + esc(r.order_date) + '</td><td>' + esc(r.pay_amount) + '</td><td>' + esc(r.buyer_nick) + '</td></tr>';
  }
  document.getElementById('tbody').innerHTML = html;
  var pages = Math.max(1, Math.ceil(state.total / state.size));
  document.getElementById('pinfo').textContent = '第 ' + state.page + '/' + pages + ' 页, 共 ' + state.total + ' 条';
  document.getElementById('hint').textContent = '已加载 ' + rows.length + ' 条';
}
document.getElementById('search').onclick = function(){ state.page = 1; load(); };
document.getElementById('next').onclick = function(){ state.page++; load(); };
document.getElementById('prev').onclick = function(){ if (state.page > 1) { state.page--; load(); } };
load();
</script></body></html>"""


class Handler(BaseHTTPRequestHandler):
    server_version = "FakeERP/1.0"

    # ---------- 基础工具 ----------
    def _send(self, code: int, body: bytes, ctype: str = "text/html; charset=utf-8",
              extra: Optional[Dict[str, str]] = None) -> None:
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        for k, v in (extra or {}).items():
            self.send_header(k, v)
        self.end_headers()
        self.wfile.write(body)

    def _json(self, code: int, payload: Any) -> None:
        self._send(code, json.dumps(payload, ensure_ascii=False).encode("utf-8"),
                   "application/json; charset=utf-8")

    def _cookie_sid(self) -> Optional[str]:
        raw = self.headers.get("Cookie") or ""
        for part in raw.split(";"):
            k, _, v = part.strip().partition("=")
            if k == COOKIE_NAME:
                return v
        return None

    def _authed(self) -> bool:
        sid = self._cookie_sid()
        store: Store = self.server.store  # type: ignore[attr-defined]
        return bool(sid and sid in store.sessions)

    def log_message(self, fmt: str, *args: Any) -> None:  # 安静一点
        if getattr(self.server, "verbose", False):  # type: ignore[attr-defined]
            sys.stderr.write("[fake_erp] " + fmt % args + "\n")

    # ---------- 路由 ----------
    def do_GET(self) -> None:
        path = urllib.parse.urlsplit(self.path).path
        if path in ("/", "/index.html"):
            self._send(302, b"", extra={"Location": "/login"})
        elif path == "/login":
            self._send(200, LOGIN_HTML.encode("utf-8"))
        elif path == "/app/orders":
            if not self._authed():
                self._send(302, b"", extra={"Location": "/login"})
                return
            self._send(200, APP_HTML.encode("utf-8"))
        elif path == "/api/_truth":
            qs = urllib.parse.parse_qs(urllib.parse.urlsplit(self.path).query)
            if qs.get("token", [""])[0] != TRUTH_TOKEN:
                self._json(403, {"code": 403, "msg": "forbidden"})
                return
            store: Store = self.server.store  # type: ignore[attr-defined]
            self._json(200, {"code": 0, "rows": store.orders})
        elif path == "/api/_add":
            qs = urllib.parse.parse_qs(urllib.parse.urlsplit(self.path).query)
            if qs.get("token", [""])[0] != TRUTH_TOKEN:
                self._json(403, {"code": 403, "msg": "forbidden"})
                return
            store: Store = self.server.store  # type: ignore[attr-defined]
            n = int(qs.get("n", ["1"])[0])
            store.add(n)
            self._json(200, {"code": 0, "added": n, "total": len(store.orders)})
        else:
            self._json(404, {"code": 404, "msg": "not found"})

    def do_POST(self) -> None:
        path = urllib.parse.urlsplit(self.path).path
        length = int(self.headers.get("Content-Length") or 0)
        raw = self.rfile.read(length) if length else b""
        if path == "/login":
            form = urllib.parse.parse_qs(raw.decode("utf-8", "replace"))
            user = form.get("username", [""])[0]
            pwd = form.get("password", [""])[0]
            if USERS.get(user) != pwd:
                self._send(200, LOGIN_HTML.replace("<h2>", "<h2 style='color:#f56c6c'>账号或密码错误</h2><h2 style='display:none'>").encode("utf-8"))
                return
            sid = "%s-%d" % (user, int(time.time() * 1000))
            store: Store = self.server.store  # type: ignore[attr-defined]
            with store.lock:
                store.sessions[sid] = user
            self._send(302, b"", extra={"Location": "/app/orders",
                                        "Set-Cookie": "%s=%s; Path=/; HttpOnly" % (COOKIE_NAME, sid)})
        elif path == "/api/order/list":
            if not self._authed():
                self._json(401, {"code": 401, "msg": "会话已过期, 请重新登录"})
                return
            try:
                body = json.loads(raw.decode("utf-8") or "{}")
            except ValueError:
                self._json(400, {"code": 400, "msg": "bad json"})
                return
            if not isinstance(body, dict):
                # 顶层不是对象(例如传了一个 JSON 字符串/数组), 同样按坏请求处理
                self._json(400, {"code": 400, "msg": "请求体必须是 JSON 对象"})
                return
            try:
                payload = self._list(body)
            except ValueError as exc:
                self._json(200, {"code": 300, "msg": str(exc)})
                return
            self._json(200, payload)
        else:
            self._json(404, {"code": 404, "msg": "not found"})

    def _list(self, body: Dict[str, Any]) -> Dict[str, Any]:
        store: Store = self.server.store  # type: ignore[attr-defined]
        if not isinstance(body, dict):
            raise ValueError("请求体必须是 JSON 对象")
        try:
            page = int(body.get("page_index") or 1)
            size = int(body.get("page_size") or 50)
        except (TypeError, ValueError):
            raise ValueError("page_index/page_size 必须是整数")
        if page < 1:
            raise ValueError("page_index 从 1 开始")
        if size < 1 or size > 500:
            raise ValueError("page_size 允许范围 1~500")
        status = (body.get("status") or "").strip()
        shop_id = body.get("shop_id")
        start = _parse_day(body.get("start_time"))
        end = _parse_day(body.get("end_time"), end=True)
        if start and end and (end - start).total_seconds() > 32 * 86400:
            raise ValueError("时间跨度不能超过 31 天")
        rows = []
        for o in store.orders:
            od = datetime.strptime(o["order_date"], "%Y-%m-%d %H:%M:%S").replace(tzinfo=TZ)
            if status and o["status"] != status:
                continue
            if shop_id not in (None, "", 0) and str(o["shop_id"]) != str(shop_id):
                continue
            if start and od < start:
                continue
            if end and od > end:
                continue
            rows.append(o)
        total = len(rows)
        begin = (page - 1) * size
        page_rows = rows[begin:begin + size]
        return {"code": 0, "msg": "", "data": {
            "total": total, "page_index": page, "page_size": size,
            "page_count": (total + size - 1) // size, "rows": page_rows,
        }}


def serve(port: int = 18766, orders: int = 1205, verbose: bool = False) -> ThreadingHTTPServer:
    server = ThreadingHTTPServer(("127.0.0.1", port), Handler)
    server.store = Store(orders)  # type: ignore[attr-defined]
    server.verbose = verbose       # type: ignore[attr-defined]
    return server


def main(argv: Optional[List[str]] = None) -> int:
    ap = argparse.ArgumentParser(description="聚水潭网页版模拟服务端(离线自测用)")
    ap.add_argument("--port", type=int, default=18766)
    ap.add_argument("--orders", type=int, default=1205)
    ap.add_argument("--verbose", action="store_true")
    args = ap.parse_args(argv)
    server = serve(args.port, args.orders, args.verbose)
    print("模拟 ERP 已启动: http://127.0.0.1:%d/login" % args.port)
    print("账号 demo / demo123   订单 %d 条   按 Ctrl+C 停止" % args.orders)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\n已停止")
    finally:
        server.server_close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
