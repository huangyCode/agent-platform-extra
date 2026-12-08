"""repayment_assess：还款评估评分卡（场景 2）。

规则移植自 POC 演示技能 npl-borrower-profile（原来由 LLM 按规则自己算分 → 现在由代码算，
可复现、可审计）。生产版按 POC 方案由 LightGBM 递进模型（Y1 能力 / Y2 意愿 / Y3 追回概率）替换，
接口不变；本评分卡相当于"可解释基线"。
"""
from __future__ import annotations
import importlib.util, pathlib

_spec = importlib.util.spec_from_file_location(
    "_bp", pathlib.Path(__file__).resolve().parent.parent / "borrower_profile" / "handler.py")
_bp = importlib.util.module_from_spec(_spec); _spec.loader.exec_module(_bp)

TIERS = [(85, "A", "65%-85%", "自催，不减免"), (70, "B", "40%-65%", "自催 + 分期，减免 ≤10%"),
         (55, "C", "20%-40%", "委外，协商优先，减免 15%-30%"), (40, "D", "8%-20%", "委外 / 诉讼评估，减免 30%-50%"),
         (-999, "E", "<8%", "打包转让，报价 ≤本金 8%")]
QUAD = {(1, 1): "有能力·有意愿 → 直接电话协商/分期", (1, 0): "有能力·无意愿 → 法律手段 + 持续追踪",
        (0, 1): "无能力·有意愿 → 降低优先级，定期复评", (0, 0): "无能力·无意愿 → 低优先级，按档位委外或打包转让，省催收成本"}


def score(debt: dict, sg: dict | None) -> dict:
    parts = {"ability": [], "willingness": [], "stability": [], "risk": []}
    add = lambda k, v, why: parts[k].append((v, why))
    od = debt["overdue_days"]
    if sg is None:
        pass
    else:
        if sg["bank_apps"] >= 2: add("ability", 6, f"银行 App {sg['bank_apps']} 家")
        if sg["bank_apps"] == 0: add("ability", -6, "无银行 App")
        if sg["invest_apps"]: add("ability", 5, f"理财/证券 App {sg['invest_apps']} 个")
        if sg["office_apps"]: add("ability", 5, "有办公协同 App（在职信号）")
        if sg["midhigh_ecommerce"]: add("ability", 4, "有中高价位电商")
        if sg["lowend_ecommerce_only"]: add("ability", -5, "只有下沉电商")
        if sg["gig_apps"]: add("ability", -8, f"零工日结类 App {sg['gig_apps']} 个")
        if sg["complaint_apps"] == 0 and sg["anti_collection_apps"] == 0: add("willingness", 8, "无投诉/反催收类 App")
        if sg["complaint_apps"]: add("willingness", -6 * sg["complaint_apps"], f"投诉类 App {sg['complaint_apps']} 个")
        if sg["anti_collection_apps"] >= 2: add("willingness", -15, "反催收协商类 ≥2 个")
        if sg["virtual_phone_apps"]: add("willingness", -12, "虚拟号码/加密通讯")
        n = sg["night_return_pct"]
        if n >= 85: add("stability", 8, f"夜间归位率 {n}%")
        elif n >= 60: add("stability", 4, f"夜间归位率 {n}%")
        elif n < 40: add("stability", -12, f"夜间归位率仅 {n}%")
        if sg["resident_changes_90d"] == 0: add("stability", 6, "90 天常驻地未变更")
        if sg["resident_changes_90d"] >= 2: add("stability", -15, f"90 天常驻地变更 {sg['resident_changes_90d']} 次")
        if sg["stable_commute"]: add("stability", 6, "有稳定通勤线")
        if sg["location_off_7d"]: add("stability", -8, "定位关闭 ≥7 天")
        if sg["resident_district"] != sg["registered_district"]: add("stability", -6, "常驻区县与登记地址不一致（失联信号）")
        la = sg["loan_apps"]
        if la >= 6: add("risk", -20, f"借款 App {la} 个（多头借贷）")
        elif la >= 3: add("risk", -12, f"借款 App {la} 个")
        if sg["new_loan_apps_60d"] >= 2: add("risk", -8, f"近 60 天新增借款 App {sg['new_loan_apps_60d']} 个（债务恶化）")
        if sg["loan_market_apps"]: add("risk", -5, "装有贷款超市")
        if sg["gambling_apps"]: add("risk", -15, "博彩棋牌类")
        if sg["lottery_apps"]: add("risk", -4, "彩票类")
        if sg["crypto_apps"]: add("risk", -8, "虚拟币类")
        if sg["secondhand_apps"] >= 2: add("risk", -6, f"二手变现 App {sg['secondhand_apps']} 个（变现自救）")
        if sg["paid_terms"] >= 12: add("willingness", 6, f"已还 {sg['paid_terms']} 期")
    if od <= 90: add("willingness", 5, "首次逾期/逾期较短")
    if od > 120: add("risk", -8, f"逾期 {od} 天")
    elif od >= 60: add("risk", -4, f"逾期 {od} 天")
    sub = {k: sum(v for v, _ in lst) for k, lst in parts.items()}
    total = 100 + sum(sub.values())
    tier = next(t for t in TIERS if total >= t[0])
    if sg is None:  # POC 共识：只对匹配上的人群负责，未匹配不硬判能力/意愿
        return {"debt_id": debt["debt_id"], "score": None, "tier": "未评估", "quadrant": "未匹配·无法评估 → 补三方数据后复评",
                "ability_0_1": None, "willingness_0_1": None, "evidence": {"stability": ["SDK 未匹配（换号/换机/鸿蒙或部分 iOS 缺失）"]}}
    ability = 1 if sub["ability"] >= 0 else 0
    willing = 1 if sub["willingness"] + sub["risk"] / 2 >= -10 else 0
    return {"debt_id": debt["debt_id"], "score": total, "sub_scores": sub,
            "ability_0_1": ability, "willingness_0_1": willing,
            "tier": tier[1], "repay_probability": tier[2], "disposal": tier[3],
            "quadrant": QUAD[(ability, willing)],
            "evidence": {k: [f"{'+' if v > 0 else ''}{v} {why}" for v, why in lst] for k, lst in parts.items()}}


