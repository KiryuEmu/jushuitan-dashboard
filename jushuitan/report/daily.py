"""销售日报: 订单按日期 + 店铺 + 商品聚合, 成本/利润/毛利率计算与 Excel 输出。"""
from __future__ import annotations
import argparse
import csv
import json
import re
import sys
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Tuple

from ..common import HERE, COST_FILENAME

import argparse
import csv
import json
import re
import sys
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Tuple

DEFAULT_OUT_DIR = HERE / 'Daily IO'

SHOP_KEYS = ('shop_name', '店铺名称', '店铺', 'shop', 'shop_title')
DATE_KEYS = ('order_date', '订单日期', 'pay_date', '支付日期', 'created', '下单时间',
             'order_time', '订单时间', 'modified', 'modified_time', '日期')
STATUS_KEYS = ('status', '状态', '订单状态', 'order_status')
ITEMS_KEYS = ('items', 'item_list', 'items_list', 'order_items', 'details', '明细', '商品明细')
NAME_KEYS = ('name', '商品名称', 'sku_name', 'i_name', '商品名', 'title', '商品')
SKU_KEYS = ('sku_id', '商品编码', 'sku_code', '商家编码', 'sku', 'i_id', '款式编码', 'code')
QTY_KEYS = ('qty', 'quantity', '数量', 'num', '商品数量', 'sales_qty')
PRICE_KEYS = ('price', '单价', 'sale_price', '售价', 'unit_price')
AMOUNT_KEYS = ('amount', '金额', '总金额', 'line_amount', '小计', 'total_amount')
COST_KEYS = ('cost_price', '成本价', 'cost', 'avg_cost', 'avg_cost_price', 'unit_cost',
             '平均成本', '平均成本价', '采购价', '进价', 'cost_amount')
ORDER_ID_KEYS = ('o_id', 'so_id', '订单号', '内部订单号', 'order_id', 'order_no')

CANCEL_RE = re.compile(r'cancel|取消|作废|关闭', re.I)


def _setup_console() -> None:
    for stream in (sys.stdout, sys.stderr):
        try:
            if not stream.isatty():
                stream.reconfigure(encoding='utf-8', errors='replace')
        except Exception:
            pass


def to_float(value: Any) -> Optional[float]:
    if value is None:
        return None
    if isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        return float(value)
    text = str(value).strip().replace(',', '').replace('¥', '').replace('￥', '')
    if not text or text in ('-', '--', 'null', 'None', 'nan'):
        return None
    try:
        return float(text)
    except ValueError:
        return None


def _pick_column(columns: Iterable[str], names: Iterable[str]) -> Optional[str]:
    cols = [str(c) for c in columns]
    lower = {c.lower(): c for c in cols}
    for name in names:
        if name in cols:
            return name
        if name.lower() in lower:
            return lower[name.lower()]
    return None


def _pick_value(row: Dict[str, Any], columns: Iterable[str], names: Iterable[str]) -> Any:
    col = _pick_column(columns, names)
    return row.get(col) if col else None


def _parse_items(value: Any) -> Optional[List[Dict[str, Any]]]:
    """items 列: 可能是 list, 也可能是 JSON 字符串。返回 list 或 None。"""
    if isinstance(value, list):
        return [x for x in value if isinstance(x, dict)]
    if isinstance(value, dict):
        return [value]
    if not isinstance(value, str):
        return None
    text = value.strip()
    if not text or text[0] not in '[{':
        return None
    try:
        data = json.loads(text)
    except ValueError:
        return None
    if isinstance(data, dict):
        data = [data]
    if isinstance(data, list):
        return [x for x in data if isinstance(x, dict)]
    return None


def _parse_date(value: Any) -> Optional[datetime]:
    if isinstance(value, datetime):
        return value
    if value is None:
        return None
    text = str(value).strip()
    if not text:
        return None
    match = re.match(r'^(\d{4})[-/.](\d{1,2})[-/.](\d{1,2})', text)
    if match:
        try:
            return datetime(int(match.group(1)), int(match.group(2)), int(match.group(3)))
        except ValueError:
            return None
    match = re.match(r'^(\d{4})(\d{2})(\d{2})', text)
    if match:
        try:
            return datetime(int(match.group(1)), int(match.group(2)), int(match.group(3)))
        except ValueError:
            return None
    return None


