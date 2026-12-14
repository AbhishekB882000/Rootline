"""A run is one Rootline session [A3-001]; nothing is written in the program folder [A1-001/A1-002]."""
from __future__ import annotations

import json
import re
import shutil
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import helpers
from helpers import write_catalogue
from rootline_common import config
from rootline_common.errors import DataRootNotSet
from rootline_common.testing import sessions, snapshot

from evac import catalogue, paths
from evac.core.events import EventBus
from evac.core.registry import step
from evac.core.results import RawLogs, list_runs
from evac.core.runner import Runner
from evac.profile import list_profiles, load_profile, save_profile


@step("rl.set")
def rl_set(ctx, var, value) -> None:
    ctx.set(var, value.value(ctx))


YAML = """
schema_version: 1
variants:
  V1: {phases: [1], ble: true, wifi: false}
limits:
  lim: {default: 5, unit: s, min: 0, max: 10}
instruments: {}
defaults:
  timeout_s: 30
tests:
- {id: R-01, name: pass, group: R, level: A, steps: ["rl.set(x, 3)"], judge: ["le(x, limits.lim)"]}
- {id: R-02, name: fail, group: R, level: A, steps: ["rl.set(x, 7)"], judge: ["le(x, limits.lim)"]}
"""
PROFILE = {"name": "t", "variant": "V1", "mode": "real", "cfg": {"dut_serial": "SN 42/A"},
           "run": {"cleanup_timeout_s": 5}}


def doc(folder: Path) -> dict:
    return json.loads((Path(folder) / "session.json").read_text(encoding="utf-8"))


class FailingFile:
    def write(self, text: str) -> None:
        raise OSError(28, "No space left on device")

    def flush(self) -> None:
        pass

    def close(self) -> None:
        pass


