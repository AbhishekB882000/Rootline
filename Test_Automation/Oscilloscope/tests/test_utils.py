"""Configuration loading and the central error handler."""
from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

from helpers import comm_error

from oscilloscope import paths
from oscilloscope.communication import ReconnectPolicy
from oscilloscope.drivers.errors import OscilloscopeError
from oscilloscope.utils import ErrorHandler, load_config, restore_defaults, save_user_overrides


class Config(unittest.TestCase):
    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.user = Path(tmp.name) / "settings.json"

    def test_shipped_defaults_build_a_policy(self) -> None:
        cfg = load_config(paths.DEFAULTS_FILE, self.user)
        policy = ReconnectPolicy.from_config(cfg)
        self.assertEqual(policy.backoff_s, (0.5, 1.0, 2.0))
        self.assertFalse(cfg["discovery"]["probe_serial_ports"])   # serial probing is opt-in

    def test_overrides_merge_and_restore(self) -> None:
        save_user_overrides({"communication": {"timeout_ms": 5000}}, self.user)
        cfg = load_config(paths.DEFAULTS_FILE, self.user)
        self.assertEqual(cfg["communication"]["timeout_ms"], 5000)
        self.assertEqual(cfg["communication"]["heartbeat_interval_s"], 5.0)
        restore_defaults(self.user)
        self.assertEqual(load_config(paths.DEFAULTS_FILE, self.user)["communication"]["timeout_ms"], 2000)

    def test_damaged_user_file_falls_back_and_is_logged(self) -> None:
        self.user.write_text("{not json", encoding="utf-8")
        with self.assertLogs("oscilloscope.utils.config", "WARNING"):
            cfg = load_config(paths.DEFAULTS_FILE, self.user)
        self.assertEqual(cfg, json.loads(paths.DEFAULTS_FILE.read_text(encoding="utf-8")))


class Errors(unittest.TestCase):
    def test_logs_records_and_notifies(self) -> None:
        events, shown = [], []
        handler = ErrorHandler(record_event=lambda *a: events.append(a), notify=lambda t, m: shown.append((t, m)))
        exc = comm_error("VI_ERROR_TMO")
        exc.instrument_errors.append("-410,Query INTERRUPTED")
        with self.assertLogs("oscilloscope", "ERROR"):
            typed = handler.handle(exc, "Read CH1")
        self.assertIs(typed, exc)
        self.assertEqual(events[0][1].value, "COMM_ERROR")
        self.assertEqual(events[0][3]["instrument_errors"], ["-410,Query INTERRUPTED"])
        self.assertIn("VI_ERROR_TMO", shown[0][1])

    def test_foreign_exceptions_become_typed(self) -> None:
        with self.assertLogs("oscilloscope", "ERROR"):
            typed = ErrorHandler().handle(KeyError("x"), "Parse preamble")
        self.assertIsInstance(typed, OscilloscopeError)
        self.assertIsInstance(typed.__cause__, KeyError)

    def test_broken_recorder_does_not_hide_the_error(self) -> None:
        def broken(*_a: object) -> None:
            raise RuntimeError("db closed")

        with self.assertLogs("oscilloscope", "ERROR") as logs:
            ErrorHandler(record_event=broken).handle(ValueError("bad"), "ctx")
        self.assertTrue(any("could not record" in line.lower() for line in logs.output))


if __name__ == "__main__":
    unittest.main()
