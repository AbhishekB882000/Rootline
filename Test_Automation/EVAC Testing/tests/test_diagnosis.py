"""Test case documentation: every test has a description, and every error states its nature, possible
cause and required rectification (results, CSV, UI event, HTML report)."""
from __future__ import annotations

import csv
import shutil
import tempfile
import unittest
from pathlib import Path

from helpers import LIVE_CATALOGUE, write_catalogue

from evac import catalogue, diagnosis
from evac.core.errors import EvacError
from evac.core.model import JudgeResult, TestResult, Verdict
from evac.core.registry import step
from evac.core.runner import Runner


@step("d.known")
def d_known(ctx) -> None:
    raise EvacError("relay K3 stuck", cause="welded contact", fix="replace relay K3")


@step("d.observe")
def d_observe(ctx) -> None:
    ctx.observe("PWM late", "slow firmware", "check D-12")


YAML = """
schema_version: 1
variants:
  V1: {phases: [1], ble: true, wifi: false}
limits:
  lim: {default: 5, unit: s, min: 0, max: 10}
instruments: {}
defaults: {timeout_s: 30}
tests:
- {id: D-01, name: known error, group: D, level: A, description: Checks relay K3 closes., steps: [d.known]}
- {id: D-02, name: observes, group: D, level: A, description: Checks the PWM timing., steps: [d.observe]}
- {id: D-03, name: undocumented, group: D, level: A, steps: ["d.observe"]}
- {id: D-04, name: missing cfg, group: D, level: A, description: x, steps: [d.observe, "wait(cfg.nope)"]}
"""


def res(verdict: Verdict, reason: str = "", **kw) -> TestResult:
    return TestResult("X-01", "x", "X", "A", verdict=verdict, reason=reason, **kw)


class Rules(unittest.TestCase):
    def test_pass_and_unselected_have_none(self) -> None:
        self.assertIsNone(diagnosis.diagnose(res(Verdict.PASS)))
        self.assertIsNone(diagnosis.diagnose(res(Verdict.NOT_RUN, "not selected")))

    def test_every_problem_has_three_parts(self) -> None:
        for v, why in [(Verdict.ERROR, "boom"), (Verdict.ERROR, "timeout after 30 s"),
                       (Verdict.NOT_RUN, "cfg.dut_serial is not set"), (Verdict.ERROR, "BLE: charger not found"),
                       (Verdict.ERROR, "could not open port 'COM5': PermissionError"),
                       (Verdict.ERROR, "scope: the CP trace is clipped (runs off the screen) in capture 2")]:
            d = diagnosis.diagnose(res(v, why))
            self.assertTrue(d and all(d.get(k) for k in ("nature", "cause", "fix")), (why, d))

    def test_rules_pick_the_bench_cause(self) -> None:
        d = diagnosis.diagnose(res(Verdict.ERROR, "could not open port 'COM5': Access is denied"))
        self.assertIn("another program", d["cause"])
        d = diagnosis.diagnose(res(Verdict.ERROR, "BLE: charger not found"))
        self.assertIn("BLE address", d["cause"])

    def test_judge_fail_states_measured_and_limit(self) -> None:
        r = res(Verdict.FAIL, "1 judge failed",
                judges=[JudgeResult("le(x, limits.lim)", False, 7, "<= 5", "")])
        d = diagnosis.diagnose(r)
        self.assertIn("7", d["nature"])
        self.assertIn("5", d["nature"])

    def test_exception_cause_wins(self) -> None:
        d = diagnosis.diagnose(res(Verdict.ERROR, "x", diagnosis={"cause": "C", "fix": "F"}))
        self.assertEqual((d["cause"], d["fix"]), ("C", "F"))
        self.assertTrue(d["nature"])


class Catalogue(unittest.TestCase):
    def test_live_tests_all_described(self) -> None:
        cat = catalogue.load(LIVE_CATALOGUE)
        for t in cat.tests:
            self.assertGreater(len(t.description), 80, t.id)
            self.assertFalse([i for i in t.issues if i.where == "description"], t.id)

    def test_missing_description_warns(self) -> None:
        cat = catalogue.load(write_catalogue(YAML))
        issues = [i for i in cat.by_id("D-03").issues if i.where == "description"]
        self.assertEqual([i.severity for i in issues], ["warning"])
        self.assertEqual(cat.by_id("D-01").summary()["description"], "Checks relay K3 closes.")


class EndToEnd(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.root = Path(tempfile.mkdtemp(prefix="evac_diag_"))
        cat = catalogue.load(write_catalogue(YAML))
        prof = {"name": "t", "variant": "V1", "mode": "real", "cfg": {"dut_serial": "T1"}, "run": {}}
        cls.runner = Runner(cat, prof, results_root=cls.root)
        cls.runner.run()
        cls.runner.shutdown()
        cls.latest = cls.runner.store.latest()

    @classmethod
    def tearDownClass(cls) -> None:
        shutil.rmtree(cls.root, ignore_errors=True)

    def test_exception_cause_and_fix_reach_the_result(self) -> None:
        r = self.latest["D-01"]
        self.assertEqual(r.verdict, Verdict.ERROR)
        self.assertEqual(r.description, "Checks relay K3 closes.")
        self.assertEqual(r.diagnosis["cause"], "welded contact")
        self.assertEqual(r.diagnosis["fix"], "replace relay K3")
        self.assertIn("relay K3 stuck", r.diagnosis["nature"])

    def test_observation_on_a_pass(self) -> None:
        r = self.latest["D-02"]
        self.assertEqual(r.verdict, Verdict.PASS)
        self.assertEqual(r.observations, [{"nature": "PWM late", "cause": "slow firmware", "fix": "check D-12"}])
        self.assertEqual(r.diagnosis, {})

    def test_csv_columns(self) -> None:
        with (self.runner.run_dir / "results.csv").open(encoding="utf-8") as fh:
            rows = {r["id"]: r for r in csv.DictReader(fh)}
        self.assertEqual(rows["D-01"]["possible_cause"], "welded contact")
        self.assertEqual(rows["D-01"]["rectification"], "replace relay K3")
        self.assertTrue(rows["D-04"]["error_nature"])
        self.assertEqual(rows["D-02"]["error_nature"], "")

    def test_report_shows_three_parts_and_descriptions(self) -> None:
        html = (self.runner.run_dir / "report.html").read_text(encoding="utf-8")
        for text in ("Test Descriptions", "Checks relay K3 closes.", "Nature of error", "Possible cause",
                     "Required rectification", "welded contact", "replace relay K3", "Observations", "PWM late",
                     "No description in the catalogue."):
            self.assertIn(text, html)


if __name__ == "__main__":
    unittest.main()
