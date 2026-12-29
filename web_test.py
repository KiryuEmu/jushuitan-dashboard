#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""web_test.py —— jst_web.py 的离线自测(不需要真实账号)。

做法: 起一个"会讲真话"的模拟 ERP 服务端(fake_erp.py), 用真实的 Chrome 走一遍
登录 → 录制 → 翻页抓取 → 导出的完整流程, 再把结果和服务端标准答案逐项比对。

    python web_test.py          # 跑全部检查
    python web_test.py -v       # 显示每个浏览器动作的细节
"""
from __future__ import annotations

import json
import re
import shutil
import socket
import sys
import tempfile
import threading
import time
from pathlib import Path
from typing import Any, Dict, List

HERE = Path(__file__).resolve().parent
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))

import fake_erp  # noqa: E402
import jst_web  # noqa: E402
from jst_web import NetRecorder, Session, WebConfig, WebError, WebScraper, build_profile  # noqa: E402

if not sys.stdout.isatty():
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
        sys.stderr.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass

VERBOSE = False
RESULTS: List[Dict[str, Any]] = []


def log(msg: str, level: str = "INFO") -> None:
    ts = time.strftime("%H:%M:%S")
    print("[{}] {:<5} {}".format(ts, level, msg), flush=True)


def check(name: str, ok: bool, detail: str = "") -> bool:
    RESULTS.append({"name": name, "ok": ok, "detail": detail})
    print("  [{}] {}{}".format("PASS" if ok else "FAIL", name, ("  " + detail) if detail else ""), flush=True)
    return ok


def _tail(proc, n: int = 160) -> str:
    text = (proc.stdout or proc.stderr or "").replace(chr(10), " ")
    return text[-n:]


def free_port() -> int:
    sock = socket.socket()
    sock.bind(("127.0.0.1", 0))
    port = sock.getsockname()[1]
    sock.close()
    return port


def truth(base: str, ctx) -> List[Dict[str, Any]]:
    resp = ctx.request.fetch(base + "/api/_truth?token=" + fake_erp.TRUTH_TOKEN)
    return json.loads(resp.text())["rows"]


def main() -> int:
    global VERBOSE
    VERBOSE = "-v" in sys.argv

    if jst_web.sync_playwright is None:
        print("没有 playwright, 先执行: python -m pip install playwright")
        return 2

    port = free_port()
    base = "http://127.0.0.1:%d" % port
    server = fake_erp.serve(port)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()

    tmp = Path(tempfile.mkdtemp(prefix="jst_web_test_"))
    # 隔离测试环境: 登录态目录 / profile 目录 / 输出目录
    jst_web.PROFILES_DIR = tmp / "profiles"
    jst_web.DEFAULT_PROFILE_DIR = tmp / "chrome"
    jst_web.PROFILES_DIR.mkdir(parents=True, exist_ok=True)
    out_dir = tmp / "out"

    log("模拟 ERP 已启动: {}".format(base))
    log("临时目录: {}".format(tmp))
    cfg = WebConfig(None)

    try:
        with Session(cfg, headless=True, channel="chrome") as session:
            ctx = session.context
            page = session.page()

            # ---------------- 1) 登录 ----------------
            log("1) 登录")
            page.goto(base + "/login", wait_until="domcontentloaded")
            page.fill("#username", "demo")
            page.fill("#password", "demo123")
            page.click("#submit")
            try:
                page.wait_for_url("**/app/orders", timeout=15000)
                logged = True
            except Exception:
                logged = False
            check("登录后进入业务页", logged and "/app/orders" in page.url, page.url)
            check("会话 Cookie 已下发", any("erpsid" in c.get("name", "") for c in ctx.cookies()))

            # 未登录时访问业务页应被踢回登录页
            probe = ctx.new_page()
            ctx.clear_cookies()
            probe.goto(base + "/app/orders", wait_until="domcontentloaded")
            check("未登录访问业务页会跳登录", "/login" in probe.url, probe.url)
            probe.close()

            # 重新登录(清 Cookie 后)
            page = session.page()
            page.goto(base + "/login", wait_until="domcontentloaded")
            page.fill("#username", "demo")
            page.fill("#password", "demo123")
            page.click("#submit")
            page.wait_for_url("**/app/orders", timeout=15000)

            # ---------------- 2) 录制 ----------------
            log("2) 录制接口")
            recorder = NetRecorder(page)
            page.goto(base + "/app/orders", wait_until="domcontentloaded")
            page.wait_for_function("document.getElementById('pinfo').innerText.indexOf('共') >= 0", timeout=15000)
            page.wait_for_timeout(400)
            choice = recorder.best()
            check("录到了 JSON 列表请求", choice is not None,
                  (choice["entry"]["url"] if choice else "没抓到"))
            if not choice:
                return 2
            profile = build_profile("orders", choice, base + "/app/orders")
            check("识别出列表字段路径", profile["list_path"] == "data.rows", profile["list_path"])
            check("识别出总数路径", profile["total_path"] == "data.total", str(profile["total_path"]))
            check("识别出分页方式", profile["paging"]["style"] == "body" and profile["paging"]["page_field"],
                  json.dumps(profile["paging"], ensure_ascii=False))
            check("识别出分页字段=page_index", profile["paging"]["page_field"] == "page_index",
                  str(profile["paging"]["page_field"]))
            check("自动选出 o_id 作去重键", "o_id" in (profile["dedupe_keys"] or []),
                  str(profile["dedupe_keys"]))

            scraper = WebScraper(session)
            expected = truth(base, ctx)
            check("标准答案条数=1205", len(expected) == 1205, str(len(expected)))
            expected_sum = round(sum(float(o["pay_amount"]) for o in expected), 2)

            # ---------------- 3) 单页/翻页 ----------------
            log("3) 翻页抓取")
            payload = scraper.fetch_page(profile, 1)
            page1 = scraper.extract_rows(profile, payload)
            check("第 1 页 50 条", len(page1) == 50, str(len(page1)))
            payload3 = scraper.fetch_page(profile, 3)
            page3 = scraper.extract_rows(profile, payload3)
            ids1 = [r["o_id"] for r in page1]
            ids3 = [r["o_id"] for r in page3]
            check("第 3 页与第 1 页不重复", not (set(ids1) & set(ids3)))

            result = scraper.pull(profile, max_pages=100, page_size=50)
            got = result["rows"]
            check("50 条/页 共 1205 条", len(got) == 1205, str(len(got)))
            check("o_id 无重复", len(got) == len({r["o_id"] for r in got}))
            check("o_id 集合与标准答案一致", {r["o_id"] for r in got} == {r["o_id"] for r in expected})
            got_sum = round(sum(float(r["pay_amount"]) for r in got), 2)
            check("金额合计一致({})".format(expected_sum), got_sum == expected_sum, str(got_sum))
            check("停止原因=已抓满 total", result["stop_reason"] == "已抓满 total", result["stop_reason"])
            check("服务端 total 被识别", result["total"] == 1205, str(result["total"]))

            # 每页 7 条(非整页)也要抓全
            result7 = scraper.pull(profile, max_pages=400, page_size=7)
            check("7 条/页 仍为 1205 条", len(result7["rows"]) == 1205, str(len(result7["rows"])))
            check("两种页大小的 o_id 集合一致",
                  {r["o_id"] for r in result7["rows"]} == {r["o_id"] for r in got})

            # ---------------- 4) 筛选参数 ----------------
            log("4) 筛选参数")
            sent_expected = [o for o in expected if o["status"] == "Sent"]
            sent = scraper.pull(profile, max_pages=100, page_size=50, extra={"status": "Sent"})
            check("状态过滤 Sent 条数一致({})".format(len(sent_expected)),
                  len(sent["rows"]) == len(sent_expected), str(len(sent["rows"])))
            check("状态过滤后确实只剩 Sent",
                  all(o["status"] == "Sent" for o in sent["rows"]))

            shop_expected = [o for o in expected if o["shop_id"] == 102]
            shop = scraper.pull(profile, max_pages=100, page_size=50, extra={"shop_id": 102})
            check("店铺过滤 102 条数一致({})".format(len(shop_expected)),
                  len(shop["rows"]) == len(shop_expected), str(len(shop["rows"])))

            # ---------------- 5) 登录态失效 ----------------
            log("5) 登录态失效")
            ctx.clear_cookies()
            try:
                scraper.fetch_page(profile, 1)
                check("Cookie 失效时报错", False, "居然没报错")
            except WebError as exc:
                check("Cookie 失效时报错并提示重新登录", "login" in str(exc).lower() or "登录" in str(exc), str(exc)[:60])
            previous = ctx.cookies()
            action = None  # 恢复登录态: 重新登录一次
            page.goto(base + "/login", wait_until="domcontentloaded")
            page.fill("#username", "demo")
            page.fill("#password", "demo123")
            page.click("#submit")
            page.wait_for_url("**/app/orders", timeout=15000)
            check("重新登录后恢复抓取", len(scraper.extract_rows(profile, scraper.fetch_page(profile, 1))) == 50)

            # ---------------- 6) 增量: 新数据能抓到 ----------------
            log("6) 新增数据")
            before = len(got)
            ctx.request.fetch(base + "/api/_add?token=" + fake_erp.TRUTH_TOKEN + "&n=12")
            after = scraper.pull(profile, max_pages=100, page_size=50)
            check("新增 12 条后总数为 1217", len(after["rows"]) == 1205 + 12, str(len(after["rows"])))
            check("原有 {} 条一条不少".format(before),
                  {r["o_id"] for r in got} <= {r["o_id"] for r in after["rows"]})

            # ---------------- 7) 导出 ----------------
            log("7) 导出")
            import argparse
            args = argparse.Namespace(format="csv,xlsx,jsonl,sqlite", out_dir=str(out_dir),
                                      cn_headers=True, sqlite_file=str(out_dir / "jst_web.db"),
                                      dry_run=False)
            out_dir.mkdir(parents=True, exist_ok=True)
            paths = jst_web.export_rows({"rows": got}, cfg, args, "orders")
            names = {p.suffix for p in paths}
            check("导出了 4 种格式", names == {".csv", ".xlsx", ".jsonl", ".db"}, str(names))
            xlsx_path = next(p for p in paths if p.suffix == ".xlsx")
            check("文件名=抓取时间(到秒)",
                  re.fullmatch(r"\d{4}-\d{2}-\d{2}_\d{2}-\d{2}-\d{2}\.xlsx", xlsx_path.name) is not None,
                  xlsx_path.name)
            try:
                from openpyxl import load_workbook
                ws0 = load_workbook(str(xlsx_path)).worksheets[0]
                check("Excel 冻结首行", ws0.freeze_panes == "A2", str(ws0.freeze_panes))
                check("Excel 带自动筛选", (ws0.auto_filter.ref or "").startswith("A1:"), str(ws0.auto_filter.ref))
                check("Excel 中文表头", ws0["A1"].value == "内部订单号", str(ws0["A1"].value))
            except ImportError:
                log("  跳过 Excel 结构检查(没装 openpyxl)")
            probe = out_dir / "probe_2026-01-01_00-00-00.xlsx"
            probe.write_bytes(b"x")
            check("同一秒重名自动加 _2",
                  jst_web.unique_stem(out_dir, "probe_2026-01-01_00-00-00").endswith("_2"))
            csv_path = next(p for p in paths if p.suffix == ".csv")
            raw = csv_path.read_bytes()
            check("CSV 带 UTF-8 BOM", raw.startswith(b"\xef\xbb\xbf"))
            text = raw.decode("utf-8-sig")
            check("CSV 行数=1206(含表头)", text.count("\n") == 1206, str(text.count("\n")))
            check("CSV 有中文表头", "金额" in text.splitlines()[0] or "应收" in text.splitlines()[0],
                  text.splitlines()[0][:60])
            jsonl = next(p for p in paths if p.suffix == ".jsonl")
            lines = jsonl.read_text(encoding="utf-8").strip().splitlines()
            check("JSONL 1205 行", len(lines) == 1205, str(len(lines)))
            check("JSONL 保留嵌套 items", "items" in lines[0])
            import sqlite3
            conn = sqlite3.connect(str(out_dir / "jst_web.db"))
            try:
                count = conn.execute('SELECT COUNT(*) FROM "orders"').fetchone()[0]
                total = conn.execute('SELECT SUM(CAST("pay_amount" AS REAL)) FROM "orders"').fetchone()[0]
            finally:
                conn.close()
            check("SQLite 行数 1205", count == 1205, str(count))
            check("SQLite 金额合计一致", round(float(total), 2) == expected_sum, str(round(float(total), 2)))

            # ---------------- 8) 页面表格(兜底) ----------------
            log("8) DOM 表格抓取")
            expected_dom = 1205 + 12  # 第 6 步加过 12 条
            dom = scraper.dom_pull(base + "/app/orders", "#grid", "#next", max_pages=40, page_wait_ms=150)
            check("DOM 方式抓到 {} 行".format(expected_dom), len(dom["rows"]) == expected_dom, str(len(dom["rows"])))
            check("DOM 行含订单号列", any("SO2026" in str(v) for v in dom["rows"][0].values()))

            # ---------------- 9) 异常响应 ----------------
            log("9) 异常响应")
            resp = ctx.request.post(base + "/api/order/list", data="not a json",
                                    headers={"Content-Type": "application/json"})
            check("非法请求体返回 400", resp.status == 400, str(resp.status))

        # ---------------- 10) 命令行端到端 ----------------
        log("10) 命令行端到端(登录态目录 + 录制 + 抓取 + 导出)")
        import subprocess
        cli_chrome = tmp / "chrome_cli"
        with Session(cfg, headless=True, channel="chrome", profile_dir=cli_chrome) as s2:
            pg = s2.page()
            pg.goto(base + "/login", wait_until="domcontentloaded")
            pg.fill("#username", "demo")
            pg.fill("#password", "demo123")
            pg.click("#submit")
            pg.wait_for_url("**/app/orders", timeout=15000)
        time.sleep(1.0)
        py = sys.executable
        cli_root = ["--profiles-dir", str(tmp / "profiles_cli")]
        rec = subprocess.run([py, str(HERE / "jst_web.py")] + cli_root + [
            "record", "orders_cli", "--start-url", base + "/app/orders", "--seconds", "4",
            "--profile-dir", str(cli_chrome)], capture_output=True, text=True, encoding="utf-8", errors="replace")
        check("CLI record 退出码 0", rec.returncode == 0, _tail(rec))
        cli_profile = tmp / "profiles_cli" / "orders_cli.json"
        check("CLI 生成了 profile 文件", cli_profile.exists(), str(cli_profile.name))
        if cli_profile.exists():
            saved = json.loads(cli_profile.read_text(encoding="utf-8"))
            check("CLI 录到的接口字段正确", saved.get("list_path") == "data.rows", str(saved.get("list_path")))
        out_cli = tmp / "out_cli"
        pull = subprocess.run([py, str(HERE / "jst_web.py")] + cli_root + [
            "pull", "orders_cli", "--max-pages", "2", "--format", "csv",
            "--out-dir", str(out_cli), "--profile-dir", str(cli_chrome)],
            capture_output=True, text=True, encoding="utf-8", errors="replace")
        check("CLI pull 退出码 0", pull.returncode == 0, _tail(pull))
        csvs = sorted(out_cli.glob("*.csv"))
        check("CLI 导出了 CSV", len(csvs) == 1, str([c.name for c in csvs]))
        if csvs:
            check("CLI 文件名=抓取时间",
                  re.fullmatch(r"\d{4}-\d{2}-\d{2}_\d{2}-\d{2}-\d{2}\.csv", csvs[0].name) is not None,
                  csvs[0].name)
            lines = csvs[0].read_text(encoding="utf-8-sig").strip().splitlines()
            check("CLI 翻 2 页共 100 行数据", len(lines) == 101, str(len(lines)))
        listing = subprocess.run([py, str(HERE / "jst_web.py")] + cli_root + ["profiles"],
                                 capture_output=True, text=True, encoding="utf-8", errors="replace")
        check("CLI profiles 列出数据集", "orders_cli" in listing.stdout, listing.stdout.strip().splitlines()[-1] if listing.stdout.strip() else "")

    finally:
        try:
            server.shutdown()
        except Exception:
            pass
        shutil.rmtree(tmp, ignore_errors=True)

    passed = sum(1 for r in RESULTS if r["ok"])
    total = len(RESULTS)
    print()
    print("=" * 60)
    print("通过 {}/{}".format(passed, total))
    for r in RESULTS:
        if not r["ok"]:
            print("  FAIL: {}  {}".format(r["name"], r["detail"]))
    print("=" * 60)
    return 0 if passed == total else 2


if __name__ == "__main__":
    raise SystemExit(main())
