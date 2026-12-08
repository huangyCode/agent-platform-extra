"""manifest 校验与失败文案。"""
from __future__ import annotations

import unittest

from errors import ManifestError, ToolError
from schemautil import normalize_manifest, validate_arguments


VALID = {
    "name": "sql_query",
    "description": "只读查询",
    "inputSchema": {
        "type": "object",
        "properties": {"sql": {"type": "string"}},
        "required": ["sql"],
    },
    "sideEffect": False,
    "sandbox": False,
    "env": "plain",
    "image": "registry.internal/tools/sql-query:0.1",
}


class ManifestTests(unittest.TestCase):
    def test_ok(self):
        m = normalize_manifest(VALID, "sql_query")
        self.assertFalse(m["sandbox"])
        self.assertEqual(m["env"], "plain")

    def test_env_sbx_must_match_sandbox(self):
        raw = dict(VALID, env="sbx", sandbox=False)
        with self.assertRaises(ManifestError):
            normalize_manifest(raw, "sql_query")

    def test_derive_sandbox_from_env(self):
        raw = {k: v for k, v in VALID.items() if k != "sandbox"}
        raw["env"] = "plain"
        m = normalize_manifest(raw, "sql_query")
        self.assertFalse(m["sandbox"])

    def test_bad_name(self):
        with self.assertRaises(ManifestError):
            normalize_manifest(dict(VALID, name="sql-query"), "sql-query")

    def test_dir_must_match_name(self):
        with self.assertRaises(ManifestError):
            normalize_manifest(VALID, "other")

    def test_schema_invalid_arguments(self):
        m = normalize_manifest(VALID, "sql_query")
        with self.assertRaises(ToolError) as ctx:
            validate_arguments(m, {})
        self.assertEqual(ctx.exception.code, "schema_invalid")
        self.assertIn("sql", ctx.exception.message)

    def test_valid_arguments(self):
        m = normalize_manifest(VALID, "sql_query")
        args = validate_arguments(m, {"sql": "SELECT 1"})
        self.assertEqual(args["sql"], "SELECT 1")

    def test_arguments_none_becomes_empty(self):
        m = normalize_manifest(VALID, "sql_query")
        with self.assertRaises(ToolError) as ctx:
            validate_arguments(m, None)
        self.assertEqual(ctx.exception.code, "schema_invalid")

    def test_arguments_must_be_object(self):
        m = normalize_manifest(VALID, "sql_query")
        with self.assertRaises(ToolError) as ctx:
            validate_arguments(m, ["SELECT 1"])
        self.assertEqual(ctx.exception.code, "schema_invalid")
        self.assertIn("JSON 对象", ctx.exception.message)

    def test_missing_required_fields(self):
        with self.assertRaises(ManifestError) as ctx:
            normalize_manifest({"name": "sql_query"}, "sql_query")
        self.assertIn("缺字段", str(ctx.exception))

    def test_empty_description(self):
        with self.assertRaises(ManifestError):
            normalize_manifest(dict(VALID, description="  "), "sql_query")

    def test_side_effect_must_be_bool(self):
        with self.assertRaises(ManifestError):
            normalize_manifest(dict(VALID, sideEffect="false"), "sql_query")

    def test_empty_image(self):
        with self.assertRaises(ManifestError):
            normalize_manifest(dict(VALID, image=""), "sql_query")

    def test_bad_env(self):
        with self.assertRaises(ManifestError):
            normalize_manifest(dict(VALID, env="docker"), "sql_query")

    def test_need_env_or_sandbox(self):
        raw = {k: v for k, v in VALID.items() if k not in ("env", "sandbox")}
        with self.assertRaises(ManifestError):
            normalize_manifest(raw, "sql_query")

    def test_derive_env_from_sandbox_true(self):
        raw = {k: v for k, v in VALID.items() if k != "env"}
        raw["sandbox"] = True
        m = normalize_manifest(raw, "sql_query")
        self.assertEqual(m["env"], "sbx")
        self.assertTrue(m["sandbox"])

    def test_not_json_object(self):
        with self.assertRaises(ManifestError):
            normalize_manifest([], "sql_query")

    def test_bad_input_schema(self):
        with self.assertRaises(ManifestError):
            normalize_manifest(dict(VALID, inputSchema="not-schema"), "sql_query")

    def test_name_must_start_with_letter(self):
        with self.assertRaises(ManifestError):
            normalize_manifest(dict(VALID, name="1sql"), "1sql")

    def test_public_manifest_shape(self):
        from schemautil import public_manifest
        m = normalize_manifest(VALID, "sql_query")
        pub = public_manifest(m)
        self.assertEqual(pub["endpoint"], "/invoke/sql_query")
        self.assertNotIn("_validator", pub)
        self.assertIn("properties", pub["inputSchema"])
        self.assertIn('"sql"', pub["paramSchema"])

    def test_fail_ok_body(self):
        from errors import fail_body, ok_body
        self.assertEqual(
            fail_body("readonly_only", "只允许 SELECT", False),
            {"ok": False, "error": {"code": "readonly_only", "message": "只允许 SELECT", "retryable": False}},
        )
        self.assertEqual(ok_body({"n": 1}), {"ok": True, "result": {"n": 1}})

    def test_load_real_tools(self):
        from loader import load_tools
        tools = load_tools()
        self.assertTrue({"sql_query", "web_search"} <= set(tools))
        self.assertTrue(callable(tools["sql_query"]["invoke"]))


if __name__ == "__main__":
    unittest.main()
