"""The web routes, saved files, power plan handling and PDF reports."""

import json
import sys
from pathlib import Path

import pytest

import dialogs
from app import _safe_pdf_name, create_app
from automation.report_generator import (
    generate_automation_report,
    generate_firmware_brownout_report,
)
from config_store import DEFAULT_AUTOMATION_CONFIG, ConfigStore
from power import SleepGuard

HOSTILE = '<img src=x onerror="alert(1)"> & </para><b>'


@pytest.fixture
def web(tmp_path):
    return create_app(root=tmp_path, settings_dir=tmp_path).test_client()


class TestLocalOnly:
    def test_page_loads(self, web):
        assert web.get("/").status_code == 200
        assert b"Exicom RMS Logger" in web.get("/").data

    @pytest.mark.parametrize(
        "path",
        [
            "core",
            "log",
            "decoder",
            "setup",
            "settings_config",
            "commands",
            "automation",
            "brownout",
            "main",
        ],
    )
    def test_scripts_load(self, web, path):
        assert web.get(f"/static/js/{path}.js").status_code == 200

    def test_a_foreign_host_is_refused(self, web):
        assert (
            web.get("/api/status", headers={"Host": "evil.example"}).status_code == 403
        )

    def test_a_foreign_page_cannot_publish(self, web):
        response = web.post(
            "/api/mqtt/publish",
            json={"topic": "x", "payload": "{}"},
            headers={"Origin": "http://evil.example"},
        )
        assert response.status_code == 403

    def test_a_foreign_page_cannot_open_the_log_socket(self, web):
        response = web.get(
            "/ws/logs",
            headers={
                "Origin": "http://evil.example",
                "Connection": "Upgrade",
                "Upgrade": "websocket",
            },
        )
        assert response.status_code == 403


class TestProfiles:
    PROFILE = {
        "name": "UAT 1",
        "rms_url": "x.example.com",
        "rms_port": 8883,
        "mac_address": "B42F03987C79",
        "serial_number": "S1",
        "ca_path": "C:/a b/ca.txt",
        "cert_path": "C:/c.txt",
        "key_path": "C:/k.txt",
    }

    def test_save_load_delete(self, web, tmp_path):
        assert web.post("/api/profiles", json=self.PROFILE).get_json() == {"ok": True}
        saved = web.get("/api/profiles").get_json()["UAT 1"]
        assert saved["ca_path"] == "C:/a b/ca.txt"
        assert (tmp_path / "profiles.json").exists()
        assert web.delete("/api/profiles/UAT%201").get_json() == {"ok": True}
        assert web.get("/api/profiles").get_json() == {}

    def test_the_log_file_is_not_saved_in_a_profile(self, web):
        web.post("/api/profiles", json={**self.PROFILE, "log_file_path": "C:/l.txt"})
        assert "log_file_path" not in web.get("/api/profiles").get_json()["UAT 1"]

    def test_name_required(self, web):
        response = web.post("/api/profiles", json={"name": "  "})
        assert response.status_code == 400
        assert response.get_json()["error"] == "Profile name required"

    def test_deleting_a_missing_profile_is_fine(self, web):
        assert web.delete("/api/profiles/none").get_json() == {"ok": True}

    def test_a_damaged_file_reads_as_empty(self, web, tmp_path):
        (tmp_path / "profiles.json").write_text("{oops")
        assert web.get("/api/profiles").get_json() == {}

    def test_saved_in_config_json_not_next_to_the_program(self, tmp_path):
        from rootline_common import config

        web = create_app(root=tmp_path).test_client()  # the real store: config.json
        assert web.post("/api/profiles", json=self.PROFILE).get_json() == {"ok": True}
        assert (
            config.tool_settings("RMS")["profiles"]["UAT 1"]["rms_url"]
            == "x.example.com"
        )
        web.post("/api/automation-config", json={"test_run_count": 3})
        assert config.tool_settings("RMS")["automation_config"]["test_run_count"] == 3
        assert not (tmp_path / "profiles.json").exists()

    def test_old_files_move_into_config_json_with_their_certificates(
        self, tmp_path, monkeypatch
    ):
        import app as rms_app
        from rootline_common import config, paths

        install = tmp_path / "install"
        old = install / "RMS"
        certs = old / "example_certs" / "RMS_Certs" / "UAT_1"
        certs.mkdir(parents=True)
        (certs / "ca.pem").write_text("not a real certificate")
        profile = {**self.PROFILE, "ca_path": str(certs / "ca.pem")}
        (old / "profiles.json").write_text(json.dumps({"UAT 1": profile}))
        monkeypatch.setattr(paths, "install_dir", lambda: install)
        monkeypatch.setattr(rms_app, "APP_DIR", old)
        monkeypatch.setattr(
            rms_app, "OLD_CERTS_DIR", old / "example_certs" / "RMS_Certs"
        )
        rms_app.move_out_of_install_folder()
        copied = paths.certs_dir() / "UAT-1" / "ca.pem"  # env names are made file-safe
        assert (
            copied.is_file() and (certs / "ca.pem").is_file()
        )  # copied, original kept
        saved = config.tool_settings("RMS")["profiles"]["UAT 1"]
        assert saved["ca_path"] == str(copied)
        assert not (old / "profiles.json").exists()
        assert list(old.glob("profiles.json.migrated"))


