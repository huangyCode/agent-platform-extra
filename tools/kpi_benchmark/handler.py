"""kpi_benchmark：广告投放行业基准数据服务（演示版，基准内置在代码里）。

真实部署时这里换成调独立的基准数据服务（服务自管凭证），工具层只做参数校验和位置判定，
口径与"工具 = 能力声明 + 通用执行器、数据服务自管连接"一致。

位置判定规则：CTR / CVR 越高越好，CPA 越低越好；
  优于 P75 → "优秀"；P50~P75 → "良好"；P25~P50 → "偏弱"；差于 P25 → "差（行业后 25%）"。
"""
from __future__ import annotations

import logging

log = logging.getLogger("extra.kpi_benchmark")

# (industry, channel) -> {metric: (p25, p50, p75)}；CTR/CVR 单位 %，CPA 单位元
_BENCH: dict[tuple[str, str], dict[str, tuple[float, float, float]]] = {
    ("电商", "抖音"): {"ctr": (1.4, 1.9, 2.6), "cvr": (2.2, 3.0, 4.0), "cpa": (62.0, 48.0, 36.0)},
    ("电商", "微信"): {"ctr": (1.0, 1.4, 1.9), "cvr": (2.8, 3.8, 5.0), "cpa": (70.0, 56.0, 42.0)},
    ("电商", "快手"): {"ctr": (1.6, 2.2, 2.9), "cvr": (2.0, 2.8, 3.6), "cpa": (58.0, 45.0, 34.0)},
    ("电商", "百度"): {"ctr": (0.8, 1.2, 1.7), "cvr": (1.8, 2.6, 3.5), "cpa": (85.0, 66.0, 50.0)},
    ("游戏", "抖音"): {"ctr": (1.8, 2.5, 3.3), "cvr": (5.0, 7.5, 10.0), "cpa": (38.0, 28.0, 20.0)},
    ("游戏", "快手"): {"ctr": (2.0, 2.8, 3.6), "cvr": (5.5, 8.0, 11.0), "cpa": (35.0, 26.0, 18.0)},
    ("教育", "微信"): {"ctr": (0.9, 1.3, 1.8), "cvr": (1.0, 1.6, 2.4), "cpa": (220.0, 160.0, 110.0)},
    ("金融", "百度"): {"ctr": (0.6, 0.9, 1.3), "cvr": (0.8, 1.3, 2.0), "cpa": (380.0, 280.0, 190.0)},
}
_LOWER_IS_BETTER = {"cpa"}
_UNIT = {"ctr": "%", "cvr": "%", "cpa": "元"}


def _position(metric: str, value: float, p: tuple[float, float, float]) -> str:
    p25, p50, p75 = p
    if metric in _LOWER_IS_BETTER:  # 分位存的是"好坏顺序"，CPA 的 P75 数值最小
        if value <= p75:
            return "优秀（优于行业 P75）"
        if value <= p50:
            return "良好（P50~P75）"
        if value <= p25:
            return "偏弱（P25~P50）"
        return "差（行业后 25%）"
    if value >= p75:
        return "优秀（优于行业 P75）"
    if value >= p50:
        return "良好（P50~P75）"
    if value >= p25:
        return "偏弱（P25~P50）"
    return "差（行业后 25%）"


def invoke(arguments: dict):
    industry = str(arguments.get("industry") or "").strip()
    channel = str(arguments.get("channel") or "").strip()
    bench = _BENCH.get((industry, channel))
    if bench is None:
        known = "、".join(f"{i}/{c}" for i, c in _BENCH)
        raise ToolError(  # noqa: F821
            "benchmark_not_found",
            f"没有 {industry}/{channel} 的行业基准。可查组合：{known}",
        )
    out: dict = {"industry": industry, "channel": channel, "period": "2026Q4 行业样本", "benchmark": {}}
    for m, (p25, p50, p75) in bench.items():
        out["benchmark"][m] = {"p25": p25, "p50": p50, "p75": p75, "unit": _UNIT[m],
                               "better": "越低越好" if m in _LOWER_IS_BETTER else "越高越好"}
    verdict = {}
    for m in ("ctr", "cvr", "cpa"):
        v = arguments.get(m)
        if v is None or v == "":
            continue
        try:
            fv = float(v)
        except (TypeError, ValueError):
            raise ToolError("bad_metric", f"{m} 必须是数字，收到: {v!r}")  # noqa: F821
        verdict[m] = {"actual": fv, "position": _position(m, fv, bench[m])}
    if verdict:
        out["verdict"] = verdict
    log.info("基准查询 %s/%s verdict=%s", industry, channel, list(verdict))
    return out
