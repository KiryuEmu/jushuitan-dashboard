"""异常类型(统一从包根部导出, 调用方按需捕获)。"""
from __future__ import annotations
from typing import Any


class JstApiError(RuntimeError):
    def __init__(self, message: str, code: Any = None, payload: Any = None):
        super().__init__(message)
        self.code = code
        self.payload = payload


class WebError(RuntimeError):
    """网页抓取过程中的可读错误。"""
