"""MeterService and the app against the SIMULATED Modbus meter (no hardware).

These prove the engine, decoder and error handling against meters built from the same config
files; they are not a hardware validation of the register maps.
"""
from __future__ import annotations

import csv
import json
import sys
import tempfile
import time
import unittest
from dataclasses import replace
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from energy_meter import paths  # noqa: E402
from energy_meter.app import EnergyMeterApp  # noqa: E402
from energy_meter.config import loader  # noqa: E402
from energy_meter.services.meter_service import (  # noqa: E402
    COMM_ERROR, CONNECTED, RECOVERING, STOPPED, MeterError, MeterService, RecoveryPolicy)
from energy_meter.simulator.simulated_meter import DEFAULT_VALUES, SimulatedMeter  # noqa: E402
from rootline_common import config as rl_config  # noqa: E402
from rootline_common.session import read_index  # noqa: E402
from rootline_common.testing import sessions, snapshot, temp_rootline  # noqa: E402

TOOL_DIR = Path(__file__).resolve().parent.parent

CONFIGS = {c.key: c for c in loader.load_all()}
FAST = RecoveryPolicy(delays_s=(0.05,), max_attempts=3, fail_cycles_reconnect=3)


def until(cond, timeout=3.0) -> bool:
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        if cond():
            return True
        time.sleep(0.02)
    return cond()


def make(key: str, policy: RecoveryPolicy = FAST, slave: int | None = None, **sim_kw):
    cfg = CONFIGS[key]
    sim = SimulatedMeter(cfg, **sim_kw)
    comm = replace(cfg.communication, polling_interval_ms=100, timeout=0.05,
                   slave_id=slave if slave is not None else cfg.communication.slave_id)
    return sim, MeterService(cfg, comm, "SIM", transport_factory=sim.reopen, policy=policy)


class Reading(unittest.TestCase):
    def test_every_verified_model_decodes_its_values(self) -> None:
        for key, cfg in CONFIGS.items():
            if not cfg.usable:
                continue
            sim, svc = make(key)
            svc.start()
            try:
                self.assertTrue(until(lambda: svc.snapshot().measurements["voltage_r"].validity == "valid"), key)
                snap = svc.snapshot()
                for pid in cfg.supported():
                    m = snap.measurements[pid]
                    self.assertEqual(m.validity, "valid", f"{key} {pid}: {m.message}")
                    self.assertAlmostEqual(m.value, DEFAULT_VALUES[pid], delta=abs(DEFAULT_VALUES[pid]) * 1e-5 + 0.002,
                                           msg=f"{key} {pid}")
                    self.assertEqual((m.manufacturer, m.model), (cfg.manufacturer, cfg.model))
                for pid, m in snap.measurements.items():
                    if pid not in cfg.supported():
                        self.assertEqual((m.validity, m.value), ("unsupported", None), f"{key} {pid}")
                self.assertEqual(svc.log.stats()["failures"], 0)
            finally:
                svc.stop()

    def test_polling_is_continuous_and_never_overlaps(self) -> None:
        sim, svc = make("carlo_gavazzi/EM540")
        svc.start()
        try:
            self.assertTrue(until(lambda: svc.cycles >= 4, 4))
            n = len(svc.blocks)
            self.assertGreaterEqual(svc.log.stats()["requests"], 4 * n)
            self.assertEqual(svc.log.stats()["requests"], len(sim.requests))      # one at a time, all logged
        finally:
            svc.stop()

    def test_standard_structure(self) -> None:
        sim, svc = make("selec/MFM384-C-CU-MID")
        svc.start()
        try:
            self.assertTrue(until(lambda: svc.snapshot().value("active_power") is not None))
            g = svc.snapshot().grouped()
            self.assertAlmostEqual(g["voltage_per_phase"]["voltage_r"]["value"], 230.1, places=3)
            self.assertEqual(g["current_per_phase"]["current_n"]["validity"], "valid")
            self.assertEqual(g["communication"]["status"], CONNECTED)
            self.assertIn("stale_after_s", g["freshness"])
            json.dumps(svc.snapshot().to_dict())                      # plain data for other modules
        finally:
            svc.stop()


