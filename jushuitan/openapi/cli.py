"""开放平台命令入口: init / selftest / endpoints / test / raw / pull。"""
from __future__ import annotations
import argparse
import json
import sys
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any, Dict, List, Optional

from ..common import VERSION, log, parse_dt, fmt_dt, truthy
from ..config import Config
from ..errors import JstApiError
from ..export import export_result, export_workbook, resolve_out_dir
from .client import JstClient, make_sign, md5_hex, pick_rows, unwrap_payload
from .endpoints import ENDPOINTS
from .service import State, pull_endpoint

def cmd_init(args: argparse.Namespace, cfg: Config) -> None:
    path = Path(args.config)
    if path.exists() and not args.force:
        raise SystemExit("{} 已存在, 如需覆盖请加 --force".format(path))
    fresh = Config(None)
    fresh.path = path
    fresh.cp["auth"]["partnerid"] = ""
    fresh.cp["auth"]["partnerkey"] = ""
    fresh.cp["auth"]["token"] = ""
    fresh.save()
    log("已生成配置文件: {}".format(path))
    print("\n下一步:")
    print("  1. 用文本编辑器打开 {}，填写 [auth] 下的 partnerid / partnerkey / token".format(path))
    print("  2. 运行: python jst.py test      验证凭证")
    print("  3. 运行: python jst.py pull orders --days 7   抓取订单")


def cmd_selftest(args: argparse.Namespace, cfg: Config) -> None:
    expected = "403697654caffbbfe21a841782b6af8f"
    got = make_sign("shops.query", "ywv5jGT8ge6Pvlq3FZSPol345asd",
                    "ywv5jGT8ge6Pvlq3FZSPol2323", "181ee8952a88f5a57db52587472c3798", "1608000837")
    print("官方示例签名: {}".format(expected))
    print("本脚本计算结果: {}".format(got))
    if got == expected:
        log("签名算法校验通过", "INFO")
    else:
        log("签名算法校验失败", "ERROR")
        sys.exit(1)


def cmd_endpoints(args: argparse.Namespace, cfg: Config) -> None:
    print("{:<12} {:<10} {:<34} {}".format("名称", "说明", "method", "时间参数"))
    print("-" * 90)
    for name, ep in ENDPOINTS.items():
        mode = {"start_end": "start_time/end_time", "modified": "modified_begin/end", "none": "-"}[ep["time_mode"]]
        print("{:<12} {:<10} {:<34} {}".format(name, ep["label"], ep["method"], mode))
    print("\n抓取示例: python jst.py pull orders --days 7 --format csv,xlsx")


def cmd_test(args: argparse.Namespace, cfg: Config) -> None:
    client = JstClient(cfg, dry_run=args.dry_run)
    client.check_credentials()
    log("调用 shops.query 验证凭证 ...")
    resp = client.call("shops.query", {"page_index": 1, "page_size": 5})
    payload = unwrap_payload(resp)
    rows, _ = pick_rows(payload, "shops")
    log("凭证有效, 返回 {} 个店铺".format(len(rows)))
    for shop in rows[:5]:
        print("  - {} {} ({})".format(shop.get("shop_id"), shop.get("shop_name"), shop.get("shop_site")))


def cmd_raw(args: argparse.Namespace, cfg: Config) -> None:
    client = JstClient(cfg, dry_run=args.dry_run)
    body = {}
    if args.body:
        try:
            body = json.loads(args.body)
        except ValueError:
            raise SystemExit("--body 必须是合法 JSON")
    resp = client.call(args.method, body)
    print(json.dumps(resp, ensure_ascii=False, indent=2)[:20000])


def cmd_pull(args: argparse.Namespace, cfg: Config) -> None:
    client = JstClient(cfg, dry_run=args.dry_run)
    client.check_credentials()
    out_dir = resolve_out_dir(getattr(args, "out_dir", ""), cfg)
    state = State(out_dir / "state.json")

    names = list(ENDPOINTS) if args.name == "all" else [args.name]
    merge = getattr(args, "merge", None)
    if merge is None:
        merge = len(names) > 1 and truthy(cfg.get("output", "merge_sheets"), True)
    results = []
    pending_merge: List[Dict[str, Any]] = []
    failed = 0
    for name in names:
        end = parse_dt(args.until) or datetime.now().replace(microsecond=0)
        start = parse_dt(args.since)
        if start is None and args.incremental:
            start = state.last_end(name)
            if start:
                start = start - timedelta(minutes=args.overlap_minutes)
                log("{} 增量抓取, 从断点 {} 继续".format(name, fmt_dt(start)))
        if start is None:
            start = end - timedelta(days=int(args.days or 7))
        if start >= end:
            log("{} 起始时间晚于结束时间, 跳过".format(name), "WARN")
            continue
        try:
            result = pull_endpoint(client, cfg, name, start, end, args, state)
        except JstApiError as exc:
            log("{} 抓取失败: {}".format(name, exc), "ERROR")
            failed += 1
            if args.fail_fast:
                raise
            continue
        if result["rows"]:
            if args.incremental:  # 只有增量抓取才需要断点文件, 普通导出不往输出目录塞 state.json
                state.update(name, end, len(result["rows"]))
            if merge:
                pending_merge.append(result)
            else:
                for f in export_result(result, cfg, args):
                    log("已输出: {}".format(f))
        results.append(result)

    if pending_merge:
        for f in export_workbook(pending_merge, cfg, args):
            log("已输出(合并 {} 个数据集): {}".format(len(pending_merge), f))

    print("\n===== 汇总 =====")
    total = 0
    for r in results:
        total += len(r["rows"])
        print("{:<12} {:<28} {:>8} 条".format(r["name"], r["method"], len(r["rows"])))
    print("合计 {} 条, 请求 {} 次, 输出目录 {}".format(total, client.calls, out_dir))
    if failed:
        raise JstApiError("{} 个数据集抓取失败".format(failed))

