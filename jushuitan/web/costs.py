"""内置一键抓商品成本价(商品资料页成本价, 日报算利润/毛利率用)。"""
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

from .session import Session
from .profiles import _profile_dir
from .scraper import export_rows, print_summary
from .cost_fill import (COST_SOURCE_COLUMN, COST_NOTE_COLUMN, SOURCE_MISSING,
                        fill_blank_costs, is_blank_cost)

GOODS_URL = "https://src.erp321.com/erp-web-group/erp-scm-goods/goodsInventoryManagement?tabAllow=camera&_c=jst-epaas&epaas=true"
COSTS_API_HINT = "ItemSku/GetPageListV2"
# 空成本价回填用到的只读接口(详情/供应商报价都在 api.erp321.com/erp/webapi 下)
COSTS_DETAIL_ORIGIN = "https://api.erp321.com/erp/webapi/"
COSTS_COMBINE_PATH = "ItemApi/CombineSku/GetEditOrCreateCombineSku"
COSTS_SUPPLIER_PRICE_PATH = "ItemApi/SupplierSku/GetSupplierSkuPirce"
COSTS_DROP_FIELDS = ("pic", "pic_big", "co_id", "owner_co_id", "rn__", "_primary_key")
# 只保留有业务含义的列(接口还会带一堆库存分析/预警字段, 写进成本表只会干扰阅读)
COSTS_KEEP_FIELDS = (
    "sku_id", "i_id", "name", "short_name", "properties_value", "brand", "category", "vc_name",
    "labels", "supplier_name", "cost_price", "purchase_price", "market_price", "sale_price",
    "sku_code", "enabled", "stock_opensync", "weight", "volume", "unit", "sku_type",
    "created", "modified", "creator_name",
)
SKU_TYPE_LABELS = {"normal": "普通商品", "combine": "组合商品"}
COSTS_FETCH_JS = """async ({url, body}) => {
  try {
    const r = await fetch(url, {method: 'POST', credentials: 'include',
      headers: {'content-type': 'application/json;charset=UTF-8', 'accept': 'application/json, text/plain, */*'},
      body: JSON.stringify(body)});
    const text = await r.text();
    return {status: r.status, text: text};
  } catch (e) { return {error: String(e)}; }
}"""


def _costs_parse(text: Any) -> Dict[str, Any]:
    s = str(text or "").strip()
    if s.startswith("0|"):
        s = s[2:]
    try:
        data = json.loads(s)
    except ValueError:
        raise WebError("商品成本接口返回的不是 JSON(登录态可能失效, 或页面改版了), 前 120 字: {}".format(s[:120]))
    if isinstance(data, str):
        try:
            data = json.loads(data)
        except ValueError:
            raise WebError("商品成本接口返回的不是 JSON 对象, 前 120 字: {}".format(data[:120]))
    if not isinstance(data, dict):
        raise WebError("商品成本接口返回结构不认识: {}".format(str(data)[:120]))
    if data.get("code") not in (None, 0, "0") and data.get("msg"):
        msg = str(data.get("msg"))
        if "token" in msg.lower() or "登录" in msg or "失效" in msg:
            raise WebError("登录态已失效({}): 请在「聚水潭官方登录」里重新登录一次再抓成本价".format(msg))
        raise WebError("商品成本接口报错: {}".format(msg))
    return data


def _costs_clean(row: Dict[str, Any]) -> Dict[str, Any]:
    # 只保留 COSTS_KEEP_FIELDS 里的业务字段: 接口里那堆库存分析/预警数字(supplier_count、
    # outStockQty 等 30 多列)对成本表没用, 列太多 Excel 反而不好看
    clean = {k: row[k] for k in COSTS_KEEP_FIELDS if k in row}
    # 接口给的是 normal / combine, 写成中文更好读(否则成本表里看着像乱码)
    if isinstance(clean.get("sku_type"), str):
        clean["sku_type"] = SKU_TYPE_LABELS.get(clean["sku_type"], clean["sku_type"])
    return clean


def prepare_costs_body(base_body: Dict[str, Any]) -> Dict[str, Any]:
    """把页面捕获的请求体改造成「全部商品」查询。

    商品资料页默认只请求 启用 + 普通商品(sku_type=1, enabled="1"); 真实订单里还有大量
    组合商品(如 xxx-2/-3/-5)和停用商品, 它们的成本价也要抓, 否则日报/看板里这些商品
    会缺成本。去掉 sku_type 限制、enabled 置空即可拿到全部商品(普通 + 组合 + 停用)。
    """
    body = json.loads(json.dumps(base_body, ensure_ascii=False))
    data = body.get("data")
    if isinstance(data, dict):
        data.pop("sku_type", None)
        data["enabled"] = ""
    return body