class TestSettingsConfig:
    def test_save_and_read(self, web):
        data = {
            "51.1.1": {"displayName": "Volts", "min": 1, "max": None, "readOnly": True}
        }
        assert web.post("/api/settings-config", json=data).get_json() == {"ok": True}
        assert web.get("/api/settings-config").get_json() == data

    @pytest.mark.parametrize(
        "bad",
        [
            {"51.1": {"min": "low"}},
            {"51.1": {"readOnly": "yes"}},
            {"51.1": {"dataType": "weird"}},
            {"51.1": {"unknown": 1}},
            {"51.1": "text"},
            {"../x": {}},
            ["not", "an", "object"],
        ],
    )
    def test_bad_values_change_nothing(self, web, bad):
        assert web.post("/api/settings-config", json=bad).status_code == 400
        assert web.get("/api/settings-config").get_json() == {}

    def test_overrides_apply_to_decoding(self, web):
        web.post("/api/settings-config", json={"51.1.77": {"displayName": "Temp"}})
        packet = web.post(
            "/api/decode",
            json={"topic": "rms/dev/ac/A|B/status", "payload": '{"51":{"1":{"77":1}}}'},
        ).get_json()
        assert packet["fields"][0]["name"] == "Temp"


class TestAutomationConfig:
    def test_defaults_suit_a_real_charger(self, web):
        config = web.get("/api/automation-config").get_json()
        assert config["status_interval_expected_sec"] == 60
        assert config["auth_timeout_sec"] == 180
        assert config["test_run_count"] == 1
        # A packet late by the whole tolerance must not time out first.
        late = config["status_interval_expected_sec"] * 1.1
        assert config["status_timeout_sec"] > late
        assert config["pdf_default_dir"] == ""

    def test_save_merges_and_persists(self, web, tmp_path):
        web.post("/api/automation-config", json={"test_run_count": 20})
        config = ConfigStore(tmp_path).automation_config()
        assert config["test_run_count"] == 20
        assert config["auth_timeout_sec"] == 180

    @pytest.mark.parametrize(
        "bad",
        [
            {"test_run_count": 0},
            {"auth_timeout_sec": "soon"},
            {"status_interval_tolerance_pct": -1},
            {"auth_timeout_sec": True},
            {"unknown": 1},
        ],
    )
    def test_bad_values_change_nothing(self, web, bad):
        response = web.post("/api/automation-config", json=bad)
        assert response.status_code == 400
        assert web.get("/api/automation-config").get_json()["test_run_count"] == 1

    def test_one_bad_value_in_the_file_only_loses_itself(self, tmp_path):
        (tmp_path / "automation_config.json").write_text(
            json.dumps({"test_run_count": "many", "auth_timeout_sec": 99})
        )
        config = ConfigStore(tmp_path).automation_config()
        assert config["test_run_count"] == DEFAULT_AUTOMATION_CONFIG["test_run_count"]
        assert config["auth_timeout_sec"] == 99


class TestFieldMap:
    def test_shape(self, web):
        data = web.get("/api/field-map").get_json()
        assert data["fields"]["51.1.1"]["name"] == "L1 Phase Voltage"
        assert data["alarm1_bits"][0] == [0, 0, "Mains Fail"]
        assert data["message_types"]["status"]["color"] == "#4ADE80"
        assert data["section_names"]["51.1"] == "System Status Parameters"
        assert data["fine_sections"]["51.4.2"] == "Connector 1 Data"
        assert data["workbook"] is None


