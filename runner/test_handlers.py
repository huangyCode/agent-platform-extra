"""sql_query / web_search handler 业务规则（不经 HTTP）。"""
from __future__ import annotations

import importlib.util
import os
import unittest
from pathlib import Path
from unittest.mock import patch, sentinel

from errors import ToolError

ROOT = Path(__file__).resolve().parent.parent


def _load(name: str):
    hp = ROOT / "tools" / name / "handler.py"
    spec = importlib.util.spec_from_file_location(f"handler_{name}", hp)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)  # type: ignore[union-attr]
    mod.ToolError = ToolError
    return mod


SQL = _load("sql_query")
WEB = _load("web_search")


class SqlQueryHandlerTests(unittest.TestCase):
    def test_empty_sql(self):
        with self.assertRaises(ToolError) as ctx:
            SQL.invoke({"sql": "   "})
        self.assertEqual(ctx.exception.code, "empty_sql")
        self.assertFalse(ctx.exception.retryable)

    def test_missing_sql(self):
        with self.assertRaises(ToolError) as ctx:
            SQL.invoke({})
        self.assertEqual(ctx.exception.code, "empty_sql")

    def test_readonly_ddl_and_dml(self):
        for sql in (
            "ALTER TABLE ads_daily DROP COLUMN conversions",
            "DROP TABLE ads_daily",
            "INSERT INTO ads_daily VALUES (1)",
            "UPDATE ads_daily SET cost=0",
            "DELETE FROM ads_daily",
            "TRUNCATE TABLE ads_daily",
        ):
            with self.subTest(sql=sql):
                with self.assertRaises(ToolError) as ctx:
                    SQL.invoke({"sql": sql})
                self.assertEqual(ctx.exception.code, "readonly_only")
                self.assertFalse(ctx.exception.retryable)
                self.assertIn("SELECT", ctx.exception.message)

    def test_select_strips_semicolon_before_connect(self):
        """去掉分号后仍是 SELECT；未配置 TiDB 时停在 tidb_unavailable，不会误判 readonly。"""
        with patch.dict(os.environ, {"TIDB_HOST": ""}, clear=False):
            with self.assertRaises(ToolError) as ctx:
                SQL.invoke({"sql": "SELECT 1;"})
            self.assertEqual(ctx.exception.code, "tidb_unavailable")
            self.assertTrue(ctx.exception.retryable)

    def test_db_not_in_allowlist(self):
        env = {
            "TIDB_HOST": "127.0.0.1",
            "TIDB_PORT": "4000",
            "TIDB_DB_ALLOWLIST": "agent_platform_dev",
        }
        for db in ("agent_platform", "datafactory", "mysql", "agent_platform_prod"):
            with self.subTest(db=db):
                with patch.dict(os.environ, {**env, "TIDB_DB": db}, clear=False):
                    with self.assertRaises(ToolError) as ctx:
                        SQL.invoke({"sql": "SELECT 1"})
                    self.assertEqual(ctx.exception.code, "tidb_unavailable")
                    self.assertFalse(ctx.exception.retryable)
                    self.assertIn("白名单", ctx.exception.message)

    def test_allowlist_from_env(self):
        """白名单来自 TIDB_DB_ALLOWLIST；名单内停在连接失败，名单外被拒绝。"""
        with patch.dict(os.environ, {
            "TIDB_HOST": "127.0.0.1",
            "TIDB_PORT": "1",
            "TIDB_PASSWORD": "",
            "TIDB_DB": "my_demo",
            "TIDB_DB_ALLOWLIST": "my_demo, other_db",
        }, clear=False):
            with self.assertRaises(ToolError) as ctx:
                SQL.invoke({"sql": "SELECT 1"})
            self.assertEqual(ctx.exception.code, "tidb_unavailable")
            self.assertTrue(ctx.exception.retryable)
            self.assertNotIn("白名单", ctx.exception.message)
        with patch.dict(os.environ, {
            "TIDB_HOST": "127.0.0.1",
            "TIDB_PORT": "1",
            "TIDB_DB": "agent_platform_dev",
            "TIDB_DB_ALLOWLIST": "my_demo",
        }, clear=False):
            with self.assertRaises(ToolError) as ctx:
                SQL.invoke({"sql": "SELECT 1"})
            self.assertFalse(ctx.exception.retryable)
            self.assertIn("白名单", ctx.exception.message)

    def test_empty_allowlist_rejects(self):
        with patch.dict(os.environ, {
            "TIDB_HOST": "127.0.0.1",
            "TIDB_DB": "agent_platform_dev",
            "TIDB_DB_ALLOWLIST": "  ,  ",
        }, clear=False):
            with self.assertRaises(ToolError) as ctx:
                SQL.invoke({"sql": "SELECT 1"})
            self.assertEqual(ctx.exception.code, "tidb_unavailable")
            self.assertFalse(ctx.exception.retryable)
            self.assertIn("TIDB_DB_ALLOWLIST", ctx.exception.message)

    def test_illegal_db_name(self):
        with patch.dict(os.environ, {"TIDB_HOST": "127.0.0.1", "TIDB_DB": "bad-name"}, clear=False):
            with self.assertRaises(ToolError) as ctx:
                SQL.invoke({"sql": "SELECT 1"})
            self.assertEqual(ctx.exception.code, "tidb_unavailable")
            self.assertFalse(ctx.exception.retryable)


