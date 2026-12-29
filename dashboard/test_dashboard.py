#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""看板自测: 造数据 -> 起服务 -> 逐个接口核对。不需要浏览器, 不需要聚水潭账号。

    python dashboard/test_dashboard.py
"""
from __future__ import annotations

import csv
import importlib.util
import io
import json
import os
import random
import shutil
import sqlite3
import sys
import tempfile
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timedelta
from pathlib import Path

HERE = Path(__file__).resolve().parent
DASH = HERE / "app.py"

if hasattr(sys.stdout, "reconfigure"):
    try:
        sys.stdout.reconfigure(encoding="utf-8")
    except Exception:
        pass

spec = importlib.util.spec_from_file_location("dash_app", str(DASH))
app = importlib.util.module_from_spec(spec)
spec.loader.exec_module(app)  # type: ignore[union-attr]

PASS = 0
FAIL = 0
ERRORS = []


def check(name: str, condition: bool, detail: str = "") -> None:
    global PASS, FAIL
    if condition:
        PASS += 1
        print("  PASS  {}".format(name))
    else:
        FAIL += 1
        ERRORS.append(name + (" :: " + detail if detail else ""))
        print("  FAIL  {}  {}".format(name, detail))


def eq(name: str, actual, expected, detail: str = "") -> None:
    check(name, actual == expected,
          "actual={!r} expected={!r} {}".format(actual, expected, detail))


# ---------------------------------------------------------------------------
# 造数据
# ---------------------------------------------------------------------------

STATUSES = ["Sent", "Delivering", "WaitConfirm", "Cancelled"]
SHOPS = [101, 102, 103]
START = datetime(2026, 11, 1, 8, 0, 0)


def make_rows(count: int, seed: int, start_id: int = 1):
    rng = random.Random(seed)
    rows = []
    for index in range(count):
        moment = START + timedelta(hours=int(index * 5.5) % (24 * 40))
        rows.append({
            "o_id": 900000 + start_id + index,
            "so_id": "SO{}{}".format(seed, start_id + index),
            "shop_id": SHOPS[index % len(SHOPS)],
            "shop_name": "店铺{}".format(SHOPS[index % len(SHOPS)]),
            "status": STATUSES[index % len(STATUSES)],
            "order_date": moment.strftime("%Y-%m-%d %H:%M:%S"),
            "pay_amount": round(rng.uniform(10, 900), 2),
            "qty": rng.randint(1, 5),
            # 每行都有值但只有 5 个不同取值: 老版本会误选它当合并去重主键, 把 260 行压成 5 行
            "商品编码": "SKU-{:02d}".format(index % 5),
            "receiver": "客户{}".format(index % 50),
        })
    return rows


def write_xlsx(path: Path, rows) -> None:
    from openpyxl import Workbook
    wb = Workbook(write_only=True)
    ws = wb.create_sheet("orders")
    ws.freeze_panes = "A2"
    columns = list(rows[0].keys())
    ws.append(columns)
    for row in rows:
        ws.append([row[c] for c in columns])
    wb.save(str(path))


def write_sqlite(path: Path, rows) -> None:
    conn = sqlite3.connect(str(path))
    try:
        columns = list(rows[0].keys())
        conn.execute('DROP TABLE IF EXISTS "orders"')
        conn.execute('CREATE TABLE "orders" ({})'.format(
            ", ".join('"{}" TEXT'.format(c) for c in columns)))
        conn.executemany(
            'INSERT INTO "orders" VALUES ({})'.format(", ".join("?" * len(columns))),
            [[str(r[c]) for c in columns] for r in rows])
        conn.commit()
    finally:
        conn.close()


def build_fixtures(folder: Path):
    first = make_rows(160, 11, 1)
    # 第二个文件有 60 条与第一个文件重复(靠 o_id 去重)
    second = list(first[100:160]) + make_rows(40, 12, 1000)
    db_rows = make_rows(75, 21, 5000)

    write_xlsx(folder / "orders_2026-12-13_10-00-00.xlsx", first)
    write_xlsx(folder / "orders_2026-12-13_11-30-00.xlsx", second)
    write_sqlite(folder / "jst.db", db_rows)

    seen = set()
    merged = []
    for row in first + second:
        if row["o_id"] in seen:
            continue
        seen.add(row["o_id"])
        merged.append(row)

    expected = {
        "merged_rows": len(merged),
        "merged_amount": round(sum(r["pay_amount"] for r in merged), 2),
        "merged_first": sorted(merged, key=lambda r: r["order_date"],
                               reverse=True)[0]["o_id"],
        "status_sent": sum(1 for r in merged if r["status"] == "Sent"),
        "shop_102": sum(1 for r in merged if r["shop_id"] == 102),
        "max_amount": max(r["pay_amount"] for r in merged),
        "min_amount": min(r["pay_amount"] for r in merged),
        "db_rows": len(db_rows),
        "db_amount": round(sum(r["pay_amount"] for r in db_rows), 2),
        "day_count": len({r["order_date"][:10] for r in merged}),
    }
    return expected, merged, db_rows


# ---------------------------------------------------------------------------
# HTTP 工具
# ---------------------------------------------------------------------------

BASE = ""


def get(path: str, expect: int = 200):
    try:
        with urllib.request.urlopen(BASE + path, timeout=20) as resp:
            body = resp.read()
            return resp.status, body
    except urllib.error.HTTPError as exc:
        return exc.code, exc.read()


def get_json(path: str, expect: int = 200):
    status, body = get(path)
    data = json.loads(body.decode("utf-8")) if body else None
    return status, data


def post_json(path: str, payload):
    data = json.dumps(payload).encode("utf-8")
    req = urllib.request.Request(BASE + path, data=data, method="POST",
                                 headers={"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=20) as resp:
            return resp.status, json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        body = exc.read()
        try:
            return exc.code, json.loads(body.decode("utf-8"))
        except Exception:
            return exc.code, {"raw": body[:200]}


def wait_job(job_id: str, timeout: float = 25.0):
    deadline = time.time() + timeout
    while time.time() < deadline:
        status, job = get_json("/api/jobs/" + job_id)
        if status == 200 and job.get("status") != "running":
            return job
        time.sleep(0.15)
    return None


# ---------------------------------------------------------------------------
# 主流程
# ---------------------------------------------------------------------------

def main() -> int:
    global BASE, PASS, FAIL
    tmp = Path(tempfile.mkdtemp(prefix="jst_dash_"))
    data_dir = tmp / "Daily IO"
    data_dir.mkdir(parents=True)
    expected, merged, db_rows = build_fixtures(data_dir)

    root = tmp / "root"
    (root / "web_profiles").mkdir(parents=True)
    (root / "web_profiles" / "demo_orders.json").write_text(
        json.dumps({"label": "演示订单列表",
                    "request": {"method": "POST", "url": "http://demo/api/order/list"},
                    "paging": {"style": "page", "page_field": "page_index",
                               "size_field": "page_size", "url_param": ""},
                    "dedupe_keys": ["o_id"]}), encoding="utf-8")
    # 登录态备份也放在这个目录里, 它不能被当成数据集
    (root / "web_profiles" / "_backup.state.json").write_text(
        json.dumps({"cookies": [{"name": "sid"}]}), encoding="utf-8")

    app.DATA_DIRS = [data_dir]
    app.PROFILES_DIR = root / "web_profiles"
    app.SOURCE_CACHE["ts"] = 0.0
    app.DATA_CACHE.clear()

    from http.server import ThreadingHTTPServer
    httpd = ThreadingHTTPServer(("127.0.0.1", 0), app.DashboardHandler)
    httpd.daemon_threads = True
    port = httpd.server_address[1]
    BASE = "http://127.0.0.1:{}".format(port)
    thread = threading.Thread(target=httpd.serve_forever, kwargs={"poll_interval": 0.05},
                              daemon=True)
    thread.start()
    print("测试服务: {}  数据目录: {}".format(BASE, data_dir))

    try:
        print("\n[1] 健康检查与静态页面")
        status, data = get_json("/api/health")
        eq("health 200", status, 200)
        check("health ok", bool(data and data.get("ok")))
        status, body = get("/")
        html = body.decode("utf-8")
        eq("首页 200", status, 200)
        check("首页标题", "聚水潭数据看板" in html)
        check("首页引用 app.js", "/app.js" in html)
        status, body = get("/app.js")
        check("app.js 可访问", status == 200 and b"renderTrend" in body)
        status, body = get("/style.css")
        check("style.css 可访问", status == 200 and b"--accent" in body)
        status, _ = get("/static/../app.py")
        check("目录穿越被拒", status == 404, "status={}".format(status))

        print("\n[2] 数据源扫描")
        status, data = get_json("/api/sources?refresh=1")
        eq("sources 200", status, 200)
        items = data["items"]
        kinds = [i["kind"] for i in items]
        check("识别到合并源", kinds.count("merged") == 1, str(kinds))
        check("识别到两个 Excel", kinds.count("xlsx") == 2, str(kinds))
        check("识别到 SQLite 表", kinds.count("sqlite") == 1, str(kinds))
        check("合并源排在最前", items[0]["kind"] == "merged")
        check("目录回显", data["dirs"][0]["exists"] is True)

        merged_id = items[0]["id"]
        sqlite_item = [i for i in items if i["kind"] == "sqlite"][0]
        xlsx_item = [i for i in items if i["kind"] == "xlsx"][0]

        print("\n[3] 概览与自动识别")
        status, ov = get_json("/api/overview?src=" + merged_id)
        eq("overview 200", status, 200)
        eq("合并后条数", ov["kpis"]["rows"], expected["merged_rows"])
        eq("合并后金额", round(ov["kpis"]["amount"], 2), expected["merged_amount"])
        eq("识别日期字段", ov["fields"]["date"], "订单日期")
        eq("识别金额字段", ov["fields"]["amount"], "应付金额")
        eq("识别分类字段", ov["fields"]["category"] in ("状态", "店铺名称"), True,
           str(ov["fields"]))
        eq("覆盖天数", ov["kpis"]["days"], expected["day_count"])
        eq("趋势合计=记录数", sum(d["count"] for d in ov["trend"]), expected["merged_rows"])
        eq("分类合计=记录数", sum(d["count"] for d in ov["category"]), expected["merged_rows"])
        check("分类2 有数据", len(ov["category2"]) >= 2, str(ov["category2"]))
        check("日期候选非空", len(ov["candidates"]["date"]) >= 1)
        check("金额候选非空", len(ov["candidates"]["amount"]) >= 1)
        check("趋势日期有序", [d["date"] for d in ov["trend"]] ==
              sorted(d["date"] for d in ov["trend"]))

        print("\n[4] 明细分页 / 搜索 / 排序")
        status, page1 = get_json("/api/rows?src={}&page=1&page_size=20".format(merged_id))
        eq("rows 200", status, 200)
        eq("明细总数与概览一致", page1["total"], expected["merged_rows"])
        eq("每页 20 条", len(page1["rows"]), 20)
        eq("默认按日期倒序", str(page1["rows"][0]["内部订单号"]).strip(), str(expected["merged_first"]))
        status, page2 = get_json("/api/rows?src={}&page=2&page_size=20".format(merged_id))
        check("第二页不同", page1["rows"][0]["内部订单号"] != page2["rows"][0]["内部订单号"])
        check("明细列有店铺名称", "店铺名称" in page1["columns"], str(page1["columns"]))
        check("明细列无英文 checked/labels", "checked" not in page1["columns"] and "labels" not in page1["columns"],
              str(page1["columns"]))
        eq("总页数", page1["pages"], (expected["merged_rows"] + 19) // 20)
        status, last_page = get_json("/api/rows?src={}&page={}&page_size=20".format(
            merged_id, page1["pages"]))
        check("最后一页不空", len(last_page["rows"]) > 0)
        eq("最后一页条数", len(last_page["rows"]),
           expected["merged_rows"] - (page1["pages"] - 1) * 20)

        status, found = get_json("/api/rows?src={}&q=Sent&page_size=200".format(merged_id))
        check("搜索命中数>0", found["total"] > 0)
        status, sent = get_json("/api/overview?src=" + merged_id)
        status, rows_sent = get_json("/api/rows?src={}&q={}&page_size=200".format(
            merged_id, urllib.request.quote("Sent")))
        eq("搜索条数<=全部", rows_sent["total"] <= expected["merged_rows"], True)

        amount_key = urllib.request.quote("应付金额")
        status, asc = get_json("/api/rows?src={}&sort={}&dir=asc&page_size=200".format(merged_id, amount_key))
        eq("金额升序首行", round(float(asc["rows"][0]["应付金额"]), 2), round(expected["min_amount"], 2))
        status, desc = get_json("/api/rows?src={}&sort={}&dir=desc&page_size=200".format(merged_id, amount_key))
        eq("金额降序首行", round(float(desc["rows"][0]["应付金额"]), 2), round(expected["max_amount"], 2))

        print("\n[5] 日期过滤")
        status, filtered = get_json("/api/overview?src={}&start=2026-11-10&end=2026-11-20".format(merged_id))
        manual = [r for r in merged if "2026-11-10" <= r["order_date"][:10] <= "2026-11-20"]
        eq("日期区间条数", filtered["kpis"]["rows"], len(manual))
        eq("日期区间金额", round(filtered["kpis"]["amount"], 2),
           round(sum(r["pay_amount"] for r in manual), 2))
        status, range_rows = get_json("/api/rows?src={}&start=2026-11-10&end=2026-11-20&page_size=200".format(merged_id))
        eq("明细区间一致", range_rows["total"], len(manual))

        print("\n[6] SQLite 与单文件 Excel")
        status, db_ov = get_json("/api/overview?src=" + sqlite_item["id"])
        eq("sqlite 条数", db_ov["kpis"]["rows"], expected["db_rows"])
        eq("sqlite 金额", round(db_ov["kpis"]["amount"], 2), expected["db_amount"])
        eq("sqlite 识别日期", db_ov["fields"]["date"], "订单日期")
        check("sqlite 表头中文化", "内部订单号" in db_ov["columns"] and "店铺名称" in db_ov["columns"],
              str(db_ov["columns"]))
        status, xl_ov = get_json("/api/overview?src=" + xlsx_item["id"])
        check("单文件条数在 1..合并数之间", 1 <= xl_ov["kpis"]["rows"] <= expected["merged_rows"])

        print("\n[7] CSV 导出")
        status, body = get("/api/export?src=" + merged_id)
        eq("export 200", status, 200)
        check("导出带 BOM", body.startswith(b"\xef\xbb\xbf"))
        text = body.decode("utf-8-sig")
        reader = list(csv.reader(io.StringIO(text)))
        eq("CSV 行数=记录数+表头", len(reader), expected["merged_rows"] + 1)
        eq("CSV 表头", reader[0][:2], ["内部订单号", "线上订单号"])
        check("CSV 金额合计一致",
              abs(sum(float(r[reader[0].index("应付金额")]) for r in reader[1:])
                  - expected["merged_amount"]) < 0.05)
        status, body = get("/api/export?src={}&q=Sent".format(merged_id))
        filtered_reader = list(csv.reader(io.StringIO(body.decode("utf-8-sig"))))
        check("带搜索导出更少", 0 < len(filtered_reader) < len(reader),
              "{} vs {}".format(len(filtered_reader), len(reader)))

        print("\n[8] 错误处理")
        status, data = get_json("/api/overview?src=not-exist", 404)
        eq("未知数据源 404", status, 404)
        check("404 带错误信息", bool(data and data.get("error")))
        status, data = get_json("/api/nope")
        eq("未知接口 404", status, 404)

        print("\n[9] 抓取插件: 选项")
        status, options = get_json("/api/scrape/options")
        eq("options 200", status, 200)
        engines = {e["id"]: e for e in options["engines"]}
        check("两个引擎", set(engines) == {"api", "web"}, str(set(engines)))
        check("api 数据集包含订单", "orders" in [d["id"] for d in engines["api"]["datasets"]])
        eq("api 数据集数量", len(engines["api"]["datasets"]), 12)
        eq("web 数据集=内置订单+成本价+录制", [d["id"] for d in engines["web"]["datasets"]],
           ["@orders", "@costs", "demo_orders"])
        check("web 内置订单标注不用录制", "不用录制" in engines["web"]["datasets"][0]["label"])
        check("web 内置成本价标注不用录制", "成本价" in engines["web"]["datasets"][1]["label"]
              and "不用录制" in engines["web"]["datasets"][1]["label"], str(engines["web"]["datasets"][1]))
        eq("web 未登录时不可抓取", engines["web"]["ready"], False)
        check("未登录提示先登录", "登录" in engines["web"]["ready_hint"], engines["web"]["ready_hint"])
        eq("web 不支持增量", engines["web"]["supports_incremental"], False)
        eq("api 支持增量", engines["api"]["supports_incremental"], True)
        eq("默认天数", options["defaults"]["days"], 7)

        print("\n[10] 抓取插件: 任务运行 / 并发保护 / 取消")
        marker = tmp / "scrape_marker.txt"
        fake = [sys.executable, "-X", "utf8", "-c",
                "import sys;print('fake scrape line 1');sys.stdout.flush();"
                "open(r'{}','w',encoding='utf-8').write('ok');"
                "print('done')".format(marker)]
        app.SCRAPE_CMD_OVERRIDE = fake
        status, data = post_json("/api/scrape", {"engine": "api", "dataset": "orders", "days": 1})
        eq("启动任务 202", status, 202)
        job = data["job"]
        check("任务返回 id", bool(job.get("id")))
        done = wait_job(job["id"])
        check("任务结束", done is not None)
        eq("任务成功", done and done.get("status"), "ok")
        check("日志包含任务输出", any("fake scrape line 1" in line for line in (done or {}).get("log", [])),
              str((done or {}).get("log")))
        check("命令真的执行了", marker.exists())

        slow = [sys.executable, "-X", "utf8", "-c",
                "import time;print('slow start');time.sleep(8);print('slow done')"]
        app.SCRAPE_CMD_OVERRIDE = slow
        status, data = post_json("/api/scrape", {"engine": "api", "dataset": "orders", "days": 1})
        eq("启动慢任务", status, 202)
        slow_id = data["job"]["id"]
        status, data = post_json("/api/scrape", {"engine": "api", "dataset": "orders", "days": 1})
        eq("并发被拒 400", status, 400)
        check("提示已有任务", "已经有一个抓取任务" in (data.get("error") or ""))
        status, data = post_json("/api/jobs/{}/cancel".format(slow_id), {})
        eq("取消 200", status, 200)
        check("状态改为取消", data["job"]["status"] == "cancelled")
        time.sleep(0.8)
        status, data = get_json("/api/jobs/" + slow_id)
        eq("取消后仍是 cancelled", data["status"], "cancelled")
        check("取消后不残留运行任务",
              all(j["status"] != "running" for j in get_json("/api/jobs")[1]["jobs"]))
        status, data = post_json("/api/jobs/not-exist/cancel", {})
        eq("取消不存在任务 404", status, 404)

        print("\n[11] 抓取参数校验")
        app.SCRAPE_CMD_OVERRIDE = None
        status, data = post_json("/api/scrape", {"engine": "web", "dataset": "missing", "days": 1})
        eq("未知数据集 400", status, 400)
        status, data = post_json("/api/scrape", {"engine": "bad", "dataset": "orders", "days": 1})
        eq("未知引擎 400", status, 400)

        print("\n[12] 缓存: 新增文件后重新扫描可见")
        extra_rows = make_rows(15, 31, 9000)
        write_xlsx(data_dir / "orders_2026-12-13_12-00-00.xlsx", extra_rows)
        status, data = get_json("/api/sources?refresh=1")
        eq("重新扫描后三个 Excel", [i["kind"] for i in data["items"]].count("xlsx"), 3)
        new_merged = [i for i in data["items"] if i["kind"] == "merged"][0]["id"]
        check("合并源 id 变化", new_merged != merged_id)

        print("\n[13] 合并去重: 不能拿低基数列(商品编码)当主键")
        cn_dir = tmp / "cn"
        cn_dir.mkdir()
        cn_rows = [{"订单号": 700000 + i, "商品编码": "SKU-{:02d}".format(i % 2),
                    "状态": "Sent", "订单日期": "2026-12-01 10:00:00"} for i in range(6)]
        write_xlsx(cn_dir / "a.xlsx", cn_rows[:4])
        write_xlsx(cn_dir / "b.xlsx", cn_rows[2:])  # 与 a 重复 2 条
        parts = [str(cn_dir / "a.xlsx") + "#orders", str(cn_dir / "b.xlsx") + "#orders"]
        columns, rows = app._read_merged({"kind": "merged", "parts": parts})
        check("识别到中文订单号列", "订单号" in columns)
        eq("按订单号去重后 6 条(不是按商品编码压成 2 条)", len(rows), 6)
        eq("去重后金额字段不重复计算", len({str(r.get("订单号")) for r in rows}), 6)

        print("\n[14] 网页版: 聚水潭官方登录")
        status, st = get_json("/api/web/status")
        eq("status 200", status, 200)
        eq("初始未登录", st["logged_in"], False)
        eq("初始不在运行", st["running"], False)
        check("返回官方登录页地址", st["login_url"].endswith("login.aspx"), st["login_url"])
        check("返回登录态文件路径", bool(st["state_file"]), str(st))
        status, data = post_json("/api/web/login", {"mode": "password"})
        eq("账号密码缺参数 400", status, 400)
        status, data = post_json("/api/web/login", {"mode": "bad"})
        eq("未知登录方式 400", status, 400)

        profile_dir = app._web_profile_dir()
        state_file = profile_dir.parent / (profile_dir.name + ".state.json")
        state_file.parent.mkdir(parents=True, exist_ok=True)
        stub = [sys.executable, "-X", "utf8", "-c",
                "import sys, json;"
                "print('已打开聚水潭官方登录页', flush=True);"
                "sys.stdin.readline();"
                "open(r'{path}','w',encoding='utf-8').write(json.dumps({{'cookies':[{{'name':'a'}},{{'name':'b'}}]}}));"
                "print('登录态已保存', flush=True)".format(path=state_file)]
        app.WEB_LOGIN_CMD_OVERRIDE = stub
        try:
            status, data = post_json("/api/web/login",
                                     {"mode": "password", "user": "demo", "password": "secret"})
            eq("启动登录 202", status, 202)
            check("登录返回 running", data["login"]["running"] is True)
            time.sleep(1.0)
            status, st = get_json("/api/web/status")
            check("登录日志有输出", any("聚水潭官方登录页" in line for line in st["log"]),
                  str(st["log"]))
            status, data = post_json("/api/web/login/confirm", {})
            eq("确认登录 200", status, 200)
            deadline = time.time() + 10
            finished = None
            while time.time() < deadline:
                status, st = get_json("/api/web/status")
                if not st["running"]:
                    finished = st
                    break
                time.sleep(0.15)
            check("登录进程结束", finished is not None)
            eq("登录成功状态", (finished or {}).get("status"), "ok")
            eq("保存了 2 个 Cookie", (finished or {}).get("cookies"), 2)
            check("状态变为已登录", bool((finished or {}).get("logged_in")))
            check("日志包含保存成功", any("登录态已保存" in line for line in (finished or {}).get("log", [])))

            status, options = get_json("/api/scrape/options")
            web = {e["id"]: e for e in options["engines"]}["web"]
            check("options 带登录态", web["login"]["logged_in"] is True, str(web.get("login")))
            check("ready_hint 提示已登录", "已登录" in web["ready_hint"], web["ready_hint"])
            check("登录后 web 可直接抓取", web["ready"] is True)
            check("登录后 hint 指向内置订单", "订单列表" in web["ready_hint"], web["ready_hint"])

            slow = [sys.executable, "-X", "utf8", "-c",
                    "import time;print('waiting', flush=True);time.sleep(20)"]
            app.WEB_LOGIN_CMD_OVERRIDE = slow
            status, data = post_json("/api/web/login", {"mode": "qr"})
            eq("启动扫码登录 202", status, 202)
            time.sleep(0.6)
            status, data = post_json("/api/web/login/cancel", {})
            eq("取消登录 200", status, 200)
            time.sleep(0.4)
            status, st = get_json("/api/web/status")
            check("取消后不在运行", st["running"] is False, str(st))
            eq("取消状态", st["status"], "cancelled")
            status, data = post_json("/api/web/login/confirm", {})
            eq("没有登录时确认 400", status, 400)
        finally:
            app.WEB_LOGIN_CMD_OVERRIDE = None
            if state_file.exists():
                state_file.unlink()

        print("\n[15] 网页版: 录制列表(不用先跑命令行)")
        profiles_dir = root / "web_profiles"
        status, rec = get_json("/api/web/record")
        eq("录制状态 200", status, 200)
        eq("登录态备份不算数据集", [p["id"] for p in rec["profiles"]], ["demo_orders"])
        status, data = post_json("/api/web/record", {})
        eq("缺名字 400", status, 400)
        status, data = post_json("/api/web/record", {"name": "_bad"})
        eq("下划线开头 400", status, 400)
        status, data = post_json("/api/web/record", {"name": "a b"})
        eq("名字带空格 400", status, 400)

        profile_file = profiles_dir / "orders.json"
        stub = [sys.executable, "-X", "utf8", "-c",
                "import sys, json, pathlib;"
                "print('浏览器已打开: demo', flush=True);"
                "sys.stdin.readline();"
                "pathlib.Path(r'{path}').write_text(json.dumps({{'name':'orders',"
                "'request':{{'method':'POST','url':'http://demo/api/order/list'}},"
                "'paging':{{'style':'page','page_field':'page_index','size_field':'page_size','url_param':''}},"
                "'dedupe_keys':['o_id']}}, ensure_ascii=False), encoding='utf-8');"
                "print('已保存: orders.json', flush=True)".format(path=profile_file)]
        app.WEB_RECORD_CMD_OVERRIDE = stub
        try:
            status, data = post_json("/api/web/record", {"name": "orders"})
            eq("启动录制 202", status, 202)
            check("录制返回 running", data["record"]["running"] is True)
            time.sleep(0.8)
            status, rec = get_json("/api/web/record")
            check("录制日志有输出", any("浏览器已打开" in line for line in rec["log"]),
                  str(rec["log"]))
            status, data = post_json("/api/web/record/confirm", {})
            eq("确认录制 200", status, 200)
            deadline = time.time() + 10
            finished = None
            while time.time() < deadline:
                status, rec = get_json("/api/web/record")
                if not rec["running"]:
                    finished = rec
                    break
                time.sleep(0.15)
            check("录制进程结束", finished is not None)
            eq("录制成功状态", (finished or {}).get("status"), "ok")
            eq("录制后多了一个数据集", [p["id"] for p in (finished or {}).get("profiles", [])],
               ["demo_orders", "orders"])

            status, options = get_json("/api/scrape/options")
            web = {e["id"]: e for e in options["engines"]}["web"]
            eq("options 里出现录制的数据集", [d["id"] for d in web["datasets"]],
               ["@orders", "@costs", "demo_orders", "orders"])
            check("未登录时 web 引擎不算就绪", web["ready"] is False)
            check("未登录 hint 提示重新登录", "登录" in web["ready_hint"], web["ready_hint"])
            cmd, meta = app.build_scrape_cmd({"engine": "web", "dataset": "orders"})
            check("录制后能拼出 pull 命令", "pull" in cmd and "orders" in cmd and meta["dataset"] == "orders",
                  str(cmd))

            # 模拟已登录(写入 Cookie 文件)后: 内置订单列表一键可用
            login_state = app._web_profile_dir().parent / (app._web_profile_dir().name + ".state.json")
            login_state.parent.mkdir(parents=True, exist_ok=True)
            login_state.write_text(json.dumps({"cookies": [{"name": "sid"}]}), encoding="utf-8")
            try:
                status, options = get_json("/api/scrape/options")
                web = {e["id"]: e for e in options["engines"]}["web"]
                check("登录后 web 引擎 ready(不用录制也能抓)", web["ready"] is True)
                check("已登录 hint 指向订单列表", "订单列表" in web["ready_hint"], web["ready_hint"])
                check("已登录且已录制时 hint 提到已录制",
                      "2 个列表" in web["ready_hint"] or "已录制" in web["ready_hint"], web["ready_hint"])
                cmd, meta = app.build_scrape_cmd({"engine": "web", "dataset": "@orders",
                                                  "days": 3, "max_pages": 5})
                check("内置订单拼出 orders 命令", "orders" in cmd and "pull" not in cmd, str(cmd))
                check("内置订单带天数/页数", "--days" in cmd and "3" in cmd and "--max-pages" in cmd and "5" in cmd,
                      str(cmd))
                check("内置订单命令有 xlsx 导出", "--format" in cmd and "xlsx" in " ".join(cmd), str(cmd))
                check("内置订单 label 正确", "订单列表" in meta.get("label", ""), str(meta))
                cmd, meta = app.build_scrape_cmd({"engine": "web", "dataset": "@costs",
                                                  "days": 3, "max_pages": 5})
                check("内置成本价拼出 costs 命令", "costs" in cmd and "pull" not in cmd, str(cmd))
                check("内置成本价带页数", "--max-pages" in cmd and "5" in cmd, str(cmd))
                check("内置成本价不再按日期/前缀命名(脚本固定写 商品成本价.xlsx)", "--keep-name" not in cmd and "--name-by-time" not in cmd, str(cmd))
                check("内置成本价有 xlsx 导出", "--format" in cmd and "xlsx" in " ".join(cmd), str(cmd))
                check("内置成本价 label 正确", "成本价" in meta.get("label", ""), str(meta))
            finally:
                if login_state.exists():
                    login_state.unlink()

            slow = [sys.executable, "-X", "utf8", "-c",
                    "import time;print('recording', flush=True);time.sleep(20)"]
            app.WEB_RECORD_CMD_OVERRIDE = slow
            status, data = post_json("/api/web/record", {"name": "orders2"})
            eq("再启动录制 202", status, 202)
            time.sleep(0.6)
            status, data = post_json("/api/web/record/cancel", {})
            eq("取消录制 200", status, 200)
            time.sleep(0.4)
            status, rec = get_json("/api/web/record")
            check("取消后不在运行", rec["running"] is False, str(rec))
            eq("取消状态", rec["status"], "cancelled")
            status, data = post_json("/api/web/record/confirm", {})
            eq("没有录制时确认 400", status, 400)
        finally:
            app.WEB_RECORD_CMD_OVERRIDE = None
            if profile_file.exists():
                profile_file.unlink()

        print("\n[16] 网页版: 内嵌浏览器已取消, 改回外部窗口登录/录制")
        status, data = post_json("/api/web/input?session=login", {"type": "click", "x": 0.5, "y": 0.5})
        eq("输入转发接口已移除 404", status, 404)
        status, data = get_json("/api/web/screen?session=login")
        eq("内嵌画面接口已移除 404", status, 404)
        status, data = get_json("/api/web/status")
        check("登录状态接口正常", "logged_in" in data and "login_url" in data, str(data))
        status, data = get_json("/api/web/record")
        check("录制状态接口正常", "profiles" in data and "running" in data, str(data))
        with urllib.request.urlopen(BASE + "/index.html", timeout=10) as resp:
            index_html = resp.read().decode("utf-8", "replace")
        with urllib.request.urlopen(BASE + "/app.js", timeout=10) as resp:
            app_js = resp.read().decode("utf-8", "replace")
        check("页面不再有内嵌画面模态框", "live-modal" not in index_html and "live-screen" not in index_html)
        check("脚本不再有内嵌画面逻辑", "openLive" not in app_js and "sendLiveInput" not in app_js)
        check("页面恢复外部窗口文案", "打开登录窗口" in index_html and "打开录制窗口" in index_html)

        print("\n[17] 销售日报")
        detail_rows = [
            {"订单号": "R1", "店铺名称": "A店", "状态": "Sent", "订单日期": "2026-11-01 10:00:00",
             "商品编码": "SKU-1", "商品名称": "苹果", "数量": 2, "单价": 10, "金额": 20},
            {"订单号": "R2", "店铺名称": "A店", "状态": "Sent", "订单日期": "2026-11-01 11:00:00",
             "商品编码": "SKU-2", "商品名称": "香蕉", "数量": 1, "单价": 30, "金额": 30},
            {"订单号": "R3", "店铺名称": "B店", "状态": "Sent", "订单日期": "2026-11-01 12:00:00",
             "商品编码": "SKU-1", "商品名称": "苹果", "数量": 1, "单价": 10, "金额": 10},
            {"订单号": "R4", "店铺名称": "B店", "状态": "Cancelled", "订单日期": "2026-11-01 13:00:00",
             "商品编码": "SKU-2", "商品名称": "香蕉", "数量": 5, "单价": 30, "金额": 150},
            {"订单号": "R5", "店铺名称": "A店", "状态": "Sent", "订单日期": "2026-11-02 10:00:00",
             "商品编码": "SKU-1", "商品名称": "苹果", "数量": 3, "单价": 10, "金额": 30},
        ]
        cost_rows = [
            {"商品编码": "SKU-1", "商品名称": "苹果", "成本价": 4},
            {"商品编码": "SKU-2", "商品名称": "香蕉", "成本价": 12},
        ]
        write_xlsx(data_dir / "销售明细_2026-11-02.xlsx", detail_rows)
        cost_path = data_dir / "商品成本价.xlsx"
        write_xlsx(cost_path, cost_rows)
        status, data = get_json("/api/sources?refresh=1")
        source_map = {}
        for item in data["items"]:
            source_map[item["label"]] = item["id"]
        detail_id = source_map.get("销售明细_2026-11-02.xlsx")
        cost_id = source_map.get("商品成本价.xlsx")
        check("找到日报测试数据源与固定成本表", bool(detail_id and cost_id), str(list(source_map)))
        status, data = post_json("/api/report", {"source": detail_id,
                                                 "date": "2026-11-01", "exclude_cancelled": True})
        eq("生成日报 200", status, 200)
        rep = (data or {}).get("report") or {}
        check("日报文件名用销售日报", str(rep.get("name", "")).startswith("销售日报_2026-11-01"), str(rep.get("name")))
        rep_path = data_dir / str(rep.get("name"))
        check("日报文件已写到数据目录", rep_path.is_file(), str(rep_path))
        eq("日报排除取消单数", rep.get("excluded_cancelled"), 1)
        eq("日报明细行数", rep.get("detail_count"), 3)
        eq("日报商品数", rep.get("product_count"), 2)
        total = rep.get("total") or {}
        eq("日报总销售额", total.get("amount"), 60.0)
        eq("日报总成本", total.get("cost_total"), 24.0)
        eq("日报总利润", total.get("profit"), 36.0)
        check("日报总毛利率", total.get("margin") is not None and abs(total["margin"] - 0.6) < 1e-9,
              str(total.get("margin")))
        eq("日报无缺成本", rep.get("entries_without_cost"), 0)
        summary = rep.get("summary") or []
        eq("日报按店铺汇总 2 行", len(summary), 2)
        a_row = [r for r in summary if r.get("shop") == "A店"]
        check("A店汇总正确", bool(a_row) and a_row[0]["amount"] == 50.0 and a_row[0]["profit"] == 30.0,
              str(a_row))
        if rep_path.is_file():
            from openpyxl import load_workbook
            wb = load_workbook(str(rep_path), read_only=True)
            names = list(wb.sheetnames)
            eq("日报 4 个 sheet", names, ["日报汇总", "商品明细", "商品汇总", "说明"])
            header_summary = [c.value for c in next(wb["日报汇总"].iter_rows(max_row=1))]
            for col in ("店铺名称", "当日全商品总销售额", "当日利润", "当日毛利率"):
                check("汇总表头含 " + col, col in header_summary, str(header_summary))
            header_detail = [c.value for c in next(wb["商品明细"].iter_rows(max_row=1))]
            for col in ("商品名称", "销售数量", "单价", "总销售额", "单商品成本价", "利润", "毛利率"):
                check("明细表头含 " + col, col in header_detail, str(header_detail))
            wb.close()
        # 把固定成本表暂时移走 -> 不传任何成本源也只能按无成本表处理
        cost_backup = data_dir.parent / "cost_backup_17.xlsx"
        shutil.move(str(cost_path), str(cost_backup))
        try:
            status, data = post_json("/api/report", {"source": detail_id,
                                                     "date": "2026-11-01", "exclude_cancelled": True})
        finally:
            shutil.move(str(cost_backup), str(cost_path))
        eq("没有固定成本表也能生成 200", status, 200)
        rep2 = (data or {}).get("report") or {}
        eq("缺成本时标记行数", rep2.get("entries_without_cost"), 3)
        check("缺成本时利润留空", (rep2.get("total") or {}).get("profit") is None,
              str(rep2.get("total")))
        status, data = post_json("/api/report", {"source": detail_id, "all_dates": True})
        eq("全部日期生成 200", status, 200)
        rep3 = (data or {}).get("report") or {}
        eq("全部日期行数", len(rep3.get("summary") or []), 3)
        eq("全部日期总销售额", (rep3.get("total") or {}).get("amount"), 90.0)
        status, data = post_json("/api/report", {})
        eq("缺数据源 400", status, 400)
        status, data = post_json("/api/report", {"source": "nope"})
        eq("未知数据源 404", status, 404)
        # 旧前端/脚本传来的 cost_source 不再被采用: 依然只读取固定文件 商品成本价.xlsx
        status, data = post_json("/api/report", {"source": detail_id, "cost_source": "nope",
                                                 "date": "2026-11-01", "exclude_cancelled": True})
        eq("旧 cost_source 参数被忽略仍走固定成本表 200", status, 200)
        rep_fixed = (data or {}).get("report") or {}
        eq("日报成本源为固定文件 商品成本价.xlsx", rep_fixed.get("cost_source"), "商品成本价.xlsx")
        eq("忽略旧选择后仍按固定成本表算成本", (rep_fixed.get("total") or {}).get("cost_total"), 24.0)
        for path in data_dir.glob("销售日报_*.xlsx"):
            path.unlink()
        for path in (data_dir / "销售明细_2026-11-02.xlsx", cost_path):
            if path.exists():
                path.unlink()

        print("\n[18] 网页版内置订单: 解析与日期工具")
        import importlib.util
        spec = importlib.util.spec_from_file_location("jst_web_test", str(app.ROOT / "jst_web.py"))
        jw = importlib.util.module_from_spec(spec)
        sys.modules["jst_web_test"] = jw
        spec.loader.exec_module(jw)
        from datetime import datetime as _dt
        eq("解析开始日期", jw._parse_date_arg("2026-12-01"), _dt(2026, 12, 1, 0, 0, 0))
        eq("解析结束日期补到 23:59:59", jw._parse_date_arg("2026-12-01", is_end=True), _dt(2026, 12, 1, 23, 59, 59))
        eq("空日期返回 None", jw._parse_date_arg(""), None)
        try:
            jw._parse_date_arg("12/01"); ok = False
        except jw.WebError:
            ok = True
        check("错误日期报 WebError", ok)
        eq("订单日期解析", jw._order_dt("2026-12-14 20:58:21"), _dt(2026, 12, 14, 20, 58, 21))
        eq("订单日期空值", jw._order_dt(""), None)
        payload = {"dp": {"PageIndex": 1, "PageCount": 2, "DataCount": 60, "IsLast": False},
                   "datas": [{"o_id": 1, "order_date": "2026-12-14 20:58:21", "items": [{"sku_id": "a"}]},
                             {"o_id": 2, "order_date": "2026-12-14 10:00:00", "items": []}]}
        dp, datas = jw._orders_parse("0|" + json.dumps(payload, ensure_ascii=False))
        eq("解析 0| 前缀 ok", len(datas), 2)
        eq("解析 dp 总数", dp.get("DataCount"), 60)
        eq("保留 items 嵌套", datas[0]["items"][0]["sku_id"], "a")
        dp2, datas2 = jw._orders_parse(json.dumps(payload))
        eq("解析纯 JSON ok", len(datas2), 2)
        try:
            jw._orders_parse("<html>login</html>"); ok = False
        except jw.WebError:
            ok = True
        check("非 JSON 报 WebError(已登录失效或改版)", ok)
        try:
            jw._orders_parse(json.dumps({"foo": 1})); ok = False
        except Exception:
            ok = False
        check("缺 datas 时返回空列表而不是崩溃",
              jw._orders_parse(json.dumps({"foo": 1}))[1] == [])

        print("\n[19] 字段中文化 / 金额字段校验")
        # [12] 往 Daily IO 里加过文件, 合并源的 id 已经变了, 这里重新取一次
        status, data = get_json("/api/sources?refresh=1")
        merged_items = [x for x in data["items"] if x["kind"] == "merged"]
        merged_id = merged_items[0]["id"]
        # 合并源含 [12] 里新增的 test_new.xlsx(2 条 100 元), 这里用当前合并数据重新算期望值
        status, ov_now = get_json("/api/overview?src={}".format(merged_id))
        exp_rows = ov_now["kpis"]["rows"]
        exp_amount = round(ov_now["kpis"]["amount"], 2)
        cols3, rows3 = app._localize_dataset(
            ["checked", "labels", "items", "shop_name", "shop_id"],
            [{"checked": None, "labels": "先用后付", "items": "[]", "shop_name": "小店", "shop_id": 1}])
        eq("英文字段翻译为中文", cols3, ["是否勾选", "标签", "商品明细", "店铺名称", "店铺ID"])
        eq("行数据键同步翻译", sorted(rows3[0].keys()), sorted(cols3))
        eq("标签值保留", rows3[0]["标签"], "先用后付")
        cols_c, _ = app._localize_dataset(["shop_name", "店铺名称"], [{"shop_name": "a", "店铺名称": "b"}])
        eq("中文目标名冲突时保留原列名", cols_c, ["shop_name", "店铺名称"])
        check("金额名判定: 应付金额", app._looks_like_amount_name("应付金额"))
        check("金额名判定: 运费", app._looks_like_amount_name("运费"))
        for bad_name in ("数量", "店铺ID", "内部订单号", "毛利率", "支付时间", "手机"):
            check("金额名判定排除: " + bad_name, not app._looks_like_amount_name(bad_name))
        synth = [{"店铺ID": 101, "内部订单号": 9001, "数量": 3, "应付金额": 12.5,
                  "实付金额": 10.0, "标签": "x", "商品编码": "SKU-1"} for _ in range(5)]
        synth_cols = ["店铺ID", "内部订单号", "数量", "应付金额", "实付金额", "标签", "商品编码"]
        cands = app.amount_candidates(synth_cols, synth)
        eq("金额候选只含真金额列", cands, ["应付金额", "实付金额"])
        bad_q = urllib.request.quote("数量")
        status, bad_ov = get_json("/api/overview?src={}&amount={}".format(merged_id, bad_q))
        eq("选数量当金额: 回退自动识别列", bad_ov["fields"]["amount"], "应付金额")
        eq("选数量当金额: 金额合计仍正确", round(bad_ov["kpis"]["amount"], 2), exp_amount)
        eq("选数组内金额不被打折: 记录数不变", bad_ov["kpis"]["rows"], exp_rows)
        bad_q2 = urllib.request.quote("店铺ID")
        status, bad_ov2 = get_json("/api/overview?src={}&amount={}".format(merged_id, bad_q2))
        eq("选店铺ID当金额: 回退自动识别列", bad_ov2["fields"]["amount"], "应付金额")
        eq("选店铺ID当金额: 金额合计仍正确", round(bad_ov2["kpis"]["amount"], 2), exp_amount)
        status, ok_ov = get_json("/api/overview?src={}&amount={}".format(
            merged_id, urllib.request.quote("应付金额")))
        eq("选合法金额列生效", ok_ov["fields"]["amount"], "应付金额")
        check("金额候选不含数量/ID", "数量" not in ov_now["candidates"]["amount"]
              and "店铺ID" not in ov_now["candidates"]["amount"], str(ov_now["candidates"]["amount"]))
        check("明细列含店铺名称", "店铺名称" in ov_now["table_columns"], str(ov_now["table_columns"]))
        realish = ["是否勾选", "内部订单号", "标签", "店铺ID", "附加信息(its)", "订单运费", "多运单号",
                   "处理信息", "线上订单号", "采购单ID", "采购物流单号", "外部订单号", "订单日期",
                   "支付时间", "审核时间", "平台买家ID", "应付金额", "实付金额", "金额明细", "状态",
                   "店铺名称", "收件人"]
        tc = app._table_columns(realish)
        check("店铺名称进入优先明细列", "店铺名称" in tc, str(tc))
        check("优先明细列含应付金额/状态/订单日期",
              all(x in tc for x in ("应付金额", "状态", "订单日期")), str(tc))
        check("明细列不含商品明细 JSON", "商品明细" not in tc, str(tc))

        print("\n[20] 网页版内置商品成本价: 解析与字段")
        payload2 = {"page": {"currentPage": 1, "pageSize": 50, "count": 513, "pages": 11},
                    "code": 0, "data": [{"rn__": 1, "pic": "http://img/x.jpg", "sku_id": "SKU-1",
                                         "i_id": "I-1", "name": "商品A", "cost_price": 2.5,
                                         "labels": "货号类", "co_id": 1}]}
        parsed2 = jw._costs_parse("0|" + json.dumps(payload2, ensure_ascii=False))
        eq("成本接口解析 0| 前缀", parsed2["page"]["count"], 513)
        eq("成本接口解析 data", len(parsed2.get("data") or []), 1)
        parsed3 = jw._costs_parse(json.dumps(payload2, ensure_ascii=False))
        eq("成本接口解析纯 JSON", parsed3["page"]["pages"], 11)
        try:
            jw._costs_parse("<html>login</html>"); ok2 = False
        except jw.WebError:
            ok2 = True
        check("成本接口非 JSON 报 WebError", ok2)
        clean2 = jw._costs_clean(parsed2["data"][0])
        check("成本行剔除图片等字段", "pic" not in clean2 and "rn__" not in clean2 and "co_id" not in clean2,
              str(clean2))
        eq("成本行保留成本价", clean2.get("cost_price"), 2.5)
        eq("成本行保留商品编码/名称", (clean2.get("sku_id"), clean2.get("name")), ("SKU-1", "商品A"))
        cost_cols4, cost_rows4 = app._localize_dataset(
            ["sku_id", "i_id", "name", "cost_price", "purchase_price", "market_price",
             "sale_price", "brand", "labels", "supplier_name"],
            [{"sku_id": "SKU-1", "i_id": "I-1", "name": "商品A", "cost_price": 2.5,
              "purchase_price": 3.0, "market_price": 9.9, "sale_price": 8.8,
              "brand": "通用组", "labels": "货号类", "supplier_name": "某供应商"}])
        eq("成本字段翻译为中文", cost_cols4,
           ["商品编码", "款式编码", "商品名称", "成本价", "采购价", "市场吊牌价",
            "基本售价", "品牌", "标签", "供应商名称"])
        eq("成本字段翻译后取值正确", cost_rows4[0]["成本价"], 2.5)
        check("金额候选含成本价", "成本价" in app.amount_candidates(cost_cols4, cost_rows4),
              str(app.amount_candidates(cost_cols4, cost_rows4)))

        print("\n[21] 收货地分布(省份地图/饼图)")
        npv = app.common.normalize_province
        eq("省份全称归一", npv("广东省"), "广东")
        eq("自治区归一", npv("内蒙古自治区"), "内蒙古")
        eq("维吾尔自治区归一", npv("新疆维吾尔自治区"), "新疆")
        eq("壮族自治区归一", npv("广西壮族自治区"), "广西")
        eq("特别行政区归一", npv("香港特别行政区"), "香港")
        eq("直辖市归一", npv("北京市"), "北京")
        eq("短名保持", npv("浙江"), "浙江")
        eq("带中国前缀归一", npv("中国广东"), "广东")
        eq("英文省份归一", npv("Guangdong"), "广东")
        eq("英文自治区归一", npv("Inner Mongolia"), "内蒙古")
        eq("英文西藏归一", npv("Tibet"), "西藏")
        eq("英文本澳归一", (npv("Macau"), npv("Hong Kong")), ("澳门", "香港"))
        eq("空白/未知返回 None", (npv(""), npv("海外")), (None, None))
        prov_rows = [
            {"o_id": 1, "订单日期": "2026-12-01 10:00:00", "应付金额": 10, "省": "广东省", "状态": "Sent"},
            {"o_id": 2, "订单日期": "2026-12-01 11:00:00", "应付金额": 20, "省": "广东", "状态": "Sent"},
            {"o_id": 3, "订单日期": "2026-12-01 12:00:00", "应付金额": 30, "省": "Guangdong", "状态": "Sent"},
            {"o_id": 4, "订单日期": "2026-12-02 10:00:00", "应付金额": 40, "省": "内蒙古自治区", "状态": "Sent"},
            {"o_id": 5, "订单日期": "2026-12-02 11:00:00", "应付金额": 50, "省": "新疆维吾尔自治区", "状态": "Sent"},
            {"o_id": 6, "订单日期": "2026-12-02 12:00:00", "应付金额": 60, "省": "香港特别行政区", "状态": "Sent"},
            {"o_id": 7, "订单日期": "2026-12-02 13:00:00", "应付金额": 70, "省": "", "状态": "Sent"},
            {"o_id": 8, "订单日期": "2026-12-02 14:00:00", "应付金额": 80, "省": "海外", "状态": "Sent"},
        ]
        write_xlsx(data_dir / "province_test.xlsx", prov_rows)
        app.DATA_CACHE.clear()
        status, data = get_json("/api/sources?refresh=1")
        prov_item = [i for i in data["items"] if i["label"] == "province_test.xlsx"][0]
        status, pov = get_json("/api/overview?src=" + prov_item["id"])
        eq("分布识别省份列", pov["fields"]["province"], "省")
        eq("分布列", pov["province"]["column"], "省")
        eq("分布总数=记录数", pov["province"]["total"], 8)
        eq("已匹配条数(全称/短名/英文/自治区/特区)", pov["province"]["matched"], 6)
        eq("空省份单独计数(不计入分布项)", pov["province"]["blank"], 1)
        by_name = {i["name"]: i for i in pov["province"]["items"]}
        eq("广东全称+短名+英文合并", by_name["广东"]["count"], 3)
        eq("广东金额合计", by_name["广东"]["amount"], 60.0)
        eq("分布项按数量降序", pov["province"]["items"][0]["name"], "广东")
        check("内蒙古/新疆/香港归一", all(n in by_name for n in ("内蒙古", "新疆", "香港")),
              str(list(by_name)))
        eq("新疆归一数量", by_name["新疆"]["count"], 1)
        check("空省份不再作为(未知)条目",
              "(未知)" not in by_name and sum(i["count"] for i in pov["province"]["items"]) == 7,
              str(list(by_name)))
        check("未知省份保留原值且 known=False",
              "海外" in by_name and by_name["海外"]["known"] is False, str(list(by_name)))
        check("已知省份 known=True",
              all(by_name[n]["known"] is True for n in ("广东", "内蒙古", "新疆", "香港")))
        status, fov = get_json("/api/overview?src={}&start=2026-12-01&end=2026-12-01".format(prov_item["id"]))
        eq("过滤后分布只统计当天", sum(i["count"] for i in fov["province"]["items"]), 3)
        eq("过滤后分布总数", fov["province"]["total"], 3)
        status, db_ov2 = get_json("/api/overview?src=" + sqlite_item["id"])
        check("无省份列时列为空", db_ov2["fields"].get("province") in (None, ""),
              str(db_ov2["fields"].get("province")))
        check("无省份列时 items 为空", not (db_ov2.get("province") or {}).get("items"))
        status, body = get("/china-map.js")
        check("china-map.js 可访问", status == 200 and b"CHINA_MAP" in body)
        check("china-map.js 含 34 省",
              all(("\"%s\"" % p).encode("utf-8") in body for p in
                  ("北京", "广东", "新疆", "香港", "澳门", "台湾")))
        status, appjs = get("/app.js")
        check("app.js 含分布图渲染",
              status == 200 and b"renderProvince" in appjs and b"setMapMode" in appjs)
        check("app.js 对空省份给提示且不画入图内",
              "无省份信息".encode("utf-8") in appjs and b"prov.blank" in appjs)
        status, body_html = get("/")
        html2 = body_html.decode("utf-8")
        check("首页含分布图卡片与切换按钮",
              "map-card" in html2 and "map-mode" in html2 and "china-map.js" in html2)

        print("\n[22] 模块完整性(缺失 import 回归) 与 内置命令冒烟")
        import ast
        import builtins
        import importlib

        root_dir = app.ROOT
        if str(root_dir) not in sys.path:
            sys.path.insert(0, str(root_dir))
        scan_files = sorted((root_dir / "jushuitan").rglob("*.py"))
        scan_files += sorted(p for p in (root_dir / "dashboard").glob("*.py") if p.name != "test_dashboard.py")
        scan_files += [root_dir / "jst.py", root_dir / "jst_web.py", root_dir / "daily_report.py"]
        missing_any = []
        for path in scan_files:
            rel = path.relative_to(root_dir).with_suffix("")
            modname = ".".join(rel.parts)
            if modname.endswith(".__init__"):
                modname = modname[:-9]
            try:
                mod = importlib.import_module(modname)
            except Exception as exc:
                missing_any.append((modname, "IMPORT FAIL: " + repr(exc)))
                continue
            tree = ast.parse(path.read_text(encoding="utf-8"))
            defined = set(dir(builtins)) | set(dir(mod))
            for node in ast.walk(tree):
                if isinstance(node, ast.Import):
                    for alias in node.names:
                        defined.add((alias.asname or alias.name).split(".")[0])
                elif isinstance(node, ast.ImportFrom):
                    for alias in node.names:
                        if alias.name != "*":
                            defined.add(alias.asname or alias.name)
                elif isinstance(node, ast.Name) and isinstance(node.ctx, (ast.Store, ast.Del)):
                    defined.add(node.id)
                elif isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                    defined.add(node.name)
                elif isinstance(node, ast.arg):
                    defined.add(node.arg)
                elif isinstance(node, ast.ExceptHandler) and node.name:
                    defined.add(node.name)
            used = {n.id for n in ast.walk(tree) if isinstance(n, ast.Name) and isinstance(n.ctx, ast.Load)}
            missing = sorted(used - defined)
            if missing:
                missing_any.append((modname, missing))
        eq("全部模块无未导入名字(缺失 import 回归)", missing_any, [])

        from jushuitan.web import costs as web_costs
        from jushuitan.web import login as web_login
        from jushuitan.web import orders as web_orders
        from jushuitan.web import scraper as web_scraper
        from jushuitan import export as pkg_export
        check("orders 模块有 _profile_dir / PWTimeout / export_rows / print_summary",
              all(hasattr(web_orders, n) for n in ("_profile_dir", "PWTimeout", "export_rows", "print_summary")))
        check("costs 模块有 _profile_dir / export_rows / print_summary",
              all(hasattr(web_costs, n) for n in ("_profile_dir", "export_rows", "print_summary")))
        check("login 模块有 Session / _profile_dir",
              hasattr(web_login, "Session") and hasattr(web_login, "_profile_dir"))
        check("scraper 模块有 Session / _replace_query",
              hasattr(web_scraper, "Session") and hasattr(web_scraper, "_replace_query"))
        check("export 模块有 hashlib / fmt_dt", hasattr(pkg_export, "hashlib") and hasattr(pkg_export, "fmt_dt"))

        # cmd_orders 冒烟: 假 Session + 假分页, 确认不再 NameError, 且导出的是 orders
        now_text = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        rv = "0|" + json.dumps({"dp": {"PageSize": 50, "PageIndex": 1, "PageCount": 1, "DataCount": 2, "IsLast": True},
                                "datas": [{"o_id": 1, "so_id": "S1", "shop_id": 101, "order_date": now_text, "pay_amount": 10},
                                          {"o_id": 2, "so_id": "S2", "shop_id": 101, "order_date": now_text, "pay_amount": 20}]})

        class _OrderPageStub(object):
            url = web_orders.ORDERS_URL

            def wait_for_function(self, *a, **k):
                return None

            def wait_for_timeout(self, *a, **k):
                return None

            def evaluate(self, script, idx):
                return {"rv": rv}

        class _OrderSessionStub(object):
            def __init__(self, *a, **k):
                self._p = _OrderPageStub()

            def __enter__(self):
                return self

            def __exit__(self, *a):
                return False

            def goto(self, url):
                return self._p

        args_o = type("Args", (), {})()
        args_o.start = ""
        args_o.end = ""
        args_o.days = 1
        args_o.max_pages = 2
        args_o.max_rows = 0
        args_o.dry_run = False
        args_o.show = False
        args_o.channel = "chrome"
        args_o.profile_dir = ""
        seen_o = {}
        orig_orders = (web_orders.Session, web_orders.export_rows, web_orders.print_summary)
        web_orders.Session = _OrderSessionStub
        web_orders.export_rows = lambda result, cfg, args, name: seen_o.update(result=result, name=name) or [Path("x.xlsx")]
        web_orders.print_summary = lambda result, paths: seen_o.update(paths=paths)
        try:
            rc_o = web_orders.cmd_orders(args_o, jw.WebConfig(None))
        except Exception as exc:
            rc_o = -1
            seen_o["error"] = repr(exc)
        finally:
            web_orders.Session, web_orders.export_rows, web_orders.print_summary = orig_orders
        eq("cmd_orders 冒烟不再 NameError", rc_o, 0, str(seen_o.get("error", "")))
        eq("cmd_orders 抓到 2 条", len((seen_o.get("result") or {}).get("rows") or []), 2)
        eq("cmd_orders 导出数据集名 orders", seen_o.get("name"), "orders")

        # cmd_costs 冒烟: 假页面触发接口捕获 + 假接口返回, 确认不再 NameError
        hint_url = "https://apiweb.erp321.com/webapi/ItemApi/ItemSku/GetPageListV2"

        class _CostPageStub(object):
            url = web_costs.GOODS_URL

            def __init__(self):
                self.handlers = []

            def on(self, event, cb):
                self.handlers.append(cb)

            def goto(self, url, **kw):
                req = type("Req", (), {"method": "POST",
                                       "post_data": json.dumps({"page": {"currentPage": 1, "pageSize": 50,
                                                                         "pageAction": 2}, "data": {}})})()
                resp = type("Resp", (), {"url": hint_url, "request": req})()
                for cb in self.handlers:
                    cb(resp)

            def wait_for_timeout(self, ms):
                return None

        class _CostSessionStub(object):
            timeout_ms = 5000

            def __init__(self, *a, **k):
                self._p = _CostPageStub()

            def __enter__(self):
                return self

            def __exit__(self, *a):
                return False

            def page(self):
                return self._p

        def _fake_costs_request(page, url, body, page_index, action):
            if action == 2:
                return {"page": {"currentPage": 1, "pageSize": 50, "count": 2, "pages": 2}, "data": []}
            return {"page": {"currentPage": page_index, "pageSize": 50, "count": 2, "pages": 2},
                    "data": [{"sku_id": "SKU-%d" % page_index, "i_id": "I-%d" % page_index,
                              "name": "商品%d" % page_index, "cost_price": 1.5}]}

        args_c = type("Args", (), {})()
        args_c.max_pages = 2
        args_c.max_rows = 0
        args_c.show = False
        args_c.channel = "chrome"
        args_c.profile_dir = ""
        args_c.dry_run = False
        args_c.name_by_time = None
        seen_c = {}
        orig_costs = (web_costs.Session, web_costs._costs_request, web_costs.export_rows, web_costs.print_summary)
        web_costs.Session = _CostSessionStub
        web_costs._costs_request = _fake_costs_request
        web_costs.export_rows = lambda result, cfg, args, name, **kw: seen_c.update(result=result, name=name, fixed=kw.get("fixed_filename")) or [Path("y.xlsx")]
        web_costs.print_summary = lambda result, paths: seen_c.update(paths=paths)
        try:
            rc_c = web_costs.cmd_costs(args_c, jw.WebConfig(None))
        except Exception as exc:
            rc_c = -1
            seen_c["error"] = repr(exc)
        finally:
            (web_costs.Session, web_costs._costs_request, web_costs.export_rows,
             web_costs.print_summary) = orig_costs
        eq("cmd_costs 冒烟不再 NameError", rc_c, 0, str(seen_c.get("error", "")))
        eq("cmd_costs 抓到 1 条", len((seen_c.get("result") or {}).get("rows") or []), 1)
        eq("cmd_costs 默认按商品成本价命名", seen_c.get("name"), "商品成本价")
        eq("cmd_costs 固定导出文件名 商品成本价.xlsx", seen_c.get("fixed"), "商品成本价.xlsx")

        print("\n[23] 打开数据源路径 / 数据目录")
        status, src_data = get_json("/api/sources")
        src_items = src_data["items"]
        xlsx_src = [i for i in src_items if i["kind"] == "xlsx"][0]
        merged_src = [i for i in src_items if i["kind"] == "merged"][0]
        sqlite_src = [i for i in src_items if i["kind"] == "sqlite"][0]
        opened = []
        orig_open_path = app.OPEN_PATH_OVERRIDE
        app.OPEN_PATH_OVERRIDE = lambda p: opened.append(Path(p))
        try:
            status, data = post_json("/api/open-path", {"src": xlsx_src["id"]})
            eq("open-path 打开 xlsx 200", status, 200)
            check("open-path 返回 ok/selected", bool(data) and data.get("ok") is True and data.get("selected") is True, str(data))
            check("open-path 定位到 xlsx 文件", bool(opened) and opened[-1].is_file() and opened[-1].suffix.lower() == ".xlsx", str(opened[-1:] ))
            eq("open-path 返回目录", data.get("dir"), app.display_path(opened[-1].parent, app.ROOT))
            status, data = post_json("/api/open-path", {"src": merged_src["id"]})
            eq("open-path 合并源 200", status, 200)
            check("open-path 合并源选中第一个文件", bool(opened) and opened[-1].is_file() and opened[-1].suffix.lower() == ".xlsx")
            status, data = post_json("/api/open-path", {"src": sqlite_src["id"]})
            eq("open-path sqlite 200", status, 200)
            check("open-path sqlite 定位到 db", opened[-1].suffix.lower() in (".db", ".sqlite", ".sqlite3"), str(opened[-1]))
            status, data = post_json("/api/open-path", {"src": ""})
            eq("open-path 缺 src 返回 400", status, 400)
            status, data = post_json("/api/open-path", {"src": "not-exist-src"})
            eq("open-path 未知 src 返回 404", status, 404)
            status, data = post_json("/api/open-dir", {})
            eq("open-dir 默认目录 200", status, 200)
            check("open-dir 打开第一个数据目录", bool(opened) and opened[-1].resolve() == data_dir.resolve(), str(opened[-1:]))
            status, data = post_json("/api/open-dir", {"path": str(data_dir)})
            eq("open-dir 指定目录 200", status, 200)
            eq("open-dir selected=False", data.get("selected"), False)
            status, data = post_json("/api/open-dir", {"path": str(tmp / "elsewhere")})
            eq("open-dir 不在数据目录里被拒(404)", status, 404)
            status, data = post_json("/api/open-dir", {"path": ".."})
            eq("open-dir 相对逃逸被拒(404)", status, 404)
        finally:
            app.OPEN_PATH_OVERRIDE = orig_open_path
        status, body = get("/app.js")
        js_text = body.decode("utf-8")
        check("app.js 含打开数据源路径逻辑", "openSourcePath" in js_text and "/api/open-path" in js_text and "/api/open-dir" in js_text and "openDataDir" in js_text)
        status, body = get("/")
        html_text = body.decode("utf-8")
        check("首页数据源面板提示可打开路径", "资源管理器" in html_text)

        print("\n[24] 抓取前自检")
        orig_probe = app.PREFLIGHT_CMD_OVERRIDE
        orig_browser = app.PREFLIGHT_BROWSER_CHECK
        orig_net = app.PREFLIGHT_NET_CHECK
        orig_ready = app._config_ready
        probe_ok = tmp / "probe_ok.py"
        probe_fail = tmp / "probe_fail.py"
        probe_bad = tmp / "probe_bad.py"
        probe_ok.write_text('print("__PREFLIGHT__ " + __import__("json").dumps({"ok": True, "dataset": "x", "detail": "接口正常"}))', encoding="utf-8")
        probe_fail.write_text('import sys; print("__PREFLIGHT__ " + __import__("json").dumps({"ok": False, "dataset": "x", "detail": "登录失效了"})); sys.exit(2)', encoding="utf-8")
        probe_bad.write_text('print("no marker here"); import sys; sys.exit(1)', encoding="utf-8")
        profile_dir = app._web_profile_dir()
        state_file = profile_dir.parent / (profile_dir.name + ".state.json")
        state_existed = state_file.exists()
        state_backup = state_file.read_text(encoding="utf-8") if state_existed else None
        state_file.parent.mkdir(parents=True, exist_ok=True)
        state_file.write_text(json.dumps({"cookies": [{"name": "sid"}],
                                           "saved_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S")}),
                              encoding="utf-8")
        app.PREFLIGHT_BROWSER_CHECK = lambda: Path(sys.executable)
        app.PREFLIGHT_CMD_OVERRIDE = [sys.executable, str(probe_ok)]
        try:
            status, data = post_json("/api/scrape/preflight", {"engine": "web", "dataset": "@orders", "days": 1})
            eq("preflight @orders 200", status, 200)
            eq("preflight @orders 通过", data.get("ok"), True)
            ids = [c["id"] for c in data.get("checks", [])]
            check("检查项含 env/auth/dataset/browser/probe", all(x in ids for x in ("env", "auth", "dataset", "browser", "probe")), str(ids))
            check("summary 显示通过", "自检通过" in data.get("summary", ""), str(data.get("summary")))
            probe_check = [c for c in data["checks"] if c["id"] == "probe"][0]
            eq("probe 状态 ok", probe_check["status"], "ok")
            eq("probe 详情透传", probe_check["detail"], "接口正常")
            eq("preflight label 用内置中文名", data.get("label"), app.WEB_BUILTIN_ORDERS["label"])
            app.PREFLIGHT_CMD_OVERRIDE = [sys.executable, str(probe_fail)]
            status, data = post_json("/api/scrape/preflight", {"engine": "web", "dataset": "@costs", "days": 7})
            eq("preflight probe 失败 200", status, 200)
            eq("preflight probe 失败时 ok=False", data.get("ok"), False)
            probe_check = [c for c in data["checks"] if c["id"] == "probe"][0]
            eq("probe 失败详情", probe_check["detail"], "登录失效了")
            check("summary 含未通过和接口实测", "自检未通过" in data.get("summary", "") and "接口实测" in data.get("summary", ""), str(data.get("summary")))
            app.PREFLIGHT_CMD_OVERRIDE = [sys.executable, str(probe_bad)]
            status, data = post_json("/api/scrape/preflight", {"engine": "web", "dataset": "@orders", "days": 1})
            eq("probe 无标记时 ok=False", data.get("ok"), False)
            probe_check = [c for c in data["checks"] if c["id"] == "probe"][0]
            check("probe 无标记提示没有返回结果", "没有返回结果" in probe_check["detail"], probe_check["detail"])
            app.PREFLIGHT_CMD_OVERRIDE = [sys.executable, str(probe_ok)]
            status, data = post_json("/api/scrape/preflight", {"engine": "web", "dataset": "nope", "days": 1})
            eq("未知数据集 ok=False", data.get("ok"), False)
            ds_check = [c for c in data["checks"] if c["id"] == "dataset"][0]
            eq("未知数据集检查失败", ds_check["status"], "fail")
            probe_check = [c for c in data["checks"] if c["id"] == "probe"][0]
            eq("前置未过时 probe 跳过", probe_check["status"], "skipped")
            status, data = post_json("/api/scrape/preflight", {"engine": "web", "dataset": "", "days": 1})
            eq("空数据集 400", status, 400)
            status, data = post_json("/api/scrape/preflight", {"engine": "bad", "dataset": "@orders"})
            eq("未知引擎 400", status, 400)
            status, data = post_json("/api/scrape/preflight", {"engine": "web", "dataset": "@orders", "days": 0})
            eq("days=0 返回 400", status, 400)
            state_file.unlink()
            status, data = post_json("/api/scrape/preflight", {"engine": "web", "dataset": "@orders", "days": 1})
            eq("未登录时 ok=False", data.get("ok"), False)
            auth_check = [c for c in data["checks"] if c["id"] == "auth"][0]
            eq("未登录 auth fail", auth_check["status"], "fail")
            probe_check = [c for c in data["checks"] if c["id"] == "probe"][0]
            eq("未登录 probe skipped", probe_check["status"], "skipped")
            state_file.write_text(json.dumps({"cookies": [{"name": "sid"}],
                                              "saved_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S")}),
                                 encoding="utf-8")
            app.PREFLIGHT_BROWSER_CHECK = lambda: None
            status, data = post_json("/api/scrape/preflight", {"engine": "web", "dataset": "@orders", "days": 1})
            eq("无浏览器 ok=False", data.get("ok"), False)
            browser_check = [c for c in data["checks"] if c["id"] == "browser"][0]
            eq("无浏览器 browser fail", browser_check["status"], "fail")
            app.PREFLIGHT_BROWSER_CHECK = lambda: Path(sys.executable)
            app._config_ready = lambda: True
            app.PREFLIGHT_NET_CHECK = lambda host, port: (True, "ok")
            status, data = post_json("/api/scrape/preflight", {"engine": "api", "dataset": "orders", "days": 7})
            eq("api 引擎自检 200", status, 200)
            eq("api 引擎自检通过", data.get("ok"), True)
            api_ids = [c["id"] for c in data.get("checks", [])]
            check("api 检查含 auth/dataset/network/probe", all(x in api_ids for x in ("auth", "dataset", "network", "probe")), str(api_ids))
            app.PREFLIGHT_NET_CHECK = lambda host, port: (False, "timed out")
            status, data = post_json("/api/scrape/preflight", {"engine": "api", "dataset": "orders"})
            eq("api 网络不通 ok=False", data.get("ok"), False)
            net_check = [c for c in data["checks"] if c["id"] == "network"][0]
            eq("api 网络不通 network fail", net_check["status"], "fail")
            app._config_ready = lambda: False
            status, data = post_json("/api/scrape/preflight", {"engine": "api", "dataset": "orders"})
            eq("api 无凭证 ok=False", data.get("ok"), False)
            auth_check = [c for c in data["checks"] if c["id"] == "auth"][0]
            check("api 无凭证提示 config.ini", "config.ini" in auth_check["detail"], auth_check["detail"])
        finally:
            app.PREFLIGHT_CMD_OVERRIDE = orig_probe
            app.PREFLIGHT_BROWSER_CHECK = orig_browser
            app.PREFLIGHT_NET_CHECK = orig_net
            app._config_ready = orig_ready
            if state_existed:
                state_file.write_text(state_backup or "", encoding="utf-8")
            elif state_file.exists():
                state_file.unlink()
        status, body = get("/")
        html_text = body.decode("utf-8")
        check("首页有抓取前自检按钮/结果区", all(x in html_text for x in ("preflight-run", "preflight-box", "preflight-summary", "preflight-list")))
        status, body = get("/app.js")
        js_text = body.decode("utf-8")
        check("app.js 含 preflight 逻辑", "/api/scrape/preflight" in js_text and "preflightClick" in js_text and "renderPreflight" in js_text)
        start_fn = js_text[js_text.find("function startScrape"):js_text.find("function attachJob")]
        check("开始抓取先自检再启动", "runPreflight(payload)" in start_fn and "/api/scrape\"" in start_fn and start_fn.find("runPreflight(payload)") < start_fn.find('"/api/scrape"'), start_fn[:200])
        status, body = get("/style.css")
        css_text = body.decode("utf-8")
        check("style.css 含自检/打开按钮样式", ".preflight-list" in css_text and ".source-open" in css_text)

        print("\n[25] 金额贡献排版与大屏展示")
        status, body = get("/")
        html_text = body.decode("utf-8")
        check("首页有 大屏展示 按钮且在 重置 前面",
              'id="screen-btn"' in html_text and 'id="f-reset"' in html_text
              and html_text.find('id="screen-btn"') < html_text.find('id="f-reset"'))
        check("大屏覆盖层结构齐全", all(x in html_text for x in
              ('id="bigscreen"', 'id="bs-stage"', 'id="bs-kpis"', 'id="bs-trend"',
               'id="bs-map-card"', 'id="bs-map"', 'id="bs-donut"', 'id="bs-bars"',
               'id="bs-exit"', 'id="bs-map-mode"', 'id="bs-clock"', 'id="bs-sub"')))
        check("金额贡献卡片排在分类占比卡片前(同一行并排)",
              html_text.find('id="chart-bars"') > 0
              and html_text.find('id="chart-bars"') < html_text.find('id="chart-donut"'))
        check("大屏脚本模板在 china-map.js 之前加载 app.js",
              html_text.find('src="/china-map.js"') < html_text.find('src="/app.js"'))
        status, body = get("/app.js")
        js_text = body.decode("utf-8")
        check("app.js 有大屏渲染与自适应缩放", all(x in js_text for x in
              ("function openBigScreen", "function closeBigScreen", "function renderBigScreen",
               "function fitBigScreen", "BS_W = 1920", "BS_H = 1080", "bs-exit")))
        check("大屏等比缩放公式", "Math.min(vw / BS_W, vh / BS_H)" in js_text and "stage.style.transform" in js_text)
        check("大屏支持地图/饼图切换", 'bs-map-mode' in js_text and "renderBigProvince" in js_text)
        check("大屏支持 Esc 与全屏退出", 'ev.key === "Escape"' in js_text and "fullscreenchange" in js_text)
        check("大屏复用趋势/环形/条形渲染", "trendSvgHtml(data, 1780, 300, 15)" in js_text
              and "drawDonut($(\"bs-donut\"), data)" in js_text and "drawBars($(\"bs-bars\"), data)" in js_text)
        check("金额贡献标题取字段名而不是数组", 'f.category2' in js_text and
              js_text.count("title-cat2") >= 1)
        status, body = get("/style.css")
        css_text = body.decode("utf-8")
        check("style.css 有大屏样式与 1920x1080 舞台", ".bigscreen" in css_text and ".bs-stage" in css_text
              and "width: 1920px" in css_text and "height: 1080px" in css_text)
        check("style.css 不再强制分类占比到第 2 列", ".chart-card:nth-child(3)" not in css_text)
        check("金额贡献卡片使用拉伸均分布局", "align-items: stretch" in css_text and "justify-content: space-evenly" in css_text)

        print("\n[26] 抓取自检的自动修复")
        from jushuitan import runtime as rt
        from dashboard import preflight as pf
        rt_tmp = tmp / "runtime_tmp_test"
        orig_env = {k: os.environ.get(k) for k in ("TEMP", "TMP", "TMPDIR", "JST_RUNTIME_TMP")}
        os.environ["JST_RUNTIME_TMP"] = str(rt_tmp)
        try:
            stale = rt_tmp / "playwright-artifacts-old"
            stale.mkdir(parents=True)
            old_ts = time.time() - 3 * 86400
            os.utime(str(stale), (old_ts, old_ts))
            fresh = rt_tmp / "playwright-artifacts-new"
            fresh.mkdir()
            info = rt.prepare_runtime_temp()
            eq("临时目录可用", bool(info.get("dir")) and not info.get("error"), True)
            eq("TEMP/TMP 已指向应用临时目录",
               os.environ.get("TEMP") == info["dir"] and os.environ.get("TMP") == info["dir"], True)
            check("过期浏览器临时目录被清理, 新的保留", not stale.exists() and fresh.exists(), str(info))
            eq("清理计数", info.get("cleaned"), 1)
            check("写入测试文件已删除", not list(rt_tmp.glob(".jst-write-test-*")), "")
        finally:
            for key, val in orig_env.items():
                if val is None:
                    os.environ.pop(key, None)
                else:
                    os.environ[key] = val
        st_bad = tmp / "bad.state.json"
        st_bad.write_text("{not json", encoding="utf-8")
        rep = pf.repair_cookie_state(st_bad)
        eq("损坏的登录态备份被重置", rep.get("status"), "repaired")
        check("损坏备份另存为 .broken.bak", (tmp / "bad.state.json.broken.bak").exists() and not st_bad.exists(), rep.get("detail", ""))
        st_cookie = tmp / "c.state.json"
        now_ts = time.time()
        st_cookie.write_text(json.dumps({"cookies": [{"name": "keep"}, {"name": "exp", "expires": now_ts - 100}, {"bad": 1}],
                                        "saved_at": "x"}), encoding="utf-8")
        old_mtime = now_ts - 5 * 86400
        os.utime(str(st_cookie), (old_mtime, old_mtime))
        rep = pf.repair_cookie_state(st_cookie)
        eq("过期/无效 Cookie 被清理", rep.get("status"), "repaired")
        saved = json.loads(st_cookie.read_text(encoding="utf-8"))
        eq("只剩有效 Cookie", [c.get("name") for c in saved.get("cookies", [])], ["keep"])
        check("清理后保留原修改时间(saved_at 不被刷新)", abs(st_cookie.stat().st_mtime - old_mtime) < 5, str(st_cookie.stat().st_mtime))
        rep2 = pf.repair_cookie_state(st_cookie)
        eq("再次检查无需修复", rep2.get("status"), "none")
        rep_dirs = pf.self_repair(data_dirs=[tmp / "new_data_dir"], profile_dir=tmp / "new_prof" / "_chrome")
        check("缺失的数据目录/登录目录会被创建", (tmp / "new_data_dir").is_dir() and (tmp / "new_prof" / "_chrome").is_dir(), str(rep_dirs))
        check("self_repair 返回修复记录", all(any(r.get("id") == x for r in rep_dirs) for x in ("runtime_tmp", "dirs")), str(rep_dirs))
        res = pf.run({}, engine="api", dataset="orders", days=1, profiles=[], api_ready=True,
                     endpoints=[{"id": "orders"}], net_check=lambda h, p: (True, "ok"),
                     repairs=[{"id": "runtime_tmp", "name": "临时目录", "status": "repaired", "detail": "已创建"}])
        ids = [c["id"] for c in res.get("checks", [])]
        check("checks 含自动修复项", "repair" in ids, str(ids))
        check("summary 显示已自动修复项数", "已自动修复 1 项" in res.get("summary", ""), res.get("summary", ""))
        eq("返回体带 repairs", len(res.get("repairs", [])), 1)
        orig_probe = app.PREFLIGHT_CMD_OVERRIDE
        orig_browser = app.PREFLIGHT_BROWSER_CHECK
        profile_dir = app._web_profile_dir()
        state_file = profile_dir.parent / (profile_dir.name + ".state.json")
        state_existed = state_file.exists()
        state_backup = state_file.read_text(encoding="utf-8") if state_existed else None
        state_file.parent.mkdir(parents=True, exist_ok=True)
        state_file.write_text(json.dumps({"cookies": [{"name": "keep"}, {"name": "exp", "expires": time.time() - 10}]}),
                              encoding="utf-8")
        probe_ok = tmp / "probe_ok.py"
        app.PREFLIGHT_BROWSER_CHECK = lambda: Path(sys.executable)
        app.PREFLIGHT_CMD_OVERRIDE = [sys.executable, str(probe_ok)]
        try:
            status, data = post_json("/api/scrape/preflight", {"engine": "web", "dataset": "@orders", "days": 1})
            eq("带自动修复的自检 200", status, 200)
            eq("自检通过(过期 Cookie 已自修)", data.get("ok"), True)
            repairs = data.get("repairs", [])
            check("响应 repairs 含 临时目录/数据目录/登录态",
                  all(any(r.get("id") == x for r in repairs) for x in ("runtime_tmp", "dirs", "login_state")), str(repairs))
            ls = [r for r in repairs if r.get("id") == "login_state"][0]
            eq("过期 Cookie 在自检时被自动移除", ls.get("status"), "repaired")
            saved = json.loads(state_file.read_text(encoding="utf-8"))
            eq("状态文件只剩有效 Cookie", [c.get("name") for c in saved.get("cookies", [])], ["keep"])
            check("summary 提示已自动修复", "已自动修复" in data.get("summary", ""), data.get("summary", ""))
            rc = [c for c in data.get("checks", []) if c.get("id") == "repair"]
            check("repair 检查项 ok", bool(rc) and rc[0].get("status") == "ok", str(rc))
        finally:
            app.PREFLIGHT_CMD_OVERRIDE = orig_probe
            app.PREFLIGHT_BROWSER_CHECK = orig_browser
            if state_existed:
                state_file.write_text(state_backup or "", encoding="utf-8")
            elif state_file.exists():
                state_file.unlink()
        sess_src = (HERE.parent / "jushuitan" / "web" / "session.py").read_text(encoding="utf-8")
        check("Session.start 在启动 Playwright 前准备临时目录",
              "prepare_runtime_temp()" in sess_src and sess_src.find("prepare_runtime_temp()") < sess_src.find("sync_playwright().start()"), "")
        status, body = get("/app.js")
        js_text = body.decode("utf-8")
        check("app.js 自检结果展示 summary(含自动修复提示)", "res.summary" in js_text and "preflight-list" in js_text, "")


        print("\n[27] 成本/利润/利润率 派生字段与加权聚合")
        import importlib
        pft = importlib.import_module("dashboard.profit")
        cost_cols = ["商品编码", "款式编码", "商品名称", "成本价"]
        cost_rows = [
            {"商品编码": "SKU-1", "款式编码": "I-1", "商品名称": "苹果", "成本价": 5},
            {"商品编码": "SKU-2", "款式编码": "I-2", "商品名称": "香蕉", "成本价": 3},
        ]
        lookup = pft.build_cost_lookup(cost_cols, cost_rows)
        eq("成本表索引条数", lookup["rows"], 2)
        eq("按商品编码匹配成本价", lookup["by_sku"]["SKU-1"], 5.0)
        eq("按款式编码匹配成本价", lookup["by_iid"]["I-2"], 3.0)
        eq("按商品名称匹配成本价", lookup["by_name"]["香蕉"], 3.0)
        check("无成本价列的表返回 None", pft.build_cost_lookup(["商品编码", "名称"], [{"商品编码": "A"}]) is None)
        pcols = ["订单号", "状态", "订单日期", "实付金额", "商品成本", "商品明细"]
        prows = [
            {"订单号": "1", "状态": "已发货", "订单日期": "2026-12-01", "实付金额": 50, "商品成本": 0,
             "商品明细": json.dumps([{"sku_id": "SKU-1", "qty": 2, "name": "苹果"},
                                     {"sku_id": "SKU-2", "qty": 5, "name": "香蕉"}])},
            {"订单号": "2", "状态": "已发货", "订单日期": "2026-12-01", "实付金额": 20, "商品成本": 0,
             "商品明细": json.dumps([{"sku_id": "SKU-X", "qty": 1, "name": "未知"}])},
            {"订单号": "3", "状态": "已取消", "订单日期": "2026-12-01", "实付金额": 100, "商品成本": 0,
             "商品明细": json.dumps([{"sku_id": "SKU-1", "qty": 1, "name": "苹果"}])},
            {"订单号": "4", "状态": "已收货", "订单日期": "2026-12-02", "实付金额": 30, "商品成本": 0,
             "商品明细": json.dumps([{"i_id": "I-1", "qty": 1, "name": "苹果"}])},
        ]
        ec, erows, einfo = pft.enrich_dataset(list(pcols), [dict(r) for r in prows], lookup)
        eq("派生列追加 成本/利润/利润率", ec[-3:], ["成本", "利润", "利润率"])
        check("全 0 的订单「商品成本」不当作成本", einfo["direct_cost_columns"] == [], str(einfo))
        eq("按数量×成本价算成本", erows[0]["成本"], 25.0)
        eq("利润 = 收入 - 成本", erows[0]["利润"], 25.0)
        eq("利润率 = 利润 / 收入", erows[0]["利润率"], 0.5)
        eq("款式编码回退匹配", erows[3]["成本"], 5.0)
        eq("缺成本价订单成本留空(不用 0)", erows[1].get("成本"), None)
        eq("缺成本价订单利润留空", erows[1].get("利润"), None)
        eq("取消订单三项留空", (erows[2].get("成本"), erows[2].get("利润"), erows[2].get("利润率")), (None, None, None))
        eq("缺成本行数不含取消单", einfo["missing_cost_rows"], 1)
        check("可用标记与统计", einfo["available"] is True and einfo["margin_rows"] == 2, str(einfo))
        mc, mrows, minfo = pft.enrich_dataset(list(pcols), [dict(r) for r in prows], None)
        check("无成本表时不可用并提示", minfo["available"] is False and minfo["reason"] == "missing_cost"
              and "商品成本价" in minfo["message"], str(minfo))
        wrong_lookup = pft.build_cost_lookup(cost_cols, [{"商品编码": "OTHER", "款式编码": "OTHER", "商品名称": "其他", "成本价": 1}])
        nc, nrows, ninfo = pft.enrich_dataset(list(pcols), [dict(r) for r in prows], wrong_lookup)
        check("匹配不上时提示 no_match", ninfo["available"] is False and ninfo["reason"] == "no_match", str(ninfo))
        dc_cols = ["订单号", "实付金额", "成本合计", "状态"]
        dc_rows = [{"订单号": "a", "实付金额": 100, "成本合计": 60, "状态": "Sent"}]
        dcc, dcrows, dcinfo = pft.enrich_dataset(list(dc_cols), [dict(r) for r in dc_rows], None)
        eq("行内成本合计可直接用", (dcrows[0]["成本"], dcrows[0]["利润"], dcrows[0]["利润率"]), (60.0, 40.0, 0.4))
        eq("行内成本列保留原值", dcrows[0]["成本合计"], 60)
        nr_cols = ["订单号", "数量"]
        nrc, nrrows, nrinfo = pft.enrich_dataset(list(nr_cols), [{"订单号": "x", "数量": 1}], lookup)
        check("没有收入列时提示 missing_revenue", nrinfo["available"] is False and nrinfo["reason"] == "missing_revenue", str(nrinfo))
        ex_cols = ["订单号", "实付金额", "利润", "毛利率"]
        ex_rows = [{"订单号": "p", "实付金额": 100, "利润": 30, "毛利率": 0.3}]
        exc, exrows, exinfo = pft.enrich_dataset(list(ex_cols), [dict(r) for r in ex_rows], None)
        eq("已有利润列保留原值", exrows[0]["利润"], 30)
        check("已有毛利率不被利润率顶替", "毛利率" in exc and "利润率" in exc, str(exc))

        from openpyxl import Workbook
        profit_dir = tmp / "profit_data"
        profit_dir.mkdir()
        owb = Workbook(); ows = owb.active; ows.title = "orders"
        ows.append(["订单号", "店铺名称", "状态", "订单日期", "实付金额", "商品成本", "商品明细"])
        for r in prows:
            ows.append([r["订单号"], "旗舰店", r["状态"], r["订单日期"], r["实付金额"], r["商品成本"], r["商品明细"]])
        owb.save(str(profit_dir / "orders_2026-12-16_10-00-00.xlsx"))
        cwb = Workbook(); cws = cwb.active; cws.title = "商品成本价"
        cws.append(["商品编码", "款式编码", "商品名称", "成本价"])
        cws.append(["SKU-1", "I-1", "苹果", 5.0])
        cws.append(["SKU-2", "I-2", "香蕉", 3.0])
        cwb.save(str(profit_dir / "商品成本价.xlsx"))
        saved_dirs = app.DATA_DIRS
        saved_cost_cache = dict(app._STORE._cost_cache)
        try:
            app.DATA_DIRS = [profit_dir]
            app.SOURCE_CACHE["ts"] = 0
            app.DATA_CACHE.clear()
            app._STORE._cost_cache = {"sig": None, "lookup": None, "sources": []}
            status, pdata = get_json("/api/sources?refresh=1")
            labels = [i["label"] for i in pdata["items"]]
            check("扫描到订单与固定成本表", any(l.startswith("orders_") for l in labels)
                  and "商品成本价.xlsx" in labels, str(labels))
            pitems = [i for i in pdata["items"] if i["label"].startswith("orders_")]
            check("订单源找到", bool(pitems), str(labels))
            pid = pitems[-1]["id"] if pitems else ""
            status, pov = get_json("/api/overview?src=" + pid)
            eq("自动识别金额仍为实付金额", pov["fields"]["amount"], "实付金额")
            eq("金额类型为 money", pov["fields"].get("amount_kind"), "money")
            cands = pov["candidates"]["amount"]
            check("金额候选含 成本/利润/利润率", all(x in cands for x in ("成本", "利润", "利润率")), str(cands))
            check("成本/利润/利润率标记 available", pov.get("profit", {}).get("available") is True, str(pov.get("profit")))
            eq("缺成本价行数", pov["profit"]["missing_cost_rows"], 1)
            check("明细列含 成本/利润/利润率", all(x in pov["table_columns"] for x in ("成本", "利润", "利润率")),
                  str(pov["table_columns"]))
            status, lov = get_json("/api/overview?src={}&amount={}".format(pid, urllib.request.quote("利润")))
            eq("选利润字段合计(只算有成本的订单)", lov["kpis"]["amount"], 50.0)
            eq("利润有效记录数", lov["kpis"]["valued"], 2)
            eq("利润字段类型仍为 money", lov["fields"].get("amount_kind"), "money")
            status, rov = get_json("/api/overview?src={}&amount={}".format(pid, urllib.request.quote("利润率")))
            eq("利润率字段类型为 rate", rov["fields"].get("amount_kind"), "rate")
            eq("利润率按收入加权平均 (25+25)/(50+30)=0.625", rov["kpis"]["amount"], 0.625)
            eq("利润率有效记录数", rov["kpis"]["valued"], 2)
            eq("趋势按日加权利润率", [t["amount"] for t in rov["trend"]], [0.5, 0.833333])
            cat_by = {g["name"]: g["amount"] for g in rov["category"]}
            eq("分类聚合按加权(已发货只算有成本的)", cat_by.get("已发货"), 0.5)
            eq("取消订单的分类无利润率", cat_by.get("已取消"), None)
            eq("已收货分类利润率", cat_by.get("已收货"), 0.833333)
            status, rpage = get_json("/api/rows?src=" + pid)
            by_no = {r["订单号"]: r for r in rpage["rows"]}
            eq("明细表利润率显示为百分比", by_no["1"]["利润率"], "50.00%")
            eq("缺成本价订单利润率单元格为空", by_no["2"]["利润率"], "")
            eq("明细表成本数值", by_no["1"]["成本"], 25.0)
            status, filtered = get_json("/api/overview?src={}&amount={}&start=2026-12-02&end=2026-12-02".format(pid, urllib.request.quote("利润率")))
            eq("日期过滤后只算当天", filtered["kpis"]["amount"], 0.833333)
            merged_items = [i for i in pdata["items"] if i["kind"] == "merged"]
            if merged_items:
                status, mov = get_json("/api/overview?src=" + merged_items[0]["id"])
                check("合并源金额候选也含 利润率", "利润率" in mov["candidates"]["amount"], str(mov["candidates"]["amount"]))
                check("合并源 profit 可用", mov.get("profit", {}).get("available") is True, str(mov.get("profit")))
            # 去掉成本表 -> 不可用并提示
            cost_file = profit_dir / "商品成本价.xlsx"
            backup_cost = tmp / "cost_backup.xlsx"
            shutil.move(str(cost_file), str(backup_cost))
            app.SOURCE_CACHE["ts"] = 0
            app.DATA_CACHE.clear()
            app._STORE._cost_cache = {"sig": None, "lookup": None, "sources": []}
            status, pdata2 = get_json("/api/sources?refresh=1")
            pid2 = [i for i in pdata2["items"] if i["label"].startswith("orders_")][-1]["id"]
            status, nov = get_json("/api/overview?src=" + pid2)
            check("无成本表时 profit 提示 missing_cost",
                  nov.get("profit", {}).get("available") is False and nov.get("profit", {}).get("reason") == "missing_cost",
                  str(nov.get("profit")))
            check("无成本表时不出现 成本/利润/利润率 候选",
                  not any(x in nov["candidates"]["amount"] for x in ("成本", "利润", "利润率")),
                  str(nov["candidates"]["amount"]))
            shutil.move(str(backup_cost), str(cost_file))
        finally:
            app.DATA_DIRS = saved_dirs
            app.SOURCE_CACHE["ts"] = 0
            app.DATA_CACHE.clear()
            app._STORE._cost_cache = saved_cost_cache
        status, html_p = get("/")
        html_txt = html_p.decode("utf-8")
        check("首页有成本利润提示条", 'id="profit-hint"' in html_txt)
        status, js_p = get("/app.js")
        js_txt = js_p.decode("utf-8")
        check("app.js 有利润率格式化与提示逻辑",
              all(x in js_txt for x in ("fmtPct", "renderProfitHint", "isRateField", "kpis.valued")))
        status, css_p = get("/style.css")
        check("style.css 有 profit-hint 样式", b".profit-hint" in css_p)

        print("\n[28] 安装程序覆盖升级与卸载")
        import importlib.util, zipfile
        spec = importlib.util.spec_from_file_location("jst_installer_test", str(HERE.parent / "packaging" / "installer.py"))
        ins = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(ins)
        # 1) 双击 卸载.exe 无参数也能识别为卸载模式
        check("文件名 卸载.exe 识别为卸载程序", ins._invoked_as_uninstaller("卸载.exe") is True)
        check("文件名 聚水潭数据看板_卸载.exe 也识别", ins._invoked_as_uninstaller("聚水潭数据看板_卸载.exe") is True)
        check("看板主程序不误判为卸载", ins._invoked_as_uninstaller("聚水潭数据看板.exe") is False)
        check("安装程序不误判为卸载", ins._invoked_as_uninstaller("聚水潭数据看板_安装程序_v1.1.3.exe") is False)
        calls = []
        orig_invoked, orig_uninstall, orig_payload, orig_install = ins._invoked_as_uninstaller, ins.uninstall, ins.payload_path, ins.install
        try:
            ins._invoked_as_uninstaller = lambda exe_name=None: True
            ins.uninstall = lambda app_dir=None, remove_data=False, progress=None: (calls.append(("uninstall", str(app_dir), remove_data)) or {"ok": True})
            rc = ins.main(["--silent", "--dir", str(tmp / "auto_uninst")])
            check("无参数进入卸载: main 调 uninstall 并返回 0", rc == 0 and len(calls) == 1 and calls[0][1].endswith("auto_uninst"), str(calls))
            calls.clear()
            fake_payload = tmp / "fake_payload.zip"
            fake_payload.write_bytes(b"PK")
            ins.payload_path = lambda override="": fake_payload
            ins.install = lambda app_dir, payload, shortcuts=True, progress=None: (calls.append(("install", str(app_dir))) or {"ok": True, "app_dir": str(app_dir)})
            rc = ins.main(["--silent", "--install", "--no-shortcuts", "--no-launch", "--dir", str(tmp / "force_install")])
            check("--install 可强制进入安装", rc == 0 and len(calls) == 1 and calls[0][0] == "install", str(calls))
        finally:
            ins._invoked_as_uninstaller, ins.uninstall, ins.payload_path, ins.install = orig_invoked, orig_uninstall, orig_payload, orig_install
        # 2) 覆盖升级: 程序文件替换, 用户数据与配置保留
        inst = tmp / "inst_app"
        (inst / "_internal").mkdir(parents=True)
        (inst / "_internal" / "old.txt").write_text("old", encoding="utf-8")
        (inst / ins.APP_EXE).write_bytes(b"old-app")
        (inst / ins.WORKER_EXE).write_bytes(b"old-worker")
        (inst / "使用说明.txt").write_text("old", encoding="utf-8")
        (inst / "config.ini").write_text("user=1", encoding="utf-8")
        (inst / "Daily IO").mkdir()
        (inst / "Daily IO" / "data.csv").write_text("a,b", encoding="utf-8")
        (inst / "web_profiles").mkdir()
        (inst / "web_profiles" / "state.json").write_text("{}", encoding="utf-8")
        (inst / "卸载.exe").write_bytes(b"old-uninstaller")
        payload = tmp / "upgrade_payload.zip"
        with zipfile.ZipFile(str(payload), "w") as zf:
            for name, data in (("_internal/new.txt", "new"), (ins.APP_EXE, "new-app"), (ins.WORKER_EXE, "new-worker"),
                               ("使用说明.txt", "new-readme"), ("config.ini", "template"), ("web_config.ini", "default")):
                zf.writestr(ins.APP_NAME + "/" + name, data)
        ins.extract_payload(payload, inst)
        check("覆盖升级替换 _internal 内容", not (inst / "_internal" / "old.txt").exists() and (inst / "_internal" / "new.txt").read_text(encoding="utf-8") == "new")
        eq("覆盖升级替换主程序", (inst / ins.APP_EXE).read_bytes(), b"new-app")
        eq("覆盖升级替换 worker", (inst / ins.WORKER_EXE).read_bytes(), b"new-worker")
        eq("覆盖升级替换使用说明", (inst / "使用说明.txt").read_text(encoding="utf-8"), "new-readme")
        eq("覆盖升级保留用户 config.ini", (inst / "config.ini").read_text(encoding="utf-8"), "user=1")
        eq("覆盖升级补充默认 web_config.ini", (inst / "web_config.ini").read_text(encoding="utf-8"), "default")
        check("覆盖升级保留 Daily IO", (inst / "Daily IO" / "data.csv").exists())
        check("覆盖升级保留 web_profiles 登录态", (inst / "web_profiles" / "state.json").exists())
        check("extract_payload 不动旧卸载程序(由替换步骤处理)", (inst / "卸载.exe").read_bytes() == b"old-uninstaller")
        # 3) 安装程序替换旧卸载程序(新 卸载.exe 即新安装器副本)
        src_fake = tmp / "new_installer.exe"
        src_fake.write_bytes(b"new-uninstaller-binary")
        old_exe = sys.executable
        try:
            sys.executable = str(src_fake)
            ins._replace_uninstaller(inst, inst / "卸载.exe")
        finally:
            sys.executable = old_exe
        eq("升级后 卸载.exe 被替换为新安装程序副本", (inst / "卸载.exe").read_bytes(), b"new-uninstaller-binary")
        # 4) 卸载清理: 保留数据模式只留用户数据, 其余程序文件删除; 彻底卸载删除全部
        for name in (ins.APP_EXE, ins.WORKER_EXE, "使用说明.txt"):
            (inst / name).write_bytes(b"x")
        (inst / "runtime_tmp").mkdir()
        (inst / "runtime_tmp" / "junk.tmp").write_text("x", encoding="utf-8")
        (inst / "dashboard.log").write_text("log", encoding="utf-8")
        (inst / "unused.dll").write_text("dll", encoding="utf-8")
        removed, failed = ins._clean_app_dir(inst, keep_user_data=True, skip=(inst / "卸载.exe",))
        check("保留数据卸载: 程序文件全部删除", all(not (inst / n).exists() for n in (ins.APP_EXE, ins.WORKER_EXE, "_internal", "使用说明.txt", "runtime_tmp", "dashboard.log", "unused.dll"))
              and not failed, "removed={} failed={}".format(removed, failed))
        check("保留数据卸载: 用户数据保留", all((inst / n).exists() for n in ("Daily IO", "web_profiles", "config.ini", "web_config.ini")))
        check("保留数据卸载: 跳过的卸载程序自身保留待自删", (inst / "卸载.exe").exists())
        removed2, failed2 = ins._clean_app_dir(inst, keep_user_data=False, skip=(inst / "卸载.exe",))
        left = [x.name for x in inst.iterdir()]
        eq("彻底卸载模式删除目录下全部内容(仅剩运行中的卸载程序)", left, ["卸载.exe"])
        check("彻底卸载删除操作无失败", not failed2, str(failed2))
        # 5) 版本号 >= 1.1.3 且安装器入口修复存在
        src_txt = (HERE.parent / "packaging" / "installer.py").read_text(encoding="utf-8")
        check("installer 源码含自动卸载模式与覆盖升级提示",
              all(k in src_txt for k in ("_invoked_as_uninstaller", "_replace_uninstaller", "覆盖升级", "_clean_app_dir")))

        print("\n[29] 成本价抓全量商品(普通+组合+停用)与缺成本说明")
        base_body = {"ip": "", "uid": "u", "coid": "c",
                     "page": {"currentPage": 1, "pageSize": 50, "pageAction": 1},
                     "data": {"sku_type": 1, "enabled": "1", "queryFlds": ["sku_id", "cost_price"],
                              "orderBy": ""}}
        full_body = jw.prepare_costs_body(base_body)
        check("全量成本请求去掉商品类型限制", "sku_type" not in full_body.get("data", {}))
        eq("全量成本请求状态置空(含停用商品)", full_body.get("data", {}).get("enabled"), "")
        eq("全量成本请求保留查询字段", full_body.get("data", {}).get("queryFlds"), ["sku_id", "cost_price"])
        eq("prepare_costs_body 不修改原请求体", base_body["data"].get("sku_type"), 1)
        check("prepare_costs_body 深拷贝(改嵌套页参数不影响原对象)",
              full_body["page"] is not base_body["page"] and full_body["data"] is not base_body["data"])
        c_norm = jw._costs_clean({"sku_id": "A", "name": "普通", "sku_type": "normal", "cost_price": 1.2})
        c_comb = jw._costs_clean({"sku_id": "A-2", "name": "组合", "sku_type": "combine", "cost_price": 3.4})
        eq("成本行 普通商品 类型翻译为中文", c_norm.get("sku_type"), "普通商品")
        eq("成本行 组合商品 类型翻译为中文", c_comb.get("sku_type"), "组合商品")
        eq("翻译后仍保留成本价", (c_norm.get("cost_price"), c_comb.get("cost_price")), (1.2, 3.4))
        c_other = jw._costs_clean({"sku_id": "B", "sku_type": "virtual", "cost_price": 1})
        eq("未知商品类型原样保留", c_other.get("sku_type"), "virtual")
        costs_src = (HERE.parent / "jushuitan" / "web" / "costs.py").read_text(encoding="utf-8")
        check("cmd_costs 使用了全量商品请求体",
              "base_body = prepare_costs_body(base_body)" in costs_src and "全部商品" in costs_src,
              "costs.py 缺少全量商品改造")
        # 日报缺成本说明: 列出缺失商品编码并解释旧版成本表漏组合商品/未关联商品
        import jushuitan.report.daily as daily_mod
        dcols = ["订单日期", "店铺名称", "订单状态", "应付金额", "商品明细"]
        drows = [{"订单日期": "2026-12-20 10:00:00", "店铺名称": "测试店", "订单状态": "已发货",
                  "应付金额": 10.0,
                  "商品明细": json.dumps([{"sku_id": "MISS-1", "name": "缺成本商品",
                                           "qty": 1, "price": 10, "amount": 10}], ensure_ascii=False)}]
        rep = daily_mod.build_report(drows, dcols, None, None, date="2026-12-20", all_dates=False,
                                     exclude_cancelled=True, source_name="t.xlsx", cost_source_name="")
        notes_txt = "\n".join(rep.get("notes") or [])
        check("日报说明列出缺成本商品编码", "缺成本价的商品编码" in notes_txt and "MISS-1" in notes_txt, notes_txt[-200:])
        check("日报说明解释旧版成本表漏组合商品", "只含启用普通商品" in notes_txt and "组合商品" in notes_txt)
        check("日报说明解释未关联商品", "sku_correspond=0" in notes_txt)
        profit_src = (HERE.parent / "dashboard" / "profit.py").read_text(encoding="utf-8")
        check("看板缺成本提示提到组合商品与未关联商品",
              "组合商品" in profit_src and "sku_correspond=0" in profit_src)

        print("\n[30] 空成本价自动回填(组合明细/供应商报价/仍缺说明)")
        from jushuitan.web import cost_fill as cf
        from jushuitan import fields as fields_mod
        eq("cost_number 识别各类数字", [cf.cost_number(v) for v in (3.2, "4.5", " 1,234.50 ", "￥6.0", None, "", True)], [3.2, 4.5, 1234.5, 6.0, None, None, None])
        check("cost_number 拒绝 NaN/百分比", cf.cost_number(float("nan")) is None and cf.cost_number("12%") is None)
        check("空成本判定: 空白为真, 0 与有值为假", cf.is_blank_cost({"cost_price": None}) and cf.is_blank_cost({"cost_price": "  "}) and not cf.is_blank_cost({"cost_price": 0}) and not cf.is_blank_cost({"cost_price": "0"}))
        check("组合商品类型识别(英文/中文)", cf.is_combine_row({"sku_type": "combine"}) and cf.is_combine_row({"sku_type": "组合商品"}) and not cf.is_combine_row({"sku_type": "普通商品"}))
        cc = cf.combine_components({"combineSkus": [{"src_sku_id": "B-1", "qty": 2, "per_unit": 1.0}]})
        eq("组合明细解析出子件/数量/换算", cc, [{"src_sku_id": "B-1", "qty": 2.0, "per_unit": 1.0}])
        cc2 = cf.combine_components({"data": json.dumps({"combineSkus": [{"src_sku_id": "B-2", "qty": "3"}]})})
        eq("组合明细支持字符串 data 且 per_unit 默认 1", cc2, [{"src_sku_id": "B-2", "qty": 3.0, "per_unit": 1.0}])
        eq("组合明细无 combineSkus 视为空", cf.combine_components({"data": {}}), [])

        def _bad_value(fn):
            try:
                fn()
                return False
            except ValueError:
                return True

        check("组合明细缺子件编码报错", _bad_value(lambda: cf.combine_components({"data": {"combineSkus": [{"qty": 1}]}})))
        check("组合明细数量无效报错", _bad_value(lambda: cf.combine_components({"data": {"combineSkus": [{"src_sku_id": "A", "qty": 0}]}})))
        check("组合明细 per_unit 无效报错", _bad_value(lambda: cf.combine_components({"data": {"combineSkus": [{"src_sku_id": "A", "qty": 1, "per_unit": 0}]}})))
        check("组合明细结构不对报错", _bad_value(lambda: cf.combine_components({"data": "oops"})) and _bad_value(lambda: cf.combine_components([])))

        rows = [
            {"sku_id": "BASE", "name": "基础", "sku_type": "普通商品", "cost_price": 4.2},
            {"sku_id": "X", "name": "配件", "sku_type": "普通商品", "cost_price": 2.0},
            {"sku_id": "BASE-2", "name": "基础两个装", "sku_type": "组合商品", "cost_price": None},
            {"sku_id": "MULTI", "name": "多子件组合", "sku_type": "组合商品", "cost_price": ""},
            {"sku_id": "PER", "name": "换算组合", "sku_type": "组合商品", "cost_price": None},
            {"sku_id": "SUB", "name": "子组合", "sku_type": "组合商品", "cost_price": None},
            {"sku_id": "TOP", "name": "递归组合", "sku_type": "组合商品", "cost_price": None},
            {"sku_id": "KEEP", "name": "已有成本", "sku_type": "组合商品", "cost_price": 9.9},
        ]
        boms = {
            "BASE-2": [{"src_sku_id": "BASE", "qty": 2, "per_unit": 1}],
            "MULTI": [{"src_sku_id": "BASE", "qty": 1, "per_unit": 1}, {"src_sku_id": "X", "qty": 3, "per_unit": 1}],
            "PER": [{"src_sku_id": "BASE", "qty": 2, "per_unit": 0.5}],
            "SUB": [{"src_sku_id": "BASE", "qty": 0.5, "per_unit": 1}],
            "TOP": [{"src_sku_id": "SUB", "qty": 2, "per_unit": 1}],
        }
        bcalls = []
        def get_bom(sku):
            bcalls.append(sku)
            return {"data": {"combineSkus": boms[sku]}}
        report = cf.fill_blank_costs(rows, get_combine=get_bom)
        by = {r["sku_id"]: r for r in rows}
        eq("组合按子件成本×数量回填", [by[k]["cost_price"] for k in ("BASE-2", "MULTI", "PER", "SUB", "TOP")], [8.4, 10.2, 4.2, 2.1, 4.2])
        eq("组合回填写成本来源", [by[k]["cost_source"] for k in ("BASE-2", "MULTI", "PER", "SUB", "TOP")], ["组合明细计算"] * 5)
        check("组合回填说明含算式", "BASE 4.2×2 = 8.4" in by["BASE-2"]["cost_note"] and "X 2×3" in by["MULTI"]["cost_note"] and "×0.5" in by["PER"]["cost_note"])
        check("递归组合用子组合成本计算", "SUB 2.1×2 = 4.2" in by["TOP"]["cost_note"], by["TOP"].get("cost_note", ""))
        eq("原有成本不覆盖", (by["KEEP"]["cost_price"], by["KEEP"]["cost_source"]), (9.9, "ERP成本价"))
        eq("原始非空行标记 ERP 成本价", (by["BASE"]["cost_source"], by["X"]["cost_source"]), ("ERP成本价", "ERP成本价"))
        eq("空成本回填报告", (report["blanks"], report["filled"], report["unresolved"], report["combine_calls"]), (5, 5, 0, 5))
        check("报告 items 列出每个空成本", len(report["items"]) == 5 and all(i["status"] == "filled" and i["source"] == "组合明细计算" for i in report["items"]) and report["items"][0]["sku_id"] == "BASE-2")
        def _no_call(*a, **k):
            raise AssertionError("不应再发查询")
        again = cf.fill_blank_costs(rows, get_combine=_no_call, get_supplier_price=_no_call)
        eq("回填后再次运行幂等且不再查询", (again["blanks"], again["filled"], again["combine_calls"], again["supplier_calls"]), (0, 0, 0, 0))
        eq("回填后再运行保留原值与来源", [by[k]["cost_price"] for k in ("BASE-2", "MULTI", "PER", "SUB", "TOP")], [8.4, 10.2, 4.2, 2.1, 4.2])

        srows = [
            {"sku_id": "DROP", "name": "代发", "sku_type": "普通商品", "cost_price": None, "supplier_name": "三步马"},
            {"sku_id": "ZERO", "name": "空报价", "sku_type": "普通商品", "cost_price": None},
            {"sku_id": "NOSUP", "name": "无供应商", "sku_type": "普通商品", "cost_price": None},
            {"sku_id": "ERR", "name": "异常", "sku_type": "普通商品", "cost_price": None},
            {"sku_id": "NEG", "name": "负报价", "sku_type": "普通商品", "cost_price": None},
            {"sku_id": "DONE", "name": "已有", "sku_type": "普通商品", "cost_price": 3.0},
            {"sku_id": "ZEROCOST", "name": "零成本", "sku_type": "普通商品", "cost_price": 0},
        ]
        sids = {"DROP": 35814942, "ZERO": 1, "ERR": 2, "NEG": 3}
        quoted = []
        def get_quote(sku, sid):
            quoted.append((sku, sid))
            if sku == "DROP":
                return 1.25
            if sku == "ZERO":
                return None
            if sku == "NEG":
                return -2
            if sku == "ERR":
                raise RuntimeError("boom")
            return 99.0
        sreport = cf.fill_blank_costs(srows, get_supplier_price=get_quote, supplier_ids=sids)
        sby = {r["sku_id"]: r for r in srows}
        eq("供应商报价正数回填代发成本", (sby["DROP"]["cost_price"], sby["DROP"]["cost_source"]), (1.25, "供应商报价"))
        check("供应商报价说明含 supplier_id 与金额", "supplier_id=35814942" in sby["DROP"]["cost_note"] and "1.25" in sby["DROP"]["cost_note"])
        check("供应商报价为空/负数不填", all(cf.cost_number(sby[k]["cost_price"]) is None for k in ("ZERO", "NEG")))
        check("供应商报价异常不中断其它商品并写明原因", sby["ERR"]["cost_source"] == "未取到成本价" and "boom" in sby["ERR"]["cost_note"] and sby["DROP"]["cost_price"] == 1.25)
        check("无供应商的空成本不填且说明", sby["NOSUP"]["cost_price"] is None and "未设置供应商" in sby["NOSUP"]["cost_note"])
        check("空/负供应商报价说明", "未配置有效报价" in sby["ZERO"]["cost_note"] and "未配置有效报价" in sby["NEG"]["cost_note"])
        eq("原有成本不被供应商报价覆盖", (sby["DONE"]["cost_price"], sby["DONE"]["cost_source"]), (3.0, "ERP成本价"))
        eq("原始 0 成本不当作空置也不覆盖", (sby["ZEROCOST"]["cost_price"], sby["ZEROCOST"]["cost_source"]), (0, "ERP成本价"))
        eq("供应商空成本统计与调用次数", (sreport["blanks"], sreport["filled"], sreport["unresolved"], sreport["supplier_calls"]), (5, 1, 4, 4))

        mrows = [
            {"sku_id": "A", "name": "缺子件组合", "sku_type": "组合商品", "cost_price": None},
            {"sku_id": "C", "name": "循环一", "sku_type": "组合商品", "cost_price": None},
            {"sku_id": "D", "name": "循环二", "sku_type": "组合商品", "cost_price": None},
            {"sku_id": "E", "name": "子件无成本", "sku_type": "组合商品", "cost_price": None},
            {"sku_id": "F", "name": "无源子件", "sku_type": "普通商品", "cost_price": None},
            {"sku_id": "G", "name": "空明细", "sku_type": "组合商品", "cost_price": None},
            {"sku_id": "H", "name": "明细异常", "sku_type": "组合商品", "cost_price": None},
        ]
        mboms = {
            "A": [{"src_sku_id": "GHOST", "qty": 1, "per_unit": 1}],
            "C": [{"src_sku_id": "D", "qty": 1, "per_unit": 1}],
            "D": [{"src_sku_id": "C", "qty": 1, "per_unit": 1}],
            "E": [{"src_sku_id": "F", "qty": 2, "per_unit": 1}],
            "G": [],
        }
        def get_mbom(sku):
            if sku == "H":
                raise RuntimeError("detail boom")
            return {"data": {"combineSkus": mboms.get(sku, [])}}
        mreport = cf.fill_blank_costs(mrows, get_combine=get_mbom)
        mby = {r["sku_id"]: r for r in mrows}
        check("缺子件/循环/子件无成本/空明细/请求异常都不写 0", all(cf.cost_number(mby[k]["cost_price"]) is None for k in ("A", "C", "D", "E", "F", "G", "H")))
        check("缺子件原因写明子件编码", "GHOST" in mby["A"]["cost_note"] and "成本表中没有子件" in mby["A"]["cost_note"])
        check("循环引用被检测并写明链路", "循环引用" in mby["C"]["cost_note"] and "C → D → C" in mby["C"]["cost_note"])
        check("子件缺成本写明子件", "子件缺成本" in mby["E"]["cost_note"] and "F" in mby["E"]["cost_note"] and "未设置供应商" in mby["F"]["cost_note"])
        check("组合明细为空写明原因", "组合明细为空" in mby["G"]["cost_note"])
        check("组合明细请求异常写明原因", "detail boom" in mby["H"]["cost_note"])
        eq("未回填统一标记成本来源", set(mby[k]["cost_source"] for k in ("A", "C", "D", "E", "F", "G", "H")), {"未取到成本价"})
        eq("未回填报告计数", (mreport["blanks"], mreport["filled"], mreport["unresolved"]), (7, 0, 7))

        eq("成本来源字段中文标签", fields_mod.FIELD_LABELS.get("cost_source"), "成本来源")
        eq("成本说明字段中文标签", fields_mod.FIELD_LABELS.get("cost_note"), "成本说明")
        list_url = "https://apiweb.erp321.com/webapi/ItemApi/ItemSku/GetPageListV2?__from=web_component&owner_co_id=13126044&authorize_co_id=13126044&extra=drop"
        durl = web_costs._costs_detail_url(list_url, web_costs.COSTS_COMBINE_PATH)
        eq("详情 URL 继承 owner/authorize 并换到详情域名", durl, "https://api.erp321.com/erp/webapi/ItemApi/CombineSku/GetEditOrCreateCombineSku?owner_co_id=13126044&authorize_co_id=13126044")
        missing_owner_error = ""
        try:
            web_costs._costs_detail_url("https://apiweb.erp321.com/webapi/ItemApi/ItemSku/GetPageListV2", "p")
        except Exception as exc:
            missing_owner_error = str(exc)
        check("详情 URL 缺 owner 参数时明确报错", "owner_co_id" in missing_owner_error)
        env = web_costs._costs_envelope({"ip": "10.0.0.1", "uid": "23934085", "coid": "13126044", "data": {}}, "BASE-2")
        eq("详情请求信封取自列表接口 ip/uid/coid", env, {"ip": "10.0.0.1", "uid": "23934085", "coid": "13126044", "data": "BASE-2"})

        cb_calls = []
        def _fake_call_low(page, url, body):
            cb_calls.append((url, body))
            if "GetEditOrCreateCombineSku" in url:
                return {"code": 0, "data": {"combineSkus": [{"src_sku_id": "BASE", "qty": 2, "per_unit": 1.0}]}}
            if "GetSupplierSkuPirce" in url:
                return {"code": 0, "data": [{"skuId": "DROP", "costPrice": 2.75}, {"skuId": "OTHER", "costPrice": 99}]}
            raise AssertionError("unexpected URL " + url)
        orig_low_call = web_costs._costs_call
        web_costs._costs_call = _fake_call_low
        try:
            gc, gs = web_costs._costs_fill_callbacks(object(), list_url, {"ip": "10.0.0.1", "uid": "23934085", "coid": "13126044"})
            eq("组合详情回调返回可解析组合明细", cf.combine_components(gc("BASE-2")), [{"src_sku_id": "BASE", "qty": 2.0, "per_unit": 1.0}])
            eq("供应商报价回调按 skuId 取 costPrice", gs("DROP", "35814942"), 2.75)
            eq("供应商报价回调无匹配 sku 时返回空", gs("DROP-2", 35814942), None)
        finally:
            web_costs._costs_call = orig_low_call
        check("详情回调信封带 ip/uid/coid 与业务 data", len(cb_calls) == 3 and cb_calls[0][1].get("data") == "BASE-2" and cb_calls[0][1].get("coid") == "13126044" and cb_calls[1][1].get("data") == {"supplierId": 35814942, "skuIds": ["DROP"]})
        check("供应商报价回调 URL 正确", len(cb_calls) > 1 and cb_calls[1][0].startswith("https://api.erp321.com/erp/webapi/ItemApi/SupplierSku/GetSupplierSkuPirce?owner_co_id=13126044&authorize_co_id=13126044"))

        full_hint_url = hint_url + "?owner_co_id=13126044&authorize_co_id=13126044"
        class _FillPageStub(object):
            url = web_costs.GOODS_URL
            def __init__(self):
                self.handlers = []
            def on(self, event, cb):
                self.handlers.append(cb)
            def goto(self, url, **kw):
                body = {"ip": "10.0.0.1", "uid": "23934085", "coid": "13126044", "page": {"currentPage": 1, "pageSize": 50, "pageAction": 2}, "data": {}}
                req = type("Req", (), {"method": "POST", "post_data": json.dumps(body)})()
                resp = type("Resp", (), {"url": full_hint_url, "request": req})()
                for cb in self.handlers:
                    cb(resp)
            def wait_for_timeout(self, ms):
                return None
        class _FillSessionStub(object):
            timeout_ms = 5000
            def __init__(self, *a, **k):
                self._p = _FillPageStub()
            def __enter__(self):
                return self
            def __exit__(self, *a):
                return False
            def page(self):
                return self._p
        fill_calls = []
        def _fake_costs_call(page, url, body):
            fill_calls.append((url, body))
            if "GetPageListV2" in url:
                act = (body.get("page") or {}).get("pageAction")
                if act == 2:
                    return {"page": {"currentPage": 1, "pageSize": 50, "count": 4, "pages": 1}, "data": []}
                return {"page": {"currentPage": 1, "pageSize": 50, "count": 4, "pages": 1}, "data": [
                    {"sku_id": "BASE", "i_id": "I-BASE", "name": "基础", "sku_type": "normal", "cost_price": 4.2},
                    {"sku_id": "BASE-2", "i_id": "I-BASE-2", "name": "组合三个", "sku_type": "combine", "cost_price": None},
                    {"sku_id": "DROP", "i_id": "I-DROP", "name": "代发", "sku_type": "normal", "cost_price": None, "supplier_id": 35814942, "supplier_name": "三步马"},
                    {"sku_id": "DD", "i_id": "I-DD", "name": "无源", "sku_type": "normal", "cost_price": None},
                ]}
            if "GetEditOrCreateCombineSku" in url:
                return {"code": 0, "data": {"combineSkus": [{"src_sku_id": "BASE", "qty": 3, "per_unit": 1.0}]}}
            if "GetSupplierSkuPirce" in url:
                return {"code": 0, "data": [{"skuId": "DROP", "costPrice": 2.66}]}
            raise AssertionError("unexpected URL: " + url)
        args_f = type("Args", (), {})()
        args_f.max_pages = 5
        args_f.max_rows = 0
        args_f.show = False
        args_f.channel = "chrome"
        args_f.profile_dir = ""
        args_f.dry_run = False
        args_f.name_by_time = None
        seen_f = {}
        logs_f = []
        orig_f = (web_costs.Session, web_costs._costs_call, web_costs.export_rows, web_costs.print_summary, web_costs.log)
        web_costs.Session = _FillSessionStub
        web_costs._costs_call = _fake_costs_call
        web_costs.export_rows = lambda result, cfg, args, name, **kw: seen_f.update(result=result, name=name, fixed=kw.get("fixed_filename")) or [Path("cost.xlsx")]
        web_costs.print_summary = lambda result, paths: seen_f.update(paths=paths)
        web_costs.log = lambda message: logs_f.append(str(message))
        try:
            rc_f = web_costs.cmd_costs(args_f, jw.WebConfig(None))
        except Exception as exc:
            rc_f = -1
            seen_f["error"] = repr(exc)
        finally:
            web_costs.Session, web_costs._costs_call, web_costs.export_rows, web_costs.print_summary, web_costs.log = orig_f
        eq("cmd_costs 空成本回填端到端成功", rc_f, 0, str(seen_f.get("error", "")))
        fres = seen_f.get("result") or {}
        frows = {r.get("sku_id"): r for r in fres.get("rows") or []}
        eq("空成本端到端: 组合按明细计算回填", (frows.get("BASE-2", {}).get("cost_price"), frows.get("BASE-2", {}).get("cost_source")), (12.6, "组合明细计算"))
        eq("空成本端到端: 代发普通商品按供应商报价回填", (frows.get("DROP", {}).get("cost_price"), frows.get("DROP", {}).get("cost_source")), (2.66, "供应商报价"))
        check("空成本端到端: 原始成本保留并标 ERP 成本价", frows.get("BASE", {}).get("cost_price") == 4.2 and frows.get("BASE", {}).get("cost_source") == "ERP成本价")
        check("空成本端到端: 无来源的空成本保持空白并写说明", cf.cost_number(frows.get("DD", {}).get("cost_price")) is None and frows.get("DD", {}).get("cost_source") == "未取到成本价" and "未设置供应商" in frows.get("DD", {}).get("cost_note", ""))
        fsum = fres.get("cost_fill") or {}
        eq("空成本端到端: 成本价回填报告", (fsum.get("blanks"), fsum.get("filled"), fsum.get("unresolved")), (3, 2, 1))
        check("空成本端到端: 日志列出回填与仍缺明细", any("空置 3 条" in s and "已自动回填 2 条" in s for s in logs_f) and any("已回填 BASE-2" in s for s in logs_f) and any("仍缺 DD" in s for s in logs_f))
        detail_calls = [c for c in fill_calls if "GetEditOrCreateCombineSku" in c[0] or "GetSupplierSkuPirce" in c[0]]
        eq("空成本端到端: 只对空成本查 1 次组合 + 1 次供应商", len(detail_calls), 2)
        check("空成本端到端: 明细查询继承列表接口 owner/authorize", all("owner_co_id=13126044" in c[0] and "authorize_co_id=13126044" in c[0] for c in detail_calls))
        check("空成本端到端: 供应商 ID 在 clean 之前从列表原始行留存", any("GetSupplierSkuPirce" in c[0] and c[1].get("data", {}).get("supplierId") == 35814942 and c[1].get("data", {}).get("skuIds") == ["DROP"] for c in detail_calls))
        check("导出数据集名仍为 商品成本价", seen_f.get("name") == "商品成本价")
        eq("空成本回填后仍固定导出 商品成本价.xlsx", seen_f.get("fixed"), "商品成本价.xlsx")

        print("\n[30] 成本表固定文件名: 每次抓取覆盖替换, 读取只认该文件")
        from jushuitan.web import scraper as web_scraper_mod
        from jushuitan.common import COST_FILENAME, COST_STEM
        status30, body30 = get("/")
        pure_html = body30.decode("utf-8")
        status30b, body30b = get("/app.js")
        pure_js = body30b.decode("utf-8")
        eq("成本表固定文件名", COST_FILENAME, "商品成本价.xlsx")
        check("日报页面自动读取固定成本提示, 无手选成本下拉", 'id="report-cost-note"' in pure_html and 'id="report-cost"' not in pure_html)
        check("日报脚本不再发送 cost_source / 不再猜最新成本表", "cost_source" not in pure_js and "guesses" not in pure_js and "商品成本价.xlsx" in pure_js)
        fixed_dir = tmp / "fixed_cost_data"
        fixed_dir.mkdir()
        ex_args = type("ExportArgs", (), {})()
        ex_args.out_dir = str(fixed_dir)
        ex_args.format = "xlsx"
        ex_args.cn_headers = True
        ex_args.name_by_time = True
        ex_cfg = jw.WebConfig(None)

        def _fixed_rows(value):
            return [{"sku_id": "SKU-1", "i_id": "I-1", "name": "苹果", "sku_type": "普通商品",
                     "cost_price": value, "cost_source": "ERP成本价"}]

        paths1 = web_scraper_mod.export_rows({"rows": _fixed_rows(5.25)}, ex_cfg, ex_args, COST_STEM,
                                                        fixed_filename=COST_FILENAME)
        fixed_path = fixed_dir / COST_FILENAME
        eq("固定导出只产出 商品成本价.xlsx(不带时间)", [x.name for x in paths1], ["商品成本价.xlsx"])
        check("固定成本表已生成且没有 _2 或日期副本", fixed_path.is_file() and len(list(fixed_dir.glob("商品成本价*.xlsx"))) == 1,
              str([x.name for x in fixed_dir.iterdir()]))
        from openpyxl import load_workbook as _load_wb30
        wb1 = _load_wb30(str(fixed_path), read_only=True, data_only=True)
        vals1 = list(wb1.active.iter_rows(values_only=True)); wb1.close()
        eq("固定成本表内容为首次抓取 5.25", vals1[1][list(vals1[0]).index("成本价")], 5.25)

        legacy_cost = fixed_dir / "商品成本价_2026-12-16_10-00-00.xlsx"
        user_cost = fixed_dir / "商品成本价_自定义.xlsx"
        write_xlsx(legacy_cost, [{"商品编码": "OLD", "成本价": 99.0}])
        write_xlsx(user_cost, [{"商品编码": "KEEP", "成本价": 1.0}])
        time.sleep(0.02)
        paths2 = web_scraper_mod.export_rows({"rows": _fixed_rows(6.25)}, ex_cfg, ex_args, COST_STEM,
                                                        fixed_filename=COST_FILENAME)
        eq("再次抓取仍写同一个固定文件", [str(x) for x in paths2], [str(fixed_path)])
        check("再次抓取直接覆盖旧版本, 不产生 _2 文件", not (fixed_dir / "商品成本价_2.xlsx").exists() and len(list(fixed_dir.glob("商品成本价_2026*.xlsx"))) == 0)
        check("旧版按日期命名的成本表被自动清理", not legacy_cost.exists())
        check("只清理旧抓取器生成的文件名, 不误删用户其它文件", user_cost.exists())
        wb2 = _load_wb30(str(fixed_path), read_only=True, data_only=True)
        vals2 = list(wb2.active.iter_rows(values_only=True)); wb2.close()
        eq("覆盖后固定成本表内容为新值 6.25", vals2[1][list(vals2[0]).index("成本价")], 6.25)

        orig_write_xlsx = web_scraper_mod.write_xlsx
        def _boom_write_xlsx(*a, **k):
            raise RuntimeError("disk full boom")
        web_scraper_mod.write_xlsx = _boom_write_xlsx
        failed_atomic = False
        try:
            web_scraper_mod.export_rows({"rows": _fixed_rows(9.99)}, ex_cfg, ex_args, COST_STEM,
                                        fixed_filename=COST_FILENAME)
        except RuntimeError:
            failed_atomic = True
        finally:
            web_scraper_mod.write_xlsx = orig_write_xlsx
        check("写入失败会抛错", failed_atomic)
        wb3 = _load_wb30(str(fixed_path), read_only=True, data_only=True)
        vals3 = list(wb3.active.iter_rows(values_only=True)); wb3.close()
        eq("写入失败不会损坏原成本表(仍是 6.25)", vals3[1][list(vals3[0]).index("成本价")], 6.25)
        check("写入失败不残留临时文件", not [x for x in fixed_dir.iterdir() if x.name.startswith(".商品成本价.")])

        saved_dirs30 = app.DATA_DIRS
        saved_sig30 = dict(app._STORE._cost_cache)
        try:
            app.DATA_DIRS = [fixed_dir]
            app.SOURCE_CACHE["ts"] = 0
            app.DATA_CACHE.clear()
            app._STORE._cost_cache = {"sig": None, "lookup": None, "sources": []}
            lookup1 = app._STORE.cost_lookup()
            by1 = ((lookup1 or {}).get("by_sku") or {}).get("SKU-1")
            eq("看板读取固定成本表成本价 6.25", by1, 6.25)
            eq("成本索引来源只有固定文件", app._STORE._cost_cache.get("sources"), [COST_FILENAME])
            stale_cost = fixed_dir / "商品成本价_2026-12-15_10-00-00.xlsx"
            write_xlsx(stale_cost, [{"商品编码": "SKU-1", "成本价": 99.0}])
            other_cost = fixed_dir / "商品成本_其它.xlsx"
            write_xlsx(other_cost, [{"商品编码": "SKU-1", "成本价": 88.0}])
            lookup_stale = app._STORE.cost_lookup()
            by_stale = ((lookup_stale or {}).get("by_sku") or {}).get("SKU-1")
            eq("旧日期成本表/其它含成本字样的表不会被读取", by_stale, 6.25)
            time.sleep(0.02)
            web_scraper_mod.export_rows({"rows": _fixed_rows(7.25)}, ex_cfg, ex_args, COST_STEM,
                                        fixed_filename=COST_FILENAME)
            lookup2 = app._STORE.cost_lookup()
            by2 = ((lookup2 or {}).get("by_sku") or {}).get("SKU-1")
            eq("同名成本表被覆盖后缓存自动重读新值 7.25", by2, 7.25)
            eq("覆盖后成本索引来源仍是唯一固定文件", app._STORE._cost_cache.get("sources"), [COST_FILENAME])
            check("覆盖后旧日期成本表也被清理", not stale_cost.exists())
        finally:
            app.DATA_DIRS = saved_dirs30
            app.SOURCE_CACHE["ts"] = 0
            app.DATA_CACHE.clear()
            app._STORE._cost_cache = saved_sig30

        daily_src = importlib.import_module("jushuitan.report.daily")
        cli_dir = tmp / "fixed_cli_data"
        cli_dir.mkdir()
        write_xlsx(cli_dir / "orders.xlsx", [{"订单号": "X1", "店铺名称": "A店", "状态": "Sent",
                                                   "订单日期": "2026-12-20 10:00:00", "商品编码": "SKU-1",
                                                   "商品名称": "苹果", "数量": 1, "单价": 10, "金额": 10}])
        cli_args = type("CliExport", (), {})()
        cli_args.out_dir = str(cli_dir); cli_args.format = "xlsx"; cli_args.cn_headers = True; cli_args.name_by_time = True
        web_scraper_mod.export_rows({"rows": _fixed_rows(6.25)}, ex_cfg, cli_args, COST_STEM, fixed_filename=COST_FILENAME)
        rc_daily = daily_src.main(["--input", str(cli_dir / "orders.xlsx"), "--date", "2026-12-20",
                                   "--out-dir", str(cli_dir)])
        eq("销售日报命令行成功", rc_daily, 0)
        daily_reports = sorted(cli_dir.glob("销售日报_2026-12-20*.xlsx"))
        check("销售日报命令行已生成文件", bool(daily_reports), str([x.name for x in cli_dir.iterdir()]))
        if daily_reports:
            rwb = _load_wb30(str(daily_reports[-1]), read_only=True, data_only=True)
            rws = rwb["商品明细"]
            rvals = list(rws.iter_rows(values_only=True))
            rwb.close()
            cost_col = list(rvals[0]).index("单商品成本价")
            eq("销售日报命令行默认自动读到固定成本表 6.25", rvals[1][cost_col], 6.25)

    finally:
        app.DATA_CACHE.clear()
        shutil.rmtree(str(tmp), ignore_errors=True)

    print("\n" + "=" * 52)
    print("通过 {} 项, 失败 {} 项".format(PASS, FAIL))
    if ERRORS:
        print("失败明细:")
        for item in ERRORS:
            print("  - " + item)
    return 0 if FAIL == 0 else 1


if __name__ == "__main__":
    sys.exit(main())