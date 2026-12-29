#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""离线自测用的模拟聚水潭服务端。

用途: 在没有真实 partnerid/partnerkey/token 的情况下, 验证 jst.py 的
      签名、分页、时间切片、导出流程是否正常。

启动:
    python mock_server.py 18765
然后在另一个终端:
    set JST_PARTNERID=test_partnerid
    set JST_PARTNERKEY=test_partnerkey
    set JST_TOKEN=test_token_123456
    python jst.py pull orders --days 1 --base-url http://127.0.0.1:18765/api/open/query.aspx
"""

import hashlib
import json
import sys
import urllib.parse
from datetime import datetime, timedelta
from http.server import BaseHTTPRequestHandler, HTTPServer

PARTNERID = "test_partnerid"
PARTNERKEY = "test_partnerkey"
TOKEN = "test_token_123456"
TOTAL_ORDERS = 47


def md5(text):
    return hashlib.md5(text.encode("utf-8")).hexdigest()


def order(i):
    day = datetime(2024, 5, 1) + timedelta(minutes=i)
    return {
        "o_id": 100000 + i,
        "so_id": "SO{:05d}".format(i),
        "shop_id": 101,
        "shop_name": "测试店铺",
        "status": "Sent",
        "order_date": day.strftime("%Y-%m-%d %H:%M:%S"),
        "pay_amount": round(10 + i * 0.5, 2),
        "receiver_name": "张三",
        "receiver_mobile": "13800000000",
        "receiver_state": "浙江省",
        "receiver_city": "杭州市",
        "receiver_address": "文一西路 100 号",
        "items": [
            {"sku_id": "SKU-{}".format(i), "qty": 1, "price": 9.9, "amount": 9.9, "name": "测试商品"}
        ],
    }


class Handler(BaseHTTPRequestHandler):
    def log_message(self, fmt, *args):
        pass

    def _send(self, obj):
        data = json.dumps(obj, ensure_ascii=False).encode("utf-8")
        self.send_response(200)
        self.send_header("Content-Type", "application/json;charset=utf-8")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def do_POST(self):
        query = urllib.parse.parse_qs(urllib.parse.urlparse(self.path).query)
        for key in ("method", "partnerid", "token", "ts", "sign"):
            if key not in query:
                return self._send({"code": 100, "msg": "缺少系统参数 " + key, "issuccess": False})
        method = query["method"][0]
        pid = query["partnerid"][0]
        token = query["token"][0]
        ts = query["ts"][0]
        sign = query["sign"][0]

        expected = md5(method + pid + "token" + token + "ts" + ts + PARTNERKEY)
        if sign != expected:
            return self._send({"code": 101, "msg": "sign 校验失败", "issuccess": False})
        if pid != PARTNERID or token != TOKEN:
            return self._send({"code": 102, "msg": "partnerid 或 token 无效", "issuccess": False})

        length = int(self.headers.get("Content-Length") or 0)
        raw = self.rfile.read(length) if length else b"{}"
        try:
            body = json.loads(raw or b"{}")
        except ValueError:
            return self._send({"code": 103, "msg": "body 不是合法 JSON", "issuccess": False})

        if method == "refresh.token":
            expired = (datetime.now() + timedelta(days=30)).strftime("%Y-%m-%d %H:%M:%S")
            return self._send({"code": 0, "msg": "刷新成功", "data": {"expired_date": expired}})

        if method == "shops.query":
            return self._send({
                "code": 0, "issuccess": True, "page_size": 100, "page_index": 1,
                "data_count": 2, "page_count": 1, "has_next": False,
                "shops": [
                    {"shop_id": 101, "shop_name": "测试店铺", "shop_site": "商家自有商城"},
                    {"shop_id": 102, "shop_name": "天猫旗舰店", "shop_site": "天猫"},
                ],
            })

        if method == "jushuitan.order.list.query":
            if "start_time" not in body or "end_time" not in body:
                return self._send({"code": 104, "msg": "缺少 start_time/end_time", "issuccess": False})
            page = int(body.get("page_index") or 1)
            size = int(body.get("page_size") or 30)
            start = (page - 1) * size
            rows = [order(i) for i in range(start, min(start + size, TOTAL_ORDERS))]
            page_count = (TOTAL_ORDERS + size - 1) // size
            return self._send({
                "code": 0, "issuccess": True,
                "page_size": size, "page_index": page,
                "data_count": TOTAL_ORDERS, "page_count": page_count,
                "has_next": page < page_count,
                "orders": rows,
            })

        return self._send({"code": 404, "msg": "模拟服务未实现接口 " + method, "issuccess": False})


def main():
    port = int(sys.argv[1]) if len(sys.argv) > 1 else 18765
    server = HTTPServer(("127.0.0.1", port), Handler)
    print("mock server on http://127.0.0.1:{}/api/open/query.aspx".format(port), flush=True)
    server.serve_forever()


if __name__ == "__main__":
    main()