class WebSearchHandlerTests(unittest.TestCase):
    def test_without_web_search_proxy_forces_direct_connection(self):
        with patch.dict(os.environ, {}, clear=True), \
                patch.object(WEB.urllib.request, "ProxyHandler",
                             return_value=sentinel.handler) as proxy_handler, \
                patch.object(WEB.urllib.request, "build_opener",
                             return_value=sentinel.opener) as build_opener:
            opener, mode = WEB._build_opener()

        proxy_handler.assert_called_once_with({})
        build_opener.assert_called_once_with(sentinel.handler)
        self.assertIs(opener, sentinel.opener)
        self.assertEqual(mode, "direct")

    def test_empty_web_search_proxy_forces_direct_connection(self):
        with patch.dict(os.environ, {"WEB_SEARCH_PROXY": "  "}, clear=True), \
                patch.object(WEB.urllib.request, "ProxyHandler",
                             return_value=sentinel.handler) as proxy_handler, \
                patch.object(WEB.urllib.request, "build_opener",
                             return_value=sentinel.opener):
            _, mode = WEB._build_opener()

        proxy_handler.assert_called_once_with({})
        self.assertEqual(mode, "direct")

    def test_configured_web_search_proxy_is_used_explicitly(self):
        proxy = "http://127.0.0.1:9674"
        with patch.dict(os.environ, {"WEB_SEARCH_PROXY": f" {proxy} "}, clear=True), \
                patch.object(WEB.urllib.request, "ProxyHandler",
                             return_value=sentinel.handler) as proxy_handler, \
                patch.object(WEB.urllib.request, "build_opener",
                             return_value=sentinel.opener):
            _, mode = WEB._build_opener()

        proxy_handler.assert_called_once_with({"http": proxy, "https": proxy})
        self.assertEqual(mode, "proxy")

    def test_empty_query(self):
        with self.assertRaises(ToolError) as ctx:
            WEB.invoke({"query": "  "})
        self.assertEqual(ctx.exception.code, "empty_query")
        self.assertFalse(ctx.exception.retryable)

    def test_missing_query(self):
        with self.assertRaises(ToolError) as ctx:
            WEB.invoke({})
        self.assertEqual(ctx.exception.code, "empty_query")

    def test_roi_hits_conversions_doc(self):
        with patch.object(WEB, "_search", return_value=[]):
            out = WEB.invoke({"query": "DROP COLUMN conversions ROI"})
        self.assertEqual(out["query"], "DROP COLUMN conversions ROI")
        self.assertTrue(out["results"])
        titles = [d["title"] for d in out["results"]]
        self.assertTrue(any("ROI" in t or "conversions" in t.lower() or "字段" in t for t in titles)
                        or any("ROI" in d["snippet"] for d in out["results"]))
        for doc in out["results"]:
            self.assertIn("title", doc)
            self.assertIn("url", doc)
            self.assertIn("snippet", doc)

    def test_top_n(self):
        with patch.object(WEB, "_search", return_value=[]):
            out = WEB.invoke({"query": "DDL DROP 字段", "top_n": 1})
        self.assertEqual(len(out["results"]), 1)

    def test_unknown_query_falls_back(self):
        with patch.object(WEB, "_search", return_value=[]):
            out = WEB.invoke({"query": "zzzz-no-match-zzzz"})
        self.assertEqual(len(out["results"]), 3)


if __name__ == "__main__":
    unittest.main()
