"""ad_performance：投放效果对比（业务查询封装成工具；SQL 与表结构不出服务端）。"""
from __future__ import annotations
import importlib.util, pathlib

_spec = importlib.util.spec_from_file_location(
    "_dpm4", pathlib.Path(__file__).resolve().parent.parent / "_common" / "db.py")
_dpm = importlib.util.module_from_spec(_spec); _spec.loader.exec_module(_dpm)


def _rows(cur):
    cols = [c[0] for c in cur.description]
    return [dict(zip(cols, [float(v) if hasattr(v, "is_finite") else (str(v) if hasattr(v, "isoformat") else v) for v in r]))
            for r in cur.fetchall()]


def invoke(arguments: dict):
    level = arguments.get("level")
    ch = (arguments.get("channel") or "").strip()
    cp = (arguments.get("campaign") or "").strip()
    conn = _dpm.conn()
    try:
        with conn.cursor() as cur:
            if level == "channel":
                cur.execute("SELECT * FROM v_channel_recent_vs_base ORDER BY channel")
                return {"level": level, "window": "近3天 vs 前7天", "rows": _rows(cur)}
            if not ch:
                raise ToolError("missing_channel", f"level={level} 需要传 channel")  # noqa: F821
            if level == "campaign":
                cur.execute("SELECT * FROM v_campaign_recent_vs_base WHERE channel=%s ORDER BY campaign", (ch,))
                rows = _rows(cur)
                if not rows:
                    raise ToolError("not_found", f"没有渠道 {ch} 的数据")  # noqa: F821
                return {"level": level, "channel": ch, "window": "近3天 vs 前7天", "rows": rows}
            if level == "daily":
                if not cp:
                    raise ToolError("missing_campaign", "level=daily 需要传 campaign")  # noqa: F821
                cur.execute("SELECT dt, ROUND(clicks/impressions*100,2) AS ctr, ROUND(conversions/clicks*100,2) AS cvr, "
                            "ROUND(cost/conversions,2) AS cpa FROM ad_campaign_daily "
                            "WHERE channel=%s AND campaign=%s AND dt >= DATE_SUB((SELECT MAX(dt) FROM ad_campaign_daily), INTERVAL 6 DAY) "
                            "ORDER BY dt", (ch, cp))
                rows = _rows(cur)
                if not rows:
                    raise ToolError("not_found", f"没有 {ch}/{cp} 的数据")  # noqa: F821
                return {"level": level, "channel": ch, "campaign": cp, "rows": rows}
            raise ToolError("bad_level", "level 只能是 channel / campaign / daily")  # noqa: F821
    finally:
        conn.close()
