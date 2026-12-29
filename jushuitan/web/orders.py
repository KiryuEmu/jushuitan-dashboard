"""内置一键抓订单列表(ERP 页面 jTable 分页接口, 不用录制)。"""
from __future__ import annotations
import argparse
import copy
import json
import os
import re
import sys
import threading
import time
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

from ..common import *  # noqa: F401,F403
from ..config import *  # noqa: F401,F403
from ..errors import WebError
from ..export import *  # noqa: F401,F403
from ..fields import FIELD_LABELS  # noqa: F401
from . import config as webcfg
from .config import *  # noqa: F401,F403

from .session import PWTimeout, Session
from .profiles import _profile_dir
from .scraper import export_rows, print_summary

ORDERS_URL = "https://www.erp321.com/app/order/order/list.aspx?_c=jst-epaas&epaas=true"
ORDERS_PAGE_JS = """(idx) => new Promise((resolve) => {
  let done = false;
  const timer = setTimeout(() => { if (!done) { done = true; resolve({timeout: true}); } }, 25000);
  try {
    if (typeof jTable === 'undefined' || !jTable.Call) throw new Error('页面里没有 jTable');
    jTable.Call('LoadDataToJSON', function (rv) {
      if (done) return; done = true; clearTimeout(timer);
      resolve({rv: (typeof rv === 'string') ? rv : JSON.stringify(rv)});
    }, idx, '[]', '{}');
  } catch (e) { clearTimeout(timer); done = true; resolve({error: String(e)}); }
})"""


def _parse_date_arg(text: str, is_end: bool = False) -> Optional[datetime]:
    text = (text or "").strip()
    if not text:
        return None
    for fmt, pad_end in (("%Y-%m-%d", True), ("%Y-%m-%d %H:%M:%S", False), ("%Y-%m-%d %H:%M", False)):
        try:
            dt = datetime.strptime(text, fmt)
            if is_end and pad_end:
                dt = dt.replace(hour=23, minute=59, second=59)
            return dt
        except ValueError:
            continue
    raise WebError("日期格式不对: {} (应为 YYYY-MM-DD 或 YYYY-MM-DD HH:MM:SS)".format(text))


def _order_dt(value: Any) -> Optional[datetime]:
    """订单日期可能是 '2026-12-14 20:58:21' 或时间戳, 统一转成 datetime。"""
    if isinstance(value, datetime):
        return value
    if isinstance(value, (int, float)) and value > 0:
        if value > 1e12:  # 毫秒
            value = value / 1000.0
        try:
            return datetime.fromtimestamp(value)
        except (OSError, ValueError):
            return None
    text = str(value or "").strip()
    if not text:
        return None
    for fmt in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%dT%H:%M:%S", "%Y-%m-%d %H:%M", "%Y-%m-%d", "%Y/%m/%d %H:%M:%S"):
        try:
            return datetime.strptime(text[:19], fmt)
        except ValueError:
            continue
    return None


def _orders_parse(rv: Any) -> Tuple[Dict[str, Any], List[Dict[str, Any]]]:
    """解析 jTable 回调的返回值(可能是 JSON 字符串, 也可能带 '0|' 前缀)。"""
    if isinstance(rv, dict):
        data = rv
    else:
        text = str(rv or "").strip()
        if text.startswith("0|"):
            text = text[2:]
        try:
            data = json.loads(text)
        except ValueError:
            raise WebError("订单列表返回的不是 JSON(登录态可能失效, 或页面改版了), 前 120 字: {}".format(text[:120]))
        if isinstance(data, str):
            try:
                data = json.loads(data)
            except ValueError:
                raise WebError("订单列表返回的不是 JSON 对象, 前 120 字: {}".format(data[:120]))
    if not isinstance(data, dict):
        raise WebError("订单列表返回结构不认识: {}".format(str(data)[:120]))
    dp = data.get("dp") or {}
    datas = data.get("datas")
    if datas is None:
        datas = data.get("Datas") or data.get("data") or []
    return dp, list(datas or [])