class TestReportFieldMap:
    def test_a_report_can_show_what_a_value_means(self, web):
        rms = web.application.extensions["rms"]
        field = rms["automation"]._field_map_source()["53.1.7"]
        assert field["name"] == "Supply Phase Configuration"
        assert field["enum"][1] == "Three Phase"

    def test_rows_are_in_number_order_with_values_decoded(self):
        from automation.report_generator import _decoded_section

        table = _decoded_section(
            {"52.1.10": 1, "52.1.9": 0},
            {"52.1.9": {"name": "Nine", "enum": {"0": "Off"}}},
        )
        rows = table._cellvalues[1:]
        assert [row[0].text for row in rows] == ["52.1.9", "52.1.10"]
        assert rows[0][2].text == "Off"


class TestAutomationRoutes:
    def test_needs_a_session(self, web):
        response = web.post("/api/automation/start", json={})
        assert response.status_code == 400
        assert web.get("/api/automation/state").get_json() is None

    def test_report_for_nothing(self, web):
        assert web.get("/api/automation/report/0").status_code == 404

    def test_respond_with_nothing_running(self, web):
        response = web.post("/api/automation/respond", json={"choice": "wait"})
        assert response.status_code == 400

    @pytest.mark.parametrize(
        "body,message",
        [
            ({"firmware_list": [], "cycle_count": 1}, "at least one"),
            ({"firmware_list": [{"url": "x"}], "cycle_count": 1}, "URL and a version"),
            (
                {
                    "firmware_list": [{"url": "x", "expectedVersion": "1"}],
                    "cycle_count": 0,
                },
                "Cycle count",
            ),
            (
                {
                    "firmware_list": [
                        {"url": "x", "expectedVersion": "1"},
                        {"url": "y", "expectedVersion": "1"},
                    ],
                    "cycle_count": 1,
                },
                "different version",
            ),
        ],
    )
    def test_brownout_plan_is_checked(self, web, body, message):
        response = web.post("/api/firmware-brownout/start", json=body)
        assert response.status_code == 400
        assert message in response.get_json()["error"]

    def test_brownout_needs_a_session(self, web):
        response = web.post(
            "/api/firmware-brownout/start",
            json={
                "firmware_list": [{"url": "x", "expectedVersion": "1"}],
                "cycle_count": 1,
            },
        )
        assert response.status_code == 400
        assert "session" in response.get_json()["error"]


class TestDialogRoutes:
    def test_browse_returns_the_path(self, web, monkeypatch):
        monkeypatch.setattr(dialogs, "browse_file", lambda *args: "C:/ca.txt")
        assert web.post("/api/browse-file", json={}).get_json() == {"path": "C:/ca.txt"}

    def test_a_dialog_failure_is_reported(self, web, monkeypatch):
        def fail(*args):
            raise dialogs.DialogError("No display")

        monkeypatch.setattr(dialogs, "save_file", fail)
        response = web.post("/api/save-file", json={})
        assert response.status_code == 500
        assert response.get_json()["error"] == "No display"

    def test_filetypes_become_what_tk_needs(self):
        assert dialogs._filetypes([["Certs", "*.crt;*.pem"]]) == [
            ("Certs", ("*.crt", "*.pem"))
        ]
        assert dialogs._filetypes(None) == [("All files", ("*.*",))]
        assert dialogs._filetypes("junk") == [("All files", ("*.*",))]


def automation_data(**changes):
    return {
        "charger_id": "S1|B42F03987C79",
        "serial": "S1",
        "mac": "B42F03987C79",
        "fw_version": "1.2.3",
        "test_date": "2026-11-03",
        "test_time": "14:22:31",
        "run_number": 1,
        "total_runs": 20,
        "start_ts": "2026-11-03T14:22:31Z",
        "status_packet_count_target": 3,
        "status_interval_expected_sec": 60,
        "status_interval_tolerance_pct": 10,
        "results": dict.fromkeys(
            (
                "online",
                "rebootSent",
                "ctrlConf",
                "auth",
                "sysinfo",
                "settings",
                "status",
                "fiveStatus",
            ),
            True,
        ),
        "timeline": [
            {"ts": "2026-11-03T14:22:31Z", "state": "WAIT_ONLINE", "event": HOSTILE}
        ],
        "mqtt_log": [
            {
                "ts": "2026-11-03T14:22:35Z",
                "direction": "Device → RMS Server",
                "topic": HOSTILE,
                "payload": HOSTILE * 100,
            }
        ],
        "packets": {
            "auth": {"ts": "x", "flat": {"SN": HOSTILE}},
            "sysinfo": {"ts": "x", "flat": {"53.1.2": "1.2.3"}},
            "settings": {"ts": "x", "flat": {}},
        },
        "status_packets": [
            {"ts": "x", "flat": {"51.1.1": 230}, "interval_ms": None},
            {"ts": "x", "flat": {"51.1.1": 231}, "interval_ms": 60000},
            {"ts": "x", "flat": {"51.1.1": 231}, "interval_ms": 90000},
        ],
        "failures": [HOSTILE],
        "field_map": {"53.1.2": {"name": HOSTILE, "unit": "<V>"}},
        **changes,
    }


