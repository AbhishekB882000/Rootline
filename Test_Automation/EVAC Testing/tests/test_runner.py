"""Runner paths: crash, timeout, link retry, cleanup, gates, retest, resume, results after each test."""
from __future__ import annotations

import csv
import json
import shutil
import tempfile
import time
import unittest
from pathlib import Path

from helpers import write_catalogue

from evac import catalogue
from evac.core.errors import LinkError
from evac.core.model import Verdict
from evac.core.registry import step
from evac.core.runner import Runner

CALLS: dict[str, int] = {"cleanup": 0, "flaky": 0}


@step("t.crash")
def t_crash(ctx) -> None:
    raise RuntimeError("boom inside a step")


@step("t.hang")
def t_hang(ctx) -> None:
    while True:
        ctx.sleep(0.05)              # cancellable: the runner's timeout stops it


@step("t.flaky_link")
def t_flaky(ctx) -> None:
    CALLS["flaky"] += 1
    raise LinkError("cable pulled")


@step("t.set")
def t_set(ctx, var, value) -> None:
    ctx.set(var, value.value(ctx))


@step("t.cleanup_mark")
def t_cleanup(ctx) -> None:
    CALLS["cleanup"] += 1


YAML = """
schema_version: 1
variants:
  V1: {phases: [1], ble: true, wifi: false}
limits:
  lim: {default: 5, unit: s, min: 0, max: 10}
  nul: {default: null, unit: C}
instruments: {}
defaults:
  timeout_s: 30
  retries_on_link_error: 2
  cleanup: [t.cleanup_mark]
tests:
- {id: A-01, name: crash, group: A, level: A, steps: [t.crash]}
- {id: A-02, name: pass after crash, group: A, level: A, steps: ["t.set(x, 3)"], judge: ["le(x, limits.lim)"]}
- {id: A-03, name: hang, group: A, level: A, timeout_s: 0.5, steps: [t.hang]}
- {id: A-04, name: fail, group: A, level: A, steps: ["t.set(x, 7)"], judge: ["le(x, limits.lim)"]}
- {id: A-05, name: link, group: A, level: A, steps: [t.flaky_link]}
- {id: A-06, name: needs wifi, group: A, level: A, requires: [wifi], steps: ["t.set(x, 1)"]}
- {id: A-07, name: depends on a fail, group: A, level: A, depends_on: [A-04], steps: ["t.set(x, 1)"]}
- {id: A-08, name: missing cfg, group: A, level: A, steps: ["t.set(x, cfg.not_there)"]}
- {id: A-09, name: null limit, group: A, level: A, steps: ["t.set(x, 1)"], judge: ["le(x, limits.nul)"]}
- {id: A-10, name: unknown step, group: A, level: A, steps: [no.such_step]}
- {id: A-11, name: not measured, group: A, level: A, steps: ["t.set(x, 1)"], judge: ["le(y, limits.lim)"]}
"""