def build_parser() -> argparse.ArgumentParser:
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument("--config", default="config.ini", help="配置文件路径 (默认 config.ini)")
    common.add_argument("--out-dir", default=None, help="输出目录 (默认脚本目录下的 Daily IO)")
    common.add_argument("--format", default=None, help="导出格式: csv,xlsx,sqlite,jsonl 可组合")
    common.add_argument("--cn-headers", action="store_true", help="CSV/Excel 表头使用中文")
    common.add_argument("--verbose", "-v", action="store_true", help="输出详细日志")
    common.add_argument("--dry-run", action="store_true", help="只打印请求不真正发送")
    common.add_argument("--base-url", default=None, help="覆盖接口地址(正式/沙箱)")

    parser = argparse.ArgumentParser(
        prog="jst.py",
        description="聚水潭 ERP 数据抓取脚本 v{}".format(VERSION),
        epilog="示例: python jst.py pull orders --days 7 --format csv,xlsx",
    )
    parser.add_argument("--version", action="version", version="jst.py " + VERSION)
    sub = parser.add_subparsers(dest="command")

    p_init = sub.add_parser("init", parents=[common], help="生成配置文件")
    p_init.add_argument("--force", action="store_true", help="覆盖已存在的配置")
    p_init.set_defaults(func=cmd_init)

    p_self = sub.add_parser("selftest", parents=[common], help="校验签名算法")
    p_self.set_defaults(func=cmd_selftest)

    p_eps = sub.add_parser("endpoints", parents=[common], help="查看内置接口清单")
    p_eps.set_defaults(func=cmd_endpoints)

    p_test = sub.add_parser("test", parents=[common], help="验证凭证是否可用")
    p_test.set_defaults(func=cmd_test)

    p_raw = sub.add_parser("raw", parents=[common], help="调用任意接口并打印返回")
    p_raw.add_argument("--method", required=True, help="接口名, 如 shops.query")
    p_raw.add_argument("--body", default="{}", help="请求体 JSON 字符串")
    p_raw.set_defaults(func=cmd_raw)

    p_pull = sub.add_parser("pull", parents=[common], help="抓取数据并导出")
    p_pull.add_argument("name", choices=list(ENDPOINTS) + ["all"], help="要抓取的数据集")
    p_pull.add_argument("--since", default=None, help="开始时间, 如 '2024-05-01 00:00:00'")
    p_pull.add_argument("--until", default=None, help="结束时间, 默认当前时间")
    p_pull.add_argument("--days", type=int, default=None, help="未指定 --since 时, 抓最近 N 天 (默认 7)")
    p_pull.add_argument("--incremental", action="store_true", help="从上次断点继续")
    p_pull.add_argument("--overlap-minutes", type=int, default=10, help="增量抓取回溯分钟数, 防漏单")
    p_pull.add_argument("--date-type", type=int, default=None, help="时间类型: 0 修改时间 / 2 订单日期 等")
    p_pull.add_argument("--status", default=None, help="单据状态过滤, 如 Sent / Confirmed")
    p_pull.add_argument("--wms-co-id", type=int, default=None, help="分仓编号")
    p_pull.add_argument("--shop-id", type=int, default=None, help="店铺编号")
    p_pull.add_argument("--page-size", type=int, default=None, help="每页条数")
    p_pull.add_argument("--max-pages", type=int, default=None, help="每个时间片最多翻页数")
    p_pull.add_argument("--max-rows", type=int, default=0, help="最多抓取行数, 0 表示不限制")
    p_pull.add_argument("--window-days", type=int, default=None, help="时间切片天数, 默认 7")
    p_pull.add_argument("--explode", default=None, help="把嵌套明细展开成独立文件, 如 items")
    p_pull.add_argument("--extra", default=None, help="附加请求参数 JSON")
    p_pull.add_argument("--fail-fast", action="store_true", help="任一数据集失败即退出")
    p_pull.add_argument("--name-by-time", dest="name_by_time", action="store_true", default=None,
                        help="文件名只用抓取时间(精确到秒), 默认读配置 name_by_time")
    p_pull.add_argument("--keep-name", dest="name_by_time", action="store_false", default=None,
                        help="文件名带上数据集名(旧命名方式)")
    p_pull.add_argument("--merge", dest="merge", action="store_true", default=None,
                        help="多个数据集合并进一个 Excel(每个数据集一个 sheet)")
    p_pull.add_argument("--no-merge", dest="merge", action="store_false", default=None,
                        help="多个数据集分别导出")
    p_pull.set_defaults(func=cmd_pull)
    return parser


def main(argv: Optional[List[str]] = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    if not getattr(args, "func", None):
        parser.print_help()
        return 1
    cfg_path = Path(args.config)
    cfg = Config(cfg_path)
    if args.base_url:
        cfg.cp["api"]["base_url"] = args.base_url
    try:
        args.func(args, cfg)
    except KeyboardInterrupt:
        log("已中断", "WARN")
        return 130
    except JstApiError as exc:
        log(str(exc), "ERROR")
        return 2
    return 0
