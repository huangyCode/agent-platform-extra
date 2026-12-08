"""沙箱容器入口：stdin {"arguments": {...}} → stdout 一行 JSON。

镜像内约定：/tool/handler.py 暴露 invoke()；或环境变量 TOOL_DIR 指向工具目录。
"""
from __future__ import annotations

import importlib.util
import json
import os
import sys
from pathlib import Path

sys.path.insert(0, "/app")
try:
    from errors import ToolError  # type: ignore
except Exception:  # pragma: no cover
    class ToolError(Exception):  # type: ignore
        def __init__(self, code, message, retryable=False):
            self.code, self.message, self.retryable = code, message, retryable


def _load_invoke():
    tool_dir = Path(os.environ.get("TOOL_DIR", "/tool"))
    hp = tool_dir / "handler.py"
    spec = importlib.util.spec_from_file_location("sandboxed_handler", hp)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)  # type: ignore[union-attr]
    mod.ToolError = ToolError
    return mod.invoke


OUT_DIR = Path("/tmp/out")
MAX_OUT_FILES = 10
MAX_OUT_BYTES = 20 * 1024 * 1024


def _collect_outputs() -> list[dict]:
    """收走工具写到 /tmp/out 的产出文件（base64 随结果带出，extra 负责上传落库）。"""
    import base64
    if not OUT_DIR.is_dir():
        return []
    out, total = [], 0
    for p in sorted(OUT_DIR.iterdir())[:MAX_OUT_FILES]:
        if not p.is_file():
            continue
        data = p.read_bytes()
        total += len(data)
        if total > MAX_OUT_BYTES:
            break
        out.append({"name": p.name, "data": base64.b64encode(data).decode()})
    return out


def main() -> None:
    raw = sys.stdin.read() or "{}"
    try:
        body = json.loads(raw)
    except json.JSONDecodeError:
        json.dump({"ok": False, "error": {
            "code": "invalid_json", "message": "沙箱 stdin 不是合法 JSON", "retryable": False,
        }}, sys.stdout)
        return
    args = body.get("arguments") or {}
    try:
        result = _load_invoke()(args)
        body = {"ok": True, "result": result}
        files = _collect_outputs()
        if files:
            body["__files__"] = files
        json.dump(body, sys.stdout, ensure_ascii=False)
    except ToolError as e:
        json.dump({"ok": False, "error": {
            "code": e.code, "message": e.message, "retryable": e.retryable,
        }}, sys.stdout, ensure_ascii=False)
    except Exception as e:
        json.dump({"ok": False, "error": {
            "code": "internal", "message": str(e), "retryable": True,
        }}, sys.stdout, ensure_ascii=False)


if __name__ == "__main__":
    main()
