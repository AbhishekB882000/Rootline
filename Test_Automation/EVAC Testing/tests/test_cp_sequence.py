"""TC_01_Start_Stop_Session: the IO card EV driver (through EV_Simulator, fake Modbus card), the CP
snapshot helpers, iec_duty, and the whole sequence end to end on the simulated charger, including
the report's CP Sequence section and a firmware that keeps the PWM after the stop (must FAIL)."""
from __future__ import annotations

import copy
import json
import shutil
import tempfile
import time
import unittest
from dataclasses import dataclass, field
from pathlib import Path

from helpers import LIVE_CATALOGUE, judge_ctx

from evac import catalogue, waveform
from evac.core.errors import InstrumentUnavailable, LinkError, NotSupported
from evac.core.model import Verdict
from evac.core.runner import Runner
from evac.drivers.real_ev import IoCardEv
from evac.profile import load_profile
from evac.steps.cp_sequence import iec_duty

TEST_ID = "TC_01_Start_Stop_Session"
MAP = {"states": {"12V": [0], "9V": [0, 1], "6V": [0, 1, 2]}, "verified": True, "verified_note": "test",
       "on_failure": None}


@dataclass
class Reply:
    registers: list[int] = field(default_factory=list)
    error: bool = False

    def isError(self) -> bool:                                # noqa: N802 - pymodbus name
        return self.error


class FakeCard:
    """Register 0x0000 = the 16 relays, slave 0x70 (as the EV_Simulator tool's card)."""

    def __init__(self) -> None:
        self.relays = 0x8000                                    # a relay that isn't the simulator's
        self.silent = False
        self.writes: list[int] = []
        self.status_reads = 0
        self.watchdog_s = 0.0                                   # > 0: relays off after this long without a request
        self._last = time.monotonic()

    def _tick(self) -> None:
        now = time.monotonic()
        if self.watchdog_s and now - self._last > self.watchdog_s:
            self.relays = 0
        self._last = now

    def connect(self) -> bool:
        return True

    def close(self) -> None:
        pass

    def _check(self, device_id: int) -> None:
        if self.silent or device_id != 0x70:
            raise ConnectionError("No response received")
        self._tick()

    def read_holding_registers(self, address: int, *, count: int, device_id: int) -> Reply:
        self._check(device_id)
        return Reply([self.relays])

    def read_input_registers(self, address: int, *, count: int, device_id: int) -> Reply:
        self._check(device_id)
        self.status_reads += 1
        return Reply([0])

    def write_register(self, address: int, value: int, *, device_id: int) -> Reply:
        self._check(device_id)
        self.writes.append(value)
        self.relays = value
        return Reply([value])


class FakeRun:
    def __init__(self) -> None:
        self.alerts: list[str] = []
        self.events: list[tuple[str, object]] = []
        self.current = None

    def alert(self, text: str, level: str = "warning") -> None:
        self.alerts.append(text)

    def publish(self, channel: str, data: object) -> None:
        self.events.append((channel, data))


