"""Safety watchdog (current, temperature, link) and the mock CSMS against the simulated charger."""
from __future__ import annotations

import shutil
import tempfile
import time
import unittest
from pathlib import Path

import helpers  # noqa: F401  (sys.path)

from evac import catalogue
from evac.core.model import Verdict
from evac.core.runner import Runner
from evac.profile import load_profile


def sim_runner(root: Path, variant: str = "SPIN_AIR_LC") -> Runner:
    prof = load_profile("sim_dryrun")
    prof["variant"] = variant
    return Runner(catalogue.load(), prof, results_root=root)


class Watchdog(unittest.TestCase):
    def setUp(self) -> None:
        self.root = Path(tempfile.mkdtemp(prefix="evac_wd_"))
        self.r = sim_runner(self.root)
        self.r.prepare()
        self.r.watchdog.stop_event.set()           # drive check() by hand
        self.w = self.r.rc.world
        self.alerts: list = []
        self.r.bus.subscribe(lambda e: self.alerts.append(e) if e["ch"] == "alert" else None)

    def tearDown(self) -> None:
        self.r.shutdown()
        shutil.rmtree(self.root, ignore_errors=True)

    def test_over_current_stops_the_load(self) -> None:
        load = self.r.rc.drivers.get("load")
        load.set_current(40.0)
        self.w.relay, self.w.drawn = True, 40.0
        self.r.watchdog.check()
        self.assertTrue(self.r.rc.safety.is_set())
        self.assertIn("current", self.r.rc.safety_reason)
        self.assertEqual(self.w.load_set, 0.0)
        self.assertTrue(any(a["data"]["level"] == "danger" for a in self.alerts))

    def test_over_temperature(self) -> None:
        self.w.ntc = 100.0
        self.r.watchdog.check()
        self.assertTrue(self.r.rc.safety.is_set())
        self.assertIn("temperature", self.r.rc.safety_reason)

    def test_shorted_ntc_is_not_a_temperature(self) -> None:
        self.w.ntc_mode = "short"                  # reads 150 C: a sensor fault, not heat
        self.r.watchdog.check()
        self.assertFalse(self.r.rc.safety.is_set())

    def test_link_loss_and_expected_outage(self) -> None:
        class Dead:
            def link_ok(self) -> bool:
                return False

            def reconnect(self) -> None:
                raise OSError("still down")
        from evac.core.context import TestContext
        from evac.core.model import TestResult
        t = self.r.catalogue.by_id("PWR-01")
        self.r.rc.current = TestContext(self.r.rc, t, TestResult(t.id, t.name, t.group, t.level))
        self.r.rc.drivers._drivers["uart"] = Dead()
        self.r.used_instruments = {"uart"}
        self.r.rc.expect_outage(1000)
        self.r.watchdog.check()
        self.assertFalse(self.r.rc.safety.is_set())             # mains switched off on purpose
        self.r.rc.expected_outage_until = 0
        self.r.watchdog.check()
        self.r.watchdog.lost["uart"] -= 60                     # pretend it has been down for a minute
        self.r.watchdog.check()
        self.assertTrue(self.r.rc.safety.is_set())
        self.assertIn("link to uart", self.r.rc.safety_reason)
        self.assertTrue(self.r.rc.current.cancel.is_set())     # the running test is stopped


class CsmsAgainstSimCharger(unittest.TestCase):
    def test_ocpp_tests_need_no_run_setup_and_the_url_is_restored_at_the_end(self) -> None:
        # bench profiles run without ocpp_during_run: OCPP-01 pointed the charger at the mock CSMS and its
        # cleanup pointed it back, so OCPP-02 waited for a charger that was talking to its own CSMS
        root = Path(tempfile.mkdtemp(prefix="evac_ocppurl_"))
        self.addCleanup(shutil.rmtree, root, ignore_errors=True)
        r = sim_runner(root)
        r.profile.setdefault("run", {})["ocpp_during_run"] = False
        ids = ["OCPP-01", "OCPP-02", "OCPP-05"]
        try:
            r.run(ids)
            world_url = r.rc.world.ocpp_url
        finally:
            r.shutdown()
        latest = r.store.latest()
        self.assertEqual({k: latest[k].verdict.value for k in ids}, {k: "PASS" for k in ids},
                         {k: latest[k].reason for k in ids})
        self.assertEqual(world_url, "")                          # the charger's own (empty) URL is back
        self.assertEqual(r.rc.run_config_backup, {})

    def test_ocpp_tests_pass(self) -> None:
        root = Path(tempfile.mkdtemp(prefix="evac_ocpp_"))
        r = sim_runner(root)
        ids = ["OCPP-01", "OCPP-02", "OCPP-05", "OCPP-14", "OCPP-16", "OCPP-24"]
        try:
            r.run(ids)
        finally:
            r.shutdown()
        latest = r.store.latest()
        bad = {k: (v.verdict.value, v.reason) for k, v in latest.items() if k in ids and v.verdict != Verdict.PASS}
        self.assertEqual(set(ids) <= set(latest), True)
        # Firmware D-29: the vendorId is never checked, so an unknown vendor gets Rejected, not
        # UnknownVendorId (OCPP 1.6): OCPP-16 must FAIL on exactly that judge.
        dt = bad.pop("OCPP-16", None)
        self.assertIsNotNone(dt)
        self.assertEqual(dt[0], "FAIL")
        self.assertIn("UnknownVendorId", dt[1])
        self.assertNotIn("status_known", dt[1])
        self.assertFalse(bad, bad)
        msgs = (r.run_dir / "ocpp.jsonl").read_text(encoding="utf-8")
        self.assertIn("BootNotification", msgs)
        shutil.rmtree(root, ignore_errors=True)


if __name__ == "__main__":
    unittest.main()