class RunnerPaths(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.root = Path(tempfile.mkdtemp(prefix="evac_runs_"))
        cls.cat = catalogue.load(write_catalogue(YAML))
        cls.profile = {"name": "t", "variant": "V1", "mode": "real", "cfg": {"dut_serial": "T1"},
                       "run": {"cleanup_timeout_s": 5}}
        CALLS.update(cleanup=0, flaky=0)
        cls.runner = Runner(cls.cat, cls.profile, results_root=cls.root)
        t0 = time.time()
        cls.runner.run()
        cls.elapsed = time.time() - t0
        cls.runner.shutdown()
        cls.latest = cls.runner.store.latest()

    @classmethod
    def tearDownClass(cls) -> None:
        shutil.rmtree(cls.root, ignore_errors=True)

    def v(self, tid: str) -> Verdict:
        return self.latest[tid].verdict

    def test_crash_is_error_and_run_continues(self) -> None:
        self.assertEqual(self.v("A-01"), Verdict.ERROR)
        self.assertIn("boom inside a step", self.latest["A-01"].reason)
        self.assertIn("Traceback", self.latest["A-01"].error)
        self.assertEqual(self.v("A-02"), Verdict.PASS)

    def test_timeout(self) -> None:
        self.assertEqual(self.v("A-03"), Verdict.ERROR)
        self.assertIn("timeout", self.latest["A-03"].reason)
        self.assertLess(self.elapsed, 25)

    def test_fail_does_not_stop(self) -> None:
        self.assertEqual(self.v("A-04"), Verdict.FAIL)
        self.assertEqual(self.v("A-11"), Verdict.ERROR)        # later tests still ran

    def test_link_error_retried_then_error(self) -> None:
        self.assertEqual(self.v("A-05"), Verdict.ERROR)
        self.assertEqual(CALLS["flaky"], 3)                   # 1 + retries_on_link_error
        self.assertTrue(any("retrying" in n for n in self.latest["A-05"].notes))

    def test_gates(self) -> None:
        self.assertEqual(self.v("A-06"), Verdict.SKIPPED)
        self.assertIn("needs wifi", self.latest["A-06"].reason)
        self.assertEqual(self.v("A-07"), Verdict.SKIPPED)
        self.assertIn("A-04 (FAIL)", self.latest["A-07"].reason)
        self.assertEqual(self.v("A-08"), Verdict.NOT_RUN)
        self.assertIn("cfg.not_there", self.latest["A-08"].reason)
        self.assertEqual(self.v("A-09"), Verdict.NOT_RUN)
        self.assertIn("limits.nul is null", self.latest["A-09"].reason)
        self.assertEqual(self.v("A-10"), Verdict.NOT_RUN)
        self.assertIn("unknown step", self.latest["A-10"].reason)

    def test_cleanup_always_runs(self) -> None:
        # every test that got past its gates ran the default cleanup (crash, timeout, fail, link retries too)
        self.assertGreaterEqual(CALLS["cleanup"], 6)

    def test_files_written(self) -> None:
        d = self.runner.run_dir
        rows = list(csv.DictReader((d / "results.csv").open(encoding="utf-8")))
        self.assertEqual({r["id"] for r in rows}, {f"A-{n:02d}" for n in range(1, 12)})
        self.assertEqual(rows[0].keys() >= {"id", "name", "level", "limits", "measured", "verdict", "timestamp", "retest"}, True)
        self.assertTrue((d / "report.html").exists())
        self.assertEqual(json.loads((d / "run_state.json").read_text())["status"], "done")

    def test_retest_failed_only_appends(self) -> None:
        r = Runner(self.cat, self.profile, run_dir=self.runner.run_dir)
        try:
            out = r.retest("failed")
        finally:
            r.shutdown()
        ids = sorted({x.id for x in out})
        self.assertEqual(ids, ["A-01", "A-03", "A-04", "A-05", "A-11"])
        self.assertTrue(all(x.retest and x.attempt == 2 for x in out))
        allrows = r.store.results
        self.assertEqual(len([x for x in allrows if x.id == "A-04"]), 2)     # the original is kept
        sel = Runner(self.cat, self.profile, run_dir=self.runner.run_dir)
        try:
            out2 = sel.retest("selected", ["A-02"])
        finally:
            sel.shutdown()
        self.assertEqual([(x.id, x.verdict) for x in out2], [("A-02", Verdict.PASS)])


class Resume(unittest.TestCase):
    def test_resume_runs_the_rest(self) -> None:
        root = Path(tempfile.mkdtemp(prefix="evac_resume_"))
        try:
            cat = catalogue.load(write_catalogue(YAML))
            prof = {"name": "t", "variant": "V1", "mode": "real", "cfg": {"dut_serial": "T2"}}
            first = Runner(cat, prof, results_root=root)
            first.prepare()
            plan = [t.id for t in first.plan()]
            first.store.save_state(status="running", plan=plan)
            first.execute(cat.by_id("A-01"))                          # stored by execute()
            first.store.save_state(current="A-02")                    # ... then the PC "crashed" during A-02
            first.shutdown()
            from evac.core.runner import resume
            again = resume(first.run_dir, cat)
            try:
                again.run(plan, resume=True)
            finally:
                again.shutdown()
            ids = [r.id for r in again.store.results]
            self.assertEqual(ids.count("A-01"), 1)                    # finished before the crash: not run again
            self.assertIn("A-11", ids)
            a02 = [r for r in again.store.results if r.id == "A-02"]
            self.assertTrue(any("resumed" in " ".join(r.notes) for r in a02))
            self.assertEqual(sum(1 for r in again.store.results if r.id == "A-03"), 1)
        finally:
            shutil.rmtree(root, ignore_errors=True)


if __name__ == "__main__":
    unittest.main()
