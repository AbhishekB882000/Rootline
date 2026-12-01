"""Judge functions / limit checks."""
from __future__ import annotations

import unittest

from helpers import judge_ctx

from evac.core.model import Verdict
from evac.core.runner import eval_judge, verdict_of
from evac.expr import parse


def run(text: str, **vars):
    ctx = judge_ctx(vars, cfg={"expected_fw": "35.1.2.3", "cal_sanity": [0.9, 1.1], "rsr": ["0x00000000", "0x10"]})
    return eval_judge(ctx, parse(text))


class Comparisons(unittest.TestCase):
    def test_eq(self) -> None:
        self.assertTrue(run("eq(fw, cfg.expected_fw)", fw="35.1.2.3").passed)
        self.assertFalse(run("eq(fw, cfg.expected_fw)", fw="35.1.2.4").passed)
        self.assertTrue(run("eq(a, b)", a={"0x04": 1.0000001}, b={"0X04": 1.0}).passed)   # float32 readback, hex keys
        self.assertTrue(run("eq(cnt1 - cnt0, 1)", cnt0=180, cnt1="181").passed)

    def test_le_ge_and_phases(self) -> None:
        self.assertTrue(run("le(t, limits.boot_time_max_s)", t=10).passed)
        self.assertFalse(run("le(t, limits.boot_time_max_s)", t=15.01).passed)
        r = run("le(i, 7)", i=[6.0, 6.5, 7.2])
        self.assertFalse(r.passed)
        self.assertEqual(r.measured, 7.2)                    # worst phase
        self.assertTrue(run("ge(r, limits.isolation_min_mohm)", r=10).passed)

    def test_tolerances(self) -> None:
        self.assertTrue(run("in_tol(v, limits.cp_state_a_v, limits.cp_state_a_tol_v)", v=12.55).passed)
        self.assertFalse(run("in_tol(v, limits.cp_state_a_v, limits.cp_state_a_tol_v)", v=12.61).passed)
        self.assertTrue(run("in_tol_pct(f, limits.cp_freq_hz, limits.cp_freq_tol_pct)", f=1004.9).passed)
        self.assertFalse(run("in_tol_pct(f, limits.cp_freq_hz, limits.cp_freq_tol_pct)", f=1005.1).passed)
        self.assertFalse(run("in_tol_pct(v, 230, 10)", v=[230.0, 260.0]).passed)
        self.assertTrue(run("tol_pct(d, e, limits.mtr_energy_tol_pct)", d=1.009, e=1.0).passed)
        self.assertFalse(run("tol_pct(d, e, limits.mtr_energy_tol_pct)", d=1.011, e=1.0).passed)

    def test_sets_and_text(self) -> None:
        self.assertTrue(run("in_set(rsr, cfg.rsr)", rsr="0X00000000").passed)
        self.assertFalse(run("in_set(rsr, cfg.rsr)", rsr="0x1").passed)
        self.assertTrue(run("none_match(lines, 'fail|error|not ok')", lines=["Init OK", "Certificate not available"]).passed)
        self.assertFalse(run("none_match(lines, 'fail|error|not ok')", lines=["NAND FAIL"]).passed)
        self.assertTrue(run("not_empty(x)", x="FC41").passed)
        self.assertFalse(run("not_empty(x)", x="").passed)


class KeyedResults(unittest.TestCase):
    def test_each_in_tol_binds_loop_variable(self) -> None:
        ctx = judge_ctx({"duty": {6: 10.0, 16: 26.9, 32: 53.3}})
        ctx.meta["loopvar"]["duty"] = "i"
        r = eval_judge(ctx, parse("each_in_tol(duty, i / 0.6, limits.cp_duty_tol_abs_pct)"))
        self.assertTrue(r.passed, r.detail)
        ctx.vars["duty"][16] = 25.0
        self.assertFalse(eval_judge(ctx, parse("each_in_tol(duty, i / 0.6, limits.cp_duty_tol_abs_pct)")).passed)
        self.assertEqual(len(ctx.tables["duty"]), 3)

    def test_each_tol_pct_with_low_point_tolerance(self) -> None:
        ctx = judge_ctx({"i_dut": {1.6: [1.623], 16: [16.1]}, "i_ref": {1.6: [1.6], 16: [16.0]}})
        r = eval_judge(ctx, parse("each_tol_pct(i_dut, i_ref, tol_by_point(limits.mtr_i_tol_pct, limits.mtr_i_low_tol_pct))"))
        self.assertTrue(r.passed, r.detail)       # 1.44 % at 1.6 A is inside the 1.5 % low-current band

    def test_dlb_floor_else(self) -> None:
        ctx = judge_ctx({"i_ch": {0: [32.0], 20: [12.2], 30: [0.0]}})
        ctx.meta["loopvar"]["i_ch"] = "h"
        r = eval_judge(ctx, parse("each_tol(i_ch, max(limits.dlb_sanctioned_a - h, 0) floor 6 else pause, limits.dlb_tol_a)"))
        self.assertTrue(r.passed, r.detail)

    def test_generic_expression(self) -> None:
        r = run("max_spread([a, b, c]) <= limits.energy_agree_kwh", a=1.000, b=1.004, c=1.009)
        self.assertTrue(r.passed)
        self.assertAlmostEqual(r.measured, 0.009)
        self.assertFalse(run("ratio(ok) >= limits.ble_connect_pass_ratio", ok={0: True, 1: False}).passed)


class NotMeasured(unittest.TestCase):
    def test_unbound_value_is_error_not_fail(self) -> None:
        ctx = judge_ctx()
        from evac.core.runner import evaluate_judges
        test = ctx.test
        res = evaluate_judges(ctx, test)
        self.assertTrue(all(j.passed is None for j in res))
        v, reason = verdict_of(res)
        self.assertEqual(v, Verdict.ERROR)
        self.assertIn("never measured", reason)

    def test_fail_beats_error(self) -> None:
        from evac.core.model import JudgeResult
        v, _ = verdict_of([JudgeResult("a", None), JudgeResult("b", False)])
        self.assertEqual(v, Verdict.FAIL)


if __name__ == "__main__":
    unittest.main()
