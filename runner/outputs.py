"""沙箱产出文件落库：沙箱把 /tmp/out 里的文件随结果带出（base64），这里转交后端 /internal/files
写进对象存储 + ap_file，返回文件编号给模型。沙箱自己碰不到存储凭证，也不知道后端地址。"""
from __future__ import annotations

import base64
import logging
import mimetypes
import os
from typing import Any

import httpx

from errors import ToolError

log = logging.getLogger("extra.outputs")

BACKEND_URL = os.environ.get("BACKEND_URL", "http://127.0.0.1:8088")
INTERNAL_TOKEN = os.environ.get("INTERNAL_TOKEN", "")


def upload_outputs(files: list[dict[str, Any]], ctx: dict[str, Any], tool_name: str) -> list[dict[str, Any]]:
    if not ctx.get("agent_no"):
        raise ToolError("output_unbound", "工具产出了文件，但请求没带智能体信息，无法落库", False)
    refs = []
    with httpx.Client(timeout=30, trust_env=False) as client:
        for f in files:
            name = f.get("name") or "output"
            data = base64.b64decode(f.get("data") or "")
            mime = mimetypes.guess_type(name)[0] or "application/octet-stream"
            headers = {"X-Internal-Token": INTERNAL_TOKEN} if INTERNAL_TOKEN else {}
            r = client.post(f"{BACKEND_URL}/internal/files", headers=headers,
                            data={"agentNo": ctx.get("agent_no", ""), "conversationNo": ctx.get("conversation_no", ""),
                                  "runNo": ctx.get("run_no", ""), "tool": tool_name},
                            files={"file": (name, data, mime)})
            if r.status_code != 200:
                raise ToolError("output_upload_failed", f"产出文件 {name} 落库失败：HTTP {r.status_code} {r.text[:200]}", True)
            body = r.json()
            refs.append({"file_no": body["fileNo"], "name": body["name"], "size_bytes": body["sizeBytes"],
                         "mime_type": body["mimeType"]})
            log.info("产出文件已落库 tool=%s file=%s name=%s", tool_name, body["fileNo"], name)
    return refs
