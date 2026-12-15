"""All Command Test: the plan, the job against simulated chargers (fake clock), the report and the tab."""
from __future__ import annotations

import csv
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from ble_ate.command_function import all_test, codec, operations  # noqa: E402
from ble_ate.command_function.all_test import Options, Verdict  # noqa: E402
from ble_ate.command_function.service import Result  # noqa: E402
from test_command_function_service import REG, make  # noqa: E402


class FakeCharger:
    """Stores what a write-back SET writes and answers GETs with it; echo-only rows echo."""

    def __init__(self, *, reject=lambda command, frame: False, corrupt_sets: bool = False) -> None:
        self.values: dict[tuple[int, int], bytes] = {}
        self.reject, self.corrupt_sets = reject, corrupt_sets

    def __call__(self, frame: bytes) -> bytes:
        code, sub = frame[2], frame[3]
        command = REG.by_code(code, sub)
        if command is None:
            return frame
        if self.reject(command, frame):
            return frame[:4] + codec.REJECTED_DATA
        if command.echo_only:
            return frame
        is_set = (any(o.value == sub for o in command.set_options)
                  and not any(o.value == sub for o in command.get_options))
        if is_set:
            data = frame[4:8] if not self.corrupt_sets else bytes(b ^ 0x01 for b in frame[4:8])
            self.values[(code, operations.verify_sub(command, sub))] = data
            return frame
        if operations.is_ascii_command(command):
            return frame[:4] + b"ABCD"
        return frame[:4] + self.values.get((code, sub), bytes((0, 0, 0, 1)))


def run(respond, options: Options = Options(), max_silent: int = all_test.DEFAULT_MAX_SILENT):
    clock, charger, service, outcomes = make(respond)
    items = all_test.plan(REG, options)
    seen: list[all_test.ItemResult] = []
    error = service.run(all_test.TITLE, all_test.job(service, items, seen.append, max_silent))
    return clock, charger, service, outcomes, items, seen, error


class Plan(unittest.TestCase):
    def test_every_command_appears(self) -> None:
        items = all_test.plan(REG)
        self.assertEqual({i.command.id for i in items}, {c.id for c in REG.commands})
        self.assertEqual([i.index for i in items], list(range(len(items))))

    def test_nothing_dangerous_is_sent(self) -> None:
        for options in (Options(), Options(True, True, True)):
            for item in all_test.plan(REG, options):
                if item.kind != "SET":
                    continue
                c = item.command
                self.assertFalse(c.is_action or c.confirm_before_send or c.echo_only or c.undefined_access, c.id)
                self.assertFalse(operations.is_ascii_command(c), c.id)
                self.assertFalse(operations.reboots(c, codec.build_frame(c.code, item.sub)), c.id)
                self.assertNotIn(c.code, operations.READ_ALL_SKIP)
                self.assertIsNotNone(item.read_sub)
        runnable_codes = {i.command.code for i in all_test.plan(REG, Options(True, True, True)) if i.runs}
        for code in operations.READ_ALL_SKIP:                       # GETs that change state stay out
            self.assertNotIn(code, runnable_codes)
        for cid in ("0x3B", "0x53", "0x41", "0x88", "0x98", "0xD7", "0x80", "0xCA"):   # actions
            self.assertTrue(all(not i.runs for i in all_test.plan(REG, Options(True, True, True))
                                if i.command.id == cid), cid)

    def test_defaults(self) -> None:
        items = all_test.plan(REG)
        self.assertFalse(any(i.kind == "SET" for i in items))
        self.assertTrue(all(not i.runs for i in items if i.command.other_model))
        self.assertTrue(any(i.kind == "GET" and i.command.undefined_access for i in items))
        not_run = [i for i in items if not i.runs]
        self.assertTrue(all(i.reason for i in not_run))
        no_undefined = all_test.plan(REG, Options(include_undefined=False))
        self.assertFalse(any(i.kind == "GET" and i.command.undefined_access for i in no_undefined))

    def test_write_back_pairs_subs(self) -> None:
        sets = {(i.command.id, i.sub): i.read_sub for i in all_test.plan(REG, Options(set_write_back=True))
                if i.kind == "SET"}
        self.assertEqual(sets[("0x10", 0x01)], 0x00)
        self.assertEqual(sets[("0x95 (D3 0x02)", 0x03)], 0x02)
        self.assertNotIn(("0xAD", 0x01), sets)             # two SETs, one GET: not paired
        self.assertTrue(len(sets) > 50)

    def test_ascii_identity_is_one_test(self) -> None:
        ascii_ids = [c for c in REG.commands if operations.ascii_get_subs(c) and not c.other_model]
        self.assertTrue(ascii_ids)
        command = ascii_ids[0]
        gets = [i for i in all_test.plan(REG) if i.command is command and i.kind == "GET"]
        self.assertEqual(len(gets), 1)
        self.assertIn("+", gets[0].test)


