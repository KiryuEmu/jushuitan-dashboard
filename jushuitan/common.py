"""公共常量、控制台编码、日志与时间解析。"""
from __future__ import annotations
import os
import sys
from datetime import datetime
from pathlib import Path
from typing import Any, Optional

from . import __version__ as VERSION

PROD_URL = "https://open.erp321.com/api/open/query.aspx"
SANDBOX_URL = "https://c.jushuitan.com/api/open/query.aspx"
TIME_FMT = "%Y-%m-%d %H:%M:%S"
DAILY_DIR = "Daily IO"
TIME_NAME_FMT = "%Y-%m-%d_%H-%M-%S"
# 成本表固定文件名(不按日期命名): 每次抓取成功后覆盖替换, 看板/日报读取时只认这个文件
COST_STEM = "商品成本价"
COST_FILENAME = COST_STEM + ".xlsx"

# 数据目录: 源码版 = 项目根目录; 打包版 = exe 所在目录 (__file__ 在 _internal 里只读)
if getattr(sys, "frozen", False):
    HERE = Path(sys.executable).resolve().parent
else:
    HERE = Path(__file__).resolve().parent.parent

def _setup_console() -> None:
    """Windows 下把重定向输出统一成 UTF-8, 避免中文乱码写进文件或管道。"""
    for stream in (sys.stdout, sys.stderr):
        try:
            if not stream.isatty():
                stream.reconfigure(encoding="utf-8")
        except (AttributeError, ValueError, OSError):
            pass


_setup_console()


def log(msg: str, level: str = "INFO") -> None:
    ts = datetime.now().strftime("%H:%M:%S")
    stream = sys.stderr if level in ("WARN", "ERROR") else sys.stdout
    print("[{}] {:<5} {}".format(ts, level, msg), file=stream, flush=True)

def parse_dt(text: Optional[str]) -> Optional[datetime]:
    if not text:
        return None
    text = text.strip()
    if text.isdigit():
        return datetime.fromtimestamp(int(text))
    for fmt in (TIME_FMT, "%Y-%m-%d", "%Y/%m/%d", "%Y-%m-%dT%H:%M:%S", "%Y-%m-%d %H:%M"):
        try:
            return datetime.strptime(text, fmt)
        except ValueError:
            continue
    raise SystemExit("无法识别的时间格式: {!r} (建议 yyyy-MM-dd HH:mm:ss)".format(text))


def fmt_dt(dt: datetime) -> str:
    return dt.strftime(TIME_FMT)


def truthy(value: Any, default: bool = False) -> bool:
    if value is None or value == "":
        return default
    if isinstance(value, bool):
        return value
    return str(value).strip().lower() in ("1", "yes", "true", "on", "y")
