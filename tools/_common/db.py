"""演示库连接（MySQL 协议，TiDB / MySQL 均可）。连接参数全部来自环境变量，见 .env.example。"""
from __future__ import annotations
import os
import pymysql


def conn():
    return pymysql.connect(host=os.environ.get("TIDB_HOST", "127.0.0.1"), port=int(os.environ.get("TIDB_PORT", "4000")),
                           user=os.environ.get("TIDB_USER", "root"), password=os.environ.get("TIDB_PASSWORD", ""),
                           database=os.environ.get("TIDB_DB", "agent_platform_dev"), charset="utf8mb4", connect_timeout=5)
