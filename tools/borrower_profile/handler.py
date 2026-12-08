"""borrower_profile：单个债务人的脱敏画像（场景 2：收购后逐人分析）。

合规（对齐 POC 法务结论）：地址最细到区县；不返回原始 App 清单（只给语义类目计数，
来自 LLM 离线建好的 App 语义库聚合）；不返回经纬度；不提供任何关联联系人信息。
"""
from __future__ import annotations
import importlib.util, pathlib

_spec = importlib.util.spec_from_file_location(
    "_dpm2", pathlib.Path(__file__).resolve().parent.parent / "_common" / "db.py")
_dpm = importlib.util.module_from_spec(_spec); _spec.loader.exec_module(_dpm)

SIGNAL_COLS = ["bank_apps", "invest_apps", "office_apps", "midhigh_ecommerce", "lowend_ecommerce_only", "gig_apps",
               "loan_apps", "new_loan_apps_60d", "loan_market_apps", "gambling_apps", "lottery_apps", "crypto_apps",
               "secondhand_apps", "complaint_apps", "anti_collection_apps", "virtual_phone_apps",
               "night_return_pct", "resident_changes_90d", "stable_commute", "location_off_7d",
               "resident_district", "registered_district", "device_price_tier", "paid_terms"]


def fetch(debt_id: str) -> dict:
    conn = _dpm.conn()
    try:
        with conn.cursor() as cur:
            cur.execute("SELECT debt_id, package_id, principal, interest, overdue_days, last_payment_date, has_collateral, "
                        "lawsuit_status, province, age_band FROM npl_debt WHERE debt_id=%s", (debt_id,))
            d = cur.fetchone()
            if not d:
                raise ToolError("debt_not_found", f"债权 {debt_id} 不存在")  # noqa: F821
            cur.execute(f"SELECT {','.join(SIGNAL_COLS)} FROM sdk_borrower_signal WHERE debt_id=%s", (debt_id,))
            s = cur.fetchone()
    finally:
        conn.close()
    debt = dict(zip(["debt_id", "package_id", "principal", "interest_and_installment", "overdue_days", "last_payment_date",
                     "has_collateral", "lawsuit_status", "province", "age_band"], d))
    debt["principal"] = float(debt["principal"]); debt["interest_and_installment"] = float(debt["interest_and_installment"])
    debt["last_payment_date"] = str(debt["last_payment_date"])
    return {"debt": debt, "matched": s is not None, "signals": dict(zip(SIGNAL_COLS, s)) if s else None}


def invoke(arguments: dict):
    debt_id = str(arguments.get("debt_id") or "").strip()
    p = fetch(debt_id)
    if not p["matched"]:
        p["note"] = "SDK 未匹配到该债务人（可能换号/换机/鸿蒙或部分 iOS 缺失），只能基于债务信息评估"
    else:
        sg = p["signals"]
        p["location_summary"] = (f"常驻{sg['resident_district']}，夜间归位率 {sg['night_return_pct']}%，"
                                 f"90 天常驻地变更 {sg['resident_changes_90d']} 次，"
                                 f"{'有' if sg['stable_commute'] else '无'}稳定通勤线；"
                                 f"登记地址区县{'一致' if sg['resident_district'] == sg['registered_district'] else '不一致（' + sg['registered_district'] + '）'}")
        p["data_scope"] = "App 信号为语义类目计数（不含 App 名称清单），位置为区县级聚合，无坐标"
    return p