def _costs_call(page, url: str, body: Dict[str, Any]) -> Dict[str, Any]:
    result = page.evaluate(COSTS_FETCH_JS, {"url": url, "body": body})
    if not isinstance(result, dict):
        raise WebError("调用商品成本接口时页面没有返回结果")
    if result.get("error"):
        raise WebError("调用商品成本接口失败: {}".format(result["error"]))
    if result.get("status") in (401, 403):
        raise WebError("HTTP {} —— 登录态失效或没有权限查看商品成本价。请先重新登录一次。".format(result.get("status")))
    if result.get("status") and int(result["status"]) >= 400:
        raise WebError("商品成本接口 HTTP {} 错误".format(result.get("status")))
    return _costs_parse(result.get("text"))


def _costs_request(page, url: str, base_body: Dict[str, Any],
                   page_index: int, page_action: int) -> Dict[str, Any]:
    body = json.loads(json.dumps(base_body, ensure_ascii=False))
    page_obj = dict(body.get("page") or {})
    page_obj["currentPage"] = page_index
    page_obj["pageAction"] = page_action
    body["page"] = page_obj
    return _costs_call(page, url, body)


def _costs_detail_url(list_url: str, path: str) -> str:
    """从商品列表 URL 只继承 owner_co_id/authorize_co_id, 拼出详情接口地址。"""
    parts = urlsplit(str(list_url or ""))
    params = [(k, v) for k, v in parse_qsl(parts.query, keep_blank_values=True)
              if k in ("owner_co_id", "authorize_co_id")]
    if not params:
        raise WebError("当前商品列表接口缺少 owner_co_id/authorize_co_id, 无法查询组合明细或供应商报价")
    return COSTS_DETAIL_ORIGIN + path + "?" + urlencode(params)


def _costs_envelope(base_body: Dict[str, Any], data: Any) -> Dict[str, Any]:
    """详情/供应商接口的请求信封: ip/uid/coid 取商品列表请求, 业务参数放 data。"""
    return {"ip": base_body.get("ip", ""), "uid": base_body.get("uid", ""),
            "coid": base_body.get("coid", ""), "data": data}


def _costs_fill_callbacks(page, list_url: str, base_body: Dict[str, Any]):
    """返回 (get_combine, get_supplier_price) 两个只读查询回调, 供 fill_blank_costs 使用。

    回调在真正需要时才解析地址/发请求, 失败会抛出由 fill_blank_costs 捕获并写入成本说明。
    """

    def get_combine(sku: str) -> Dict[str, Any]:
        url = _costs_detail_url(list_url, COSTS_COMBINE_PATH)
        return _costs_call(page, url, _costs_envelope(base_body, sku))

    def get_supplier_price(sku: str, supplier_id: Any) -> Any:
        sid: Any = supplier_id
        if isinstance(sid, str) and sid.strip().isdigit():
            sid = int(sid.strip())
        url = _costs_detail_url(list_url, COSTS_SUPPLIER_PRICE_PATH)
        data: Any = _costs_call(page, url, _costs_envelope(
            base_body, {"supplierId": sid, "skuIds": [sku]}))
        rows = data.get("data") if isinstance(data, dict) else None
        if isinstance(rows, list):
            for row in rows:
                if not isinstance(row, dict):
                    continue
                rid = str(row.get("skuId") or row.get("sku_id") or "").strip()
                if rid and rid != sku:
                    continue
                if "costPrice" in row:
                    return row.get("costPrice")
                if "cost_price" in row:
                    return row.get("cost_price")
        return None

    return get_combine, get_supplier_price


def _log_cost_fill(report: Dict[str, Any]) -> None:
    blanks = int(report.get("blanks") or 0)
    if not blanks:
        log("成本价完整性检查: 没有空置成本价")
        return
    log("成本价完整性检查: 空置 {} 条, 已自动回填 {} 条, 仍缺 {} 条".format(
        blanks, int(report.get("filled") or 0), int(report.get("unresolved") or 0)))
    for item in report.get("items") or []:
        if not isinstance(item, dict):
            continue
        if item.get("status") == "filled":
            log("  已回填 {}: 成本价 {} <- {} ({})".format(
                item.get("sku_id"), item.get("value"), item.get("note"), item.get("source")))
        else:
            log("  仍缺 {}: {}".format(item.get("sku_id"), item.get("note") or "未知原因"))


def open_costs_api(session) -> Tuple[Any, str, Dict[str, Any]]:
    """打开商品资料页并捕获 GetPageListV2 的 URL 与请求体; 失败(登录失效/超时)抛 WebError。"""
    page = session.page()
    captured: Dict[str, Any] = {}

    def _on_response(response) -> None:
        if captured.get("url"):
            return
        try:
            if COSTS_API_HINT not in response.url:
                return
            request = response.request
            if request.method.upper() != "POST" or not request.post_data:
                return
            body = json.loads(request.post_data)
            if isinstance(body, dict) and isinstance(body.get("page"), dict):
                captured["url"] = response.url
                captured["body"] = body
        except Exception:
            return

    page.on("response", _on_response)
    page.goto(GOODS_URL, wait_until="domcontentloaded", timeout=session.timeout_ms)
    low = (page.url or "").lower()
    if any(h in low for h in LOGIN_URL_HINTS):
        raise WebError("登录态已失效, 被跳到了登录页。请先重新登录一次(看板里的「重新登录」)。")
    deadline = time.time() + 40
    while time.time() < deadline and not captured.get("url"):
        page.wait_for_timeout(300)
    if not captured.get("url"):
        low = (page.url or "").lower()
        if any(h in low for h in LOGIN_URL_HINTS):
            raise WebError("登录态已失效, 页面被跳到了登录页。请先重新登录一次。")
        raise WebError("40 秒内没等到商品列表接口(页面可能改版或网络太慢)。可加 --show 打开浏览器窗口看看, "
                       "或稍后重试。")
    url = captured["url"]
    base_body = captured["body"]
    log("已捕获商品列表接口: {}".format(url.split("?")[0]))
    return page, url, base_body