class IoCardDriverTest(unittest.TestCase):
    def setUp(self) -> None:
        self.dir = Path(tempfile.mkdtemp(prefix="evac_ev_"))
        self.map_file = self.dir / "voltage_map.json"
        self.map_file.write_text(json.dumps(MAP), encoding="utf-8")
        self.card = FakeCard()
        IoCardEv.client_factory = lambda _settings: self.card

    def tearDown(self) -> None:
        IoCardEv.client_factory = None
        shutil.rmtree(self.dir, ignore_errors=True)

    def driver(self, **settings: object) -> IoCardEv:
        s = {"port": "COM7", "slave_id": 112, "baud": 9600, "map_file": str(self.map_file), **settings}
        return IoCardEv(FakeRun(), s)

    def test_states_switch_the_mapped_relays_and_keep_the_others(self) -> None:
        drv = self.driver()
        drv.open()
        for state, mask in (("A", 0x0001), ("B", 0x0003), ("C", 0x0007), ("B", 0x0003), ("A", 0x0001)):
            drv.set_state(state)
            self.assertEqual(self.card.relays, 0x8000 | mask, state)
            self.assertEqual(drv.state, state)
        drv.close()
        self.assertFalse(drv.connected())

    def test_states_the_card_cannot_make_are_refused(self) -> None:
        drv = self.driver()
        drv.open()
        for state in ("D", "E", "NO_DIODE"):
            with self.assertRaises(NotSupported):
                drv.set_state(state)
        self.assertEqual(self.card.writes, [])

    def test_a_card_that_stops_answering_is_a_link_error(self) -> None:
        drv = self.driver()
        drv.open()
        self.card.silent = True
        with self.assertRaises(LinkError):
            drv.set_state("B")

    def test_open_needs_a_port_a_complete_map_and_an_answer(self) -> None:
        with self.assertRaises(InstrumentUnavailable):
            self.driver(port="").open()
        partial = dict(MAP, states={"12V": [0], "9V": [0, 1], "6V": None})
        self.map_file.write_text(json.dumps(partial), encoding="utf-8")
        with self.assertRaises(InstrumentUnavailable):
            self.driver().open()
        self.map_file.write_text(json.dumps(MAP), encoding="utf-8")
        with self.assertRaises(InstrumentUnavailable):
            self.driver(slave_id=5).open()                      # wrong slave: the card doesn't answer

    def test_keepalive_holds_the_state_through_the_card_watchdog(self) -> None:
        # bench 2026-12-10: the card turns its relays off after ~15 s without a request
        self.card.watchdog_s = 0.3
        drv = self.driver(keepalive_s=0.05)
        drv.open()
        drv.set_state("B")
        time.sleep(1.0)                                         # >3 watchdog periods with no test traffic
        self.assertGreater(self.card.status_reads, 5)
        self.assertEqual(self.card.relays & 0x0007, 0x0003)     # still 9 V
        self.assertTrue(drv.link_ok())
        self.assertEqual(drv.run.alerts, [])
        drv.close()
        reads = self.card.status_reads
        time.sleep(0.3)
        self.assertEqual(self.card.status_reads, reads)         # close stops the keep-alive

    def test_without_keepalive_the_watchdog_drops_the_relays(self) -> None:
        self.card.watchdog_s = 0.2
        drv = self.driver(keepalive_s=0)                        # off: what the driver did before the fix
        drv.open()
        drv.set_state("B")
        time.sleep(0.4)
        self.card.read_holding_registers(0, count=1, device_id=0x70)
        self.assertEqual(self.card.relays, 0)
        drv.close()

    def test_relays_that_change_by_themselves_are_alerted(self) -> None:
        drv = self.driver(keepalive_s=0.03)
        drv.open()
        drv.set_state("C")
        self.card.relays = 0                                    # card reset / power dip
        deadline = time.monotonic() + 2
        while not drv.run.alerts and time.monotonic() < deadline:
            time.sleep(0.02)
        drv.close()
        self.assertTrue(any("changed by themselves" in a for a in drv.run.alerts), drv.run.alerts)

    def test_a_card_that_stops_answering_makes_the_link_down(self) -> None:
        drv = self.driver(keepalive_s=0.03)
        drv.open()
        self.card.silent = True
        deadline = time.monotonic() + 2
        while drv.link_ok() and time.monotonic() < deadline:
            time.sleep(0.02)
        drv.close()
        self.assertFalse(drv.link_ok())
        self.assertTrue(any("stopped answering" in a for a in drv.run.alerts))

    def test_unverified_map_raises_an_alert(self) -> None:
        self.map_file.write_text(json.dumps(dict(MAP, verified=False)), encoding="utf-8")
        drv = self.driver()
        drv.open()
        self.assertTrue(any("NOT VERIFIED" in a for a in drv.run.alerts))