class BusyMeter(SimulatedMeter):
    """Ignores a request that comes too soon after its last answer, as the real EM340 does."""
    needs_s = 0.02
    answered = 0.0
    ignored = 0

    def write(self, data: bytes) -> None:
        super().write(data)
        if time.monotonic() - self.answered < self.needs_s:
            self.ignored += 1
            self._out.clear()

    def read(self, size: int, deadline: float) -> bytes:
        out = super().read(size, deadline)
        if out:
            self.answered = time.monotonic()
        return out


class DroppingMeter(SimulatedMeter):
    """Loses the first answer to ``drop`` consecutive requests for one address, when armed."""
    drop = 0

    def write(self, data: bytes) -> None:
        super().write(data)
        if self.drop and data[2:4] == b"\x00\x14":
            self.drop -= 1
            self._out.clear()


class Pacing(unittest.TestCase):
    def service(self, sim: SimulatedMeter, cfg) -> MeterService:
        comm = replace(cfg.communication, polling_interval_ms=100, timeout=0.1)
        return MeterService(cfg, comm, "SIM", transport_factory=sim.reopen, policy=FAST)

    def test_the_em340_gets_its_pause(self) -> None:
        cfg = CONFIGS["carlo_gavazzi/EM340"]
        self.assertGreaterEqual(cfg.request_pause_ms, 20)
        for pause, all_answered in ((cfg.request_pause_ms, True), (0, False)):
            sim = BusyMeter(cfg)
            svc = self.service(sim, replace(cfg, request_pause_ms=pause))
            svc.start()
            try:
                self.assertTrue(until(lambda: svc.cycles >= 4, 8))
                self.assertEqual(sim.ignored == 0, all_answered, pause)
            finally:
                svc.stop()

    def test_one_lost_answer_is_asked_for_again_but_two_are_not_hidden(self) -> None:
        cfg = replace(CONFIGS["carlo_gavazzi/EM340"], request_pause_ms=0)
        sim = DroppingMeter(cfg)
        svc = self.service(sim, cfg)
        svc.start()
        seen: list[str] = []
        svc._on_update = lambda snap: seen.append(snap.measurements["active_power_y"].validity)
        try:
            self.assertTrue(until(lambda: "valid" in seen))
            sim.drop = 1
            self.assertTrue(until(lambda: svc.log.stats()["failures"] == 1))        # counted, not hidden
            done = svc.cycles
            self.assertTrue(until(lambda: svc.cycles >= done + 2))
            self.assertNotIn("invalid", seen)
            sim.drop = 2
            self.assertTrue(until(lambda: "invalid" in seen))
        finally:
            svc.stop()

    def test_a_silent_meter_is_not_asked_twice(self) -> None:
        cfg = CONFIGS["carlo_gavazzi/EM340"]
        sim = SimulatedMeter(cfg)
        sim.fault = "silent"
        svc = self.service(sim, cfg)
        svc.start()
        try:
            self.assertTrue(until(lambda: svc.cycles >= 1))
            self.assertEqual(len({bytes(r) for r in sim.requests[:len(svc.blocks)]}), len(svc.blocks))
        finally:
            svc.stop()


