# -*- coding: utf-8 -*-
"""看板公共工具: 常量、字段中文化、金额列判定、表格列排序。"""
from __future__ import annotations

import hashlib
import json
import os
import re
import subprocess
import sys
import time
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

MAX_ROWS = 200000
CACHE_TTL = 2.0
DATA_CACHE_SIZE = 6
TABLE_COLUMN_LIMIT = 20

DATE_NAMES = ["订单日期", "支付日期", "下单时间", "订单时间", "modified", "order_date", "created",
              "pay_date", "send_date", "出库时间", "制单时间", "修改时间", "日期", "时间", "date"]
AMOUNT_NAMES = ["应付金额", "实付金额", "应收金额", "销售金额", "销售额", "总金额", "商品总金额",
                "实际支付金额", "金额", "pay_amount", "paid_amount", "amount", "total_amount",
                "payment", "price", "单价"]
# 只有"看起来像金额"且大部分行能转成数字的列, 才能进金额候选; 数量/编号/ID 等数值列不算
MONEY_NAME_HINT = re.compile(
    r"(金额|应付|实付|应收|实收|总价|单价|价格|售价|成交价|含税价|成本|利润|毛利|销售额|销售金额|"
    r"费用|运费|优惠|折扣|退款|税额|余额|amount|price|cost|profit|fee|freight|discount|refund|"
    r"tax|payment|paid|total|subtotal|revenue|income|charge|balance|sales)", re.I)
NON_MONEY_NAME = re.compile(
    r"(?:^|[_\s])(?:id|ids|no|num|count|qty|quantity|phone|mobile|tel|time|date|weight|volume|"
    r"flag|status|ratio|rate|percent)(?:$|[_\s])|(?:ID|编号|单号|编码|数量|件数|笔数|重量|体积|"
    r"时间|日期|状态|标记|率)$", re.I)
CATEGORY_NAMES = ["状态", "status", "店铺名称", "shop_name", "店铺", "仓库", "warehouse", "类型",
                  "订单类型", "type", "物流公司", "logistics_company", "订单来源", "平台渠道",
                  "店铺站点", "分仓名称", "省", "province", "市"]
KEY_NAMES = ["o_id", "so_id", "sku_id", "refund_id", "purchase_id", "as_id", "id",
             "订单号", "内部订单号", "线上订单号", "线上单号", "商品编码", "款号"]
SKIP_COLUMNS = {"items", "item_list", "details", "明细", "商品明细"}
# 利润率/毛利率等"率"列默认不算金额列(不能求和), 但派生/自带的利润率类列可作为加权比率指标进入金额字段
RATE_COLUMN_NAMES = ["利润率", "毛利率", "净利润率", "经营利润率"]
# 明细表优先展示这些有业务含义的列(尤其要把店铺名称放进去), 其余列依次补齐
TABLE_PRIORITY = ["内部订单号", "订单号", "线上订单号", "线上单号", "店铺名称", "店铺ID", "店铺",
                  "店铺编号", "状态", "订单日期", "下单时间", "支付时间", "应付金额", "实付金额",
                  "成本", "利润", "利润率", "应收金额", "金额", "优惠金额", "运费", "标签", "是否勾选",
                  "收件人", "手机", "电话", "省", "市", "区", "地址", "商品名称", "商品编码", "款式编码",
                  "数量", "单价"]


def reveal_in_explorer(path: Path, select: bool = True) -> None:
    """在系统文件管理器里打开 path 所在位置: select=True 时定位选中文件, False 时直接打开目录。"""
    target = Path(path).resolve()
    if os.name == "nt":
        if target.is_dir() and not select:
            os.startfile(str(target))  # type: ignore[attr-defined]
        elif target.is_dir():
            os.startfile(str(target))  # type: ignore[attr-defined]
        else:
            subprocess.Popen(["explorer", "/select,", str(target)])
    elif sys.platform == "darwin":
        subprocess.Popen(["open", "-R", str(target)] if target.is_file() else ["open", str(target)])
    else:
        subprocess.Popen(["xdg-open", str(target if target.is_dir() else target.parent)])


def log(message: str) -> None:
    sys.stderr.write("[{}] {}\n".format(time.strftime("%H:%M:%S"), message))
    sys.stderr.flush()


def sid(desc: Dict[str, Any]) -> str:
    raw = json.dumps(desc, sort_keys=True, ensure_ascii=False)
    return hashlib.sha1(raw.encode("utf-8")).hexdigest()[:10]


def display_path(path: Path, root: Path) -> str:
    try:
        return str(path.relative_to(root))
    except ValueError:
        return str(path)


