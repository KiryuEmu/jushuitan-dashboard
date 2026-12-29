#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""数据准确性自测: 内嵌模拟服务端 + 实际运行 jst.py, 检查抓取结果是否正确。

校验项(每一项都对着"已知标准答案"比对):
  1. 分页完整性   不同 page_size 得到的订单集合完全一致
  2. 时间范围     导出数据不越界, 且区间内的订单一条不少
  3. 去重         时间片重叠处不重复, o_id 唯一
  4. 边界值       正好落在时间片切分点上的订单只出现一次
  5. 金额/条数     JSONL / CSV / SQLite 三份导出与标准答案一致
  6. 状态过滤     只返回指定状态
  7. 时间类型切换 date_type=2 按订单日期取数, 与修改时间结果不同
  8. 店铺过滤     只返回指定店铺
  9. 增量抓取     断点续抓不漏不重, 新数据能带上
 10. 跨度限制     超过 7 天的单次查询被服务端拒绝且脚本不静默成功
 11. 中文表头     --cn-headers 输出中文表头, 编码为 UTF-8 BOM
 12. 行数上限     --max-rows 精确截断

用法:
    python accuracy_test.py            # 全部检查
    python accuracy_test.py -v         # 显示每一步命令行输出
"""

import json
import os
import random
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import threading
import urllib.parse
import urllib.request
from datetime import datetime, timedelta
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

HERE = os.path.dirname(os.path.abspath(__file__))
JST = os.path.join(HERE, "jst.py")
PARTNERID = "test_partnerid"
PARTNERKEY = "test_partnerkey"
TOKEN = "test_token_123456"
TMPFMT = "%Y-%m-%d %H:%M:%S"
VERBOSE = "-v" in sys.argv
MAX_SPAN = 7 * 24 * 3600
TEST_CFG = ""  # 由 main() 生成: 固定测试用配置, 不读用户改过的 config.ini

SINCE = datetime(2026, 11, 1, 0, 0, 0)
UNTIL = datetime(2026, 11, 29, 0, 0, 0)

ORDERS = []
LOCK = threading.Lock()
STATUSES = ["WaitPay", "WaitConfirm", "Sent", "Cancelled"]
SHOPS = [(101, "天猫旗舰店"), (102, "京东自营店"), (103, "抖音小店")]


for _s in (sys.stdout, sys.stderr):
    try:
        _s.reconfigure(encoding="utf-8")
    except (AttributeError, ValueError, OSError):
        pass


def pdt(text):
    return datetime.strptime(text, TMPFMT)


def fdt(dt):
    return dt.strftime(TMPFMT)


def make_order(idx, ts, status, shop_id, shop_name):
    items = []
    for k in range(1 + idx % 3):
        qty = 1 + (idx + k) % 3
        price = round(9.9 + (idx * 7 + k * 3) % 500 / 10.0, 2)
        items.append({
            "sku_id": "SKU-{:05d}-{}".format(idx, k),
            "i_id": "I-{:04d}".format(idx % 97),
            "name": "测试商品{}-{}".format(idx, k),
            "qty": qty,
            "price": price,
            "amount": round(qty * price, 2),
        })
    pay = round(sum(i["amount"] for i in items) + round((idx % 20) * 0.5, 2), 2)
    return {
        "o_id": 200000 + idx,
        "so_id": "SO{:06d}".format(idx),
        "shop_id": shop_id,
        "shop_name": shop_name,
        "status": status,
        "order_date": fdt(ts),
        # 修改时间通常晚于下单时间, 这里错开 0~59 小时, 让两种时间口径可区分
        "modified": fdt(ts + timedelta(hours=(idx * 7) % 60)),
        "send_date": fdt(ts + timedelta(hours=6 + idx % 40)),
        "pay_amount": pay,
        "freight": round((idx % 7) * 1.5, 2),
        "receiver_name": "客户{}".format(idx % 50),
        "receiver_mobile": "138{:08d}".format(idx),
        "receiver_state": "浙江省",
        "receiver_city": "杭州市",
        "receiver_address": "文一西路 {} 号".format(idx),
        "items": items,
    }


def build_dataset():
    rnd = random.Random(42)
    orders = []
    span = int((UNTIL - SINCE).total_seconds())
    for idx in range(1200):
        ts = SINCE + timedelta(seconds=rnd.randrange(1, span))
        shop_id, shop_name = SHOPS[idx % len(SHOPS)]
        orders.append(make_order(idx, ts, STATUSES[idx % len(STATUSES)], shop_id, shop_name))
    # 精确落在时间切片边界上的订单(7 天一片时会落在 11-08 / 11-15 / 11-22 / 11-29 / 11-01)
    for n, boundary in enumerate([SINCE, datetime(2026, 11, 8), datetime(2026, 11, 15),
                                  datetime(2026, 11, 22), UNTIL]):
        item = make_order(90000 + n, boundary, "Sent", 101, "天猫旗舰店")
        item["modified"] = fdt(boundary)
        orders.append(item)
    return orders


# ---------------------------------------------------------------------------
# 模拟服务端
# ---------------------------------------------------------------------------


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def _send(self, obj):
        data = json.dumps(obj, ensure_ascii=False).encode("utf-8")
        self.send_response(200)
        self.send_header("Content-Type", "application/json;charset=utf-8")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def _err(self, code, msg):
        return self._send({"code": code, "msg": msg, "issuccess": False})

    def do_POST(self):
        length = int(self.headers.get("Content-Length") or 0)
        raw = self.rfile.read(length) if length else b"{}"
        parsed = urllib.parse.urlparse(self.path)
        if parsed.path.endswith("/admin/add"):
            payload = json.loads(raw or b"{}")
            with LOCK:
                ORDERS.extend(payload.get("orders") or [])
            return self._send({"ok": True})

        query = urllib.parse.parse_qs(parsed.query)
        need = ("method", "partnerid", "token", "ts", "sign")
        if any(k not in query for k in need):
            return self._err(100, "缺少系统参数")
        method = query["method"][0]
        pid = query["partnerid"][0]
        token = query["token"][0]
        ts = query["ts"][0]
        sign = query["sign"][0]
        import hashlib
        expect = hashlib.md5((method + pid + "token" + token + "ts" + ts + PARTNERKEY).encode("utf-8")).hexdigest()
        if sign != expect:
            return self._err(101, "sign 校验失败")
        if pid != PARTNERID or token != TOKEN:
            return self._err(102, "partnerid 或 token 无效")
        try:
            body = json.loads(raw or b"{}")
        except ValueError:
            return self._err(103, "body 不是合法 JSON")

        if method == "shops.query":
            return self._send({"code": 0, "issuccess": True, "page_size": 100, "page_index": 1,
                               "data_count": len(SHOPS), "page_count": 1, "has_next": False,
                               "shops": [{"shop_id": s, "shop_name": n} for s, n in SHOPS]})

        if method == "jushuitan.order.list.query":
            return self._orders(body)

        return self._err(404, "模拟服务未实现该接口: " + method)

    def _orders(self, body):
        for key in ("start_time", "end_time"):
            if key not in body:
                return self._err(201, "缺少参数 " + key)
        try:
            begin, end = pdt(body["start_time"]), pdt(body["end_time"])
        except ValueError:
            return self._err(202, "时间格式错误")
        if (end - begin).total_seconds() > MAX_SPAN:
            return self._err(300, "单次查询时间跨度不能超过 7 天")
        date_type = int(body.get("date_type") or 0)
        field = {0: "modified", 2: "order_date", 3: "send_date"}.get(date_type)
        if field is None:
            return self._err(301, "date_type 不支持")
        with LOCK:
            rows = [o for o in ORDERS if begin <= pdt(o[field]) <= end]
        status = body.get("status")
        if status:
            rows = [o for o in rows if o["status"] == status]
        shop_id = body.get("shop_id")
        if shop_id:
            rows = [o for o in rows if int(o["shop_id"]) == int(shop_id)]
        rows.sort(key=lambda o: o["o_id"])
        size = min(int(body.get("page_size") or 30), 50)
        page = max(1, int(body.get("page_index") or 1))
        total = len(rows)
        page_count = (total + size - 1) // size
        chunk = rows[(page - 1) * size: page * size]
        return self._send({
            "code": 0, "issuccess": True,
            "page_size": size, "page_index": page,
            "data_count": total, "page_count": page_count,
            "has_next": page < page_count,
            "orders": chunk,
        })


# ---------------------------------------------------------------------------
# 工具
# ---------------------------------------------------------------------------


def truth(**kw):
    """按参数从内存数据集算标准答案。"""
    field = {0: "modified", 2: "order_date", 3: "send_date"}[kw.get("date_type", 0)]
    begin = kw["begin"]
    end = kw["end"]
    rows = [o for o in ORDERS if begin <= pdt(o[field]) <= end]
    if kw.get("status"):
        rows = [r for r in rows if r["status"] == kw["status"]]
    if kw.get("shop_id"):
        rows = [r for r in rows if int(r["shop_id"]) == int(kw["shop_id"])]
    return rows


class Checker(object):
    def __init__(self):
        self.items = []

    def check(self, name, ok, detail=""):
        self.items.append((name, bool(ok), detail))
        print("  [{}] {}{}".format("通过" if ok else "失败", name, ("  — " + detail) if detail else ""))
        return ok

    def done(self):
        bad = [i for i in self.items if not i[1]]
        print("\n" + "=" * 60)
        print("检查项 {} 个, 通过 {} 个, 失败 {} 个".format(
            len(self.items), len(self.items) - len(bad), len(bad)))
        for name, _, detail in bad:
            print("  失败: {}  {}".format(name, detail))
        return 0 if not bad else 1


def run_cli(args, out_dir, extra_env=None):
    env = dict(os.environ)
    env.update({"JST_PARTNERID": PARTNERID, "JST_PARTNERKEY": PARTNERKEY,
                "JST_TOKEN": TOKEN, "PYTHONIOENCODING": "utf-8"})
    if extra_env:
        env.update(extra_env)
    cmd = [sys.executable, JST] + args + ["--out-dir", out_dir]
    if TEST_CFG:
        cmd += ["--config", TEST_CFG]
    proc = subprocess.run(cmd, cwd=HERE, capture_output=True, text=True,
                          encoding="utf-8", errors="replace", env=env, timeout=600)
    if VERBOSE:
        print("    $ " + " ".join(cmd[1:]))
        for line in (proc.stdout or "").splitlines():
            print("      " + line)
        for line in (proc.stderr or "").splitlines():
            print("      ! " + line)
    return proc


def files_of(out_dir, pattern):
    return sorted(os.path.join(out_dir, f) for f in os.listdir(out_dir) if pattern in f)


def read_jsonl(path):
    with open(path, encoding="utf-8") as fh:
        return [json.loads(line) for line in fh if line.strip()]


def read_csv(path):
    import csv
    with open(path, encoding="utf-8-sig", newline="") as fh:
        return list(csv.DictReader(fh))


def make_test_config(root):
    """测试专用配置: 英文表头 + jsonl, 不受用户 config.ini 改动影响。"""
    path = os.path.join(root, "accuracy_config.ini")
    with open(path, "w", encoding="utf-8") as fh:
        fh.write("[output]\ncn_headers = no\nformat = jsonl\n\n[pull]\npage_size = 50\n")
    return path


def main():
    global ORDERS, TEST_CFG
    ORDERS = build_dataset()
    boundary_ids = {o["o_id"] for o in ORDERS if o["o_id"] >= 290000}
    standard = truth(begin=SINCE, end=UNTIL, date_type=0)

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    port = server.server_address[1]
    base_url = "http://127.0.0.1:{}/api/open/query.aspx".format(port)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    print("模拟服务端: {}  |  数据集: {} 条订单 ({} ~ {})".format(
        base_url, len(ORDERS), fdt(SINCE), fdt(UNTIL)))
    print("标准答案: 该区间共 {} 条订单\n".format(len(standard)))

    root = tempfile.mkdtemp(prefix="jst_accuracy_", dir=HERE)
    TEST_CFG = make_test_config(root)
    ck = Checker()
    common = ["--since", fdt(SINCE), "--until", fdt(UNTIL)]
    try:
        # --- 1/2/3/4/5: 分页、范围、去重、边界、多格式一致性 -----------------
        print("[1] 分页完整性 + 时间范围 + 去重 + 导出一致性")
        d1 = os.path.join(root, "p7")
        p7 = run_cli(["pull", "orders", "--page-size", "7", "--format", "jsonl,csv,sqlite",
                      "--base-url", base_url] + common, d1)
        rows7 = read_jsonl(files_of(d1, ".jsonl")[0]) if files_of(d1, ".jsonl") else []
        ids7 = [r["o_id"] for r in rows7]
        ck.check("小分页(7条/页)抓全", len(rows7) == len(standard),
                 "抓到 {} 条, 期望 {} 条".format(len(rows7), len(standard)))
        ck.check("o_id 无重复", len(set(ids7)) == len(ids7),
                 "{} 条 / {} 个 id".format(len(ids7), len(set(ids7))))
        ck.check("与标准答案集合完全一致", set(ids7) == {o["o_id"] for o in standard})
        in_range = all(SINCE <= pdt(r["modified"]) <= UNTIL for r in rows7)
        ck.check("没有越界数据", in_range)
        dup_boundary = [i for i in boundary_ids if ids7.count(i) != 1]
        ck.check("时间片边界数据只出现一次", not dup_boundary,
                 "异常 {}".format(dup_boundary) if dup_boundary else "{} 条边界记录各 1 次".format(len(boundary_ids)))

        d2 = os.path.join(root, "p50")
        run_cli(["pull", "orders", "--page-size", "50", "--format", "jsonl",
                 "--base-url", base_url] + common, d2)
        rows50 = read_jsonl(files_of(d2, ".jsonl")[0]) if files_of(d2, ".jsonl") else []
        ck.check("不同分页大小结果一致", set(r["o_id"] for r in rows50) == set(ids7),
                 "50/页 {} 条 vs 7/页 {} 条".format(len(rows50), len(rows7)))

        expect_sum = round(sum(o["pay_amount"] for o in standard), 2)
        got_sum = round(sum(r["pay_amount"] for r in rows7), 2)
        ck.check("金额合计与标准答案一致", abs(got_sum - expect_sum) < 0.005,
                 "抓取 {:.2f} / 期望 {:.2f}".format(got_sum, expect_sum))

        csv_rows = read_csv(files_of(d1, ".csv")[0]) if files_of(d1, ".csv") else []
        ck.check("CSV 行数一致", len(csv_rows) == len(rows7),
                 "csv {} 行 / jsonl {} 行".format(len(csv_rows), len(rows7)))
        if csv_rows:
            csv_sum = round(sum(float(r["pay_amount"]) for r in csv_rows if r["pay_amount"]), 2)
            ck.check("CSV 金额合计一致", abs(csv_sum - expect_sum) < 0.005,
                     "{:.2f}".format(csv_sum))
            ck.check("CSV 嵌套明细完整保留",
                     all(r["items"] and r["items"].startswith("[") for r in csv_rows))

        db = os.path.join(d1, "jst.db")
        conn = sqlite3.connect(db)
        try:
            cur = conn.execute('SELECT COUNT(*), SUM(CAST(pay_amount AS REAL)) FROM "orders"')
            n_db, sum_db = cur.fetchone()
        finally:
            conn.close()
        ck.check("SQLite 行数一致", n_db == len(rows7), "{} 行".format(n_db))
        ck.check("SQLite 金额合计一致", abs(round(sum_db or 0, 2) - expect_sum) < 0.01,
                 "{:.2f}".format(sum_db or 0))

        # --- 6: 状态过滤 ---------------------------------------------------
        print("\n[2] 状态过滤")
        d3 = os.path.join(root, "status")
        run_cli(["pull", "orders", "--status", "Sent", "--format", "jsonl",
                 "--base-url", base_url] + common, d3)
        rows_sent = read_jsonl(files_of(d3, ".jsonl")[0]) if files_of(d3, ".jsonl") else []
        exp_sent = truth(begin=SINCE, end=UNTIL, status="Sent")
        ck.check("只返回 Sent 状态", all(r["status"] == "Sent" for r in rows_sent))
        ck.check("Sent 条数与标准答案一致", len(rows_sent) == len(exp_sent),
                 "{} vs {}".format(len(rows_sent), len(exp_sent)))

        # --- 7: 时间类型切换 -------------------------------------------------
        print("\n[3] 时间类型切换 (date_type)")
        # 用较窄的 7 天窗口, 两种时间口径才会有可观察的差异
        w_begin, w_end = datetime(2026, 11, 10), datetime(2026, 11, 17)
        d4a = os.path.join(root, "dt0w")
        run_cli(["pull", "orders", "--date-type", "0", "--format", "jsonl",
                 "--base-url", base_url, "--since", fdt(w_begin), "--until", fdt(w_end)], d4a)
        rows_dt0 = read_jsonl(files_of(d4a, ".jsonl")[0]) if files_of(d4a, ".jsonl") else []
        d4 = os.path.join(root, "dt2")
        run_cli(["pull", "orders", "--date-type", "2", "--format", "jsonl",
                 "--base-url", base_url, "--since", fdt(w_begin), "--until", fdt(w_end)], d4)
        rows_dt2 = read_jsonl(files_of(d4, ".jsonl")[0]) if files_of(d4, ".jsonl") else []
        exp_dt0 = truth(begin=w_begin, end=w_end, date_type=0)
        exp_dt2 = truth(begin=w_begin, end=w_end, date_type=2)
        ck.check("date_type=0 按修改时间取数正确",
                 set(r["o_id"] for r in rows_dt0) == {o["o_id"] for o in exp_dt0},
                 "{} 条".format(len(rows_dt0)))
        ck.check("date_type=2 按订单日期取数正确",
                 set(r["o_id"] for r in rows_dt2) == {o["o_id"] for o in exp_dt2},
                 "{} 条".format(len(rows_dt2)))
        ck.check("两种时间口径结果不同",
                 set(r["o_id"] for r in rows_dt0) != set(r["o_id"] for r in rows_dt2),
                 "修改时间 {} 条 / 订单日期 {} 条".format(len(rows_dt0), len(rows_dt2)))

        # --- 8: 店铺过滤 ----------------------------------------------------
        print("\n[4] 店铺过滤")
        d5 = os.path.join(root, "shop")
        run_cli(["pull", "orders", "--shop-id", "102", "--format", "jsonl",
                 "--base-url", base_url] + common, d5)
        rows_shop = read_jsonl(files_of(d5, ".jsonl")[0]) if files_of(d5, ".jsonl") else []
        exp_shop = truth(begin=SINCE, end=UNTIL, shop_id=102)
        ck.check("只返回店铺 102", all(int(r["shop_id"]) == 102 for r in rows_shop))
        ck.check("店铺过滤条数一致", len(rows_shop) == len(exp_shop),
                 "{} vs {}".format(len(rows_shop), len(exp_shop)))

        # --- 9: 增量抓取 ----------------------------------------------------
        print("\n[5] 增量抓取 (断点续抓)")
        d6 = os.path.join(root, "inc")
        run_cli(["pull", "orders", "--format", "jsonl", "--incremental",
                 "--base-url", base_url] + common, d6)
        state_path = os.path.join(d6, "state.json")
        with open(state_path, encoding="utf-8") as fh:
            last_end = pdt(json.load(fh)["orders"]["last_end"])
        ck.check("断点已记录", last_end == UNTIL, "last_end={}".format(fdt(last_end)))

        live = []
        now = datetime.now().replace(microsecond=0)
        for k in range(12):
            o = make_order(95000 + k, now - timedelta(seconds=60 - k), "Sent", 101, "天猫旗舰店")
            o["modified"] = fdt(now - timedelta(seconds=45 - k * 3))
            o["order_date"] = fdt(now - timedelta(seconds=45 - k * 3))
            live.append(o)
        req = urllib.request.Request(base_url.rsplit("/api/", 1)[0] + "/admin/add",
                                     data=json.dumps({"orders": live}).encode("utf-8"),
                                     headers={"Content-Type": "application/json"}, method="POST")
        urllib.request.urlopen(req, timeout=10).read()

        cutoff = datetime.now().replace(microsecond=0)
        d7 = os.path.join(root, "inc2")
        shutil.copytree(d6, d7)
        run_cli(["pull", "orders", "--format", "jsonl", "--incremental",
                 "--base-url", base_url], d7)
        inc_files = files_of(d7, ".jsonl")
        run2 = read_jsonl(max(inc_files, key=os.path.getmtime)) if inc_files else []
        start2 = last_end - timedelta(minutes=10)
        exp_inc = [o for o in ORDERS if start2 <= pdt(o["modified"]) <= cutoff]
        ids2 = [r["o_id"] for r in run2]
        ck.check("增量抓取无重复", len(set(ids2)) == len(ids2))
        ck.check("增量抓取不漏数据", set(ids2) == {o["o_id"] for o in exp_inc},
                 "抓到 {} 条, 期望 {} 条".format(len(ids2), len(exp_inc)))
        ck.check("新产生的 {} 条订单全部抓到".format(len(live)),
                 {o["o_id"] for o in live} <= set(ids2))
        with open(os.path.join(d7, "state.json"), encoding="utf-8") as fh:
            new_end = pdt(json.load(fh)["orders"]["last_end"])
        ck.check("断点已推进", new_end > last_end, "{} -> {}".format(fdt(last_end), fdt(new_end)))

        # --- 10: 跨度限制 ----------------------------------------------------
        print("\n[6] 单次跨度超限的处理")
        d8 = os.path.join(root, "span")
        proc = run_cli(["pull", "orders", "--window-days", "30", "--fail-fast",
                        "--format", "jsonl", "--base-url", base_url] + common, d8)
        ck.check("超 7 天被服务端拒绝时脚本报错", proc.returncode != 0,
                 "退出码 {}".format(proc.returncode))
        ck.check("错误信息可见", "时间跨度" in (proc.stderr + proc.stdout))
        ck.check("失败时不产出文件", not files_of(d8, ".jsonl"))

        # --- 11: 中文表头 ----------------------------------------------------
        print("\n[7] 中文表头")
        d9 = os.path.join(root, "cn")
        run_cli(["pull", "orders", "--format", "csv", "--cn-headers",
                 "--base-url", base_url] + common, d9)
        csv_path = files_of(d9, ".csv")[0]
        with open(csv_path, "rb") as fh:
            head = fh.read(3)
        with open(csv_path, encoding="utf-8-sig") as fh:
            header = fh.readline()
        ck.check("UTF-8 BOM", head == b"\xef\xbb\xbf")
        ck.check("表头已翻译成中文", "内部订单号" in header and "状态" in header)

        # --- 12: 行数上限 ----------------------------------------------------
        print("\n[8] 行数上限")
        d10 = os.path.join(root, "max")
        run_cli(["pull", "orders", "--max-rows", "5", "--format", "jsonl",
                 "--base-url", base_url] + common, d10)
        rows_max = read_jsonl(files_of(d10, ".jsonl")[0]) if files_of(d10, ".jsonl") else []
        ck.check("--max-rows 精确截断", len(rows_max) == 5, "{} 条".format(len(rows_max)))
    finally:
        server.shutdown()
        shutil.rmtree(root, ignore_errors=True)

    return ck.done()


if __name__ == "__main__":
    sys.exit(main())
