"""沙箱分流：路由判断、stdout 协议、无 docker 时的错误码。"""
from __future__ import annotations

import json
import os
import unittest
from unittest.mock import patch

from errors import ToolError
from sandbox import _parse_stdout, _runtime_flag, invoke_sandbox, is_sandbox


class SandboxRouteTests(unittest.TestCase):
    def test_plain(self):
        self.assertFalse(is_sandbox({"sandbox": False, "env": "plain"}))

    def test_sbx(self):
        self.assertTrue(is_sandbox({"sandbox": True, "env": "sbx"}))

    def test_env_only(self):
        self.assertTrue(is_sandbox({"env": "sbx"}))
        self.assertFalse(is_sandbox({"env": "plain"}))

    def test_sandbox_flag_only(self):
        self.assertTrue(is_sandbox({"sandbox": True}))
        self.assertFalse(is_sandbox({"sandbox": False}))


class SandboxStdoutTests(unittest.TestCase):
    def test_ok_result(self):
        self.assertEqual(_parse_stdout('{"ok": true, "result": {"n": 1}}'), ({"n": 1}, []))

    def test_ok_with_output_files(self):
        out = '{"ok": true, "result": 1, "__files__": [{"name": "a.xlsx", "b64": "eA=="}]}'
        result, files = _parse_stdout(out)
        self.assertEqual(result, 1)
        self.assertEqual(files[0]["name"], "a.xlsx")

    def test_ok_after_log_noise(self):
        out = "starting...\n{\"ok\": true, \"result\": 7}\n"
        self.assertEqual(_parse_stdout(out), (7, []))

    def test_tool_error(self):
        payload = json.dumps({
            "ok": False,
            "error": {"code": "empty_query", "message": "query 不能为空", "retryable": False},
        })
        with self.assertRaises(ToolError) as ctx:
            _parse_stdout(payload)
        self.assertEqual(ctx.exception.code, "empty_query")
        self.assertFalse(ctx.exception.retryable)

    def test_empty(self):
        with self.assertRaises(ToolError) as ctx:
            _parse_stdout("  ")
        self.assertEqual(ctx.exception.code, "sandbox_failed")
        self.assertTrue(ctx.exception.retryable)

    def test_not_json(self):
        with self.assertRaises(ToolError) as ctx:
            _parse_stdout("boom")
        self.assertEqual(ctx.exception.code, "sandbox_failed")


class SandboxRuntimeTests(unittest.TestCase):
    def test_default_runsc(self):
        with patch.dict(os.environ, {}, clear=False):
            os.environ.pop("SANDBOX_RUNTIME", None)
            self.assertEqual(_runtime_flag(), ["--runtime", "runsc"])

    def test_none_disables_gvisor(self):
        with patch.dict(os.environ, {"SANDBOX_RUNTIME": "none"}):
            self.assertEqual(_runtime_flag(), [])

    def test_no_docker(self):
        tool = {"manifest": {"image": "example:tag"}, "dir": None}
        with patch("sandbox.shutil.which", return_value=None):
            with self.assertRaises(ToolError) as ctx:
                invoke_sandbox(tool, {"q": 1}, timeout_s=5)
            self.assertEqual(ctx.exception.code, "sandbox_unavailable")
            self.assertTrue(ctx.exception.retryable)


if __name__ == "__main__":
    unittest.main()