def parse_date(value: Any) -> Optional[datetime]:
    if isinstance(value, datetime):
        return value
    if value is None:
        return None
    text = str(value).strip()
    if not text:
        return None
    head = text[:19].replace("/", "-").replace("T", " ")
    if len(head) >= 19:
        try:
            return datetime.strptime(head[:19], "%Y-%m-%d %H:%M:%S")
        except ValueError:
            pass
    if len(head) >= 16:
        try:
            return datetime.strptime(head[:16], "%Y-%m-%d %H:%M")
        except ValueError:
            pass
    if len(head) >= 10:
        try:
            return datetime.strptime(head[:10], "%Y-%m-%d")
        except ValueError:
            pass
    match = re.match(r"^(\d{4})-(\d{1,2})-(\d{1,2})", head)
    if match:
        try:
            return datetime(int(match.group(1)), int(match.group(2)), int(match.group(3)))
        except ValueError:
            return None
    return None


def to_number(value: Any) -> Optional[float]:
    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        return float(value)
    text = str(value).strip().replace(",", "").replace("￥", "").replace("¥", "").replace(" ", "")
    if not text or text in ("-", "--", "None", "null"):
        return None
    try:
        return float(text)
    except ValueError:
        return None


def cell_text(value: Any) -> str:
    if value is None:
        return ""
    if isinstance(value, datetime):
        return value.strftime("%Y-%m-%d %H:%M:%S")
    if isinstance(value, float):
        return ("%.2f" % value).rstrip("0").rstrip(".")
    return str(value)


def jsonable(value: Any) -> Any:
    if value is None or isinstance(value, (str, int, float, bool)):
        return value
    if isinstance(value, datetime):
        return value.strftime("%Y-%m-%d %H:%M:%S")
    return str(value)


def localize_dataset(columns: List[str], rows: List[Dict[str, Any]],
                     labels: Dict[str, str]) -> Tuple[List[str], List[Dict[str, Any]]]:
    """把英文表头换成有意义的中文名(checked -> 是否勾选 等), 已中文的列原样保留。"""
    if not labels:
        return columns, rows
    rename: Dict[str, str] = {}
    used = set()
    new_columns: List[str] = []
    for col in columns:
        target = labels.get(col, col)
        if target != col and (target in used or target in columns):
            # 中文名已经被另一列占用: 保留原列名, 不吞数据
            target = col
        if target in used:
            n = 2
            while "{}_{}".format(target, n) in used:
                n += 1
            target = "{}_{}".format(target, n)
        used.add(target)
        rename[col] = target
        new_columns.append(target)
    if all(k == v for k, v in rename.items()):
        return columns, rows
    new_rows = [{rename.get(k, k): v for k, v in row.items()} for row in rows]
    return new_columns, new_rows


def looks_like_amount_name(name: str) -> bool:
    text = str(name or "").strip()
    if not text:
        return False
    if not MONEY_NAME_HINT.search(text):
        return False
    if NON_MONEY_NAME.search(text):
        return False
    return True