def build_cost_lookup(cost_rows: Optional[List[Dict[str, Any]]] = None,
                      cost_columns: Optional[List[str]] = None) -> Dict[str, Any]:
    """商品成本表 -> {'by_sku': {..: 成本价}, 'by_name': {..: 成本价}, 'rows': n}。"""
    lookup: Dict[str, Any] = {'by_sku': {}, 'by_name': {}, 'rows': 0}
    if not cost_rows:
        return lookup
    columns = list(cost_columns or (cost_rows[0].keys() if cost_rows else []))
    sku_col = _pick_column(columns, SKU_KEYS)
    name_col = _pick_column(columns, NAME_KEYS)
    cost_col = _pick_column(columns, COST_KEYS)
    if not cost_col:
        return lookup
    for row in cost_rows:
        cost = to_float(row.get(cost_col))
        if cost is None:
            continue
        lookup['rows'] += 1
        if sku_col:
            sku = str(row.get(sku_col) or '').strip()
            if sku:
                lookup['by_sku'][sku] = cost
        if name_col:
            name = str(row.get(name_col) or '').strip()
            if name:
                lookup['by_name'][name] = cost
    return lookup


def _lookup_cost(item: Dict[str, Any], item_columns: List[str], lookup: Dict[str, Any]) -> Optional[float]:
    cost = to_float(_pick_value(item, item_columns, COST_KEYS))
    if cost is not None:
        return cost
    sku = _pick_value(item, item_columns, SKU_KEYS)
    if sku is not None:
        sku_text = str(sku).strip()
        if sku_text and sku_text in lookup['by_sku']:
            return lookup['by_sku'][sku_text]
    name = _pick_value(item, item_columns, NAME_KEYS)
    if name is not None:
        name_text = str(name).strip()
        if name_text and name_text in lookup['by_name']:
            return lookup['by_name'][name_text]
    return None


def expand_entries(rows: List[Dict[str, Any]], columns: Optional[List[str]] = None,
                   lookup: Optional[Dict[str, Any]] = None,
                   exclude_cancelled: bool = True) -> Tuple[List[Dict[str, Any]], Dict[str, int]]:
    """把订单行(含嵌套 items)或已展开的明细行统一成一条条商品销售记录。"""
    lookup = lookup or {'by_sku': {}, 'by_name': {}, 'rows': 0}
    columns = list(columns or (rows[0].keys() if rows else []))
    items_col = _pick_column(columns, ITEMS_KEYS)
    entries: List[Dict[str, Any]] = []
    stats = {'orders': 0, 'skipped_cancelled': 0, 'skipped_rows': 0, 'items': 0}
    for row in rows:
        if not isinstance(row, dict):
            continue
        status = str(_pick_value(row, columns, STATUS_KEYS) or '')
        is_cancelled = bool(CANCEL_RE.search(status))
        date_raw = _pick_value(row, columns, DATE_KEYS)
        shop = _pick_value(row, columns, SHOP_KEYS)
        shop_text = str(shop).strip() if shop is not None else ''
        nested = _parse_items(row.get(items_col)) if items_col else None
        if nested:
            stats['orders'] += 1
            if is_cancelled and exclude_cancelled:
                stats['skipped_cancelled'] += 1
                continue
            order_id = _pick_value(row, columns, ORDER_ID_KEYS)
            for item in nested:
                item_cols = list(item.keys())
                entry = _make_entry(item, item_cols, date_raw, shop_text, order_id, lookup)
                if entry is None:
                    stats['skipped_rows'] += 1
                    continue
                entries.append(entry)
                stats['items'] += 1
        else:
            # 已经展开的明细行(每行一个商品)
            if items_col and not nested and _pick_column(columns, NAME_KEYS) is None:
                stats['skipped_rows'] += 1
                continue
            if _pick_value(row, columns, NAME_KEYS) is None and _pick_value(row, columns, SKU_KEYS) is None:
                stats['skipped_rows'] += 1
                continue
            stats['orders'] += 1
            if is_cancelled and exclude_cancelled:
                stats['skipped_cancelled'] += 1
                continue
            order_id = _pick_value(row, columns, ORDER_ID_KEYS)
            entry = _make_entry(row, columns, date_raw, shop_text, order_id, lookup)
            if entry is None:
                stats['skipped_rows'] += 1
                continue
            entries.append(entry)
            stats['items'] += 1
    return entries, stats


