"""OCPP network mode (cfg.net_mode): only the selected network (Wi-Fi or SIM) is configured and tested."""
from __future__ import annotations

import shutil
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

import helpers
from helpers import write_catalogue

from evac import catalogue, netmode, sync
from evac.core.errors import MissingConfig
from evac.core.model import Verdict
from evac.core.registry import step
from evac.core.runner import Runner, instruments_needed

RAN: list[str] = []


@step("nm.mark")
def nm_mark(ctx, name) -> None:
    RAN.append(name.value(ctx))


YAML = """
schema_version: 1
variants:
  V1: {phases: [1], ble: true, wifi: true, lte: true}
  NOSIM: {phases: [1], ble: true, wifi: true, lte: false}
limits: {}
instruments:
  net: {impl: [windows_hotspot, sim]}
defaults:
  timeout_s: 30
  cleanup: []
tests:
- id: N-01
  name: both networks
  group: N
  level: A
  network:
    wifi: {requires: [wifi], instruments: [net]}
    sim:  {requires: [lte]}
  steps: ["nm.mark('both')"]
- {id: N-02, name: wifi only, group: N, level: A, network: {wifi: {requires: [wifi]}}, steps: ["nm.mark('wifi')"]}
- {id: N-03, name: sim only, group: N, level: A, network: {sim: {}}, steps: ["nm.mark('sim')"]}
- {id: N-04, name: no network section, group: N, level: A, steps: ["nm.mark('plain')"]}
"""


class ModeNames(unittest.TestCase):
    def test_names_and_default(self) -> None:
        for v in (None, "", "wifi", "Wi-Fi", "HOTSPOT"):
            self.assertEqual(netmode.net_mode({"net_mode": v}), "wifi", v)
        for v in ("sim", "LTE", "4g", "gsm", "cellular"):
            self.assertEqual(netmode.net_mode({"net_mode": v}), "sim", v)
        self.assertEqual(netmode.net_mode(None), "wifi")
        with self.assertRaises(MissingConfig):
            netmode.net_mode({"net_mode": "ethernet"})

    def test_bad_network_section_is_a_catalogue_error(self) -> None:
        cat = catalogue.load(write_catalogue(YAML.replace("network: {sim: {}}", "network: {ethernet: {}}")))
        self.assertTrue(cat.by_id("N-03").errors)


