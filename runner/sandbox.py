"""沙箱执行分流：sandbox=false 进程内跑；true 用 gVisor(runsc) 拉镜像、传参、收结果、销毁。

对 worker / 网关完全透明，仍然是 POST /invoke/{name}。
容器协议：stdin 一行 JSON {"arguments": {...}}，stdout 一行
{"ok": true, "result": ...} 或 {"ok": false, "error": {code, message, retryable}}。
"""
from __future__ import annotations

import json
import logging
import os
import shutil
import subprocess
from pathlib import Path
from typing import Any

from errors import ToolError

log = logging.getLogger("extra.sandbox")

ROOT = Path(__file__).resolve().parent.parent
ENTRYPOINT = ROOT / "tools" / "_sandbox" / "entrypoint.py"
DEFAULT_TIMEOUT = int(os.environ.get("INVOKE_TIMEOUT_S", "30"))


def is_sandbox(manifest: dict[str, Any]) -> bool:
    return bool(manifest.get("sandbox")) or manifest.get("env") == "sbx"


def _runtime_flag() -> list[str]:
    runtime = os.environ.get("SANDBOX_RUNTIME", "runsc")
    if not runtime or runtime == "none":
        return []
    return ["--runtime", runtime]


def _docker_bin() -> str:
    docker = shutil.which("docker")
    if not docker:
        log.warning("沙箱不可用：找不到 docker 命令")
        raise ToolError(
            "sandbox_unavailable",
            "沙箱执行需要本机 docker，当前找不到 docker 命令。演示工具 sql_query/web_search 不走沙箱。",
            retryable=True,
        )
    return docker


def _run(cmd: list[str], payload: str, timeout_s: int, env: dict[str, str] | None = None) -> str:
    try:
        proc = subprocess.run(
            cmd,
            input=payload,
            env=env,
            capture_output=True,
            text=True,
            timeout=timeout_s,
            check=False,
        )
    except subprocess.TimeoutExpired as e:
        log.warning("沙箱执行超时 timeoutS=%s", timeout_s)
        raise ToolError(
            "sandbox_timeout",
            f"沙箱执行超过 {timeout_s} 秒，容器已要求销毁",
            retryable=True,
        ) from e
    except FileNotFoundError as e:
        raise ToolError("sandbox_unavailable", f"无法启动沙箱: {e}", retryable=True) from e

    if proc.returncode != 0:
        err = (proc.stderr or proc.stdout or "").strip() or f"exit {proc.returncode}"
        if "unknown runtime" in err or "runsc" in err.lower():
            log.warning("沙箱不可用：gVisor runsc 异常 err=%s", err[:300])
            raise ToolError(
                "sandbox_unavailable",
                f"gVisor runsc 不可用（{err[:300]}）。联调机未装 runsc 时，沙箱工具不能跑；演示两工具不受影响。",
                retryable=True,
            )
        log.warning("沙箱进程异常退出 err=%s", err[:500])
        raise ToolError("sandbox_failed", f"沙箱进程异常退出: {err[:500]}", retryable=True)
    return proc.stdout


def _parse_stdout(stdout: str) -> tuple[Any, list]:
    text = stdout.strip()
    if not text:
        raise ToolError("sandbox_failed", "沙箱没有写出任何结果", retryable=True)
    for line in reversed(text.splitlines()):
        line = line.strip()
        if line.startswith("{"):
            try:
                data = json.loads(line)
            except json.JSONDecodeError:
                continue
            if not isinstance(data, dict) or "ok" not in data:
                continue
            if data.get("ok"):
                return data.get("result"), data.get("__files__") or []
            err = data.get("error") or {}
            raise ToolError(
                str(err.get("code") or "sandbox_failed"),
                str(err.get("message") or "沙箱内工具失败"),
                bool(err.get("retryable", False)),
            )
    raise ToolError("sandbox_failed", f"沙箱输出不是约定 JSON: {text[:300]}", retryable=True)


def invoke_sandbox(tool: dict[str, Any], arguments: dict[str, Any], timeout_s: int = DEFAULT_TIMEOUT,
                   ctx: dict[str, Any] | None = None) -> Any:
    """ctx：本次调用的平台上下文（ap_files=可用文件及其沙箱只读地址，run_no/conversation_no/agent_no
    用于产出文件落库），由 main 从 worker 的请求头里取。"""
    ctx = ctx or {}
    docker = _docker_bin()
    payload = json.dumps({"arguments": arguments}, ensure_ascii=False)
    mode = os.environ.get("SANDBOX_MODE", "image")
    runtime = _runtime_flag()
    manifest = tool["manifest"]
    # 网络默认 none；需要访问业务 API 的工具在 manifest 写 sandboxNetwork，
    # 指向一个 --internal 网络（只挂了该业务 API，出不了公网、碰不到宿主机和数据库）。
    network = manifest.get("sandboxNetwork") or "none"
    # 凭证由 extra 从自己的环境变量注入容器，模型和代码参数里都不出现。
    # 用 `-e KEY`（不带值）从 docker 子进程环境继承，值不出现在命令行/ps 里。
    # dry_run=true 时按 sandboxEnvDryRun 换成只读凭证：预览阶段从权限上就发不了券。
    child_env = dict(os.environ)
    if arguments.get("dry_run"):
        for key, src in (manifest.get("sandboxEnvDryRun") or {}).items():
            child_env[key] = os.environ.get(src, "")
    env_flags: list[str] = []
    for key in manifest.get("sandboxEnv") or []:
        if child_env.get(key):
            env_flags += ["-e", key]
    # 本次可用的文件：只有短时效只读地址，经环境变量交给沙箱里的 apfiles
    if ctx.get("ap_files"):
        child_env["AP_FILES"] = ctx["ap_files"]
        env_flags += ["-e", "AP_FILES"]
    mem_mb = int(manifest.get("sandboxMemoryMB") or 256)
    tmp_mb = int(manifest.get("sandboxTmpMB") or 16)
    base = [
        docker, "run", "--rm", "-i",
        f"--network={network}",
        f"--memory={mem_mb}m",
        "--cpus=1",
        "--pids-limit=64",
        "--read-only", "--tmpfs", f"/tmp:size={tmp_mb}m",
        "--cap-drop=ALL",
        "--security-opt=no-new-privileges",
        "--user=65534:65534",
        *env_flags,
        *runtime,
    ]

    if mode == "bind":
        tool_dir: Path = tool["dir"]
        image = os.environ.get("SANDBOX_BIND_IMAGE", "python:3.12-slim")
        cmd = [
            *base,
            "-v", f"{tool_dir}:/tool:ro",
            "-v", f"{ENTRYPOINT}:/app/entrypoint.py:ro",
            "-v", f"{Path(__file__).parent / 'errors.py'}:/app/errors.py:ro",
            "-e", "TOOL_DIR=/tool",
            "-w", "/app",
            image,
            "python", "/app/entrypoint.py",
        ]
    else:
        image = manifest["image"]
        cmd = [*base, image]

    result, files = _parse_stdout(_run(cmd, payload, timeout_s, child_env))
    if files:
        from outputs import upload_outputs
        refs = upload_outputs(files, ctx, tool["manifest"]["name"])
        if isinstance(result, dict):
            result["output_files"] = refs
        else:
            result = {"result": result, "output_files": refs}
    return result