class Faults(unittest.TestCase):
    def test_wrong_slave_id_times_out_and_values_never_show_as_current(self) -> None:
        sim, svc = make("carlo_gavazzi/EM540", slave=7, policy=RecoveryPolicy((0.05,), 50, 1000))
        svc.start()
        try:
            self.assertTrue(until(lambda: svc.status == COMM_ERROR))
            snap = svc.snapshot()
            self.assertTrue(all(m.value is None for m in snap.measurements.values()))
            self.assertIn("No response", svc.log.stats()["last_error"])
        finally:
            svc.stop()

    def test_meter_switched_off_marks_values_stale_then_invalid(self) -> None:
        sim, svc = make("carlo_gavazzi/EM540", policy=RecoveryPolicy((0.05,), 50, 1000))
        svc.start()
        try:
            self.assertTrue(until(lambda: svc.snapshot().value("voltage_r") is not None))
            sim.fault = "silent"
            self.assertTrue(until(lambda: svc.status == COMM_ERROR))
            m = svc.snapshot().measurements["voltage_r"]
            self.assertNotEqual(m.validity, "valid")
            self.assertIsNone(svc.snapshot().value("voltage_r"))
            sim.fault = None
            self.assertTrue(until(lambda: svc.snapshot().value("voltage_r") is not None))
        finally:
            svc.stop()

    def test_crc_short_wrong_slave_and_exception(self) -> None:
        for fault, kind in (("crc", "crc"), ("short", "timeout"), ("wrong_slave", "invalid"), ("exception:4", "exception")):
            sim, svc = make("carlo_gavazzi/EM540", policy=RecoveryPolicy((0.05,), 50, 1000))
            sim.fault = fault
            svc.start()
            try:
                self.assertTrue(until(lambda: svc.log.stats()["failures"] >= 3), fault)
                self.assertIn(kind, svc.log.stats()["by_kind"], fault)
                self.assertTrue(all(m.value is None for m in svc.snapshot().measurements.values()), fault)
            finally:
                svc.stop()

    def test_illegal_address_splits_the_block(self) -> None:
        cfg = CONFIGS["selec/MFM384-C-CU-MID"]
        sim, svc = make("selec/MFM384-C-CU-MID")
        sim.fault = "exception:2"
        before = len(svc.blocks)
        svc.start()
        try:
            self.assertTrue(until(lambda: len(svc.blocks) > before))
            sim.fault = None
            self.assertTrue(until(lambda: svc.snapshot().value("frequency") is not None))
            self.assertEqual(len(svc.blocks), len([r for r in cfg.registers if r.enabled and r.available]))
        finally:
            svc.stop()

    def test_converter_unplugged_then_back(self) -> None:
        sim, svc = make("carlo_gavazzi/EM340", policy=RecoveryPolicy((0.1,), 20, 3))
        svc.start()
        try:
            self.assertTrue(until(lambda: svc.snapshot().value("voltage_r") is not None))
            sim.fault = "unplug"
            self.assertTrue(until(lambda: svc.status == RECOVERING))
            self.assertEqual(svc.snapshot().measurements["voltage_r"].validity, "stale")
            sim.fault = None
            self.assertTrue(until(lambda: svc.status == CONNECTED and svc.reconnects >= 1, 5))
            self.assertIsNotNone(svc.snapshot().value("voltage_r"))
        finally:
            svc.stop()

    def test_recovery_gives_up(self) -> None:
        sim, svc = make("carlo_gavazzi/EM540", policy=RecoveryPolicy((0.02,), 2, 2))
        sim.fault = "silent"
        svc.start()
        self.assertTrue(until(lambda: svc.status == STOPPED, 6))
        self.assertIn("press Connect", svc.message)
        self.assertFalse(until(lambda: svc.running, 0.3))
        svc.stop()

    def test_unverified_map_only_when_explicitly_allowed(self) -> None:
        sim, svc = make("selec/EM4M-3P-C-100A")
        with self.assertRaises(MeterError):
            svc.start()
        svc.start(allow_unverified=True)
        try:
            self.assertTrue(until(lambda: svc.snapshot().value("voltage_r") is not None))
            self.assertFalse(svc.snapshot().communication["map_verified"])
        finally:
            svc.stop()

    def test_unconfirmed_unit_is_flagged(self) -> None:
        sim, svc = make("selec/EM2M-1P-C-100A")
        svc.start()
        try:
            self.assertTrue(until(lambda: svc.snapshot().value("active_power") is not None))
            snap = svc.snapshot()
            self.assertFalse(snap.measurements["active_power"].unit_confirmed)
            self.assertTrue(snap.measurements["voltage_r"].unit_confirmed)
            self.assertTrue(snap.communication["map_verified"])
        finally:
            svc.stop()

    def test_refuses_unverified_and_invalid_settings(self) -> None:
        cfg = CONFIGS["selec/MFM383A"]
        with self.assertRaises(MeterError):
            MeterService(cfg, cfg.communication, "SIM", transport_factory=lambda: None).start()
        cfg = CONFIGS["carlo_gavazzi/EM540"]
        with self.assertRaises(MeterError):
            MeterService(cfg, replace(cfg.communication, baudrate=1234), "SIM").start()