def _make_entry(item: Dict[str, Any], item_columns: List[str], date_raw: Any, shop: str,
                order_id: Any, lookup: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    qty = to_float(_pick_value(item, item_columns, QTY_KEYS))
    if qty is None:
        qty = 1.0
    price = to_float(_pick_value(item, item_columns, PRICE_KEYS))
    amount = to_float(_pick_value(item, item_columns, AMOUNT_KEYS))
    if amount is None:
        if price is None:
            return None
        amount = qty * price
    if price is None and qty:
        price = amount / qty
    name = _pick_value(item, item_columns, NAME_KEYS)
    name_text = str(name).strip() if name is not None else ''
    sku = _pick_value(item, item_columns, SKU_KEYS)
    sku_text = str(sku).strip() if sku is not None else ''
    if not name_text and not sku_text:
        return None
    date = _parse_date(date_raw)
    cost = _lookup_cost(item, item_columns, lookup)
    return {
        'date': date.strftime('%Y-%m-%d') if date else '',
        'shop': shop or '(未填店铺)',
        'name': name_text or sku_text,
        'sku': sku_text,
        'qty': qty,
        'price': price,
        'amount': amount,
        'cost': cost,
        'order_id': '' if order_id is None else str(order_id),
    }


def _agg_group(entries: List[Dict[str, Any]], key_fields: Tuple[str, ...],
               label_fields: Optional[Tuple[str, ...]] = None) -> List[Dict[str, Any]]:
    groups: Dict[Tuple[str, ...], List[Dict[str, Any]]] = {}
    order: List[Tuple[str, ...]] = []
    for entry in entries:
        key = tuple(entry.get(field) or '' for field in key_fields)
        if key not in groups:
            groups[key] = []
            order.append(key)
        groups[key].append(entry)
    result: List[Dict[str, Any]] = []
    for key in order:
        items = groups[key]
        qty = sum(item['qty'] for item in items)
        amount = sum(item['amount'] for item in items)
        cost_known = [item for item in items if item['cost'] is not None]
        missing = len(items) - len(cost_known)
        complete = missing == 0 and len(items) > 0
        cost_total = sum(item['qty'] * item['cost'] for item in cost_known) if cost_known else None
        profit = (amount - cost_total) if complete else None
        margin = (profit / amount) if complete and amount else None
        unit_cost = (cost_total / qty) if complete and qty else None
        row: Dict[str, Any] = {field: key[i] for i, field in enumerate(key_fields)}
        if label_fields:
            row['label'] = ''
        row.update({
            'qty': qty,
            'amount': round(amount, 2),
            'unit_price': round(amount / qty, 2) if qty else None,
            'unit_cost': round(unit_cost, 4) if unit_cost is not None else None,
            'cost_total': round(cost_total, 2) if cost_total is not None else None,
            'profit': round(profit, 2) if profit is not None else None,
            'margin': margin,
            'cost_complete': complete,
            'missing_cost_items': missing,
        })
        result.append(row)
    return result


def build_report(rows: List[Dict[str, Any]], columns: Optional[List[str]] = None,
                 cost_rows: Optional[List[Dict[str, Any]]] = None,
                 cost_columns: Optional[List[str]] = None,
                 date: Optional[str] = None,
                 all_dates: bool = False,
                 exclude_cancelled: bool = True,
                 source_name: str = '',
                 cost_source_name: str = '') -> Dict[str, Any]:
    lookup = build_cost_lookup(cost_rows, cost_columns)
    entries, stats = expand_entries(rows, columns, lookup, exclude_cancelled)
    available_dates = sorted({entry['date'] for entry in entries if entry['date']})
    chosen = (date or '').strip()
    if all_dates:
        chosen_dates = available_dates
    elif chosen:
        chosen_dates = [chosen]
    else:
        today = datetime.now().strftime('%Y-%m-%d')
        if today in available_dates:
            chosen_dates = [today]
        elif available_dates:
            chosen_dates = [available_dates[-1]]
        else:
            chosen_dates = []
    if chosen_dates:
        wanted = set(chosen_dates)
        entries = [entry for entry in entries if entry['date'] in wanted]
    elif date or all_dates:
        entries = []
    details = _agg_group(entries, ('date', 'shop', 'name', 'sku'))
    details.sort(key=lambda item: (item['date'], item['shop'], -(item['amount'] or 0), item['name']))
    products = _agg_group(entries, ('date', 'name', 'sku'))
    products.sort(key=lambda item: (item['date'], -(item['amount'] or 0), item['name']))
    summary = _agg_group(entries, ('date', 'shop'))
    summary.sort(key=lambda item: (item['date'], -(item['amount'] or 0)))
    total_agg = _agg_group(entries, ('date',)) if entries else []
    total = total_agg[0] if len(total_agg) == 1 else None
    if len(total_agg) > 1:
        total = {
            'qty': sum(row['qty'] for row in total_agg),
            'amount': round(sum(row['amount'] for row in total_agg), 2),
            'unit_price': None,
            'unit_cost': None,
            'cost_total': round(sum(row['cost_total'] for row in total_agg), 2) if all(row['cost_total'] is not None for row in total_agg) else None,
            'profit': round(sum(row['profit'] for row in total_agg), 2) if all(row['profit'] is not None for row in total_agg) else None,
            'margin': None,
            'cost_complete': all(row['cost_complete'] for row in total_agg),
            'missing_cost_items': sum(row['missing_cost_items'] for row in total_agg),
        }
        if total['profit'] is not None and total['amount']:
            total['margin'] = total['profit'] / total['amount']
    entries_without_cost = sum(1 for entry in entries if entry['cost'] is None)
    notes: List[str] = []
    notes.append('数据来源: {}'.format(source_name or '(未命名)'))
    notes.append('统计日期: {}'.format(', '.join(chosen_dates) if chosen_dates else '(无数据)'))
    notes.append('成本价来源: {}'.format(cost_source_name or ('订单商品自带成本字段' if lookup['rows'] == 0 else '商品成本表 + 订单自带字段')))
    if exclude_cancelled:
        notes.append('已排除取消/作废状态的订单 {} 单'.format(stats['skipped_cancelled']))
    else:
        notes.append('未排除取消/作废状态的订单')
    if entries_without_cost:
        notes.append('有 {} 条商品记录缺成本价, 对应的成本合计/利润/毛利率留空(不用 0 代替)'.format(entries_without_cost))
        missing_skus: List[str] = []
        for entry in entries:
            if entry['cost'] is None:
                label = entry.get('sku') or entry.get('name') or ''
                if label and label not in missing_skus:
                    missing_skus.append(str(label))
        if missing_skus:
            shown = ', '.join(missing_skus[:30]) + (' 等' if len(missing_skus) > 30 else '')
            notes.append('缺成本价的商品编码(共 {} 个): {}'.format(len(missing_skus), shown))
        notes.append('缺成本价常见原因: ① 成本价表是旧版抓取的(只含启用普通商品, 漏了组合商品/停用商品), '
                     '请在看板「抓取数据」重新抓一次「商品成本价」(新版会抓全部商品); '
                     '② 新版成本抓取完成后会按空置商品代码自动回填: 组合商品按组合明细汇总, 普通/代发商品查供应商报价, '
                     '结果见成本表的「成本来源」「成本说明」两列; 仍为空说明没有可用来源(例如组合的子件缺成本、供应商未配置有效报价、商品没有成本价), 需在 ERP 补齐; '
                     '③ 订单商品未在聚水潭商品资料建档或未关联(sku_correspond=0), 需在 ERP 里关联商品或补成本价。')
    else:
        notes.append('所有商品记录都有成本价, 利润 = 销售额 - 成本合计, 毛利率 = 利润 / 销售额')
    notes.append('单价为销售额 / 销售数量(加权平均); 成本价为加权平均单位成本')
    return {
        'dates': chosen_dates,
        'date': chosen_dates[0] if len(chosen_dates) == 1 else (','.join(chosen_dates) if chosen_dates else ''),
        'all_dates': bool(all_dates),
        'summary': summary,
        'total': total,
        'details': details,
        'products': products,
        'stats': stats,
        'entries': len(entries),
        'entries_without_cost': entries_without_cost,
        'excluded_cancelled': stats['skipped_cancelled'],
        'cost_lookup_rows': lookup['rows'],
        'notes': notes,
        'source_name': source_name,
        'cost_source_name': cost_source_name,
    }


# ---- Excel 输出 ----
SUMMARY_HEADERS = ['日期', '店铺名称', '当日全商品总销售额', '当日总成本', '当日利润', '当日毛利率', '销售数量', '成本完整']
SUMMARY_FIELDS = ['date', 'shop', 'amount', 'cost_total', 'profit', 'margin', 'qty', 'cost_complete']
DETAIL_HEADERS = ['日期', '店铺名称', '商品名称', '商品编码', '销售数量', '单价', '总销售额',
                  '单商品成本价', '成本合计', '利润', '毛利率', '缺成本价行数']
DETAIL_FIELDS = ['date', 'shop', 'name', 'sku', 'qty', 'unit_price', 'amount',
                 'unit_cost', 'cost_total', 'profit', 'margin', 'missing_cost_items']
PRODUCT_HEADERS = ['日期', '商品名称', '商品编码', '销售数量', '单价', '总销售额',
                   '单商品成本价', '成本合计', '利润', '毛利率', '缺成本价行数']
PRODUCT_FIELDS = ['date', 'name', 'sku', 'qty', 'unit_price', 'amount',
                  'unit_cost', 'cost_total', 'profit', 'margin', 'missing_cost_items']
MONEY_HEADERS = {'当日全商品总销售额', '当日总成本', '当日利润', '总销售额', '成本合计', '利润'}
PRICE_HEADERS = {'单价', '单商品成本价'}
PERCENT_HEADERS = {'当日毛利率', '毛利率'}


def _write_sheet(ws, headers: List[str], rows: List[List[Any]], money_cols: List[int],
                 price_cols: List[int], pct_cols: List[int], total_row: Optional[List[Any]] = None) -> None:
    from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
    from openpyxl.utils import get_column_letter

    thin = Side(style='thin', color='D0D7E2')
    border = Border(left=thin, right=thin, top=thin, bottom=thin)
    header_fill = PatternFill('solid', fgColor='1F4E79')
    header_font = Font(color='FFFFFF', bold=True, size=11)
    ws.append(headers)
    for col_idx in range(1, len(headers) + 1):
        cell = ws.cell(row=1, column=col_idx)
        cell.fill = header_fill
        cell.font = header_font
        cell.alignment = Alignment(horizontal='center', vertical='center', wrap_text=True)
        cell.border = border
    ws.row_dimensions[1].height = 28
    ws.freeze_panes = 'A2'
    for values in rows:
        ws.append(values)
    if total_row is not None:
        ws.append(total_row)
    last_data_row = 1 + len(rows)
    for row_idx in range(2, last_data_row + 1):
        for col_idx in range(1, len(headers) + 1):
            cell = ws.cell(row=row_idx, column=col_idx)
            cell.border = border
            header = headers[col_idx - 1]
            if col_idx - 1 in money_cols:
                cell.number_format = '#,##0.00'
            elif col_idx - 1 in price_cols:
                cell.number_format = '#,##0.0000'
            elif col_idx - 1 in pct_cols:
                cell.number_format = '0.00%'
            elif header == '销售数量':
                cell.number_format = '0.##'
    if total_row is not None:
        row_idx = last_data_row + 1
        for col_idx in range(1, len(headers) + 1):
            cell = ws.cell(row=row_idx, column=col_idx)
            cell.font = Font(bold=True)
            cell.border = border
            header = headers[col_idx - 1]
            if col_idx - 1 in money_cols:
                cell.number_format = '#,##0.00'
            elif col_idx - 1 in price_cols:
                cell.number_format = '#,##0.0000'
            elif col_idx - 1 in pct_cols:
                cell.number_format = '0.00%'
            elif header == '销售数量':
                cell.number_format = '0.##'
    try:
        ws.auto_filter.ref = 'A1:{}{}'.format(get_column_letter(len(headers)), max(1, last_data_row))
    except Exception:
        pass
    for col_idx, header in enumerate(headers, start=1):
        width = 12
        for row_idx in range(1, (2 + len(rows)) if total_row is None else (3 + len(rows))):
            value = ws.cell(row=row_idx, column=col_idx).value
            if value is None:
                continue
            text = str(value)
            if isinstance(value, float):
                text = '{:.2f}'.format(value)
            size = sum(2 if ord(ch) > 127 else 1 for ch in text)
            width = max(width, min(40, size + 3))
        ws.column_dimensions[get_column_letter(col_idx)].width = width


def write_report_xlsx(report: Dict[str, Any], out_dir: Optional[Path] = None,
                      filename: Optional[str] = None) -> Path:
    try:
        from openpyxl import Workbook
        from openpyxl.styles import Alignment, Font
    except ImportError:
        raise RuntimeError('生成 Excel 需要 openpyxl: python -m pip install openpyxl')
    out_dir = Path(out_dir or DEFAULT_OUT_DIR)
    out_dir.mkdir(parents=True, exist_ok=True)
    if not filename:
        date_part = (report.get('date') or 'all').replace(',', '_')
        stamp = datetime.now().strftime('%Y-%m-%d_%H-%M-%S')
        base = '销售日报_{}_{}'.format(date_part, stamp)
        filename = base + '.xlsx'
        seq = 2
        while (out_dir / filename).exists():
            filename = '{}_{}.xlsx'.format(base, seq)
            seq += 1
    path = out_dir / filename
    wb = Workbook()
    ws = wb.active
    ws.title = '日报汇总'
    money_cols = [i for i, h in enumerate(SUMMARY_HEADERS) if h in MONEY_HEADERS]
    price_cols = [i for i, h in enumerate(SUMMARY_HEADERS) if h in PRICE_HEADERS]
    pct_cols = [i for i, h in enumerate(SUMMARY_HEADERS) if h in PERCENT_HEADERS]
    summary_rows = []
    for row in report['summary']:
        values = []
        for field in SUMMARY_FIELDS:
            value = row.get(field)
            if field == 'cost_complete':
                value = '是' if value else '否(缺成本价)'
            values.append(value)
        summary_rows.append(values)
    total_row = None
    total = report.get('total')
    if total:
        total_label = '合计(全部店铺)' if len(report.get('dates') or []) <= 1 else '合计(全部店铺/全部日期)'
        total_row = [total_label, '', total.get('amount'), total.get('cost_total'),
                     total.get('profit'), total.get('margin'), total.get('qty'),
                     '是' if total.get('cost_complete') else '否(缺成本价)']
    _write_sheet(ws, SUMMARY_HEADERS, summary_rows, money_cols, price_cols, pct_cols, total_row)

    def _detail_rows(records: List[Dict[str, Any]], headers: List[str], fields: List[str]) -> List[List[Any]]:
        out = []
        for row in records:
            values = []
            for field in fields:
                value = row.get(field)
                if field == 'missing_cost_items' and not value:
                    value = None
                if field == 'unit_cost':
                    value = round(value, 4) if value is not None else None
                elif field == 'unit_price':
                    value = round(value, 2) if value is not None else None
                values.append(value)
            out.append(values)
        return out

    ws2 = wb.create_sheet('商品明细')
    _write_sheet(ws2, DETAIL_HEADERS, _detail_rows(report['details'], DETAIL_HEADERS, DETAIL_FIELDS),
                 [i for i, h in enumerate(DETAIL_HEADERS) if h in MONEY_HEADERS],
                 [i for i, h in enumerate(DETAIL_HEADERS) if h in PRICE_HEADERS],
                 [i for i, h in enumerate(DETAIL_HEADERS) if h in PERCENT_HEADERS])
    ws3 = wb.create_sheet('商品汇总')
    _write_sheet(ws3, PRODUCT_HEADERS, _detail_rows(report['products'], PRODUCT_HEADERS, PRODUCT_FIELDS),
                 [i for i, h in enumerate(PRODUCT_HEADERS) if h in MONEY_HEADERS],
                 [i for i, h in enumerate(PRODUCT_HEADERS) if h in PRICE_HEADERS],
                 [i for i, h in enumerate(PRODUCT_HEADERS) if h in PERCENT_HEADERS])
    ws4 = wb.create_sheet('说明')
    ws4.append(['项目', '值'])
    for row in report.get('notes') or []:
        ws4.append(['说明', row])
    ws4.append(['汇总行数', len(report['summary'])])
    ws4.append(['商品明细行数', len(report['details'])])
    ws4.append(['商品汇总行数', len(report['products'])])
    header_font = Font(color='FFFFFF', bold=True)
    for cell in ws4[1]:
        cell.font = header_font
    ws4.column_dimensions['A'].width = 14
    ws4.column_dimensions['B'].width = 90
    for row in ws4.iter_rows(min_row=2):
        row[1].alignment = Alignment(wrap_text=True, vertical='top')
    wb.save(str(path))
    return path


# ---- 独立命令行 ----
def read_table(path: Path) -> Tuple[List[str], List[Dict[str, Any]]]:
    path = Path(path)
    suffix = path.suffix.lower()
    if suffix == '.xlsx':
        try:
            import openpyxl
        except ImportError:
            raise RuntimeError('读取 Excel 需要 openpyxl: python -m pip install openpyxl')
        wb = openpyxl.load_workbook(str(path), read_only=True, data_only=True)
        try:
            ws = wb[wb.sheetnames[0]]
            iterator = ws.iter_rows(values_only=True)
            try:
                header = next(iterator)
            except StopIteration:
                return [], []
            columns = [str(c) if c is not None else '' for c in header]
            rows = []
            for values in iterator:
                row = {columns[i]: values[i] for i in range(min(len(columns), len(values)))}
                if any(v is not None and str(v).strip() != '' for v in row.values()):
                    rows.append(row)
            return columns, rows
        finally:
            wb.close()
    if suffix == '.jsonl':
        rows = []
        columns: List[str] = []
        with path.open('r', encoding='utf-8') as handle:
            for line in handle:
                line = line.strip()
                if not line:
                    continue
                try:
                    obj = json.loads(line)
                except ValueError:
                    continue
                if isinstance(obj, dict):
                    rows.append(obj)
                    for key in obj.keys():
                        if key not in columns:
                            columns.append(key)
        return columns, rows
    if suffix in ('.csv', '.tsv'):
        with path.open('r', encoding='utf-8-sig', newline='') as handle:
            reader = csv.DictReader(handle, delimiter='\t' if suffix == '.tsv' else ',')
            rows = [row for row in reader]
            columns = list(reader.fieldnames or [])
            return columns, rows
    raise RuntimeError('不支持的输入文件: {} (支持 xlsx/csv/jsonl)'.format(path))


def main(argv: Optional[List[str]] = None) -> int:
    _setup_console()
    parser = argparse.ArgumentParser(description='从抓取的订单数据生成销售日报 Excel')
    parser.add_argument('--input', required=True, help='订单数据文件(xlsx/csv/jsonl), 如 Daily IO/orders_xxx.xlsx')
    parser.add_argument('--cost', default='', help='可选: 自定义成本表; 省略时自动读取订单文件同目录的固定成本表 商品成本价.xlsx')
    parser.add_argument('--date', default='', help='统计日期 YYYY-MM-DD; 默认今天(没有今天的订单则取数据里最新一天)')
    parser.add_argument('--all-dates', action='store_true', help='输出数据里所有日期的日报')
    parser.add_argument('--include-cancelled', action='store_true', help='把取消/作废订单也算进去')
    parser.add_argument('--out-dir', default=str(DEFAULT_OUT_DIR))
    args = parser.parse_args(argv)
    columns, rows = read_table(Path(args.input))
    cost_rows = cost_columns = None
    # 成本表固定文件名: 未指定 --cost 时直接读订单文件同目录的 商品成本价.xlsx(每次抓取会覆盖替换)
    cost_path = Path(args.cost) if args.cost else Path(args.input).resolve().parent / COST_FILENAME
    cost_used = False
    if args.cost or cost_path.exists():
        cost_columns, cost_rows = read_table(cost_path)
        cost_used = True
    report = build_report(rows, columns, cost_rows, cost_columns, date=args.date,
                          all_dates=args.all_dates,
                          exclude_cancelled=not args.include_cancelled,
                          source_name=Path(args.input).name,
                          cost_source_name=cost_path.name if cost_used else '')
    if not report['entries']:
        log_text('没有可用于生成日报的订单明细(检查日期/状态/商品明细字段)')
        return 2
    path = write_report_xlsx(report, Path(args.out_dir))
    log_text('销售日报已生成: {}'.format(path))
    log_text('日期: {}  商品明细 {} 行  店铺汇总 {} 行  缺成本价 {} 条'.format(
        report['date'], len(report['details']), len(report['summary']), report['entries_without_cost']))
    total = report.get('total') or {}
    if total:
        log_text('当日总销售额: {}  总成本: {}  利润: {}  毛利率: {}'.format(
                 total.get('amount'), total.get('cost_total'), total.get('profit'),
                 '{:.2%}'.format(total['margin']) if total.get('margin') is not None else '—'))
    return 0


def log_text(message: str) -> None:
    try:
        print(message, flush=True)
    except Exception:
        pass


if __name__ == '__main__':
    sys.exit(main())