class RunIsASession(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.cat = catalogue.load(write_catalogue(YAML))

    def run_once(self, stop: bool = False) -> Runner:
        r = Runner(self.cat, dict(PROFILE))
        if stop:
            r.rc.stop_event.set()
        r.run()
        r.shutdown()
        return r

    def test_the_run_folder_is_the_session_folder(self) -> None:
        r = self.run_once()
        self.assertIn(r.run_dir, sessions(helpers.DATA_ROOT, "EVAC"))
        self.assertRegex(r.run_dir.name, r"^EVAC_SN-42-A_\d{4}-\d\d-\d\d_\d\d-\d\d-\d\d_UTC[+-]\d{4}(_\d+)?$")
        d = doc(r.run_dir)
        self.assertEqual(d["status"], "completed")      # a FAIL verdict is a result, not a broken run
        self.assertEqual(d["summary"]["verdicts"], {"PASS": 1, "FAIL": 1})
        self.assertEqual(d["meta"]["variant"], "V1")
        for name in ("run_state.json", "results.json", "results.csv", "profile.json"):
            self.assertTrue((r.run_dir / name).is_file(), name)
        state = json.loads((r.run_dir / "run_state.json").read_text(encoding="utf-8"))
        self.assertRegex(state["started"], r"[+-]\d\d:\d\d$")   # ISO with the UTC offset

    def test_a_stopped_run_is_aborted(self) -> None:
        r = self.run_once(stop=True)
        self.assertEqual(doc(r.run_dir)["status"], "aborted")

    def test_closing_evac_during_a_run_aborts_it(self) -> None:
        r = Runner(self.cat, dict(PROFILE))
        r.abort_session("EVAC closed")
        self.assertEqual(doc(r.run_dir)["status"], "aborted")

    def test_no_data_folder_starts_nothing(self) -> None:
        cfg = config.load()
        root = cfg["dataRoot"]
        cfg["dataRoot"] = None
        config.save(cfg)
        try:
            before = snapshot(helpers.DATA_ROOT)
            with self.assertRaises(DataRootNotSet):
                Runner(self.cat, dict(PROFILE))
            self.assertEqual(snapshot(helpers.DATA_ROOT), before)
            self.assertEqual(list_runs(), [])
        finally:
            cfg["dataRoot"] = root
            config.save(cfg)

    def test_a_raw_log_write_error_fails_the_session(self) -> None:
        r = Runner(self.cat, dict(PROFILE))
        bus = EventBus()
        raw = RawLogs(r.run_dir, bus, r.session)
        raw._fh["uart.log"] = FailingFile()
        bus.publish("uart", {"text": "boot"})
        self.assertEqual(raw.write_errors, 1)
        self.assertIn("No space left", raw.status()["last_error"])
        raw.close()
        r.status = "done"
        r.end_session()
        self.assertEqual(doc(r.run_dir)["status"], "failed")

    def test_a_run_left_running_by_a_dead_process_is_closed_as_failed(self) -> None:
        r = Runner(self.cat, dict(PROFILE))
        r.prepare()
        r.shutdown()
        d = doc(r.run_dir)
        d["pid"] = 999_999_999                      # no such process
        (r.run_dir / "session.json").write_text(json.dumps(d), encoding="utf-8")
        runs = {x["dir"]: x for x in list_runs()}
        rel = r.run_dir.relative_to(paths.results_root()).as_posix()
        self.assertEqual(runs[rel]["session"], "failed")
        self.assertEqual(doc(r.run_dir)["status"], "failed")

    def test_nothing_is_written_in_the_program_folder(self) -> None:
        before = snapshot(paths.APP_DIR)
        self.run_once()
        save_profile("rl test profile", dict(PROFILE))
        self.assertEqual(snapshot(paths.APP_DIR), before)


class WebRoutes(unittest.TestCase):
    def setUp(self) -> None:
        from evac.web.app import create_app
        self.client = create_app().test_client()

    def test_start_without_a_data_folder_is_412_with_the_fix(self) -> None:
        with mock.patch("evac.core.runner.Runner.__init__", side_effect=DataRootNotSet()), \
                mock.patch("evac.web.app.validate", return_value=[]):
            r = self.client.post("/api/run/start", json={"profile": dict(PROFILE)})
        self.assertEqual(r.status_code, 412)
        self.assertEqual(r.get_json()["code"], "data_root_not_set")
        self.assertIn("Settings", r.get_json()["fix"])

    def test_runs_and_files_come_from_the_data_folder(self) -> None:
        r = Runner(catalogue.load(write_catalogue(YAML)), dict(PROFILE))
        r.run()
        r.shutdown()
        rel = r.run_dir.relative_to(paths.results_root()).as_posix()
        runs = self.client.get("/api/runs").get_json()
        self.assertIn(rel, [x["dir"] for x in runs["runs"]])
        self.assertEqual(runs["data_root"], str(helpers.DATA_ROOT))
        self.assertEqual(self.client.get(f"/files/{rel}/results.csv").status_code, 200)
        self.assertEqual(self.client.get("/files/../../session.json").status_code, 404)
        opened = []
        with mock.patch("rootline_common.platform.open_folder", side_effect=opened.append):
            answer = self.client.post("/api/run/open-folder", json={"dir": rel}).get_json()
        self.assertTrue(answer["ok"])
        self.assertEqual([Path(p) for p in opened], [r.run_dir.resolve()])


class Profiles(unittest.TestCase):
    def test_saved_profiles_go_to_the_user_folder_and_win(self) -> None:
        shipped = load_profile("default")
        shipped["cfg"]["dut_serial"] = "MINE-1"
        path = save_profile("default", shipped)
        self.assertEqual(path.parent, paths.user_profiles_dir())
        self.assertEqual(load_profile("default")["cfg"]["dut_serial"], "MINE-1")
        self.assertIn("sim_dryrun", list_profiles())            # shipped ones are still listed
        path.unlink()


class MoveOutOfInstallFolder(unittest.TestCase):
    def setUp(self) -> None:
        self.app = Path(tempfile.mkdtemp(prefix="evac app é "))
        (self.app / "Prod_RMS_Certs").mkdir()
        (self.app / "Prod_RMS_Certs" / "client.txt").write_text("not a real cert", encoding="utf-8")
        (self.app / "config").mkdir()
        self.state = self.app / "config" / "rms_certs_installed.json"
        self.state.write_text(json.dumps({"CID|01": {"sha256": "ab", "installed": "2026-12-10T10:00:00"}}),
                              encoding="utf-8")

    def tearDown(self) -> None:
        shutil.rmtree(self.app, ignore_errors=True)

    def test_certs_and_the_cert_record_move_to_appdata(self) -> None:
        with mock.patch.object(paths, "APP_DIR", self.app), mock.patch.object(paths, "OLD_CERT_STATE", self.state):
            paths.move_out_of_install_folder()
        copied = paths.resolve_cert("Prod_RMS_Certs/client.txt")
        self.assertTrue(copied.is_file())
        self.assertTrue(copied.is_relative_to(helpers.CFG_DIR))
        self.assertTrue((self.app / "Prod_RMS_Certs" / "client.txt").is_file())    # originals kept
        self.assertEqual(config.tool_settings("EVAC")["rms_certs_installed"]["CID|01"]["sha256"], "ab")
        self.assertTrue((self.app / "config" / "rms_certs_installed.json.migrated").is_file())
        from evac.steps.net_steps import _cert_state
        self.assertIn("CID|01", _cert_state())


class CsmsUploadsNeedARun(unittest.TestCase):
    def test_no_run_folder_refuses_uploads(self) -> None:
        import http.client

        from evac.clock import Clock
        from evac.ocpp.csms import MockCsms
        csms = MockCsms(Clock(1.0), host="127.0.0.1", http_port=0)
        try:
            csms._start_http()
            conn = http.client.HTTPConnection("127.0.0.1", csms._http.server_address[1], timeout=10)
            conn.request("PUT", f"/u/{csms.upload_token}/diag.zip", body=b"data")
            self.assertEqual(conn.getresponse().status, 503)
            conn.close()
        finally:
            csms.close()
        self.assertFalse(re.search("Results", str(csms.workdir or "")))


if __name__ == "__main__":
    unittest.main()
