"""开放平台客户端: 签名、HTTP 调用、分页与响应解包。"""
from __future__ import annotations
import hashlib
import json
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timedelta
from typing import Any, Dict, Iterable, List, Optional, Tuple

from ..common import PROD_URL, SANDBOX_URL, TIME_FMT, VERSION, log, parse_dt, fmt_dt
from ..config import Config
from ..errors import JstApiError

def md5_hex(text: str) -> str:
    return hashlib.md5(text.encode("utf-8")).hexdigest()


def make_sign(method: str, partnerid: str, partnerkey: str, token: str, ts: str) -> str:
    """按官方规则生成 sign

    公式: MD5(method + partnerid + (k1+v1)(k2+v2)... + partnerkey)
    其中 k/v 为除 sign/method/partnerid/partnerkey 外的系统参数, 按 URL 顺序拼接。
    当前系统参数为 token、ts, 故:
        MD5(method + partnerid + "token" + token + "ts" + ts + partnerkey)
    """
    raw = "{}{}token{}ts{}{}".format(method, partnerid, token, ts, partnerkey)
    return md5_hex(raw)

class JstClient(object):
    def __init__(self, cfg: Config, dry_run: bool = False):
        self.cfg = cfg
        self.dry_run = dry_run
        self.base_url = cfg.get("api", "base_url") or PROD_URL
        self.timeout = cfg.getfloat("api", "timeout", 30.0)
        self.retries = cfg.getint("api", "retries", 3)
        self.sleep = cfg.getfloat("api", "sleep", 0.15)
        self.partnerid = cfg.get("auth", "partnerid")
        self.partnerkey = cfg.get("auth", "partnerkey")
        self.token = cfg.get("auth", "token")
        self._last_call = 0.0
        self.calls = 0

    # -- token ------------------------------------------------------------
    def check_credentials(self) -> None:
        missing = [k for k in ("partnerid", "partnerkey", "token") if not getattr(self, k)]
        if missing:
            raise SystemExit(
                "缺少对接凭证: {}\n请先在 config.ini 的 [auth] 中填写, 或设置环境变量 "
                "JST_PARTNERID / JST_PARTNERKEY / JST_TOKEN。\n"
                "凭证由聚水潭开放平台(https://open.jushuitan.com)申请获得。".format(", ".join(missing))
            )

    def refresh_token(self) -> Optional[str]:
        """刷新 token 有效期, 返回新的过期时间。"""
        if self.dry_run:
            return None
        try:
            resp = self.call("refresh.token", {}, _no_refresh=True, _retries=1)
        except JstApiError as exc:
            log("刷新 token 失败: {}".format(exc), "WARN")
            return None
        data = resp.get("data") if isinstance(resp, dict) else None
        expired = (data or {}).get("expired_date")
        if expired:
            log("token 已续期至 {}".format(expired))
        return expired

    # -- 底层请求 ---------------------------------------------------------
    def _build_url(self, method: str, ts: str, sign: str) -> str:
        params = [
            ("method", method),
            ("partnerid", self.partnerid),
            ("token", self.token),
            ("ts", ts),
            ("sign", sign),
        ]
        query = "&".join(
            "{}={}".format(k, urllib.parse.quote(str(v), safe="")) for k, v in params
        )
        sep = "&" if "?" in self.base_url else "?"
        return self.base_url + sep + query

    def _throttle(self) -> None:
        if self.sleep > 0:
            delta = time.time() - self._last_call
            if delta < self.sleep:
                time.sleep(self.sleep - delta)
        self._last_call = time.time()

    def call(
        self,
        method: str,
        body: Optional[Dict[str, Any]] = None,
        _no_refresh: bool = False,
        _retries: Optional[int] = None,
    ) -> Dict[str, Any]:
        self.check_credentials()
        body = body or {}
        retries = self.retries if _retries is None else _retries
        ts = str(int(time.time()))
        sign = make_sign(method, self.partnerid, self.partnerkey, self.token, ts)
        url = self._build_url(method, ts, sign)
        data = json.dumps(body, ensure_ascii=False).encode("utf-8")

        if self.dry_run:
            log("DRY-RUN POST {}\n        body={}".format(url.split("&sign=")[0] + "&sign=<omitted>", json.dumps(body, ensure_ascii=False)))
            self.calls += 1
            return {}

        last_err: Optional[Exception] = None
        for attempt in range(retries + 1):
            self._throttle()
            req = urllib.request.Request(
                url,
                data=data,
                method="POST",
                headers={
                    "Content-Type": "application/json;charset=utf-8",
                    "Accept": "application/json",
                    "User-Agent": "jst-scraper/{}".format(VERSION),
                },
            )
            try:
                with urllib.request.urlopen(req, timeout=self.timeout) as resp:
                    raw = resp.read().decode("utf-8", errors="replace")
                self.calls += 1
                return self._parse(method, raw)
            except urllib.error.HTTPError as exc:
                detail = ""
                try:
                    detail = exc.read().decode("utf-8", errors="replace")[:300]
                except Exception:
                    pass
                last_err = JstApiError("HTTP {}: {}".format(exc.code, detail or exc.reason), exc.code)
                if exc.code not in (429, 500, 502, 503, 504):
                    raise last_err
            except (urllib.error.URLError, TimeoutError, OSError) as exc:
                last_err = JstApiError("网络错误: {}".format(exc))
            if attempt < retries:
                wait = min(2 ** attempt + 0.3 * attempt, 15)
                log("第 {} 次调用失败({}), {:.1f}s 后重试".format(attempt + 1, last_err, wait), "WARN")
                time.sleep(wait)
        raise JstApiError("调用 {} 失败: {}".format(method, last_err))

    @staticmethod
    def _parse(method: str, raw: str) -> Dict[str, Any]:
        try:
            resp = json.loads(raw)
        except ValueError:
            snippet = raw.strip()[:300]
            raise JstApiError("返回内容不是合法 JSON: {}".format(snippet))
        if isinstance(resp, dict):
            code = resp.get("code")
            if code is not None and str(code) != "0":
                raise JstApiError(
                    "接口 {} 返回错误 code={} msg={}".format(method, code, resp.get("msg")), code, resp
                )
        return resp if isinstance(resp, dict) else {"data": resp}