class WaveformHelpersTest(unittest.TestCase):
    def test_no_value_from_the_scope_is_none_never_zero(self) -> None:
        self.assertIsNone(waveform.clean("9.9E+37"))
        self.assertIsNone(waveform.clean(float("nan")))
        self.assertEqual(waveform.clean("+5.25E+00"), 5.25)

    def test_dc_level_has_no_duty_or_edges(self) -> None:
        snap = waveform.snapshot({"top": 9.0, "base": 9.0, "vpp": 0.2, "duty": 100.0, "frequency": 1000.0, "rise_us": 1})
        self.assertFalse(snap["pwm"])
        self.assertIsNone(snap["duty"])
        self.assertIsNone(snap["rise_us"])

    def test_pwm_snapshot_keeps_its_parameters(self) -> None:
        snap = waveform.snapshot({"top": 9.0, "base": -12.0, "vpp": 21.0, "duty": 53.3, "frequency": 1000.0})
        self.assertTrue(snap["pwm"])
        self.assertEqual(snap["duty"], 53.3)

    def test_dc_level_uses_the_mean_when_the_scope_gives_no_top(self) -> None:
        # bench run 2026-12-10 capture 2: VTOP/VBASe 9.9E37 on the flat 9 V line, VAVerage 8.72
        snap = waveform.snapshot({"top": "9.9E+37", "base": "9.9E+37", "vpp": 0.6, "mean": 8.72})
        self.assertFalse(snap["pwm"])
        self.assertEqual((snap["top"], snap["base"]), (8.72, 8.72))

    def test_clipped_pwm_is_still_pwm(self) -> None:
        # bench run 2026-12-10: probe 10:1 on a 1:1 probe, CP off the screen. The scope gave no
        # Vtop/Vbase/Vpp but did give the frequency and duty: PWM must not read as "off".
        snap = waveform.snapshot({"vpp": "9.9E+37", "duty": 53.22, "frequency": 1008.06, "clipped": True},
                                 volts=[25.5, -25.5] * 10)
        self.assertTrue(snap["pwm"])
        self.assertEqual(snap["duty"], 53.22)
        self.assertTrue(snap["clipped"])
        self.assertTrue(waveform.pwm_present(None, 1000.0))
        self.assertFalse(waveform.pwm_present(None, None))      # clipped DC level: no frequency

    def test_decimate_keeps_peaks_and_limits_points(self) -> None:
        volts = [0.0] * 10000
        volts[4321] = 12.0
        volts[7000] = -12.0
        w = waveform.decimate(0.0, 1e-6, volts, 600)
        self.assertLessEqual(len(w["v"]), 600)
        self.assertIn(12.0, w["v"])
        self.assertIn(-12.0, w["v"])
        self.assertEqual(w["t_ms"], sorted(w["t_ms"]))


class IecDutyTest(unittest.TestCase):
    def test_table_a8(self) -> None:
        ctx = judge_ctx()
        self.assertAlmostEqual(iec_duty(ctx, 32), 53.3333, places=3)
        self.assertAlmostEqual(iec_duty(ctx, 6), 10.0)
        self.assertAlmostEqual(iec_duty(ctx, 63), 89.2)


