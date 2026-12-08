"""manifest 与 invoke 入参的 JSON Schema 校验。"""
from __future__ import annotations

import json
import re
from typing import Any

from jsonschema import Draft7Validator
from jsonschema.exceptions import SchemaError, ValidationError

from errors import ManifestError, ToolError

NAME_RE = re.compile(r"^[A-Za-z][A-Za-z0-9_]{0,63}$")
REQUIRED = ("name", "description", "inputSchema", "sideEffect", "image")


def _schema_path(err: ValidationError) -> str:
    parts = [str(p) for p in err.path]
    return ".".join(parts) if parts else "(根)"


def validate_json_schema(schema: Any, *, what: str) -> Draft7Validator:
    if not isinstance(schema, dict):
        raise ManifestError(f"{what} 必须是 JSON 对象，不能是 {type(schema).__name__}")
    try:
        Draft7Validator.check_schema(schema)
    except SchemaError as e:
        raise ManifestError(f"{what} 不是合法 JSON Schema: {e.message}") from e
    return Draft7Validator(schema)


def normalize_manifest(raw: Any, dir_name: str) -> dict[str, Any]:
    if not isinstance(raw, dict):
        raise ManifestError(f"{dir_name}/manifest.json 必须是 JSON 对象")
    missing = [k for k in REQUIRED if k not in raw]
    if missing:
        raise ManifestError(f"{dir_name}/manifest.json 缺字段: {', '.join(missing)}")

    name = raw["name"]
    if not isinstance(name, str) or not NAME_RE.match(name):
        raise ManifestError(
            f"{dir_name}: name 必须是字母开头、仅含字母数字下划线，收到 {name!r}")
    if name != dir_name:
        raise ManifestError(f"{dir_name}: 目录名必须与 manifest.name={name!r} 一致")

    if not isinstance(raw["description"], str) or not raw["description"].strip():
        raise ManifestError(f"{dir_name}: description 不能为空")
    if not isinstance(raw["sideEffect"], bool):
        raise ManifestError(f"{dir_name}: sideEffect 必须是 true/false")
    if not isinstance(raw["image"], str) or not raw["image"].strip():
        raise ManifestError(f"{dir_name}: image 不能为空")

    validator = validate_json_schema(raw["inputSchema"], what=f"{dir_name}.inputSchema")

    env = raw.get("env")
    sandbox = raw.get("sandbox")
    if env is None and sandbox is None:
        raise ManifestError(f"{dir_name}: 必须提供 env(plain|sbx) 或 sandbox(bool)")
    if env is None:
        if not isinstance(sandbox, bool):
            raise ManifestError(f"{dir_name}: sandbox 必须是 true/false")
        env = "sbx" if sandbox else "plain"
    if env not in ("plain", "sbx"):
        raise ManifestError(f"{dir_name}: env 只能是 plain 或 sbx，收到 {env!r}")
    derived = env == "sbx"
    if sandbox is None:
        sandbox = derived
    elif not isinstance(sandbox, bool):
        raise ManifestError(f"{dir_name}: sandbox 必须是 true/false")
    elif sandbox != derived:
        raise ManifestError(
            f"{dir_name}: sandbox={sandbox} 与 env={env} 不一致（sbx 必须配 sandbox=true）")

    out = dict(raw)
    out["env"] = env
    out["sandbox"] = sandbox
    out["_validator"] = validator
    return out


def validate_arguments(manifest: dict[str, Any], arguments: Any) -> dict[str, Any]:
    if arguments is None:
        arguments = {}
    if not isinstance(arguments, dict):
        raise ToolError(
            "schema_invalid",
            f"arguments 必须是 JSON 对象，收到 {type(arguments).__name__}",
            retryable=False,
        )
    validator: Draft7Validator | None = manifest.get("_validator")
    if validator is None:
        validator = validate_json_schema(manifest["inputSchema"], what="inputSchema")
    errors = sorted(validator.iter_errors(arguments), key=lambda e: list(e.path))
    if not errors:
        return arguments
    err = errors[0]
    loc = _schema_path(err)
    raise ToolError(
        "schema_invalid",
        f"参数不符合工具 {manifest['name']} 的 JSON Schema（字段 {loc}）: {err.message}",
        retryable=False,
    )


def public_manifest(manifest: dict[str, Any]) -> dict[str, Any]:
    """GET /tools 返回给页面抄录的字段。去掉内部 validator。"""
    name = manifest["name"]
    schema = manifest["inputSchema"]
    return {
        "name": name,
        "description": manifest["description"],
        "inputSchema": schema,
        "paramSchema": json.dumps(schema, ensure_ascii=False, indent=2),
        "sideEffect": manifest["sideEffect"],
        "sandbox": manifest["sandbox"],
        "env": manifest["env"],
        "image": manifest["image"],
        "endpoint": f"/invoke/{name}",
    }
