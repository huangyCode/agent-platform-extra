"""npl_package_summary：资产包概况（业务查询封装成工具，模型只传包号）。

为什么不用通用 sql_query：查询语句、表结构都留在服务端，不进技能正文、不进模型上下文；
参数化查询 + 包号格式校验，模型拼不出别的 SQL，也看不到同库的债务人明细表。
"""
from __future__ import annotations
import importlib.util, pathlib, re

_spec = importlib.util.spec_from_file_location(
    "_dpm3", pathlib.Path(__file__).resolve().parent.parent / "_common" / "db.py")
_dpm = importlib.util.module_from_spec(_spec); _spec.loader.exec_module(_dpm)

_COLS = ["package_id", "bank", "asset_type", "asking_price", "debt_cnt", "total_principal", "total_claim",
         "avg_principal", "avg_overdue_days", "pct_over_2y", "collateral_cnt", "judged_cnt", "asking_pct_of_principal"]


def invoke(arguments: dict):
    ids = arguments.get("package_ids") or []
    if isinstance(ids, str):
        ids = [x.strip() for x in ids.split(",") if x.strip()]
    bad = [x for x in ids if not re.fullmatch(r"PKG-[A-Z0-9]{1,8}", str(x))]
    if bad:
        raise ToolError("bad_package_id", f"包号格式不对: {bad}，应形如 PKG-B01")  # noqa: F821
    if len(ids) > 20:
        raise ToolError("too_many", "一次最多查 20 个包")  # noqa: F821
    conn = _dpm.conn()
    try:
        with conn.cursor() as cur:
            if not ids:
                # 列全部包时也带户数/本金等汇总，免得模型自己估算（12-08 出现过把总本金"估算"成 740 万）
                cur.execute(f"SELECT {','.join(_COLS)} FROM v_npl_package_summary ORDER BY package_id")
            else:
                ph = ",".join(["%s"] * len(ids))
                cur.execute(f"SELECT {','.join(_COLS)} FROM v_npl_package_summary WHERE package_id IN ({ph})", ids)
            rows = [dict(zip(_COLS, [float(v) if hasattr(v, 'is_finite') else v for v in r])) for r in cur.fetchall()]
    finally:
        conn.close()
    missing = sorted(set(ids) - {r["package_id"] for r in rows})
    out = {"packages": rows}
    if missing:
        out["not_found"] = missing
    return out
