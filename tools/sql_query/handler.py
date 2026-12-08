"""sql_query：只读查询演示数据仓库（TiDB / MySQL 协议）。

连独立库 TIDB_DB（默认 agent_platform_dev），首次 invoke 建库并灌入 ads_daily / user_profile，
以保住验收文案 ALTER TABLE ads_daily DROP COLUMN conversions。
只允许查询 TIDB_DB_ALLOWLIST 里的库（逗号分隔，环境变量）。
"""
from __future__ import annotations

import logging
import os
import re
import threading

import pymysql

log = logging.getLogger("extra.sql_query")


def _clip(s: str, n: int = 240) -> str:
    s = " ".join((s or "").split())
    return s if len(s) <= n else s[: n - 1] + "…"

_SEED_LOCK = threading.Lock()
_SEEDED_DB: str | None = None
_DB_NAME_RE = re.compile(r"^[A-Za-z][A-Za-z0-9_]{0,63}$")
_DEFAULT_ALLOWLIST = "agent_platform_dev"


def _allowed_dbs() -> frozenset[str]:
    raw = os.environ.get("TIDB_DB_ALLOWLIST", _DEFAULT_ALLOWLIST)
    return frozenset(x.strip().lower() for x in raw.split(",") if x.strip())

_SEED_TABLES = """
CREATE TABLE IF NOT EXISTS ads_daily (
  dt DATE NOT NULL,
  channel VARCHAR(64) NOT NULL,
  cost DOUBLE NOT NULL,
  impressions BIGINT NOT NULL,
  conversions BIGINT NOT NULL
);
CREATE TABLE IF NOT EXISTS user_profile (
  user_id VARCHAR(64) PRIMARY KEY,
  city VARCHAR(64),
  device VARCHAR(32),
  register_dt DATE
);
"""


def _cfg() -> dict:
    host = os.environ.get("TIDB_HOST", "").strip()
    if not host:
        log.warning("连接失败：未设置 TIDB_HOST")
        raise ToolError(  # noqa: F821
            "tidb_unavailable",
            "sql_query 需要 TiDB：请设置 TIDB_HOST（以及 TIDB_PORT/TIDB_USER/TIDB_PASSWORD/TIDB_DB）",
            retryable=True,
        )
    db = os.environ.get("TIDB_DB", "agent_platform_dev").strip() or "agent_platform_dev"
    if not _DB_NAME_RE.match(db):
        log.warning("连接失败：TIDB_DB 非法 db=%s", db)
        raise ToolError("tidb_unavailable", f"TIDB_DB 非法: {db}", retryable=False)  # noqa: F821
    allowed = _allowed_dbs()
    if not allowed:
        log.warning("连接失败：TIDB_DB_ALLOWLIST 为空")
        raise ToolError(  # noqa: F821
            "tidb_unavailable",
            "TIDB_DB_ALLOWLIST 为空，拒绝连接。请配置允许查询的库名（逗号分隔）",
            retryable=False,
        )
    if db.lower() not in allowed:
        log.warning("连接失败：TIDB_DB 不在白名单 db=%s allow=%s", db, ",".join(sorted(allowed)))
        raise ToolError(  # noqa: F821
            "tidb_unavailable",
            f"TIDB_DB={db} 不在白名单（允许: {', '.join(sorted(allowed))}）",
            retryable=False,
        )
    return {
        "host": host,
        "port": int(os.environ.get("TIDB_PORT", "4000")),
        "user": os.environ.get("TIDB_USER", "root"),
        "password": os.environ.get("TIDB_PASSWORD", ""),
        "database": db,
        "charset": "utf8mb4",
        "connect_timeout": 5,
        "read_timeout": 25,
        "write_timeout": 25,
        "autocommit": True,
    }


def _connect(with_db: bool = True):
    cfg = dict(_cfg())
    db = cfg.pop("database")
    if with_db:
        cfg["database"] = db
    target = f"{cfg['host']}:{cfg['port']}"
    try:
        conn = pymysql.connect(**cfg)
        log.info("连接 TiDB 成功 host=%s user=%s db=%s", target, cfg["user"], db if with_db else "(none)")
        return conn, db
    except pymysql.Error as e:
        log.warning(
            "连接 TiDB 失败 host=%s user=%s db=%s err=%s",
            target, cfg["user"], db if with_db else "(none)", e,
        )
        raise ToolError("tidb_unavailable", f"连接 TiDB 失败: {e}", retryable=True) from e  # noqa: F821


def _seed_if_needed() -> None:
    global _SEEDED_DB
    cfg_db = _cfg()["database"]
    if _SEEDED_DB == cfg_db:
        return
    with _SEED_LOCK:
        if _SEEDED_DB == cfg_db:
            return
        conn, db = _connect(with_db=False)
        try:
            with conn.cursor() as cur:
                cur.execute(f"CREATE DATABASE IF NOT EXISTS `{db}`")
                cur.execute(f"USE `{db}`")
                for stmt in _SEED_TABLES.strip().split(";"):
                    stmt = stmt.strip()
                    if stmt:
                        cur.execute(stmt)
                cur.execute("SELECT COUNT(*) FROM ads_daily")
                if cur.fetchone()[0] == 0:
                    cur.execute(
                        "INSERT INTO ads_daily (dt, channel, cost, impressions, conversions) VALUES "
                        "('2026-08-18','抖音',52000,1800000,4300),('2026-08-18','微信',31000,900000,1900),"
                        "('2026-08-19','抖音',54800,1850000,4550),('2026-08-19','微信',29500,880000,1750),"
                        "('2026-08-20','抖音',51200,1760000,4120),('2026-08-20','微信',33000,950000,2050)"
                    )
                cur.execute("SELECT COUNT(*) FROM user_profile")
                if cur.fetchone()[0] == 0:
                    cur.execute(
                        "INSERT INTO user_profile (user_id, city, device, register_dt) VALUES "
                        "('u001','上海','ios','2026-06-01'),('u002','北京','android','2026-07-12')"
                    )
            _SEEDED_DB = db
            log.info("演示库已就绪 db=%s", db)
        except pymysql.Error as e:
            log.warning("灌库/建表失败 db=%s err=%s", db, e)
            raise
        finally:
            conn.close()


def invoke(arguments: dict):
    sql = (arguments.get("sql") or "").strip().rstrip(";")
    if not sql:
        log.warning("执行 SQL 失败：sql 为空")
        raise ToolError("empty_sql", "sql 参数不能为空")  # noqa: F821
    if not re.match(r"(?is)^\s*select\b", sql):
        log.warning("拒绝非 SELECT sql=%s", _clip(sql))
        raise ToolError("readonly_only", "只允许 SELECT 查询，DDL/DML 请走变更单流程")  # noqa: F821
    log.info("执行 SQL sql=%s", _clip(sql))
    try:
        _seed_if_needed()
        conn, _db = _connect(with_db=True)
        try:
            with conn.cursor() as cur:
                cur.execute(sql)
                cols = [c[0] for c in (cur.description or [])]
                rows = cur.fetchmany(100)
                out = {"columns": cols, "rows": [list(r) for r in rows],
                       "rowCount": len(rows), "truncated": len(rows) == 100}
                log.info("执行 SQL 成功 rows=%s truncated=%s", out["rowCount"], out["truncated"])
                return out
        finally:
            conn.close()
    except ToolError:  # noqa: F821
        raise
    except pymysql.Error as e:
        log.warning("执行 SQL 失败 sql=%s err=%s", _clip(sql), e)
        raise ToolError("sql_error", f"SQL 执行失败: {e}") from e  # noqa: F821
