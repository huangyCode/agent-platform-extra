"""machining_quote 报价工具：确定性、分项对得上总价、错误参数报可读的错。"""
from __future__ import annotations

import unittest

from errors import ToolError
from test_handlers import _load

q = _load("machining_quote")
FLANGE = {"part_name": "法兰盘", "material": "Q235", "shape": "disc", "outer_diameter": 200, "inner_diameter": 80,
          "thickness_or_length": 20, "quantity": 500, "surface_treatment": "热镀锌", "tolerance": "±0.1", "holes": 8}


class QuoteTests(unittest.TestCase):
    def test_deterministic_and_breakdown_adds_up(self):
        a, b = q.invoke(dict(FLANGE)), q.invoke(dict(FLANGE))
        self.assertEqual(a, b)
        self.assertAlmostEqual(sum(a["breakdown_per_unit"].values()), a["unit_price"], delta=0.05)
        self.assertAlmostEqual(a["total_price"], round(a["unit_price"] * 500, 2))

    def test_more_quantity_cheaper_unit(self):
        small = q.invoke({**FLANGE, "quantity": 10})["unit_price"]
        big = q.invoke({**FLANGE, "quantity": 1000})["unit_price"]
        self.assertGreater(small, big)

    def test_heat_treatment_read_from_material(self):
        r = q.invoke({"material": "45#钢 调质 HB220-250", "shape": "shaft", "outer_diameter": 45,
                      "thickness_or_length": 320, "quantity": 100})
        self.assertEqual(r["basis"]["热处理"], "调质")
        self.assertGreater(r["breakdown_per_unit"]["热处理费"], 0)

    def test_weight_small_mismatch_warns(self):
        r = q.invoke({**FLANGE, "drawing_weight_kg": 3.7})
        self.assertTrue(r["warnings"])

    def test_guessed_thickness_rejected_with_back_solve(self):
        with self.assertRaises(ToolError) as ctx:
            q.invoke({**FLANGE, "thickness_or_length": 90, "drawing_weight_kg": 4.1})
        self.assertEqual(ctx.exception.code, "dimension_conflict")
        self.assertIn("约 19.8mm", str(ctx.exception))
        # 用户确认后放行
        r = q.invoke({**FLANGE, "thickness_or_length": 90, "drawing_weight_kg": 4.1, "dimensions_confirmed": True})
        self.assertTrue(r["warnings"])

    def test_unknown_material(self):
        with self.assertRaises(ToolError) as ctx:
            q.invoke({**FLANGE, "material": "钛合金TC4"})
        self.assertEqual(ctx.exception.code, "quote_input")
        self.assertIn("可选", str(ctx.exception))

    def test_missing_dimension(self):
        with self.assertRaises(ToolError):
            q.invoke({"material": "Q235", "shape": "disc", "quantity": 5})


if __name__ == "__main__":
    unittest.main()
