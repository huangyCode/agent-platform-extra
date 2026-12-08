"""recovery_score：不良资产回款评分卡（规则版，可解释；生产可替换为 GBDT 等模型，接口不变）。

单户回款概率 p = 基础率(逾期时长) × 画像系数 × 最近还款系数 + 抵押/判决加成，上限 0.85。
分层：A ≥ 0.35，B 0.20~0.35，C 0.10~0.20，D < 0.10。
预计回款 = Σ p × 本金；区间 ±15%（评分卡校准误差，演示假设）。
建议报价 = 预计回款 × (1 − 处置成本率 25%) / (1 + 目标收益率)，按区间上下沿给出。
"""
from __future__ import annotations
import importlib.util, logging, pathlib

log = logging.getLogger("extra.recovery_score")
_spec = importlib.util.spec_from_file_location(
    "_dpm", pathlib.Path(__file__).resolve().parent.parent / "_common" / "db.py")
_dpm = importlib.util.module_from_spec(_spec); _spec.loader.exec_module(_dpm)  # 公共演示库连接

DISPOSAL_COST = 0.25


def _base(overdue: int) -> float:
    return 0.30 if overdue < 180 else 0.20 if overdue < 365 else 0.10 if overdue < 730 else 0.04


def _score(r) -> tuple[float, list[str]]:
    overdue, coll, lawsuit, days_since_pay, a30, stab, tier = r
    p, why = _base(overdue), [f"逾期{overdue}天"]
    if a30 is None:
        p *= 0.55; why.append("SDK未匹配")
    else:
        if a30 >= 15: p *= 1.6; why.append("近30天活跃")
        elif a30 < 5: p *= 0.7; why.append("近30天几乎不活跃")
        p *= {"稳定": 1.3, "一般": 1.0, "频繁变动": 0.75}[stab]
        p *= {"高": 1.35, "中": 1.0, "低": 0.7}[tier]
        if stab == "稳定": why.append("居住地稳定")
        if tier == "高": why.append("消费层级高")
    if days_since_pay < 400: p *= 1.2; why.append("一年多内有还款")
    if coll: p += 0.15; why.append("有抵押/担保")
    if lawsuit == "已判决": p += 0.05; why.append("已判决可执行")
    return min(p, 0.85), why


def invoke(arguments: dict):
    pkg = str(arguments.get("package_id") or "").strip()
    irr = float(arguments.get("target_irr") or 0.20)
    conn = _dpm.conn()
    try:
        with conn.cursor() as cur:
            cur.execute("SELECT asking_price FROM npl_package WHERE package_id=%s", (pkg,))
            row = cur.fetchone()
            if not row:
                raise ToolError("package_not_found", f"资产包 {pkg} 不存在")  # noqa: F821
            asking = float(row[0])
            cur.execute("""SELECT d.debt_id, d.principal, d.overdue_days, d.has_collateral, d.lawsuit_status,
                                  DATEDIFF('2026-12-01', d.last_payment_date), s.active_days_30d,
                                  s.residence_stability, s.consumption_tier
                           FROM npl_debt d LEFT JOIN sdk_device_profile s USING(device_hash) WHERE d.package_id=%s""", (pkg,))
            rows = cur.fetchall()
    finally:
        conn.close()
    tiers = {t: {"cnt": 0, "principal": 0.0} for t in "ABCD"}
    total_p = exp = 0.0
    scored = []
    for debt_id, principal, *feat in rows:
        principal = float(principal)
        p, why = _score(feat)
        t = "A" if p >= 0.35 else "B" if p >= 0.20 else "C" if p >= 0.10 else "D"
        tiers[t]["cnt"] += 1; tiers[t]["principal"] += principal
        total_p += principal; exp += p * principal
        scored.append((p * principal, debt_id, round(p, 3), principal, why))
    for t in tiers.values():
        t["principal"] = round(t["principal"]); t["principal_pct"] = round(t["principal"] / total_p * 100, 1)
    rate = exp / total_p
    lo, hi = exp * 0.85, exp * 1.15
    bid = lambda x: round(x * (1 - DISPOSAL_COST) / (1 + irr), -3)
    bid_lo, bid_hi = bid(lo), bid(hi)
    verdict = "挂牌价低于建议报价下沿，有安全边际" if asking <= bid_lo else \
              "挂牌价在建议报价区间内，可议价收购" if asking <= bid_hi else "挂牌价高于建议报价上沿，按挂牌价收购预计亏损"
    top = sorted(scored, reverse=True)[:5]
    out = {
        "package_id": pkg, "debt_cnt": len(rows), "total_principal": round(total_p),
        "tiers": tiers,
        "expected_recovery": round(exp), "expected_recovery_rate_pct": round(rate * 100, 1),
        "expected_recovery_range": [round(lo), round(hi)],
        "suggested_bid_range": [bid_lo, bid_hi], "asking_price": asking, "price_verdict": verdict,
        "assumptions": {"disposal_cost_rate": DISPOSAL_COST, "target_irr": irr, "calibration_band": "±15%"},
        "top_debts": [{"debt_id": d, "p": p, "principal": round(pr), "reasons": w} for _, d, p, pr, w in top],
    }
    log.info("评分 %s rate=%.3f bid=%s~%s asking=%s", pkg, rate, bid_lo, bid_hi, asking)
    return out
