"""invoke HTTP 协议：成功 / 业务失败 / schema / 不存在的工具。"""
from __future__ import annotations

import os
import unittest

from fastapi.testclient import TestClient

from main import TOOLS, app


def _err(body: dict) -> dict:
    assert body.get("ok") is False, body
    err = body["error"]
    assert set(err) >= {"code", "message", "retryable"}
    assert isinstance(err["message"], str) and err["message"]
    return err


class InvokeTests(unittest.TestCase):
    def setUp(self):
        self.c = TestClient(app)

    def test_healthz(self):
        r = self.c.get("/healthz")
        self.assertEqual(r.status_code, 200)
        body = r.json()
        self.assertEqual(body["status"], "ok")
        self.assertIn("sql_query", body["tools"])
        self.assertIn("web_search", body["tools"])
        self.assertEqual(body["timeoutS"], 30)

    def test_sandbox_dir_not_registered(self):
        self.assertNotIn("_sandbox", TOOLS)

    def test_tools_mapping_fields(self):
        items = {i["name"]: i for i in self.c.get("/tools").json()["items"]}
        self.assertTrue({"sql_query", "web_search"} <= set(items))
        sql = items["sql_query"]
        self.assertEqual(sql["endpoint"], "/invoke/sql_query")
        self.assertFalse(sql["sandbox"])
        self.assertFalse(sql["sideEffect"])
        self.assertEqual(sql["env"], "plain")
        self.assertIn("sql", sql["paramSchema"])
        self.assertEqual(sql["inputSchema"]["required"], ["sql"])
        web = items["web_search"]
        self.assertEqual(web["endpoint"], "/invoke/web_search")
        self.assertFalse(web["sandbox"])
        self.assertFalse(web["sideEffect"])
        self.assertIn("query", web["paramSchema"])

    def test_sql_success(self):
        if not os.environ.get("TIDB_HOST"):
            self.skipTest("需要 TIDB_HOST")
        r = self.c.post("/invoke/sql_query", json={
            "arguments": {"sql": "SELECT table_name FROM information_schema.tables WHERE table_schema = DATABASE()"},
        })
        self.assertEqual(r.status_code, 200)
        body = r.json()
        self.assertTrue(body["ok"], body)
        result = body["result"]
        self.assertIn("columns", result)
        self.assertIn("rows", result)
        self.assertIn("rowCount", result)
        names = [row[0] for row in result["rows"]]
        self.assertIn("ads_daily", names)
        self.assertIn("user_profile", names)

    def test_sql_ads_daily_conversions(self):
        if not os.environ.get("TIDB_HOST"):
            self.skipTest("需要 TIDB_HOST")
        r = self.c.post("/invoke/sql_query", json={
            "arguments": {
                "sql": "SELECT column_name FROM information_schema.columns "
                       "WHERE table_schema = DATABASE() AND table_name = 'ads_daily'",
            },
        })
        self.assertTrue(r.json()["ok"], r.json())
        cols = [row[0] for row in r.json()["result"]["rows"]]
        self.assertIn("conversions", cols)

    def test_sql_error_unknown_table(self):
        if not os.environ.get("TIDB_HOST"):
            self.skipTest("需要 TIDB_HOST")
        r = self.c.post("/invoke/sql_query", json={
            "arguments": {"sql": "SELECT * FROM no_such_table_zzz"},
        })
        self.assertEqual(r.status_code, 200)
        err = _err(r.json())
        self.assertEqual(err["code"], "sql_error")
        self.assertFalse(err["retryable"])

    def test_sql_tidb_required(self):
        if os.environ.get("TIDB_HOST"):
            self.skipTest("已配置 TiDB")
        r = self.c.post("/invoke/sql_query", json={
            "arguments": {"sql": "SELECT 1"},
        })
        self.assertEqual(r.status_code, 200)
        err = _err(r.json())
        self.assertEqual(err["code"], "tidb_unavailable")
        self.assertTrue(err["retryable"])

    def test_sql_readonly(self):
        r = self.c.post("/invoke/sql_query", json={
            "arguments": {"sql": "ALTER TABLE ads_daily DROP COLUMN conversions"},
        })
        self.assertEqual(r.status_code, 200)
        err = _err(r.json())
        self.assertEqual(err["code"], "readonly_only")
        self.assertFalse(err["retryable"])
        self.assertIn("SELECT", err["message"])

    def test_sql_empty_string(self):
        r = self.c.post("/invoke/sql_query", json={"arguments": {"sql": "  "}})
        self.assertEqual(r.status_code, 200)
        self.assertEqual(_err(r.json())["code"], "empty_sql")

    def test_missing_args(self):
        r = self.c.post("/invoke/sql_query", json={"arguments": {}})
        self.assertEqual(r.status_code, 200)
        err = _err(r.json())
        self.assertEqual(err["code"], "schema_invalid")
        self.assertFalse(err["retryable"])

    def test_sql_wrong_type(self):
        r = self.c.post("/invoke/sql_query", json={"arguments": {"sql": 1}})
        self.assertEqual(_err(r.json())["code"], "schema_invalid")

    def test_arguments_not_object(self):
        r = self.c.post("/invoke/sql_query", json={"arguments": "SELECT 1"})
        self.assertEqual(_err(r.json())["code"], "schema_invalid")

    def test_body_array(self):
        r = self.c.post("/invoke/sql_query", json=[])
        self.assertEqual(r.status_code, 200)
        self.assertEqual(_err(r.json())["code"], "invalid_json")

    def test_missing_arguments_key(self):
        r = self.c.post("/invoke/sql_query", json={})
        self.assertEqual(_err(r.json())["code"], "schema_invalid")

    def test_not_found(self):
        r = self.c.post("/invoke/nope", json={"arguments": {}})
        self.assertEqual(r.status_code, 200)
        err = _err(r.json())
        self.assertEqual(err["code"], "tool_not_found")
        self.assertIn("sql_query", err["message"])

    def test_web_search(self):
        r = self.c.post("/invoke/web_search", json={
            "arguments": {"query": "DROP COLUMN ROI"},
        })
        body = r.json()
        self.assertTrue(body["ok"], body)
        result = body["result"]
        self.assertEqual(result["query"], "DROP COLUMN ROI")
        self.assertTrue(result["results"])
        self.assertIn("title", result["results"][0])

    def test_web_search_empty_query(self):
        r = self.c.post("/invoke/web_search", json={"arguments": {"query": ""}})
        # 空串通过 schema，handler 再报 empty_query
        err = _err(r.json())
        self.assertEqual(err["code"], "empty_query")

    def test_web_search_missing_query(self):
        r = self.c.post("/invoke/web_search", json={"arguments": {}})
        self.assertEqual(_err(r.json())["code"], "schema_invalid")

    def test_web_search_top_n_wrong_type(self):
        r = self.c.post("/invoke/web_search", json={
            "arguments": {"query": "ROI", "top_n": "3"},
        })
        self.assertEqual(_err(r.json())["code"], "schema_invalid")

    def test_idempotency_header_on_readonly_tool(self):
        r = self.c.post(
            "/invoke/web_search",
            json={"arguments": {"query": "ROI"}},
            headers={"X-Idempotency-Key": "idem_test_1"},
        )
        self.assertTrue(r.json()["ok"], r.json())

    def test_invalid_json(self):
        r = self.c.post("/invoke/sql_query", content=b"not-json",
                        headers={"Content-Type": "application/json"})
        self.assertEqual(r.status_code, 200)
        self.assertEqual(_err(r.json())["code"], "invalid_json")


if __name__ == "__main__":
    unittest.main()
