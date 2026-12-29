"""抓取前自检(只读): 校验登录态与接口是否可用, 供看板在抓取前调用。"""
from __future__ import annotations
import argparse
import json
from typing import Any, Dict

from ..common import log
from ..errors import WebError
from .config import WebConfig, to_int
from .profiles import _profile_dir, load_profile
from .session import Session
from .orders import ORDERS_PAGE_JS, _orders_parse, open_orders_page
from .costs import open_costs_api, _costs_request
from .scraper import WebScraper

PREFLIGHT_MARK = "__PREFLIGHT__"


def _emit(ok: bool, dataset: str, detail: str) -> None:
    payload = {"ok": bool(ok), "dataset": dataset, "detail": str(detail)}
    print(PREFLIGHT_MARK + " " + json.dumps(payload, ensure_ascii=False), flush=True)


def _check_orders(session) -> str:
    page = open_orders_page(session)
    result = page.evaluate(ORDERS_PAGE_JS, 1)
    if not isinstance(result, dict):
        raise WebError("订单接口没有返回结果")
    if result.get("error"):
        raise WebError("调用订单接口失败: {}".format(result["error"]))
    if result.get("timeout"):
        raise WebError("订单接口 25 秒内没有返回, 可能网络太慢或页面改版")
    dp, datas = _orders_parse(result.get("rv"))
    total = to_int(dp.get("DataCount")) if isinstance(dp, dict) else None
    return "订单接口可用: 第 1 页拿到 {} 条, 共 {} 单".format(len(datas), total if total is not None else "?")


def _check_costs(session) -> str:
    page, url, base_body = open_costs_api(session)
    first = _costs_request(page, url, base_body, 1, 2)
    info = first.get("page") or {}
    count = to_int(info.get("count"))
    pages = to_int(info.get("pages"))
    return "成本接口可用: 共 {} 个商品, {} 页".format(count if count is not None else "?", pages or "?")


def _check_profile(session, dataset: str) -> str:
    profile = load_profile(dataset)
    scraper = WebScraper(session)
    payload = scraper.fetch_page(profile, page_no=1)
    rows = scraper.extract_rows(profile, payload)
    return "接口可用: 第 1 页拿到 {} 条".format(len(rows))


def cmd_check(args: argparse.Namespace, cfg: WebConfig) -> int:
    dataset = (getattr(args, "dataset", "") or "").strip()
    if not dataset:
        log("用法: jst_web.py check <@orders|@costs|录制数据集名>")
        return 2
    log("抓取自检: 数据集 {} (只读探测, 不会导出文件)".format(dataset))
    try:
        with Session(cfg, headless=True, channel=getattr(args, "channel", None),
                     profile_dir=_profile_dir(args)) as session:
            if dataset == "@orders":
                detail = _check_orders(session)
            elif dataset == "@costs":
                detail = _check_costs(session)
            else:
                detail = _check_profile(session, dataset)
    except WebError as exc:
        log("自检失败: {}".format(exc))
        _emit(False, dataset, str(exc))
        return 2
    except Exception as exc:  # 任何异常都转成自检结果, 不要让看板只看到一堆 traceback
        message = "自检异常: {}: {}".format(type(exc).__name__, exc)
        log(message)
        _emit(False, dataset, message)
        return 2
    log("自检通过: {}".format(detail))
    _emit(True, dataset, detail)
    return 0
