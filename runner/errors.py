"""工具错误：业务失败走 200+ok:false，实现缺陷走 500。

message 写完整人话，worker 原样喂给模型自愈，不要堆栈、不要内部字段名。
"""
from __future__ import annotations

from typing import Any


class ToolError(Exception):
    def __init__(self, code: str, message: str, retryable: bool = False):
        self.code = code
        self.message = message
        self.retryable = retryable
        super().__init__(message)

    def as_error(self) -> dict[str, Any]:
        return {"code": self.code, "message": self.message, "retryable": self.retryable}


class ManifestError(Exception):
    """manifest.json 不合法，加载期直接失败，不要带着坏工具启动。"""


def fail_body(code: str, message: str, retryable: bool = False) -> dict[str, Any]:
    return {"ok": False, "error": {"code": code, "message": message, "retryable": retryable}}


def ok_body(result: Any) -> dict[str, Any]:
    return {"ok": True, "result": result}