class Running(unittest.TestCase):
    def test_good_charger_passes_everything(self) -> None:
        options = Options(set_write_back=True)
        clock, charger, service, outcomes, items, seen, error = run(FakeCharger(), options)
        self.assertEqual(error, "")
        clock.run()
        runnable = [i for i in items if i.runs]
        self.assertEqual(len(seen), len(runnable))
        self.assertEqual({r.verdict for r in seen}, {Verdict.PASS}, [(r.item.command.id, r.detail)
                                                                    for r in seen if r.verdict is not Verdict.PASS])
        self.assertEqual(outcomes[-1].result, Result.OK)
        self.assertTrue(outcomes[-1].text.startswith("PASS"))
        expected = sum(len(operations.ascii_get_subs(i.command)) or 1 for i in runnable if i.kind == "GET")
        expected += 3 * sum(1 for i in runnable if i.kind == "SET")
        self.assertEqual(len(charger.sent), expected)
        self.assertEqual(service.state, "idle")
        # one at a time: every frame waits for the previous reply and the frame gap
        times = [t for t, _f in charger.sent]
        self.assertTrue(all(b - a >= 0.099 for a, b in zip(times, times[1:])))

    def test_write_back_sends_the_value_it_read(self) -> None:
        clock, charger, _s, _o, _i, seen, _e = run(FakeCharger(), Options(set_write_back=True))
        clock.run()
        result = next(r for r in seen if r.item.kind == "SET" and r.item.command.id == "0x10")
        get1, set_, get2 = (bytes.fromhex(x.replace(" ", "")) for x in result.tx)
        self.assertEqual(get1, codec.get_frame(0x10, 0x00))
        self.assertEqual(set_, codec.build_frame(0x10, 0x01, bytes((0, 0, 0, 1))))
        self.assertEqual(get2, get1)

    def test_rejections(self) -> None:
        reject = lambda command, frame: command.undefined_access or command.id == "0x0A"   # noqa: E731
        clock, _c, _s, outcomes, _i, seen, _e = run(FakeCharger(reject=reject))
        clock.run()
        verdicts = {r.item.command.id: r.verdict for r in seen}
        self.assertEqual(verdicts["0x0A"], Verdict.REJECTED)
        self.assertEqual(verdicts["0x06"], Verdict.NOT_SUPPORTED)          # access undefined: not a failure
        self.assertEqual(outcomes[-1].result, Result.VERIFY_FAIL)
        self.assertTrue(outcomes[-1].text.startswith("FAIL"))
        only_undefined = run(FakeCharger(reject=lambda c, f: c.undefined_access))
        only_undefined[0].run()
        self.assertTrue(only_undefined[3][-1].text.startswith("PASS"))

    def test_write_back_mismatch_fails(self) -> None:
        clock, _c, _s, _o, _i, seen, _e = run(FakeCharger(corrupt_sets=True), Options(set_write_back=True))
        clock.run()
        result = next(r for r in seen if r.item.kind == "SET" and r.item.command.id == "0x10")
        self.assertEqual(result.verdict, Verdict.FAIL)
        self.assertIn("read back", result.detail)

    def test_silent_charger_stops(self) -> None:
        clock, charger, _s, outcomes, _i, seen, _e = run(lambda f: None, max_silent=5)
        clock.run()
        self.assertEqual(len(seen), 5)
        self.assertEqual({r.verdict for r in seen}, {Verdict.FAIL})
        self.assertEqual(outcomes[-1].result, Result.ERROR)
        self.assertIn("no reply to 5 tests in a row", outcomes[-1].text)
        self.assertEqual(len(charger.sent), 5)

    def test_link_drop_ends_the_run(self) -> None:
        state = {"n": 0}
        clock, charger, service, outcomes, *_ = run(lambda f: f[:4] + bytes(4))

        def respond(frame: bytes):
            state["n"] += 1
            if state["n"] == 4:
                service.on_link(False)
                return None
            return frame[:4] + bytes(4)
        charger.respond = respond
        clock.run()
        self.assertEqual(outcomes[-1].result, Result.ERROR)
        self.assertIn("link dropped", outcomes[-1].text)

    def test_cancel(self) -> None:
        clock, _c, service, outcomes, _i, seen, _e = run(FakeCharger())
        clock.run(until=1.0)
        service.cancel()
        clock.run()
        self.assertEqual(outcomes[-1].text, "Cancelled by the operator.")
        self.assertTrue(0 < len(seen) < 20)

    def test_busy_service_refuses(self) -> None:
        clock, _c, service, *_ = run(FakeCharger())
        self.assertNotEqual(service.run(all_test.TITLE, all_test.job(service, all_test.plan(REG), print)), "")


