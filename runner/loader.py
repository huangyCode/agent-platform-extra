"""工具加载器：扫描 tools/ 目录，加载并校验每个工具的 manifest.json 与 handler.py。

约定（新增工具照抄任一现有目录）：
  tools/<name>/manifest.json   名称/描述/inputSchema/sideEffect/sandbox|env/image
  tools/<name>/handler.py      必须暴露 invoke(arguments: dict) -> Any
                               业务失败 raise ToolError(code, message, retryable)
开发期 runner 一个进程加载全部；sandbox=true 的工具 invoke 时进 gVisor，不在加载期执行。
"""
from __future__ import annotations

import importlib.util
import json
from pathlib import Path

from errors import ManifestError, ToolError  # noqa: F401
from schemautil import normalize_manifest

TOOLS_DIR = Path(__file__).resolve().parent.parent / "tools"


def load_tools() -> dict[str, dict]:
    """返回 {name: {"manifest", "invoke", "dir"}}。任一 manifest 不合法则直接抛错。"""
    tools: dict[str, dict] = {}
    if not TOOLS_DIR.is_dir():
        raise ManifestError(f"找不到 tools 目录: {TOOLS_DIR}")
    for d in sorted(TOOLS_DIR.iterdir()):
        if not d.is_dir() or d.name.startswith(("_", ".")):
            continue
        mf, hp = d / "manifest.json", d / "handler.py"
        if not (mf.exists() and hp.exists()):
            continue
        try:
            raw = json.loads(mf.read_text(encoding="utf-8"))
        except json.JSONDecodeError as e:
            raise ManifestError(f"{d.name}/manifest.json JSON 不合法: {e}") from e
        manifest = normalize_manifest(raw, d.name)

        spec = importlib.util.spec_from_file_location(f"tools.{d.name}.handler", hp)
        mod = importlib.util.module_from_spec(spec)          # type: ignore[arg-type]
        spec.loader.exec_module(mod)                          # type: ignore[union-attr]
        mod.ToolError = ToolError
        if not callable(getattr(mod, "invoke", None)):
            raise ManifestError(f"{d.name}/handler.py 必须暴露 invoke(arguments)")
        tools[manifest["name"]] = {
            "manifest": manifest,
            "invoke": mod.invoke,
            "dir": d,
        }
    return tools