def invoke(arguments: dict):
    debt_id = str(arguments.get("debt_id") or "").strip()
    pkg = str(arguments.get("package_id") or "").strip()
    if debt_id:
        p = _bp.fetch(debt_id)
        r = score(p["debt"], p["signals"])
        d, sg = p["debt"], p["signals"]
        r["case"] = f"逾期 {d['overdue_days']} 天，剩余本金 {d['principal']:.0f} 元，{d['lawsuit_status']}" + \
                    (f"，已还 {sg['paid_terms']} 期" if sg and sg["paid_terms"] else "")
        if sg:
            r["location_summary"] = (f"常驻{sg['resident_district']}，夜间归位率 {sg['night_return_pct']}%，"
                                     f"90 天常驻地变更 {sg['resident_changes_90d']} 次，{'有' if sg['stable_commute'] else '无'}稳定通勤线，"
                                     f"登记地址区县{'一致' if sg['resident_district'] == sg['registered_district'] else '不一致'}")
        return r
    if not pkg:
        raise ToolError("missing_arg", "debt_id 和 package_id 至少传一个")  # noqa: F821
    conn = _bp._dpm.conn()
    try:
        with conn.cursor() as cur:
            cur.execute("SELECT debt_id FROM npl_debt WHERE package_id=%s", (pkg,))
            ids = [r[0] for r in cur.fetchall()]
    finally:
        conn.close()
    if not ids:
        raise ToolError("package_not_found", f"资产包 {pkg} 不存在")  # noqa: F821
    quad, tiers, principal_q, top = {}, {}, {}, []
    for i in ids:
        p = _bp.fetch(i)
        r = score(p["debt"], p["signals"])
        q = r["quadrant"].split(" → ")[0]
        quad[q] = quad.get(q, 0) + 1
        tiers[r["tier"]] = tiers.get(r["tier"], 0) + 1
        principal_q[q] = principal_q.get(q, 0) + p["debt"]["principal"]
        if r["score"] is not None:
            top.append((r["score"], i, r["tier"]))
    top.sort(reverse=True)
    return {"package_id": pkg, "debt_cnt": len(ids),
            "quadrant_cnt": quad, "quadrant_principal": {k: round(v) for k, v in principal_q.items()},
            "tier_cnt": dict(sorted(tiers.items())),
            "top10_priority": [{"debt_id": i, "score": s, "tier": t} for s, i, t in top[:10]],
            "resource_hint": "有能力·有意愿 优先自催；有能力·无意愿 走诉讼并按预估回收额排序；无能力人群降优先级或打包转让"}
