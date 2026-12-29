#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""生成一套演示数据, 用来在没有任何账号的情况下先看看看板长什么样。

    python dashboard/make_demo.py                     # 写到 "demo data" 目录
    python dashboard/app.py --data-dir "demo data"    # 用演示数据启动看板

生成三个订单 Excel(互相有重叠, 用来演示"全部 Excel 合并"去重)和一个库存 SQLite。
"""
from __future__ import annotations

import argparse
import random
import sqlite3
import sys
from datetime import datetime, timedelta
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent

SHOPS = [("天猫旗舰店", 101), ("京东自营店", 102), ("抖音小店", 103), ("拼多多店铺", 104)]
STATUSES = ["Sent", "Sent", "Sent", "Delivering", "WaitConfirm", "Cancelled"]
PROVINCES = ["广东", "浙江", "江苏", "上海", "北京", "四川", "山东", "福建"]
SKUS = ["SKU-{:03d}".format(i) for i in range(1, 26)]
START = datetime(2026, 11, 1, 9, 0, 0)


def make_orders(count: int, seed: int, start_id: int, start: datetime):
    rng = random.Random(seed)
    rows = []
    for index in range(count):
        moment = start + timedelta(minutes=int(index * 47.5))
        shop_name, shop_id = SHOPS[index % len(SHOPS)]
        rows.append({
            "订单号": 880000 + start_id + index,
            "线上单号": "ON{}{:05d}".format(seed, index),
            "店铺": shop_name,
            "店铺编号": shop_id,
            "状态": STATUSES[index % len(STATUSES)],
            "订单日期": moment.strftime("%Y-%m-%d %H:%M:%S"),
            "应付金额": round(rng.uniform(39, 1899), 2),
            "数量": rng.randint(1, 6),
            "商品编码": SKUS[index % len(SKUS)],
            "收件人": "客户{:03d}".format(index % 120),
            "省": PROVINCES[index % len(PROVINCES)],
        })
    return rows


def write_xlsx(path: Path, rows):
    from openpyxl import Workbook
    wb = Workbook(write_only=True)
    ws = wb.create_sheet("订单")
    ws.freeze_panes = "A2"
    columns = list(rows[0].keys())
    ws.append(columns)
    for row in rows:
        ws.append([row[c] for c in columns])
    path.parent.mkdir(parents=True, exist_ok=True)
    wb.save(str(path))


def write_inventory(path: Path):
    rng = random.Random(99)
    rows = []
    for index, sku in enumerate(SKUS):
        for warehouse in ("华东仓", "华南仓"):
            rows.append((sku, warehouse, rng.randint(0, 320), rng.randint(0, 80),
                         (START + timedelta(days=index)).strftime("%Y-%m-%d %H:%M:%S")))
    conn = sqlite3.connect(str(path))
    try:
        conn.execute("DROP TABLE IF EXISTS inventory")
        conn.execute('CREATE TABLE inventory ("商品编码" TEXT, "仓库" TEXT, "可用数" TEXT, "锁定数" TEXT, "修改时间" TEXT)')
        conn.executemany("INSERT INTO inventory VALUES (?, ?, ?, ?, ?)", rows)
        conn.commit()
    finally:
        conn.close()
    return len(rows)


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="生成看板演示数据")
    parser.add_argument("--out", default=str(ROOT / "demo data"), help="输出目录")
    parser.add_argument("--days", type=int, default=42, help="覆盖天数")
    parser.add_argument("--orders", type=int, default=1200, help="订单总数")
    args = parser.parse_args(argv)

    if hasattr(sys.stdout, "reconfigure"):
        try:
            sys.stdout.reconfigure(encoding="utf-8")
        except Exception:
            pass
    try:
        from openpyxl import Workbook  # noqa: F401
    except ImportError:
        print("需要 openpyxl: python -m pip install openpyxl")
        return 2

    out_dir = Path(args.out)
    out_dir.mkdir(parents=True, exist_ok=True)

    per_file = max(1, args.orders // 3)
    all_written = []
    tail = []  # 上一个文件末尾 25 条, 放进下一个文件演示"跨文件重复"
    for week in range(3):
        start = START + timedelta(days=week * (args.days // 3))
        rows = make_orders(per_file, seed=100 + week, start_id=week * per_file, start=start)
        file_rows = tail + rows
        tail = rows[-25:]
        name = "orders_{}.xlsx".format(start.strftime("%Y-%m-%d"))
        write_xlsx(out_dir / name, file_rows)
        all_written.append(name)

    count = write_inventory(out_dir / "jst.db")
    print("演示数据已生成: {}".format(out_dir))
    print("  订单文件: {}".format(", ".join(all_written)))
    print("  库存 SQLite: jst.db ({} 条)".format(count))
    print("启动看板: python dashboard/app.py --data-dir \"{}\"".format(out_dir))
    return 0


if __name__ == "__main__":
    sys.exit(main())