def brownout_data(**changes):
    return {
        "automation_name": "Firmware Brownout",
        "overall_result": "PASS",
        "start_time": "2026-11-03T10:00:00Z",
        "end_time": "2026-11-03T10:45:00Z",
        "duration_sec": 2700,
        "cycle_count": 3,
        "firmware_list": [
            {"url": HOSTILE, "expectedVersion": "1.2.0"},
            {"url": "https://x/b.bin", "expectedVersion": "1.3.0"},
        ],
        "initial_version": "1.1.0",
        "start_fw_idx": 1,
        "history": [
            {
                "cycle": 1,
                "fwIdx": 0,
                "url": "x",
                "expected": "1.2.0",
                "actual": HOSTILE,
                "result": "FAIL",
                "retries": 2,
                "ts": "2026-11-03T10:05:00Z",
            }
        ],
        "events": [{"ts": "x", "type": "lerror", "msg": HOSTILE}],
        **changes,
    }


class TestReports:
    def check_pdf(self, path):
        assert path.read_bytes()[:5] == b"%PDF-"
        assert path.stat().st_size > 1000

    def test_automation_report_survives_hostile_text(self, tmp_path):
        path = tmp_path / "report.pdf"
        generate_automation_report(automation_data(), path)
        self.check_pdf(path)

    def test_automation_report_with_almost_nothing(self, tmp_path):
        path = tmp_path / "report.pdf"
        generate_automation_report({}, path)
        self.check_pdf(path)

    def test_a_long_run_fits(self, tmp_path):
        log = [{"ts": "x", "direction": "d", "topic": "t", "payload": "{}"}] * 2000
        path = tmp_path / "report.pdf"
        generate_automation_report(automation_data(mqtt_log=log), path)
        self.check_pdf(path)

    def test_brownout_report_survives_hostile_text(self, tmp_path):
        path = tmp_path / "report.pdf"
        generate_firmware_brownout_report(brownout_data(), path)
        self.check_pdf(path)

    @pytest.mark.parametrize("result", ["PASS", "FAIL", "STOPPED"])
    def test_brownout_results(self, tmp_path, result):
        path = tmp_path / "report.pdf"
        generate_firmware_brownout_report(brownout_data(overall_result=result), path)
        self.check_pdf(path)

    def test_brownout_report_with_almost_nothing(self, tmp_path):
        path = tmp_path / "report.pdf"
        generate_firmware_brownout_report({}, path)
        self.check_pdf(path)

    def test_route_writes_where_the_dialog_says(self, web, monkeypatch, tmp_path):
        target = tmp_path / "chosen.pdf"
        monkeypatch.setattr(dialogs, "save_file", lambda *args: str(target))
        result = web.post(
            "/api/automation/generate-report", json={"report_data": automation_data()}
        ).get_json()
        assert result == {"ok": True, "path": str(target)}
        self.check_pdf(target)

    def test_route_when_cancelled(self, web, monkeypatch):
        monkeypatch.setattr(dialogs, "save_file", lambda *args: "")
        for route in ("/api/automation", "/api/firmware-brownout"):
            result = web.post(f"{route}/generate-report", json={"report_data": {}})
            assert result.get_json() == {"cancelled": True}

    def test_route_when_the_file_cannot_be_written(self, web, monkeypatch, tmp_path):
        target = tmp_path / "no such folder" / "x.pdf"
        monkeypatch.setattr(dialogs, "save_file", lambda *args: str(target))
        response = web.post("/api/automation/generate-report", json={"report_data": {}})
        assert response.status_code == 500

    def test_auto_save_goes_to_the_session_folder(self, tmp_path):
        app = create_app(root=tmp_path, settings_dir=tmp_path)
        response = app.test_client().post(
            "/api/firmware-brownout/generate-report",
            json={"auto_save": True, "report_data": brownout_data()},
        )
        assert response.status_code == 409  # no session yet

    def test_auto_save_never_overwrites(self, monkeypatch, tmp_path):
        app = create_app(root=tmp_path, settings_dir=tmp_path)
        folder = tmp_path / "RMS_S1_2026-12-14_09-30-05_UTC+0530"
        folder.mkdir()
        session = app.extensions["rms"]["session"]
        monkeypatch.setattr(session, "session_folder", lambda: folder)
        web = app.test_client()
        names = []
        for _ in range(2):
            result = web.post(
                "/api/firmware-brownout/generate-report",
                json={
                    "auto_save": True,
                    "default_filename": "r.pdf",
                    "report_data": brownout_data(),
                },
            ).get_json()
            names.append(Path(result["path"]).name)
            assert Path(result["path"]).parent == folder
        assert names == ["r.pdf", "r_2.pdf"]

    @pytest.mark.parametrize(
        "name,expected",
        [
            ("../../evil.pdf", "evil.pdf"),
            ("C:\\x\\evil", "evil.pdf"),
            ("b*c?.pdf", "b_c_.pdf"),
            ("", "fallback.pdf"),
            (None, "fallback.pdf"),
        ],
    )
    def test_auto_save_names_stay_in_the_folder(self, name, expected):
        assert _safe_pdf_name(name, "fallback.pdf") == expected