# ---------------------------------------------------------------------------
# 分页 / 时间切片
# ---------------------------------------------------------------------------


def unwrap_payload(resp: Dict[str, Any]) -> Any:
    if not isinstance(resp, dict):
        return resp
    data = resp.get("data")
    if isinstance(data, dict) and not any(k in resp for k in ("has_next", "page_index", "page_count")):
        return data
    return resp


def pick_rows(payload: Any, item_key: Optional[str]) -> Tuple[List[Dict[str, Any]], Any]:
    """从返回结构中挑出数据列表。"""
    if isinstance(payload, list):
        return [r for r in payload if isinstance(r, dict)], payload
    if not isinstance(payload, dict):
        return [], payload
    if item_key and isinstance(payload.get(item_key), list):
        return [r for r in payload[item_key] if isinstance(r, dict)], payload
    for key, value in payload.items():
        if isinstance(value, list) and value and isinstance(value[0], dict):
            return [r for r in value if isinstance(r, dict)], payload
    for key, value in payload.items():
        if isinstance(value, list):
            return [r for r in value if isinstance(r, dict)], payload
    return [], payload


def has_more(payload: Any, page: int, page_size: int, rows_in_page: int) -> bool:
    if not isinstance(payload, dict):
        return False
    if payload.get("has_next") is not None:
        return bool(payload.get("has_next"))
    page_count = payload.get("page_count")
    if isinstance(page_count, (int, float)) and page_count > 0:
        return page < int(page_count)
    data_count = payload.get("data_count")
    if isinstance(data_count, (int, float)) and data_count >= 0:
        return page * page_size < int(data_count)
    return rows_in_page >= page_size


def split_windows(start: datetime, end: datetime, days: int) -> Iterable[Tuple[datetime, datetime]]:
    if days <= 0:
        yield start, end
        return
    step = timedelta(days=days)
    cursor = start
    while cursor < end:
        nxt = min(cursor + step, end)
        yield cursor, nxt
        cursor = nxt


def build_body(
    ep: Dict[str, Any],
    window: Optional[Tuple[datetime, datetime]],
    page: int,
    page_size: int,
    date_type: Optional[int],
    status: Optional[str],
    extra: Optional[Dict[str, Any]],
    wms_co_id: Optional[int],
    shop_id: Optional[int],
) -> Dict[str, Any]:
    body: Dict[str, Any] = {"page_index": page, "page_size": page_size}
    mode = ep.get("time_mode", "none")
    if window is not None:
        begin, finish = window
        if mode == "start_end":
            body["start_time"] = fmt_dt(begin)
            body["end_time"] = fmt_dt(finish)
        elif mode == "modified":
            body["modified_begin"] = fmt_dt(begin)
            body["modified_end"] = fmt_dt(finish)
    if mode in ("start_end", "modified") and ep.get("date_type") is not None:
        body["date_type"] = ep.get("date_type") if date_type is None else date_type
    if status and ep.get("support_status"):
        body["status"] = status
    if wms_co_id:
        body["wms_co_id"] = int(wms_co_id)
    if shop_id:
        body["shop_id"] = int(shop_id)
    if extra:
        body.update(extra)
    return body
