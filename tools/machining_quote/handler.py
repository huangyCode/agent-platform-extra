"""machining_quote：机加工零件报价（演示版，价目表内置在代码里，数据虚构）。

报价必须是确定性计算：同样的参数永远算出同样的价，每一项都能对上明细。模型只负责从图纸里读参数、
把结果讲清楚，价格本身一个数字都不让模型算。

计算口径（演示价目表）：
  毛坯重量 = 成品外形加余量（外径 +5mm、厚度/长度 +4mm）的体积 × 密度
  材料费   = 毛坯重量 × 材料单价
  工时费   = （车/铣基础工时 + 钻孔 + 键槽）× 公差系数 × 机时费率
  热处理/表面处理 = 成品重量 × 每公斤单价
  开机费   = 编程调机工时 × 费率 ÷ 数量（小批量贵就贵在这儿）
  数量折扣 = 100 件以下 1.00 / 100–499 0.95 / 500–999 0.90 / 1000 件以上 0.85（只打在工时上）
  管理与利润 15%
"""
from __future__ import annotations

import math
import re

PRICE_TABLE_VERSION = "演示价目表 2026-12（虚构数据，仅供演示）"

# 材料：(规范名, 密度 g/cm³, 单价 元/kg, 切削难度系数)
_MATERIALS = [
    (r"q235|a3", ("Q235", 7.85, 5.2, 1.00)),
    (r"q345|16mn", ("Q345", 7.85, 5.8, 1.05)),
    (r"45", ("45#钢", 7.85, 6.5, 1.10)),
    (r"40cr", ("40Cr", 7.85, 8.2, 1.20)),
    (r"304", ("304不锈钢", 7.93, 18.0, 1.60)),
    (r"316", ("316不锈钢", 7.98, 28.0, 1.70)),
    (r"6061|铝", ("6061铝合金", 2.70, 26.0, 0.70)),
    (r"h62|黄铜", ("H62黄铜", 8.43, 52.0, 0.80)),
]
_SURFACE = {  # 元/kg
    "热镀锌": 3.2, "镀锌": 2.0, "发黑": 1.2, "阳极氧化": 9.0, "喷涂": 4.5, "无": 0.0,
}
_HEAT = {"调质": 2.8, "淬火": 3.5, "无": 0.0}  # 元/kg
_RATE = 85.0          # 机时费率 元/小时
_SETUP_HOURS = 2.0    # 编程调机
_MARGIN = 0.15
WEIGHT_WARN = 0.10    # 尺寸算出的单重与图纸标注差 10% 以上：报价照出，附提醒
WEIGHT_REJECT = 0.25  # 差 25% 以上：拒绝报价，先确认尺寸


class QuoteError(Exception):
    pass


def _material(raw: str):
    s = raw.lower().replace(" ", "")
    for pat, info in _MATERIALS:
        if re.search(pat, s):
            return info
    raise QuoteError(f"价目表里没有材料「{raw}」，可选：" + "、".join(i[0] for _, i in _MATERIALS))


def _pick(table: dict, raw: str, what: str) -> tuple[str, float]:
    s = (raw or "无").strip() or "无"
    for k, v in table.items():
        if k in s:
            return k, v
    if s in ("无", "不需要", "none"):
        return "无", 0.0
    raise QuoteError(f"价目表里没有{what}「{raw}」，可选：" + "、".join(table))


def _tol_factor(tol: str) -> tuple[float, str]:
    t = (tol or "").lower().replace(" ", "")
    if re.search(r"(h|it)[5-7]\b|±0\.0[0-2]", t):
        return 1.35, "精密（IT7 级及以上）"
    if re.search(r"(h|it)[8-9]\b|±0\.0[3-5]", t):
        return 1.15, "较严（IT8–9 / ±0.05）"
    return 1.0, "一般（±0.1 及以下）"


def _volume_cm3(shape: str, a: dict, allowance: bool) -> float:
    od_add, len_add = (5.0, 4.0) if allowance else (0.0, 0.0)
    L = float(a.get("thickness_or_length") or 0) + len_add
    if shape in ("disc", "shaft"):
        od = float(a.get("outer_diameter") or 0) + od_add
        idd = float(a.get("inner_diameter") or 0) if shape == "disc" and not allowance else 0.0
        if od <= 0 or L <= 0:
            raise QuoteError("盘/轴类需要外径 outer_diameter 和厚度/长度 thickness_or_length")
        return math.pi / 4 * (od ** 2 - idd ** 2) * L / 1000
    w = float(a.get("width") or 0) + len_add
    h = float(a.get("height") or 0) + len_add
    if L <= 0 or w <= 0 or h <= 0:
        raise QuoteError("块类需要长 thickness_or_length、宽 width、高 height")
    return L * w * h / 1000


def _back_solve_length(shape: str, a: dict, density: float, weight_kg: float) -> str:
    """按图纸单重反推厚度/长度（其它尺寸当真），给模型去和用户确认的参考值。"""
    try:
        if shape in ("disc", "shaft"):
            od = float(a.get("outer_diameter") or 0)
            idd = float(a.get("inner_diameter") or 0) if shape == "disc" else 0.0
            area = math.pi / 4 * (od ** 2 - idd ** 2)
        else:
            area = float(a.get("width") or 0) * float(a.get("height") or 0)
        if area <= 0:
            return ""
        length = weight_kg * 1000 / density * 1000 / area
        return f"若其它尺寸无误，按图纸单重反推{'厚度' if shape == 'disc' else '长度'}约 {length:.1f}mm。"
    except (TypeError, ValueError):
        return ""