class SequenceDryRunTest(unittest.TestCase):
    """The whole TC_01 sequence on the simulated charger, IO card, BLE and scope."""

    def run_sequence(self, firmware: dict | None = None, session_mode: str | None = None) -> tuple[Runner, object]:
        cat = catalogue.load(LIVE_CATALOGUE)              # TC_01 as it is now (no limits)
        prof = copy.deepcopy(load_profile("sim_dryrun"))
        if firmware:
            prof.setdefault("sim", {})["firmware"] = firmware
        if session_mode is not None:
            prof["cfg"]["session_mode"] = session_mode
        root = Path(tempfile.mkdtemp(prefix="evac_seq_"))
        self.addCleanup(shutil.rmtree, root, ignore_errors=True)
        r = Runner(cat, prof, results_root=root)
        try:
            r.run([TEST_ID])
        finally:
            r.shutdown()
        return r, r.store.latest()[TEST_ID]

    def test_sequence_passes_and_reports_every_capture(self) -> None:
        r, res = self.run_sequence()
        self.assertEqual(res.verdict, Verdict.PASS, res.reason)
        rows = res.tables["cp_sequence"]
        self.assertEqual([row["ev_state"] for row in rows], ["A", "B", "B", "C", "C", "B", "A"])
        self.assertEqual([row["pwm"] for row in rows], [False, False, True, True, False, False, False])
        for row in rows:
            self.assertTrue((r.run_dir / row["csv"]).is_file(), row["csv"])
            self.assertTrue(row["wave"]["v"])
        self.assertAlmostEqual(rows[2]["duty"], 53.33, delta=0.5)   # 32 A over BLE 0x4F
        html = (r.run_dir / "report.html").read_text(encoding="utf-8")
        self.assertIn(f"CP Sequence: {TEST_ID}", html)
        self.assertIn("Logs summary", html)
        self.assertEqual(html.count("<svg"), 7)
        self.assertTrue((r.run_dir / "report.pdf").is_file())

    def test_plug_and_play_needs_no_start_and_captures_five_steps(self) -> None:
        r, res = self.run_sequence(firmware={"plug_and_play": True}, session_mode="plug_and_play")
        self.assertEqual(res.verdict, Verdict.PASS, res.reason)
        rows = res.tables["cp_sequence"]
        self.assertEqual([row["ev_state"] for row in rows], ["A", "B", "C", "B", "A"])
        self.assertEqual([row["pwm"] for row in rows], [False, True, True, True, False])
        self.assertAlmostEqual(rows[1]["duty"], 53.33, delta=0.5)   # 32 A over BLE 0x4F, at 9 V without a start
        srcs = [st["src"] for st in res.steps]
        self.assertNotIn("ble.cmd(start)", srcs)
        self.assertNotIn("ble.cmd(stop)", srcs)
        self.assertEqual(res.observations, [])
        html = (r.run_dir / "report.html").read_text(encoding="utf-8")
        self.assertEqual(html.count("<svg"), 5)

    def test_plug_and_play_cleanup_sends_no_ble_stop(self) -> None:
        from evac.steps import session_steps
        asked: list[str] = []

        def no_ble(_self, _ctx):
            asked.append("session read")
            raise AssertionError("cleanup read the session over BLE")
        for name in ("charging", "authorized"):
            real = getattr(session_steps.SessionTracker, name)
            setattr(session_steps.SessionTracker, name, no_ble)
            self.addCleanup(setattr, session_steps.SessionTracker, name, real)
        _r, res = self.run_sequence(firmware={"plug_and_play": True}, session_mode="plug_and_play")
        self.assertEqual(res.verdict, Verdict.PASS, res.reason)
        self.assertEqual(asked, [])
        self.assertFalse([n for n in res.notes if "cleanup" in n], res.notes)

    def test_start_stop_is_the_default(self) -> None:
        _r, res = self.run_sequence(session_mode=None)
        self.assertEqual(len(res.tables["cp_sequence"]), 7)
        self.assertIn("ble.cmd(start)", [st["src"] for st in res.steps])

    def test_charger_start_mode_wins_over_cfg(self) -> None:
        # cfg says plug & play, but the (simulated) charger answers 0xAD = 1 (start / stop): the bench
        # run 2026-12-11 (SPIN_AIR_LC) never started. Now the start and the stop are sent.
        _r, res = self.run_sequence(session_mode="plug_and_play")
        rows = res.tables["cp_sequence"]
        self.assertTrue(any(r["pwm"] for r in rows), rows)
        self.assertFalse(any("plugged in" in o["nature"] for o in res.observations), res.observations)
        self.assertTrue(any("BLE 0xAD" in n for n in res.notes), res.notes)

    def test_unknown_session_mode_is_a_config_error(self) -> None:
        _r, res = self.run_sequence(session_mode="sometimes")
        self.assertNotEqual(res.verdict, Verdict.PASS)
        self.assertIn("session_mode", res.reason)

    def test_session_mode_spellings(self) -> None:
        from types import SimpleNamespace
        from evac.steps.cp_sequence import session_mode
        for raw, want in ((None, "start_stop"), ("", "start_stop"), ("Start/Stop", "start_stop"),
                          ("plug and play", "plug_and_play"), ("Plug-and-Play", "plug_and_play"), ("pnp", "plug_and_play")):
            ctx = SimpleNamespace(run=SimpleNamespace(cfg={"session_mode": raw}), vars={}, has=lambda n: False)
            self.assertEqual(session_mode(ctx), want, raw)

    def test_clipped_trace_stops_with_a_probe_hint(self) -> None:
        from evac.drivers import sim as sim_drivers
        real = sim_drivers.SimScope.cp_snapshot

        def clipped(drv, folder, name):
            snap = real(drv, folder, name)
            snap.update(clipped=True, top=None, base=None, vpp=None)
            return snap
        sim_drivers.SimScope.cp_snapshot = clipped
        self.addCleanup(setattr, sim_drivers.SimScope, "cp_snapshot", real)
        _r, res = self.run_sequence()
        self.assertEqual(res.verdict, Verdict.ERROR, res.reason)
        self.assertIn("clipped", res.reason + " ".join(res.notes) + str(res.error))
        self.assertEqual(len(res.tables["cp_sequence"]), 1)        # stops at the first capture

    def test_no_limits_pwm_that_stays_on_is_recorded_not_failed(self) -> None:
        # TC_01 has no pass/fail limits: a PWM still on after the stop is in the table, the test passes
        _r, res = self.run_sequence({"pwm_after_auth": False})
        self.assertEqual(res.verdict, Verdict.PASS, res.reason)
        self.assertEqual(res.judges, [])
        rows = res.tables["cp_sequence"]
        self.assertTrue(rows[1]["pwm"])                        # PWM before the start, recorded
        self.assertEqual(len(rows), 7)