def cmd_costs(args: argparse.Namespace, cfg: WebConfig) -> int:
    max_pages = args.max_pages or cfg.getint("pull", "max_pages", 200)
    max_rows = args.max_rows or 0
    log("商品成本价: 打开商品资料页, 最多翻 {} 页".format(max_pages))
    with Session(cfg, headless=not args.show, channel=args.channel,
                 profile_dir=_profile_dir(args)) as session:
        page, url, base_body = open_costs_api(session)
        # 页面默认只查「启用 + 普通商品」; 订单里的组合商品(xxx-2 等)和停用商品也要成本价
        base_body = prepare_costs_body(base_body)
        log("将抓取全部商品: 普通商品 + 组合商品 + 停用商品(不限制商品类型/状态)")
        first = _costs_request(page, url, base_body, 1, 2)
        info = first.get("page") or {}
        total = to_int(info.get("count"))
        total_pages = to_int(info.get("pages")) or 0
        page_size = to_int(info.get("pageSize")) or 50
        log("商品列表共 {} 条(含普通商品/组合商品/停用商品), {} 页, 每页 {}".format(
            total if total is not None else "?", total_pages or "?", page_size))

        rows: List[Dict[str, Any]] = []
        supplier_ids: Dict[str, Any] = {}
        seen = set()
        duplicates = 0
        pages = 0
        stop_reason = ""
        page_index = 1
        previous_first: Optional[str] = None
        while page_index <= max_pages:
            parsed = _costs_request(page, url, base_body, page_index, 1)
            datas = parsed.get("data")
            if not isinstance(datas, list):
                raise WebError("商品列表返回格式不认识(缺少 data 数组), 前 120 字: {}".format(
                    json.dumps(parsed, ensure_ascii=False)[:120]))
            pages += 1
            if not datas:
                stop_reason = "空页"
                break
            raw_rows = [r for r in datas if isinstance(r, dict)]
            for raw in raw_rows:
                raw_sku = str(raw.get("sku_id") or "").strip()
                if raw_sku and raw.get("supplier_id") not in (None, ""):
                    supplier_ids[raw_sku] = raw.get("supplier_id")
            batch = [_costs_clean(r) for r in raw_rows]
            first_key = dedupe_key(batch[0], ("sku_id", "i_id")) if batch else None
            if previous_first is not None and first_key == previous_first:
                raise WebError("第 {} 页返回了和第 {} 页完全相同的数据: 分页参数没生效。".format(
                    page_index, page_index - 1))
            previous_first = first_key
            added = 0
            for row in batch:
                key = dedupe_key(row, ("sku_id", "i_id"))
                if key in seen:
                    duplicates += 1
                    continue
                seen.add(key)
                rows.append(row)
                added += 1
            log("第 {} 页: {} 条, 新增 {} 条".format(page_index, len(batch), added))
            if max_rows and len(rows) >= max_rows:
                rows = rows[:max_rows]
                stop_reason = "达到 max_rows"
                break
            if total is not None and len(rows) >= total:
                stop_reason = "已抓满总数"
                break
            if total_pages and page_index >= total_pages:
                stop_reason = "已抓到最后一页"
                break
            if len(batch) < page_size:
                stop_reason = "本页不足一页"
                break
            page_index += 1
        else:
            stop_reason = "达到 max_pages"

        blanks_before = sum(1 for row in rows if is_blank_cost(row))
        if blanks_before:
            log("发现 {} 条空置成本价, 按商品代码自动查找: 组合商品查组合明细并递归汇总, 普通商品查供应商报价...".format(blanks_before))
            get_combine, get_supplier_price = _costs_fill_callbacks(page, url, base_body)
            report = fill_blank_costs(rows, get_combine, get_supplier_price, supplier_ids)
        else:
            report = fill_blank_costs(rows)
        _log_cost_fill(report)
        result = {"rows": rows, "pages": pages, "duplicates": duplicates,
                  "stop_reason": stop_reason, "total": total, "cost_fill": report}
        if args.dry_run:
            log("--dry-run: 不写文件, 只统计")
            print_summary(result, [])
            return 0
        # 成本表固定文件名, 每次成功抓取后直接覆盖替换旧文件(不再按日期命名)
        paths = export_rows(result, cfg, args, COST_STEM, fixed_filename=COST_FILENAME)
        print_summary(result, paths)
        log("提示: 成本表固定为 {}, 每次抓取成功后直接替换; 看板看利润/销售日报会用这份成本表。".format(COST_FILENAME))
    return 0