def _base_hours(shape: str, a: dict, finish_kg: float) -> float:
    if shape == "disc":
        return 0.25 + 0.04 * finish_kg + float(a.get("outer_diameter") or 0) / 2000
    if shape == "shaft":
        return 0.20 + float(a.get("thickness_or_length") or 0) / 1000 * 0.6
    return 0.35 + 0.05 * finish_kg


def _tier(qty: int) -> tuple[float, str]:
    if qty >= 1000:
        return 0.85, "1000 件以上 85 折"
    if qty >= 500:
        return 0.90, "500–999 件 9 折"
    if qty >= 100:
        return 0.95, "100–499 件 95 折"
    return 1.0, "100 件以下不打折"


def invoke(arguments: dict):
    a = arguments
    shape = a.get("shape")
    if shape not in ("disc", "shaft", "block"):
        raise ToolError("bad_shape", "shape 只能是 disc / shaft / block", False)  # noqa: F821
    qty = int(a.get("quantity") or 0)
    if qty < 1:
        raise ToolError("bad_quantity", "quantity 必须 ≥ 1", False)  # noqa: F821
    try:
        mat, density, price_kg, cut = _material(str(a.get("material") or ""))
        heat_raw = str(a.get("heat_treatment") or "")
        if "调质" in str(a.get("material") or "") and not heat_raw:
            heat_raw = "调质"
        heat, heat_kg = _pick(_HEAT, heat_raw, "热处理")
        surf, surf_kg = _pick(_SURFACE, str(a.get("surface_treatment") or ""), "表面处理")
        finish_kg = _volume_cm3(shape, a, allowance=False) * density / 1000
        blank_kg = _volume_cm3(shape, a, allowance=True) * density / 1000
    except QuoteError as e:
        raise ToolError("quote_input", str(e), False)  # noqa: F821

    tol_k, tol_label = _tol_factor(str(a.get("tolerance") or ""))
    holes, keyways = int(a.get("holes") or 0), int(a.get("keyways") or 0)
    hours = (_base_hours(shape, a, finish_kg) + 0.03 * holes + 0.25 * keyways) * tol_k * cut
    disc_k, disc_label = _tier(qty)

    material_cost = blank_kg * price_kg
    labor_cost = hours * _RATE * disc_k
    heat_cost = finish_kg * heat_kg
    surface_cost = finish_kg * surf_kg
    setup_cost = _SETUP_HOURS * _RATE / qty
    subtotal = material_cost + labor_cost + heat_cost + surface_cost + setup_cost
    unit = round(subtotal * (1 + _MARGIN), 2)
    total = round(unit * qty, 2)
    lead_days = 7 + (5 if heat != "无" else 0) + (3 if surf != "无" else 0) + math.ceil(qty / 500) * 2

    # 重量校验：尺寸和图纸标注的单重对不上，多半是尺寸读错或是猜的（实测模型会在图纸缺厚度时编一个）。
    # 差太多直接拒绝报价，并按图纸单重反推厚度/长度给出参考，让模型先找用户确认，而不是带着错尺寸出价。
    warnings = []
    dw = float(a.get("drawing_weight_kg") or 0)
    if dw > 0:
        diff = abs(finish_kg - dw) / dw
        if diff > WEIGHT_REJECT and not a.get("dimensions_confirmed"):
            hint = _back_solve_length(shape, a, density, dw)
            raise ToolError("dimension_conflict",  # noqa: F821
                f"按尺寸算的成品单重 {finish_kg:.2f}kg，图纸标注 {dw}kg，相差 {diff:.0%}：尺寸可能读错或缺失。{hint}"
                "请先向用户确认尺寸再报价；用户确认尺寸无误后带 dimensions_confirmed=true 重新调用。", False)
        if diff > WEIGHT_WARN:
            warnings.append(f"按尺寸算的成品重 {finish_kg:.2f}kg 与图纸标注 {dw}kg 相差 {diff:.0%}，请核对尺寸")
    r2 = lambda v: round(v, 2)  # noqa: E731
    return {
        "price_table": PRICE_TABLE_VERSION,
        "part": {"name": a.get("part_name") or "", "drawing_no": a.get("drawing_no") or "", "material": mat,
                 "shape": shape, "quantity": qty},
        "unit_price": unit, "total_price": total, "currency": "CNY", "lead_time_days": lead_days,
        "breakdown_per_unit": {
            "材料费": r2(material_cost), "工时费": r2(labor_cost), "热处理费": r2(heat_cost),
            "表面处理费": r2(surface_cost), "开机费分摊": r2(setup_cost),
            "管理与利润(15%)": r2(subtotal * _MARGIN),
        },
        "basis": {
            "成品单重kg": r2(finish_kg), "毛坯单重kg": r2(blank_kg), "材料单价元每kg": price_kg,
            "工时h": round(hours, 3), "机时费率元每h": _RATE, "公差等级": tol_label, "数量折扣": disc_label,
            "热处理": heat, "表面处理": surf, "钻孔": holes, "键槽": keyways,
        },
        "warnings": warnings,
    }
