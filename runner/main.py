"""工具宿主（开发期）：一个进程加载 tools/ 全部工具，统一暴露调用协议。

调用协议见仓库 README《worker ↔ extra 工具调用协议》。
sandbox=false 进程内跑；sandbox=true 走 gVisor，协议对调用方透明。
"""
from __future__ import annotations

import base64
import logging
import os
from concurrent.futures import ThreadPoolExecutor, TimeoutError as FuturesTimeout
from typing import Any

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse

from errors import ToolError, fail_body, ok_body
from idem import IdempotencyStore
from loader import load_tools
from sandbox import invoke_sandbox, is_sandbox
from schemautil import public_manifest, validate_arguments

log = logging.getLogger("extra")
logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")

INVOKE_TIMEOUT_S = int(os.environ.get("INVOKE_TIMEOUT_S", "30"))
_POOL = ThreadPoolExecutor(max_workers=int(os.environ.get("INVOKE_WORKERS", "16")))
IDEM = IdempotencyStore()

app = FastAPI(title="agent-platform-extra runner")
TOOLS = load_tools()


def _error_response(code: str, message: str, retryable: bool = False, status: int = 200):
    body = fail_body(code, message, retryable)
    if status == 200:
        return body
    return JSONResponse(status_code=status, content=body)


def _call_tool(tool: dict[str, Any], arguments: dict[str, Any], ctx: dict[str, Any] | None = None) -> Any:
    if is_sandbox(tool["manifest"]):
        return invoke_sandbox(tool, arguments, INVOKE_TIMEOUT_S, ctx)
    return tool["invoke"](arguments)


def _platform_ctx(request: Request) -> dict[str, Any]:
    """worker 随调用带来的平台上下文：可用文件（只读预签名地址）+ 产出文件落库要的归属信息。"""
    h = request.headers
    ap_files = ""
    if h.get("X-Ap-Files"):
        try:  # worker 发的是 base64(JSON)（头里不能直接放中文文件名）
            ap_files = base64.b64decode(h["X-Ap-Files"]).decode("utf-8")
        except Exception:
            log.warning("X-Ap-Files 解码失败，忽略")
    return {
        "ap_files": ap_files,
        "run_no": h.get("X-Run-No") or "",
        "conversation_no": h.get("X-Conversation-No") or "",
        "agent_no": h.get("X-Agent-No") or "",
    }


def _invoke_once(name: str, tool: dict[str, Any], arguments: dict[str, Any],
                 idem_key: str | None = None, ctx: dict[str, Any] | None = None) -> dict[str, Any]:
    fut = _POOL.submit(_call_tool, tool, arguments, ctx)
    try:
        result = fut.result(timeout=INVOKE_TIMEOUT_S)
    except FuturesTimeout:
        log.warning("invoke 超时 name=%s timeoutS=%s", name, INVOKE_TIMEOUT_S)
        if idem_key:
            # 有副作用的调用超时 ≠ 没执行：后台线程可能还在跑、可能已经改了外部状态。
            # 执行权不释放（同键重试会收到 busy），等后台真正结束再落结果或释放。
            def _settle(f, name=name, key=idem_key):
                try:
                    IDEM.save(name, key, ok_body(f.result()))
                    log.info("超时调用后台完成，已补记幂等结果 name=%s", name)
                except Exception:
                    IDEM.release(name, key)
            fut.add_done_callback(_settle)
        return fail_body(
            "timeout",
            f"工具 {name} 执行超过 {INVOKE_TIMEOUT_S} 秒仍未返回",
            retryable=True,
        )
    return ok_body(result)


AUDIT_LOG = os.environ.get("SANDBOX_AUDIT_LOG", "")


def _audit(name: str, idem_key: str | None, arguments: dict[str, Any], out: dict[str, Any]) -> None:
    """沙箱执行审计：谁(幂等键≈toolCallId)、跑了什么代码、结果摘要。一行一条 JSON。"""
    if not AUDIT_LOG:
        return
    import json, time
    rec = {"ts": time.strftime("%Y-%m-%d %H:%M:%S"), "tool": name, "idem": idem_key,
           "args": arguments, "result": json.dumps(out, ensure_ascii=False)[:1500]}
    with open(AUDIT_LOG, "a", encoding="utf-8") as f:
        f.write(json.dumps(rec, ensure_ascii=False) + "\n")


@app.get("/healthz")
async def healthz():
    return {
        "status": "ok",
        "tools": list(TOOLS),
        "timeoutS": INVOKE_TIMEOUT_S,
    }


@app.get("/tools")
async def list_tools():
    """平台工具页手工录入时，按 README 对照表从这里抄字段。"""
    return {"items": [public_manifest(t["manifest"]) for t in TOOLS.values()]}


@app.post("/invoke/{name}")
async def invoke(name: str, request: Request):
    tool = TOOLS.get(name)
    if tool is None:
        log.warning("invoke 失败：工具不存在 name=%s", name)
        return _error_response("tool_not_found", f"工具不存在: {name}。可用: {', '.join(TOOLS) or '（空）'}")

    try:
        body = await request.json()
    except Exception:
        log.warning("invoke 失败：请求体不是合法 JSON name=%s", name)
        return _error_response("invalid_json", "请求体不是合法 JSON 对象")

    if not isinstance(body, dict):
        log.warning("invoke 失败：请求体不是对象 name=%s", name)
        return _error_response("invalid_json", "请求体必须是 JSON 对象，字段 arguments 放参数")

    idem_key = request.headers.get("X-Idempotency-Key") or request.headers.get("x-idempotency-key")
    if idem_key:
        log.info("invoke %s idempotency_key=%s", name, idem_key)
    guarded = bool(tool["manifest"]["sideEffect"] and idem_key)
    if guarded:
        state, cached = IDEM.begin(name, idem_key)
        if state == "hit":
            log.info("invoke 命中幂等缓存 name=%s", name)
            return cached
        if state == "busy":
            return _error_response("idempotency_in_progress",
                                   f"工具 {name} 的同一次调用正在执行，请稍后用同一个幂等键重试", retryable=True)
        if state == "error":
            return _error_response("idempotency_unavailable",
                                   "幂等缓存暂不可用，为避免重复执行本次拒绝，请稍后重试", retryable=True)

    try:
        arguments = validate_arguments(tool["manifest"], body.get("arguments"))
        log.info("invoke start name=%s", name)
        out = _invoke_once(name, tool, arguments, idem_key if guarded else None, _platform_ctx(request))
        if tool["manifest"]["sandbox"]:
            _audit(name, idem_key, arguments, out)
    except ToolError as e:
        log.warning("invoke 失败 name=%s code=%s retryable=%s msg=%s", name, e.code, e.retryable, e.message)
        out = fail_body(e.code, e.message, e.retryable)
    except Exception as e:
        log.exception("invoke %s internal", name)
        if guarded:
            IDEM.release(name, idem_key)
        return _error_response("internal", f"工具 {name} 实现异常: {e}", retryable=True, status=500)

    if out.get("ok") is True:
        log.info("invoke ok name=%s", name)
    else:
        err = out.get("error") or {}
        log.warning(
            "invoke 失败 name=%s code=%s retryable=%s msg=%s",
            name, err.get("code"), err.get("retryable"), err.get("message"),
        )

    if guarded:
        if out.get("ok") is True:
            IDEM.save(name, idem_key, out)
        elif (out.get("error") or {}).get("code") != "timeout":
            IDEM.release(name, idem_key)  # 明确失败不记结果，允许用同一个键重试；超时由后台回调收尾
    return out