class Catalogue(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.cat = catalogue.load(write_catalogue(YAML))

    def test_per_mode_needs(self) -> None:
        t = self.cat.by_id("N-01")
        self.assertTrue(t.runs_in("wifi") and t.runs_in("sim"))
        self.assertEqual(t.requires_for("wifi"), ["wifi"])
        self.assertEqual(t.requires_for("sim"), ["lte"])
        self.assertIn("net", instruments_needed(t, "wifi"))
        self.assertNotIn("net", instruments_needed(t, "sim"))

    def test_single_mode_tests(self) -> None:
        self.assertFalse(self.cat.by_id("N-02").runs_in("sim"))
        self.assertFalse(self.cat.by_id("N-03").runs_in("wifi"))
        self.assertTrue(self.cat.by_id("N-04").runs_in("sim") and self.cat.by_id("N-04").runs_in("wifi"))

    def test_live_tc02(self) -> None:
        t = catalogue.load(helpers.LIVE_CATALOGUE).by_id("TC_02_Start_Stop_Session_Online_RMS_OCPP")
        self.assertFalse(t.errors)
        self.assertIn("wifi", t.requires_for("wifi"))
        self.assertNotIn("wifi", t.requires_for("sim"))
        self.assertIn("lte", t.requires_for("sim"))
        self.assertIn("net", instruments_needed(t, "wifi"))
        self.assertNotIn("net", instruments_needed(t, "sim"))


class RunnerGates(unittest.TestCase):
    """A real run in each mode: the unselected network's tests are SKIPPED, never started."""

    def run_mode(self, mode: str, variant: str = "V1") -> dict:
        RAN.clear()
        root = Path(tempfile.mkdtemp(prefix="evac_nm_"))
        try:
            prof = {"name": "t", "variant": variant, "mode": "real", "cfg": {"dut_serial": "T1", "net_mode": mode},
                    "instruments": {"net": {"impl": "sim"}}, "run": {"cleanup_timeout_s": 5}}
            r = Runner(catalogue.load(write_catalogue(YAML)), prof, results_root=root)
            r.run()
            r.shutdown()
            return r.store.latest()
        finally:
            shutil.rmtree(root, ignore_errors=True)

    def test_sim_mode_skips_wifi(self) -> None:
        res = self.run_mode("sim")
        self.assertEqual(res["N-02"].verdict, Verdict.SKIPPED)
        self.assertIn("Wi-Fi", res["N-02"].reason)
        self.assertNotIn("wifi", RAN)
        self.assertIn("sim", RAN)
        self.assertIn("both", RAN)

    def test_wifi_mode_skips_sim(self) -> None:
        res = self.run_mode("wifi")
        self.assertEqual(res["N-03"].verdict, Verdict.SKIPPED)
        self.assertIn("SIM", res["N-03"].reason)
        self.assertNotIn("sim", RAN)
        self.assertIn("wifi", RAN)

    def test_sim_needs_lte_only_in_sim(self) -> None:
        res = self.run_mode("sim", "NOSIM")
        self.assertEqual(res["N-01"].verdict, Verdict.SKIPPED)
        self.assertIn("lte", res["N-01"].reason)
        res = self.run_mode("wifi", "NOSIM")
        self.assertNotEqual(res["N-01"].verdict, Verdict.SKIPPED)

    def test_unknown_mode_is_not_run(self) -> None:
        res = self.run_mode("ethernet")
        self.assertEqual(res["N-01"].verdict, Verdict.NOT_RUN)
        self.assertEqual(RAN, [])


class Steps(unittest.TestCase):
    def ctx(self, mode: str) -> SimpleNamespace:
        reads: list[str] = []
        c = SimpleNamespace(run=SimpleNamespace(cfg={"net_mode": mode}), reads=reads,
                            log=lambda *a, **k: None, note=lambda *a, **k: None,
                            drv=mock.Mock(side_effect=AssertionError("no instrument may be touched")))
        return c

    def test_hotspot_untouched_in_sim(self) -> None:
        from evac.steps import net_steps
        c = self.ctx("sim")
        with mock.patch.object(net_steps, "_sync", return_value={}):
            net_steps.net_hotspot_on(c)           # returns without opening the 'net' instrument

    def test_link_items_read(self) -> None:
        from evac.steps import net_steps
        for mode, never in (("sim", "wifi_status"), ("wifi", "gsm_status")):
            c = self.ctx(mode)
            c.now = lambda: 0.0
            c.has = lambda name: False
            read: list[str] = []
            with mock.patch.object(net_steps, "_try_read", side_effect=lambda ctx, item: read.append(item)), \
                    mock.patch.object(net_steps, "_sync", return_value={}):
                end = net_steps._end_links(c)
            self.assertNotIn(never, read, mode)
            self.assertNotIn(never, end["ble"], mode)


class SyncRows(unittest.TestCase):
    """The sync report has no row for the network that is not under test."""

    def test_other_network_row_dropped(self) -> None:
        from test_tc02_sync import BenchReview20261210
        for mode, gone, kept in (("sim", "wifi_link", "cell_link"), ("wifi", "cell_link", "wifi_link")):
            d = BenchReview20261210().data()
            d["network"] = {"mode": mode}
            keys = {r["key"] for r in sync.build(d)["identity"]}
            self.assertNotIn(gone, keys, mode)
            self.assertIn(kept, keys, mode)


class SessionModeFromCharger(unittest.TestCase):
    """BLE 10 AC AD 00: D7 0 = plug & play (no start / stop), 1 = start / stop."""

    def ctx(self, reply: bytes | None, cfg_mode: str | None = None) -> SimpleNamespace:
        from evac.drivers import real_ble
        sent: list[bytes] = []
        drv = real_ble.BleakBle.__new__(real_ble.BleakBle)
        drv.run = SimpleNamespace(profile={})

        def exchange(frame: bytes, **kw):
            sent.append(bytes(frame))
            if reply is None:
                raise RuntimeError("no answer")
            return reply
        drv.exchange_retry = exchange
        notes: list[str] = []
        return SimpleNamespace(run=SimpleNamespace(cfg={"session_mode": cfg_mode}), vars={}, sent=sent, notes=notes,
                               has=lambda n: n == "ble", drv=lambda n: drv, note=notes.append, log=lambda *a: None)

    def test_frame_and_answers(self) -> None:
        from evac.steps.cp_sequence import session_mode
        for d7, want in ((0, "plug_and_play"), (1, "start_stop")):
            c = self.ctx(bytes.fromhex("10ACAD00000000") + bytes([d7]), cfg_mode="plug_and_play")
            self.assertEqual(session_mode(c), want)
            self.assertEqual(c.sent[0].hex().upper()[:8], "10ACAD00")
            self.assertEqual(c.vars["_session_mode_src"], "charger, BLE 0xAD")
        self.assertTrue(any("charger reports start / stop" in n for n in c.notes))   # cfg said plug & play

    def test_falls_back_to_cfg_without_an_answer(self) -> None:
        from evac.steps.cp_sequence import session_mode
        c = self.ctx(None, cfg_mode="plug_and_play")
        self.assertEqual(session_mode(c), "plug_and_play")
        self.assertEqual(c.vars["_session_mode_src"], "cfg.session_mode")
        self.assertEqual(session_mode(self.ctx(None)), "start_stop")


class CertsFirstTimeOnly(unittest.TestCase):
    """rms.install_certs sends the certificates to a charger only the first time (same files)."""

    def run_install(self, state: dict, cfg: dict | None = None) -> tuple[list, dict]:
        from evac.steps import net_steps
        d = Path(tempfile.mkdtemp())
        files = {}
        for k in ("key_path", "cert_path", "ca_path"):
            files[k] = d / f"{k}.txt"
            files[k].write_text(k, encoding="utf-8")
        sent: list = []
        ble = SimpleNamespace(simulated=False, install_cert=lambda which, path: sent.append(which) or {"result": "stored"},
                              wait_back=lambda s: True)
        rms = SimpleNamespace(cert_files=lambda: files)
        sync_state = {"ble": {"client_id": "SN1|AABB"}, "certs": []}
        saved: dict = {}
        ctx = SimpleNamespace(run=SimpleNamespace(cfg=cfg or {}, expect_outage=lambda s: None),
                              drv=lambda n: {"ble": ble, "rms": rms}[n], log=lambda *a: None, now=lambda: 0.0,
                              observe=lambda *a: None)
        with mock.patch.object(net_steps, "_sync", return_value=sync_state), \
                mock.patch.object(net_steps, "_cert_state", return_value=state), \
                mock.patch.object(net_steps, "_cert_state_save", side_effect=saved.update):
            if callable(state):
                state = state(files)
                net_steps._cert_state.return_value = state
            net_steps.rms_install_certs(ctx, None)
        shutil.rmtree(d, ignore_errors=True)
        return sent, saved

    def test_first_time_installs_and_remembers(self) -> None:
        sent, saved = self.run_install({})
        self.assertEqual(sent, ["key", "cert", "ca"])
        self.assertIn("SN1|AABB", saved)

    def test_second_time_skips(self) -> None:
        from evac.steps import net_steps
        def same(files):
            return {"SN1|AABB": {"sha256": net_steps._cert_fingerprint(files), "installed": "earlier"}}
        sent, _ = self.run_install(same)
        self.assertEqual(sent, [])
        sent, _ = self.run_install(same, cfg={"rms_certs_reinstall": True})
        self.assertEqual(sent, ["key", "cert", "ca"])

    def test_changed_files_are_sent_again(self) -> None:
        sent, _ = self.run_install({"SN1|AABB": {"sha256": "old", "installed": "earlier"}})
        self.assertEqual(sent, ["key", "cert", "ca"])


class SettleAfterStop(unittest.TestCase):
    """Bench 2026-12-11 step 5: OCPP said Finishing 1.8 s after the BLE stop; the snapshot waits for it."""

    def make(self, finishing_at: float | None):
        clock = {"t": 100.0}
        msgs: list = []

        def sleep(s: float) -> None:
            clock["t"] += s
            if finishing_at is not None and clock["t"] >= finishing_at and not msgs:
                msgs.append({"dir": "in", "action": "StatusNotification", "t": finishing_at,
                             "payload": {"connectorId": 1, "status": "Finishing"}})
        srv = SimpleNamespace(messages=msgs)
        ctx = SimpleNamespace(vars={"_settle": {"cmd": "stop", "t": 100.0, "ble_before": None}},
                              now=lambda: clock["t"], sleep=sleep, has=lambda n: n == "csms",
                              drv=lambda n: SimpleNamespace(server=srv))
        return ctx, clock

    def test_waits_for_the_status_change(self) -> None:
        from evac.steps import net_steps
        ctx, clock = self.make(101.8)
        got = net_steps.settle(ctx)
        # Finishing never leaves here: the wait stops at the hold limit (5 s + 3 s), then 1 s more
        self.assertEqual(got["by"], "OCPP Finishing")
        self.assertGreaterEqual(got["finishing_s"], 8.0)
        self.assertLess(clock["t"], 112.0)
        self.assertNotIn("_settle", ctx.vars)

    def test_gives_up_after_the_maximum(self) -> None:
        from evac.steps import net_steps
        ctx, clock = self.make(None)
        got = net_steps.settle(ctx)
        self.assertIn("no change", got["by"])
        self.assertLessEqual(clock["t"], 108.5)

    def test_nothing_pending_is_instant(self) -> None:
        from evac.steps import net_steps
        ctx, clock = self.make(None)
        ctx.vars.clear()
        self.assertIsNone(net_steps.settle(ctx))
        self.assertEqual(clock["t"], 100.0)


class FinishingHold(unittest.TestCase):
    """Finishing (RMS 5) holds ~5 s after a stop: the snapshot compares the state after it."""

    def test_waits_past_finishing(self) -> None:
        from evac.steps import net_steps
        clock = {"t": 100.0}
        msgs: list = []
        plan = [(101.8, "Finishing"), (107.7, "Preparing")]           # bench 2026-12-11 step 5

        def sleep(s: float) -> None:
            clock["t"] += s
            while plan and clock["t"] >= plan[0][0]:
                t, st = plan.pop(0)
                msgs.append({"dir": "in", "action": "StatusNotification", "t": t,
                             "payload": {"connectorId": 1, "status": st}})
        srv = SimpleNamespace(messages=msgs)
        ctx = SimpleNamespace(vars={"_settle": {"cmd": "stop", "t": 100.0, "ble_before": None}},
                              now=lambda: clock["t"], sleep=sleep, has=lambda n: n == "csms",
                              drv=lambda n: SimpleNamespace(server=srv))
        got = net_steps.settle(ctx)
        self.assertEqual(got["by"], "OCPP Preparing")
        self.assertGreaterEqual(got["finishing_s"], 5.5)
        self.assertGreaterEqual(clock["t"], 108.7)


class CpNegativeMagnitude(unittest.TestCase):
    def test_rms_size_within_one_percent(self) -> None:
        spec = next(s for s in sync.load_map()["state"] if s["key"] == "cp_neg")
        smap = sync.load_map()
        self.assertEqual(sync.compare(spec, {"ref": -12.0, "rms": 12.07}, smap)["result"], sync.MATCH)
        self.assertEqual(sync.compare(spec, {"ref": -12.0, "rms": 12.09}, smap)["result"], sync.MATCH)
        self.assertEqual(sync.compare(spec, {"ref": -12.0, "rms": 12.2}, smap)["result"], sync.MISMATCH)


class NoStaleRmsPacket(unittest.TestCase):
    """Bench 2026-12-11 step 6: the IO card went to 9 V at 16:36:36; the only RMS packet was from
    16:36:35 (still 6 V). A packet from before the state change is never compared."""

    def test_packet_before_the_change_is_not_used(self) -> None:
        from test_tc02_sync import BenchReview20261210
        d = BenchReview20261210().data()
        d["snaps"][1]["changed_t"] = 408.0            # the change came after the 407.8 packet
        res = sync.build(d)
        st = res["state"][1]
        self.assertEqual(st["rms_packet_how"], "")
        rows = {r["key"]: r for r in st["rows"]}
        self.assertIsNone(rows["cp"]["values"].get("rms") if rows["cp"]["values"].get("rms") not in ("-", "") else None)

    def test_packet_after_the_change_is_used(self) -> None:
        from test_tc02_sync import BenchReview20261210
        d = BenchReview20261210().data()
        d["snaps"][1]["changed_t"] = 407.0            # the 407.8 packet came after the change
        self.assertEqual(sync.build(d)["state"][1]["rms_packet_how"], "last sent")


class SoftResetOnce(unittest.TestCase):
    """Bench 2026-12-11 17:20: the soft reset got no reply (the charger was rebooting) and EVAC re-sent
    it for 60 s, then failed. It is sent once, and the reboot step reconnects."""

    def drv(self):
        from evac.drivers import real_ble
        from evac.core.errors import LinkError
        d = real_ble.BleakBle.__new__(real_ble.BleakBle)
        d.run = SimpleNamespace(profile={})
        d.sent = []
        d.publish = lambda *a, **k: None

        def exchange(frame, long_reply=False):
            d.sent.append(bytes(frame).hex().upper())
            raise LinkError("no reply")
        d.exchange = exchange
        d.exchange_retry = lambda *a, **k: self.fail("a reset must never be resent")
        return d

    def test_sent_once_without_reply(self) -> None:
        d = self.drv()
        d.action("soft_reset")
        self.assertEqual(d.sent, ["10AC3B0101000000"])

    def test_wait_back_drops_a_stale_link_and_reconnects(self) -> None:
        from evac.drivers import real_ble
        d = self.drv()
        state = {"connected": True, "connects": 0, "disconnects": 0}
        d.connected = lambda: state["connected"]

        def disconnect():
            state["disconnects"] += 1
            state["connected"] = False

        def connect():
            state["connects"] += 1
            state["connected"] = True
        d.disconnect, d.connect = disconnect, connect

        def exchange(frame, long_reply=False):
            if state["connects"] == 0:            # the old (dead) link never answers
                from evac.core.errors import LinkError
                raise LinkError("no reply")
            return bytes.fromhex("10ACE100") + b"SN|MAC"
        d.exchange = exchange
        with mock.patch.object(real_ble.time, "sleep", lambda s: None):
            self.assertTrue(d.wait_back(60.0))
        self.assertGreaterEqual(state["disconnects"], 1)
        self.assertEqual(state["connects"], 1)