QUERY = """Power Setting GUID: 29f6c1db (Sleep after)
  Minimum Possible Setting: 0x00000000
  Maximum Possible Setting: 0xffffffff
  Possible Settings increment: 0x00000001
  Current AC Power Setting Index: 0x00000708
  Current DC Power Setting Index: 0x0000012c
"""


class FakePowercfg:
    def __init__(self, query=QUERY, code=0):
        self.calls = []
        self.query = query
        self.code = code

    def __call__(self, *args):
        self.calls.append(args)
        stdout = self.query if args[0] in ("/query", "/qh") else ""
        return type("Result", (), {"returncode": self.code, "stdout": stdout})()

    def sets(self):
        return [call for call in self.calls if "value" in call[0]]


@pytest.fixture
def windows(monkeypatch):
    """The real powercfg must never run in a test: it changes this PC's power plan."""
    monkeypatch.setattr(sys, "platform", "win32")


class TestSleepGuard:
    def guard(self, tmp_path, powercfg):
        self.states = []
        return SleepGuard(tmp_path / "power.json", powercfg, self.states.append)

    def test_saves_then_clears_then_restores(self, tmp_path, windows):
        powercfg = FakePowercfg()
        guard = self.guard(tmp_path, powercfg)
        guard.activate()
        saved = json.loads((tmp_path / "power.json").read_text())
        assert saved["standby"] == {"ac": 0x708, "dc": 0x12C}
        zeroed = powercfg.sets()
        assert {call[-1] for call in zeroed} == {"0"}
        assert {call[3] for call in zeroed} == {"STANDBYIDLE", "LIDACTION"}
        assert ("/setactive", "SCHEME_CURRENT") in powercfg.calls

        powercfg.calls.clear()
        guard.restore()
        assert (
            "/setacvalueindex",
            "SCHEME_CURRENT",
            "SUB_SLEEP",
            "STANDBYIDLE",
            str(0x708),
        ) in powercfg.calls
        assert not (tmp_path / "power.json").exists()

    def test_a_setting_it_cannot_read_is_never_changed(self, tmp_path, windows):
        powercfg = FakePowercfg(query="Access denied", code=1)
        guard = self.guard(tmp_path, powercfg)
        guard.activate()
        assert powercfg.sets() == []
        assert not (tmp_path / "power.json").exists()
        guard.restore()

    def test_a_hidden_lid_setting_is_still_read(self, tmp_path, windows):
        """Seen on a real laptop: /query prints only the plan's name for LIDACTION."""

        class Hidden(FakePowercfg):
            def __call__(self, *args):
                result = super().__call__(*args)
                if args[0] == "/query":
                    result.stdout = "Power Scheme GUID: 381b4222 (Balanced)"
                return result

        guard = self.guard(tmp_path, Hidden())
        guard.activate()
        saved = json.loads((tmp_path / "power.json").read_text())
        assert saved["lid"] == {"ac": 0x708, "dc": 0x12C}
        guard.restore()

    def test_falls_back_to_query_if_qh_is_refused(self, tmp_path, windows):
        class NoHidden(FakePowercfg):
            def __call__(self, *args):
                result = super().__call__(*args)
                if args[0] == "/qh":
                    result.returncode = 1
                return result

        guard = self.guard(tmp_path, NoHidden())
        guard.activate()
        assert json.loads((tmp_path / "power.json").read_text())["lid"]["ac"] == 0x708
        guard.restore()

    def test_text_in_another_language_still_reads(self, tmp_path, windows):
        query = "Aktuelle Einstellung: 0x00000010\nAktuelle Einstellung: 0x00000020\n"
        guard = self.guard(tmp_path, FakePowercfg(query=query))
        guard.activate()
        saved = json.loads((tmp_path / "power.json").read_text())
        assert saved["lid"] == {"ac": 16, "dc": 32}
        guard.restore()

    def test_a_crash_is_recovered_on_the_next_start(self, tmp_path, windows):
        first = self.guard(tmp_path, FakePowercfg())
        first.activate()
        # The process dies here: restore never runs. A new run starts.
        second_cfg = FakePowercfg()
        second = self.guard(tmp_path, second_cfg)
        second.restore()
        assert any(call[-1] == str(0x708) for call in second_cfg.sets())
        assert not (tmp_path / "power.json").exists()

    def test_a_second_activation_cannot_save_zeros_as_the_original(
        self, tmp_path, windows
    ):
        powercfg = FakePowercfg()
        guard = self.guard(tmp_path, powercfg)
        guard.activate()
        guard._stop.set()
        guard._stop = None
        powercfg.query = QUERY.replace("0x00000708", "0x00000000")
        guard.activate()
        saved = json.loads((tmp_path / "power.json").read_text())
        assert saved["standby"]["ac"] == 0x708
        guard.restore()

    def test_does_nothing_off_windows(self, tmp_path, monkeypatch):
        monkeypatch.setattr(sys, "platform", "linux")
        powercfg = FakePowercfg()
        guard = self.guard(tmp_path, powercfg)
        guard.activate()
        guard.restore()
        assert powercfg.calls == []