class AppBase(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        tmp = Path(self.tmp.name)
        self.rootline = temp_rootline(tmp)              # config.json and data folder: never the real ones
        self.cfg, self.root = self.rootline.__enter__()
        self.old = mock.patch.object(paths, "OLD_SETTINGS_FILE", tmp / "energy_meter_settings.json")
        self.old.start()
        self.app = EnergyMeterApp(paths.METERS_DIR)     # settings in config.json tools.EMETER

    def tearDown(self) -> None:
        self.app.shutdown()
        self.old.stop()
        self.rootline.__exit__(None, None, None)
        self.tmp.cleanup()

    def comm(self, key: str, **over):
        return {**self.app.comm_for(key), "polling_interval_ms": 100, "timeout": 0.05, **over}


class App(AppBase):
    def test_incorrect_com_port(self) -> None:
        ok, msg = self.app.connect("carlo_gavazzi/EM540", "COM250", self.comm("carlo_gavazzi/EM540"))
        self.assertFalse(ok)
        self.assertIn("COM250", msg)
        self.assertFalse(self.app.connected)

    def test_validation_before_connecting(self) -> None:
        self.assertFalse(self.app.connect("selec/MFM376", "SIM", self.comm("selec/MFM376"))[0])
        self.assertFalse(self.app.connect("selec/MFM376", "SIM", self.comm("selec/MFM376"), allow_unverified=True)[0])
        self.assertFalse(self.app.connect("selec/EM4M-3P-C-100A", "SIM", self.comm("selec/EM4M-3P-C-100A"))[0])
        ok, msg = self.app.connect("selec/EM4M-3P-C-100A", "SIM", self.comm("selec/EM4M-3P-C-100A"), allow_unverified=True)
        self.assertTrue(ok, msg)
        self.assertIn("UNVERIFIED", msg)
        self.app.disconnect()
        ok, msg = self.app.connect("carlo_gavazzi/EM540", "SIM", self.comm("carlo_gavazzi/EM540", slave_id=0))
        self.assertFalse(ok)
        self.assertIn("Slave ID", msg)
        ok, msg = self.app.connect("carlo_gavazzi/EM540", "SIM", self.comm("carlo_gavazzi/EM540", timeout="x"))
        self.assertFalse(ok)

    def test_visibility_never_changes_polling(self) -> None:
        key = "carlo_gavazzi/EM540"
        self.assertTrue(self.app.connect(key, "SIM", self.comm(key))[0])
        svc = self.app.service
        self.assertTrue(until(lambda: svc.cycles >= 2))
        blocks = [b.key for b in svc.blocks]
        self.app.set_visibility(key, ["voltage_r"])                      # hide everything else, live
        cycles = svc.cycles
        self.assertTrue(until(lambda: svc.cycles >= cycles + 2))
        self.assertEqual([b.key for b in svc.blocks], blocks)
        self.assertEqual(svc.snapshot().measurements["frequency"].validity, "valid")   # still read
        self.assertEqual(self.app.visibility(key), ["voltage_r"])
        again = EnergyMeterApp(paths.METERS_DIR)
        self.assertEqual(again.visibility(key), ["voltage_r"])          # persisted per model

    def test_switching_models_disconnect_reconnect_and_exports(self) -> None:
        for key in ("carlo_gavazzi/EM540", "selec/MFM384-C-CU-MID", "carlo_gavazzi/EM340"):
            ok, msg = self.app.connect(key, "SIM", self.comm(key))
            self.assertTrue(ok, msg)
            self.assertIn("SIMULATED", msg)
            self.assertFalse(self.app.connect(key, "SIM", self.comm(key))[0])       # settings locked while connected
            self.assertTrue(until(lambda: self.app.state()["status"] == CONNECTED))
            st = self.app.state()
            self.assertEqual(st["snapshot"]["model"], CONFIGS[key].model)
            self.assertTrue(st["log"])
            self.assertTrue(self.app.export_log()[0])
            self.assertTrue(self.app.export_snapshot()[0])
            self.app.disconnect()
            self.assertFalse(self.app.connected)
            self.assertEqual(self.app.state()["snapshot"]["measurements"]["voltage_r"]["validity"], "stale")
        done = sessions(self.root, "EMETER")
        self.assertEqual(len(done), 3)                                   # one session per connection
        for folder in done:
            self.assertTrue((folder / f"{folder.name}.csv").stat().st_size > 0)
            self.assertTrue((folder / "measurements.json").exists())
        self.assertEqual(self.app.comm_for("carlo_gavazzi/EM340")["polling_interval_ms"], 100)   # remembered
        self.assertEqual(rl_config.tool_settings("EMETER")["last_model"], "carlo_gavazzi/EM340")

    def test_sim_faults_from_the_window(self) -> None:
        key = "carlo_gavazzi/EM540"
        self.assertFalse(self.app.set_sim_fault("silent")[0])               # not on SIM
        self.app.connect(key, "SIM", self.comm(key))
        self.assertTrue(self.app.set_sim_fault("silent")[0])
        self.assertTrue(until(lambda: self.app.state()["status"] == COMM_ERROR))
        self.assertTrue(self.app.set_sim_fault("")[0])
        self.assertTrue(until(lambda: self.app.state()["status"] == CONNECTED))


class SessionTests(AppBase):
    """Connect starts an EMETER session; every Modbus exchange is in its CSV as it happens."""
    KEY = "carlo_gavazzi/EM540"

    def test_csv_streams_and_disconnect_completes(self) -> None:
        before = snapshot(TOOL_DIR)
        ok, msg = self.app.connect(self.KEY, "SIM", self.comm(self.KEY))
        self.assertTrue(ok, msg)
        folder = self.app.session.dir
        self.assertEqual(folder.parent.parent.name, "EMETER")
        self.assertTrue(folder.name.startswith(f"EMETER_SIM-A{CONFIGS[self.KEY].communication.slave_id}_"))
        csv_file = folder / f"{folder.name}.csv"
        self.assertTrue(until(lambda: len(csv_file.read_bytes().splitlines()) >= 3))   # written while polling
        self.assertEqual(json.loads((folder / "session.json").read_text("utf-8"))["status"], "running")
        ok, msg = self.app.disconnect()
        self.assertIn(str(folder), msg)
        doc = json.loads((folder / "session.json").read_text("utf-8"))
        self.assertEqual(doc["status"], "completed")
        self.assertEqual(doc["meta"]["model"], self.KEY)
        self.assertTrue(doc["meta"]["simulated"])
        with csv_file.open(encoding="utf-8-sig", newline="") as f:
            rows = list(csv.reader(f))
        self.assertEqual(rows[0][0], "time")
        self.assertRegex(rows[1][0], r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}\.\d{3}[+-]\d{2}:\d{2}$")
        self.assertEqual([e["status"] for e in read_index(self.root)], ["completed"])
        self.assertEqual(self.app.session_folder(), folder)       # "Open session folder" after Disconnect
        self.assertEqual(snapshot(TOOL_DIR), before)              # nothing written in the install folder

    def test_no_data_root_no_connection(self) -> None:
        rl_config.save({**rl_config.load(), "dataRoot": None})
        ok, msg = self.app.connect(self.KEY, "SIM", self.comm(self.KEY))
        self.assertFalse(ok)
        self.assertEqual(self.app.last_error_code, "data_root_not_set")
        self.assertIn("data folder", msg)
        self.assertFalse(self.app.connected)
        self.assertEqual(sessions(self.root, "EMETER"), [])

    def test_refused_settings_leave_no_session_but_a_port_error_is_recorded(self) -> None:
        self.assertFalse(self.app.connect("selec/MFM376", "SIM", self.comm("selec/MFM376"))[0])   # map not usable
        self.assertEqual(sessions(self.root, "EMETER"), [])
        self.assertFalse(self.app.connect(self.KEY, "COM250", self.comm(self.KEY))[0])
        [folder] = sessions(self.root, "EMETER")
        doc = json.loads((folder / "session.json").read_text("utf-8"))
        self.assertEqual(doc["status"], "failed")
        self.assertIn("COM250", doc["summary"]["reason"])

    def test_closing_the_window_aborts(self) -> None:
        self.assertTrue(self.app.connect(self.KEY, "SIM", self.comm(self.KEY))[0])
        folder = self.app.session.dir
        self.app.shutdown()
        doc = json.loads((folder / "session.json").read_text("utf-8"))
        self.assertEqual(doc["status"], "aborted")
        self.assertIn("window closed", json.dumps(doc))

    def test_settings_move_from_the_old_file_once(self) -> None:
        paths.OLD_SETTINGS_FILE.write_text(json.dumps({"last_port": "COM7"}), encoding="utf-8")
        app = EnergyMeterApp(paths.METERS_DIR)
        self.assertEqual(app.settings["last_port"], "COM7")
        self.assertFalse(paths.OLD_SETTINGS_FILE.exists())
        self.assertEqual(rl_config.tool_settings("EMETER")["last_port"], "COM7")


if __name__ == "__main__":
    unittest.main()