def is_numeric_column(rows: List[Dict[str, Any]], column: str,
                      ratio: float = 0.6, limit: int = 200) -> bool:
    sample = rows[:limit]
    if not sample:
        return False
    values = [r.get(column) for r in sample]
    values = [v for v in values if v is not None and cell_text(v).strip() != ""]
    if len(values) < max(1, len(sample) // 3):
        return False
    hits = sum(1 for v in values if to_number(v) is not None)
    return hits >= len(values) * ratio


def amount_candidates(columns: List[str], rows: List[Dict[str, Any]]) -> List[str]:
    """可当金额统计的列: 名字像金额(含金额/价/运费/成本等, 排除 ID/数量/时间)且大部分是数字。"""
    if not rows:
        return []
    ordered: List[str] = []
    lowered = {c.lower(): c for c in columns}
    for name in AMOUNT_NAMES:
        col = lowered.get(name.lower())
        if col and col not in ordered and col not in SKIP_COLUMNS \
                and looks_like_amount_name(col) and is_numeric_column(rows, col):
            ordered.append(col)
    for col in columns:
        if col in ordered or col in SKIP_COLUMNS:
            continue
        if looks_like_amount_name(col) and is_numeric_column(rows, col):
            ordered.append(col)
    # 利润率/毛利率等比率列: 名字里带"率"本不算金额, 但这类列是加权比率指标, 允许选中
    for name in RATE_COLUMN_NAMES:
        col = lowered.get(name.lower())
        if col and col not in ordered and col not in SKIP_COLUMNS and is_numeric_column(rows, col):
            ordered.append(col)
    return ordered


def pick_amount(columns: List[str], rows: List[Dict[str, Any]],
                requested: Optional[str], fallback: Optional[str]) -> Optional[str]:
    """用户选的金额列必须是合法金额列; 选了 ID/数量等非金额列时忽略, 回退到自动识别。"""
    cands = amount_candidates(columns, rows)
    if requested and requested in cands:
        return requested
    if fallback and fallback in cands:
        return fallback
    return cands[0] if cands else None


# ---------------- 收货省份归一化(分布地图/饼图用) ----------------
PROVINCE_SHORT = [
    "北京", "天津", "河北", "山西", "内蒙古", "辽宁", "吉林", "黑龙江", "上海", "江苏",
    "浙江", "安徽", "福建", "江西", "山东", "河南", "湖北", "湖南", "广东", "广西",
    "海南", "重庆", "四川", "贵州", "云南", "西藏", "陕西", "甘肃", "青海", "宁夏",
    "新疆", "台湾", "香港", "澳门",
]
PROVINCE_SUFFIXES = ("维吾尔自治区", "壮族自治区", "回族自治区", "特别行政区", "自治区", "省", "市")
PROVINCE_EN = {
    "beijing": "北京", "tianjin": "天津", "hebei": "河北", "shanxi": "山西",
    "inner mongolia": "内蒙古", "inner mongolia autonomous region": "内蒙古", "neimenggu": "内蒙古",
    "liaoning": "辽宁", "jilin": "吉林", "heilongjiang": "黑龙江", "shanghai": "上海",
    "jiangsu": "江苏", "zhejiang": "浙江", "anhui": "安徽", "fujian": "福建",
    "jiangxi": "江西", "shandong": "山东", "henan": "河南", "hubei": "湖北",
    "hunan": "湖南", "guangdong": "广东", "guangxi": "广西", "hainan": "海南",
    "chongqing": "重庆", "sichuan": "四川", "guizhou": "贵州", "yunnan": "云南",
    "tibet": "西藏", "xizang": "西藏", "shaanxi": "陕西", "gansu": "甘肃",
    "qinghai": "青海", "ningxia": "宁夏", "xinjiang": "新疆", "taiwan": "台湾",
    "hong kong": "香港", "hongkong": "香港", "macau": "澳门", "macao": "澳门",
}
PROVINCE_COLUMN_NAMES = ["省", "省份", "收货省", "收件人省", "收货省份", "省/直辖市",
                         "receiver_state", "province", "state", "receiver_province"]


def normalize_province(value: Any) -> Optional[str]:
    """把 "广东省"/"内蒙古自治区"/"Guangdong"/"广东" 统一成地图用的短名(如 "广东"); 认不出返回 None。"""
    text = cell_text(value).strip()
    if not text:
        return None
    compact = text.replace(" ", "").replace("\u3000", "")
    if compact.startswith("中国") and len(compact) > 2:
        compact = compact[2:]
    for name in PROVINCE_SHORT:
        if compact == name:
            return name
    for name in PROVINCE_SHORT:
        if compact.startswith(name):
            rest = compact[len(name):]
            if rest in PROVINCE_SUFFIXES:
                return name
    key = text.strip().lower().replace("_", " ")
    if key.endswith(" province"):
        key = key[:-len(" province")].strip()
    return PROVINCE_EN.get(key)


def category_candidates(columns: List[str], limit: int = 60) -> List[str]:
    """分类字段候选: 常用分类列(状态/店铺名称/物流公司/省…)排前面, 其余非明细列按原顺序补上。"""
    keys = [c for c in columns if c not in SKIP_COLUMNS and not c.lower().endswith("_json")]
    lowered = {c.lower(): c for c in keys}
    ordered: List[str] = []
    for name in CATEGORY_NAMES:
        col = lowered.get(name.lower())
        if col and col not in ordered:
            ordered.append(col)
    for col in keys:
        if col not in ordered:
            ordered.append(col)
    return ordered[:limit]


def table_columns(columns: List[str], limit: int = TABLE_COLUMN_LIMIT) -> List[str]:
    keys = [c for c in columns if c not in SKIP_COLUMNS and not c.lower().endswith("_json")]
    picked: List[str] = []
    for name in TABLE_PRIORITY:
        if name in keys and name not in picked:
            picked.append(name)
            if len(picked) >= limit:
                return picked
    for col in keys:
        if col not in picked:
            picked.append(col)
            if len(picked) >= limit:
                break
    return picked