def open_orders_page(session) -> Any:
    """打开订单列表页并等 jTable 就绪; 失败(登录失效/超时)抛 WebError。"""
    page = session.goto(ORDERS_URL)
    low = (page.url or "").lower()
    if any(h in low for h in LOGIN_URL_HINTS):
        raise WebError("登录态已失效, 被跳到了登录页。请先重新登录一次(看板里的「重新登录」)。")
    try:
        page.wait_for_function(
            "() => typeof jTable !== 'undefined' && jTable && typeof jTable.Call === 'function'",
            timeout=30000)
    except PWTimeout:
        low = (page.url or "").lower()
        if any(h in low for h in LOGIN_URL_HINTS):
            raise WebError("登录态已失效, 被跳到了登录页。请先重新登录一次(看板里的「重新登录」)。")
        raise WebError("没打开订单列表页面(30 秒内没等到 jTable 组件)。可能页面改版或网络太慢, 可加 --show 看浏览器窗口。")
    page.wait_for_timeout(1200)
    return page


def cmd_orders(args: argparse.Namespace, cfg: WebConfig) -> int:
    now = datetime.now()
    start = _parse_date_arg(getattr(args, "start", ""), is_end=False)
    end = _parse_date_arg(getattr(args, "end", ""), is_end=True)
    if start is None and end is None:
        days = args.days or cfg.getint("pull", "days", 7) or 7
        today = now.replace(hour=0, minute=0, second=0, microsecond=0)
        start = today - timedelta(days=max(days, 1) - 1)
        end = now
    else:
        if start is None:
            start = (end or now) - timedelta(days=7)
        if end is None:
            end = now
    if start > end:
        raise WebError("开始日期比结束日期晚: {} > {}".format(start, end))
    max_pages = args.max_pages or cfg.getint("pull", "max_pages", 200)
    log("订单列表: {} ~ {}, 最多翻 {} 页".format(start.strftime("%Y-%m-%d %H:%M:%S"),
                                                end.strftime("%Y-%m-%d %H:%M:%S"), max_pages))

    with Session(cfg, headless=not args.show, channel=args.channel,
                 profile_dir=_profile_dir(args)) as session:
        page = open_orders_page(session)

        rows: List[Dict[str, Any]] = []
        seen = set()
        duplicates = 0
        pages = 0
        stop_reason = ""
        total: Optional[int] = None
        page_index = 1
        while True:
            result = page.evaluate(ORDERS_PAGE_JS, page_index)
            if isinstance(result, dict) and result.get("error"):
                raise WebError("调用订单列表分页接口失败: {}".format(result["error"]))
            if isinstance(result, dict) and result.get("timeout"):
                if pages == 0:
                    raise WebError("订单列表接口 25 秒没有返回, 可加 --show 看浏览器窗口排查。")
                stop_reason = "接口超时"
                break
            dp, datas = _orders_parse(result.get("rv") if isinstance(result, dict) else result)
            total = to_int(dp.get("DataCount")) or total
            pages += 1
            added = 0
            earliest: Optional[datetime] = None
            latest: Optional[datetime] = None
            before_start = False
            for row in datas:
                dt = _order_dt(row.get("order_date"))
                if dt is not None:
                    if earliest is None or dt < earliest:
                        earliest = dt
                    if latest is None or dt > latest:
                        latest = dt
                    if dt < start:
                        before_start = True
                        continue
                    if dt > end:
                        continue
                key = dedupe_key(row, ("o_id", "so_id", "shop_id", "order_date"))
                if key in seen:
                    duplicates += 1
                    continue
                seen.add(key)
                rows.append(row)
                added += 1
            log("第 {} 页: {} 条, 区间内新增 {} 条{}".format(
                page_index, len(datas), added,
                " (订单日期 {} ~ {})".format(earliest.strftime("%m-%d %H:%M"), latest.strftime("%m-%d %H:%M"))
                if earliest and latest else ""))
            page_count = to_int(dp.get("PageCount")) or 0
            if not datas:
                stop_reason = "空页"
                break
            if before_start:
                stop_reason = "已抓到开始时间之前"
                break
            if dp.get("IsLast") or (page_count and page_index >= page_count):
                stop_reason = "已抓到最后一页"
                break
            if page_index >= max_pages:
                stop_reason = "达到最大页数"
                break
            if args.max_rows and len(rows) >= args.max_rows:
                rows = rows[:args.max_rows]
                stop_reason = "达到 max_rows"
                break
            page_index += 1

        result = {"rows": rows, "pages": pages, "duplicates": duplicates,
                  "stop_reason": stop_reason, "total": total, "start": start, "end": end}
        if args.dry_run:
            log("--dry-run: 不写文件, 只统计")
            print_summary(result, [])
            return 0
        paths = export_rows(result, cfg, args, "orders")
        print_summary(result, paths)
    return 0
