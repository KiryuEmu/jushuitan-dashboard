"""配置读取 (config.ini): [auth] / [api] / [output]。"""
from __future__ import annotations
import configparser
import os
from pathlib import Path
from typing import Optional

from .common import DAILY_DIR, PROD_URL

DEFAULTS = {
    "api": {
        "base_url": PROD_URL,
        "timeout": "30",
        "retries": "3",
        "sleep": "0.15",
        "page_size": "50",
        "window_days": "7",
        "max_pages": "2000",
    },
    "auth": {
        "partnerid": "",
        "partnerkey": "",
        "token": "",
        "token_cache": ".jst_token.json",
    },
    "output": {
        "dir": DAILY_DIR,
        "format": "xlsx",
        "cn_headers": "yes",
        "name_by_time": "1",
        "merge_sheets": "1",
        "sqlite_file": "jst.db",
    },
}

class Config(object):
    def __init__(self, path: Optional[Path]):
        self.path = path
        self.cp = configparser.ConfigParser()
        for section, values in DEFAULTS.items():
            self.cp[section] = dict(values)
        if path and path.exists():
            self.cp.read(path, encoding="utf-8-sig")  # 兼容记事本保存带 BOM 的 UTF-8

    def get(self, section: str, key: str) -> str:
        env_key = "JST_" + key.upper()
        if env_key in os.environ and os.environ[env_key].strip():
            return os.environ[env_key].strip()
        return self.cp.get(section, key, fallback="")

    def getint(self, section: str, key: str, default: int = 0) -> int:
        try:
            return int(float(self.get(section, key) or default))
        except (TypeError, ValueError):
            return default

    def getfloat(self, section: str, key: str, default: float = 0.0) -> float:
        try:
            return float(self.get(section, key) or default)
        except (TypeError, ValueError):
            return default

    def save(self) -> None:
        assert self.path is not None
        with open(self.path, "w", encoding="utf-8") as fh:
            self.cp.write(fh)