class Rs485PortTest(unittest.TestCase):
    """Two RS485 buses (IO card, energy meter) and the UART must each have their own COM port."""

    def _profile(self, ev="COM5", meter="COM6", uart="COM3", ev_impl="rootline_ev_simulator"):
        from evac.profile import blank
        p = blank()
        p["instruments"]["ev"].update(impl=ev_impl, port=ev)
        p["instruments"]["modbus"]["port"] = meter
        p["instruments"]["uart"]["port"] = uart
        return p

    def test_separate_ports_ok(self):
        from evac.profile import port_clashes
        self.assertEqual(port_clashes(self._profile()), [])

    def test_io_card_and_meter_on_one_port(self):
        from evac.profile import port_clashes
        msgs = port_clashes(self._profile(ev="com6", meter="COM6"))
        self.assertEqual(len(msgs), 1)
        self.assertIn("RS485 #1 (IO card)", msgs[0])
        self.assertIn("RS485 #2 (energy meter)", msgs[0])

    def test_uart_clash_and_manual_io_card_ignored(self):
        from evac.profile import port_clashes
        self.assertEqual(len(port_clashes(self._profile(uart="COM5"))), 1)
        self.assertEqual(port_clashes(self._profile(uart="COM5", ev_impl="manual")), [])

    def test_clash_stops_bench_run_only(self):
        from evac.profile import validate
        cat = catalogue.load()
        p = self._profile(ev="COM6", meter="COM6")
        p["variant"] = next(iter(cat.variants))
        self.assertTrue(any("COM6" in x for x in validate(p, cat)))
        p["mode"] = "sim"
        self.assertFalse(any("COM6" in x for x in validate(p, cat)))


if __name__ == "__main__":
    unittest.main()