class TestPowerPlanAfterACrash:
    """B4-001: a plan saved by a run that died is put back on the next start, and the
    user is told."""

    def test_restored_from_run_dir_and_the_old_file(
        self, tmp_path, monkeypatch, data_root
    ):
        import app as rms_app
        from rootline_common import paths

        restored = []

        class FakeGuard:  # never runs the real powercfg on this PC
            def __init__(self, path):
                self.path = path

            def restore(self):
                restored.append(self.path)
                self.path.unlink()
                return True

        monkeypatch.setattr(rms_app, "SleepGuard", FakeGuard)
        monkeypatch.setattr(rms_app, "OLD_POWER_FILE", tmp_path / "power_restore.json")
        saved = paths.run_dir() / rms_app.POWER_FILE_NAME
        saved.write_text("{}")
        assert rms_app.restore_power_plan() == rms_app.POWER_RESTORED
        assert restored == [saved]
        assert rms_app.restore_power_plan() == ""  # nothing left to restore

    def test_the_notice_is_shown_once(self, tmp_path):
        web = create_app(
            root=tmp_path, settings_dir=tmp_path, notice="Restored"
        ).test_client()
        assert web.get("/api/status").get_json()["notice"] == "Restored"
        assert "notice" not in web.get("/api/status").get_json()


def test_web_port_order_cli_then_config_then_default(monkeypatch):
    """[AUDIT B2] --port, then config.json ports.rms, then 5200. main() stops at the busy-port
    check, so nothing is bound. (Each test has its own config.json: conftest.py.)"""
    import app
    from rootline_common import config

    used = []
    monkeypatch.setattr(app, "_port_free", lambda port: used.append(port) or False)
    monkeypatch.setattr(app, "_already_running", lambda port: False)
    assert app.main([]) == 1
    cfg = config.load()
    cfg["ports"]["rms"] = 5299
    config.save(cfg)
    assert app.main([]) == 1
    assert app.main(["--port", "5277"]) == 1
    assert used == [5200, 5299, 5277]