class Report(unittest.TestCase):
    def test_csv_and_json(self) -> None:
        clock, _c, _s, _o, items, seen, _e = run(FakeCharger())
        clock.run()
        by_index = {r.item.index: r for r in seen}
        results = [by_index.get(i.index) or all_test.ItemResult(i, Verdict.NOT_RUN) for i in items]
        report = all_test.Report(results, "EVAC (AA:BB)")
        with tempfile.TemporaryDirectory() as tmp:
            json_path = report.save(Path(tmp) / "r.csv")
            with (Path(tmp) / "r.csv").open(encoding="utf-8-sig") as f:
                rows = list(csv.reader(f))
            doc = json.loads(json_path.read_text(encoding="utf-8"))
        self.assertEqual(rows[1], list(all_test.CSV_COLUMNS))
        self.assertEqual(len(rows), 2 + len(items))
        self.assertEqual(doc["verdict"], "PASS")
        self.assertEqual(sum(doc["commands"].values()), len(REG.commands))
        not_run = next(r for r in doc["results"] if r["verdict"] == "NOT RUN")
        self.assertTrue(not_run["detail"])                    # the reason it was not sent


class Tab(unittest.TestCase):
    def setUp(self) -> None:
        # Start opens a Rootline session: a temp config with a data root, so the test never asks
        # for a folder (that dialog would block) and never touches the real %APPDATA%\Rootline.
        from rootline_common import testing
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        ctx = testing.temp_rootline(tmp.name)
        ctx.__enter__()
        self.addCleanup(ctx.__exit__, None, None, None)

    def test_tab_runs_and_stops(self) -> None:
        from PySide6.QtTest import QTest
        from PySide6.QtWidgets import QApplication, QMessageBox

        from ble_ate.models import ConnectionState
        from test_command_function_window import FakeController
        app = QApplication.instance() or QApplication([])
        from ble_ate.command_function.ui.window import BleCommandWindow
        controller = FakeController()
        window = BleCommandWindow(controller, lambda: "")
        original = QMessageBox.exec
        QMessageBox.exec = lambda box: QMessageBox.StandardButton.Yes
        try:
            window.show()
            panel = window.all_test
            self.assertIn("All Command Test", [window._tabs.tabText(i) for i in range(window._tabs.count())])
            self.assertFalse(panel._start.isEnabled())                       # offline
            self.assertEqual(panel._table.rowCount(), len(panel.items))
            controller.connection_state_changed.emit(ConnectionState.CONNECTED, "AA:BB:CC:DD:EE:FF")
            app.processEvents()
            window._refresh()
            self.assertTrue(panel._start.isEnabled())
            panel._start.click()
            self.assertEqual(controller.sent[0], codec.get_frame(panel.items[0].command.code, panel.items[0].sub))
            self.assertFalse(panel._stop.isHidden())
            self.assertFalse(panel._write_back.isEnabled())                  # options fixed while running
            QTest.qWait(50)
            panel._stop.click()
            app.processEvents()
            self.assertTrue(panel._stop.isHidden())
            self.assertEqual(panel._verdict.text(), "STOPPED")               # stopped before the first reply
            self.assertTrue(panel._save.isEnabled())
            stopped = [r for r in panel.results if r.verdict is Verdict.STOPPED]
            self.assertTrue(stopped)
            self.assertEqual(window.service.state, "idle")
        finally:
            QMessageBox.exec = original
            window.close()
            window.deleteLater()
            app.processEvents()


if __name__ == "__main__":
    unittest.main()
