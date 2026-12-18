"""The session against a separate fake MQTTX process, through the real web routes."""

import json
import queue
import sys
import time
from pathlib import Path

import pytest

import mqtt_session
from app import create_app
from rootline_common.session import read_index
from rootline_common.testing import sessions
from mqtt_session import OutputParser, SessionError, find_mqttx, validate_start

FAKE = str(Path(__file__).parent / "fake_mqttx.py")
CLIENT = "DSPIN001|B42F03987C79"


@pytest.fixture
def certs(tmp_path):
    folder = tmp_path / "certs dir"
    folder.mkdir()
    for name in ("ca.txt", "cert.txt", "key.txt"):
        (folder / name).write_text("x")
    return folder


@pytest.fixture
def body(certs, tmp_path):
    return {
        "rms_url": "broker.example.com",
        "rms_port": 8883,
        "mac_address": "b4:2f:03:98:7c:79",
        "serial_number": "DSPIN001",
        "ca_path": str(certs / "ca.txt"),
        "cert_path": str(certs / "cert.txt"),
        "key_path": str(certs / "key.txt"),
    }


class Rig:
    def __init__(self, folder, monkeypatch, delay=0.05):
        self.folder = folder
        monkeypatch.setenv("FAKE_MQTTX_DIR", str(folder))
        self.app = create_app(
            root=folder,
            command=[sys.executable, FAKE],
            reconnect_delay=delay,
            settings_dir=folder,
        )
        self.parts = self.app.extensions["rms"]
        self.web = self.app.test_client()
        self.messages = self.parts["hub"].add()

    def script(self, *lines):
        with open(self.folder / "script.txt", "a", encoding="utf-8") as script:
            script.write("\n".join(lines) + "\n")

    def wait_for(self, kind, timeout=15, **match):
        end = time.monotonic() + timeout
        while time.monotonic() < end:
            try:
                message = self.messages.get(timeout=0.1)
            except queue.Empty:
                continue
            if message["type"] == kind and all(
                message.get(k) == v for k, v in match.items()
            ):
                return message
        raise AssertionError(f"No {kind} message {match}")

    def published(self):
        path = self.folder / "published.jsonl"
        if not path.exists():
            return []
        return [json.loads(line) for line in path.read_text().splitlines()]

    def subscribed(self):
        path = self.folder / "subscribed.jsonl"
        if not path.exists():
            return []
        return [json.loads(line) for line in path.read_text().splitlines()]

    def stop(self):
        self.parts["session"].shutdown()


@pytest.fixture
def rig(tmp_path, monkeypatch, data_root):
    instance = Rig(tmp_path, monkeypatch)
    instance.root = data_root
    yield instance
    instance.stop()


class TestValidation:
    def test_normalises_the_mac_and_builds_the_client_id(self, body):
        config = validate_start(body)
        assert config["mac"] == "B42F03987C79"
        assert config["client_id"] == CLIENT
        assert config["rms_port"] == 8883

    def test_names_every_missing_field(self, body):
        del body["rms_url"]
        body["ca_path"] = "   "
        with pytest.raises(SessionError, match="Missing fields: rms_url, ca_path"):
            validate_start(body)

    @pytest.mark.parametrize("port", [0, 65536, "abc", -1, "8883.5"])
    def test_bad_port(self, body, port):  # CR-06
        body["rms_port"] = port
        with pytest.raises(SessionError, match="rms_port"):
            validate_start(body)

    @pytest.mark.parametrize("mac", ["B42F03987C7", "B42F03987C7Z", "B42F03987C7900"])
    def test_bad_mac(self, body, mac):  # CR-06
        body["mac_address"] = mac
        with pytest.raises(SessionError, match="mac_address"):
            validate_start(body)

    @pytest.mark.parametrize(
        "host", ["-h evil", "a b", "mqtts://x", "x;calc", 'x"', "x&calc", "x|calc"]
    )
    def test_hosts_that_could_change_the_command(self, body, host):  # CR-01
        body["rms_url"] = host
        with pytest.raises(SessionError, match="rms_url"):
            validate_start(body)

    @pytest.mark.parametrize(
        "serial", ["a/b", "a+b", "a#", "a|b", "a b", "-x", "a&calc"]
    )
    def test_serials_that_could_address_another_charger(self, body, serial):
        body["serial_number"] = serial
        with pytest.raises(SessionError, match="serial_number"):
            validate_start(body)

    @pytest.mark.parametrize("name", ["ca_path", "cert_path", "key_path"])
    def test_certificate_must_exist(self, body, name):  # CR-06
        body[name] = str(Path(body[name]).with_name("missing.txt"))
        with pytest.raises(SessionError, match=name):
            validate_start(body)

    def test_the_log_path_is_not_taken_from_the_request(self, body):  # B5-006
        config = validate_start({**body, "log_file_path": "C:/Windows/evil.txt"})
        assert "log_file_path" not in config


class TestFindMqttx:
    """The .cmd wrapper must never be run: cmd.exe would act on the | in a topic."""

    SHIM = (
        "@ECHO off\nGOTO start\n:find_dp0\nSET dp0=%~dp0\nEXIT /b\n:start\n"
        "endLocal & goto #_undefined_# 2>NUL || title %COMSPEC% & "
        '"%_prog%"  "%dp0%\\node_modules\\mqttx-cli\\bin\\index.js" %*\n'
    )

    def install(self, folder, monkeypatch, shim=SHIM, script=True):
        wrapper = folder / "mqttx.CMD"
        wrapper.write_text(shim)
        target = folder / "node_modules" / "mqttx-cli" / "bin" / "index.js"
        if script:
            target.parent.mkdir(parents=True)
            target.write_text("")
        monkeypatch.setattr(
            mqtt_session.shutil,
            "which",
            lambda name: {"mqttx": str(wrapper), "node": "NODE"}.get(name),
        )
        return target

    def test_runs_node_on_the_script(self, tmp_path, monkeypatch):
        target = self.install(tmp_path, monkeypatch)
        assert find_mqttx() == ["NODE", str(target)]

    def test_prefers_the_node_next_to_the_wrapper(self, tmp_path, monkeypatch):
        target = self.install(tmp_path, monkeypatch)
        (tmp_path / "node.exe").write_text("")
        assert find_mqttx() == [str(tmp_path / "node.exe"), str(target)]

    def test_never_falls_back_to_the_wrapper(self, tmp_path, monkeypatch):
        self.install(tmp_path, monkeypatch, script=False)
        assert find_mqttx() is None
        self.install(
            tmp_path, monkeypatch, shim="@echo off\nsomething else\n", script=False
        )
        assert find_mqttx() is None

    def test_a_real_executable_is_used_directly(self, tmp_path, monkeypatch):
        monkeypatch.setattr(mqtt_session.shutil, "which", lambda name: "C:/x/mqttx.exe")
        assert find_mqttx() == ["C:/x/mqttx.exe"]

    def test_not_installed(self, monkeypatch):
        monkeypatch.setattr(mqtt_session.shutil, "which", lambda name: None)
        assert find_mqttx() is None


class TestOutputParser:
    def feed(self, *lines):
        parser = OutputParser()
        events = []
        for line in lines:
            events.extend(parser.feed(line + "\n"))
        return events + parser.flush()

    def test_a_packet_as_mqttx_prints_it(self):
        events = self.feed(
            "topic: rms/dev/ac/A|B/status, qos: 0",
            '{"51":{"1":{"1":230}}}',
            "Appended to file: C:\\x\\run.txt",
            "",
        )
        assert events == [
            {
                "kind": "packet",
                "topic": "rms/dev/ac/A|B/status",
                "payload": '{"51":{"1":{"1":230}}}',
            }
        ]

    def test_without_a_file_the_blank_line_ends_it(self):
        events = self.feed(
            "topic: t/a, qos: 1", "{}", "", "topic: t/b, qos: 0", "[]", ""
        )
        assert [event["topic"] for event in events] == ["t/a", "t/b"]

    def test_a_multi_line_payload(self):
        events = self.feed("topic: t, qos: 0", "{", '  "a": 1', "}", "")
        assert events[0]["payload"] == '{\n  "a": 1\n}'

    def test_consecutive_packets_with_no_separator(self):
        events = self.feed("topic: t/a, qos: 0", "1", "topic: t/b, qos: 0", "2")
        assert [event["payload"] for event in events] == ["1", "2"]

    def test_status_lines(self):
        kinds = self.feed(
            "- Connecting...",
            "√ Connected",
            "√ Subscribed to rms/dev/ac/x/#",
            "× Error: Connection refused",
            "",
        )
        assert [event["kind"] for event in kinds] == [
            "text",
            "text",
            "subscribed",
            "error",
        ]

    def test_colour_codes_are_removed(self):
        events = self.feed("\x1b[32m√\x1b[39m Connected")
        assert events[0]["text"] == "√ Connected"


class TestLifecycle:
    def test_start_builds_the_documented_command_and_stop_ends_it(self, rig, body):
        response = rig.web.post("/api/start", json=body)
        assert response.get_json()["ok"]
        rig.wait_for("started")
        rig.wait_for("log", subscribed=True)
        arguments = rig.subscribed()[0]
        assert arguments[:3] == ["sub", "-l", "mqtts"]
        assert ["-h", "broker.example.com"] == arguments[3:5]
        assert f"rms/ser/ac/{CLIENT}/#" in arguments
        assert f"rms/dev/ac/{CLIENT}/#" in arguments
        assert arguments[arguments.index("--ca") + 1] == body["ca_path"]
        [folder] = sessions(rig.root, "RMS")
        assert folder.name.startswith("RMS_DSPIN001_")
        assert arguments[arguments.index("--file-write") + 1] == str(
            folder / "mqtt.log"
        )
        doc = json.loads((folder / "session.json").read_text("utf-8"))
        assert (doc["status"], doc["meta"]["client_id"]) == ("running", CLIENT)

        status = rig.web.get("/api/status").get_json()
        assert status["active"] and status["pid"]
        config = rig.web.get("/api/session-config").get_json()
        assert config["client_id"] == CLIENT and config["charger_type"] == "ac"
        assert config["session_dir"] == str(folder)

        assert rig.web.post("/api/stop", json={}).get_json()["ok"]
        rig.wait_for("stopped")
        assert rig.web.get("/api/status").get_json() == {
            "active": False,
            "pid": None,
            "uptime": "",
        }
        assert rig.web.get("/api/session-config").get_json() == {"active": False}
        assert (
            json.loads((folder / "session.json").read_text("utf-8"))["status"]
            == "completed"
        )
        assert [e["status"] for e in read_index(rig.root)] == ["completed"]

    def test_packets_reach_the_page_decoded(self, rig, body):
        rig.web.post("/api/start", json=body)
        rig.script(
            f"topic: rms/dev/ac/{CLIENT}/status, qos: 0",
            '{"51":{"1":{"1":230}}}',
            "Appended to file: x",
            "",
        )
        message = rig.wait_for("log", topic=f"rms/dev/ac/{CLIENT}/status")
        assert message["payload"] == '{"51":{"1":{"1":230}}}'
        field = message["packet"]["fields"][0]
        assert (field["key"], field["name"]) == ("51.1.1", "L1 Phase Voltage")

    def test_errors_from_mqttx_are_marked(self, rig, body):
        rig.web.post("/api/start", json=body)
        rig.script("× Error: Connection refused: Not authorized")
        message = rig.wait_for("error")
        assert "Not authorized" in message["line"]

    def test_a_second_start_is_refused(self, rig, body):
        rig.web.post("/api/start", json=body)
        response = rig.web.post("/api/start", json=body)
        assert response.status_code == 400
        assert response.get_json()["error"] == "Session already active"

    def test_stop_with_no_session(self, rig):
        response = rig.web.post("/api/stop", json={})
        assert response.status_code == 400
        assert response.get_json()["error"] == "No active session"

    def test_mqttx_not_installed(self, tmp_path, monkeypatch, body, data_root):
        monkeypatch.setattr(mqtt_session, "find_mqttx", lambda: None)
        web = create_app(root=tmp_path, settings_dir=tmp_path).test_client()
        response = web.post("/api/start", json=body)
        assert response.status_code == 500
        assert "npm install -g mqttx" in response.get_json()["error"]
        assert sessions(data_root, "RMS") == []  # no empty session

    def test_no_data_folder_no_session(self, tmp_path, monkeypatch, body):
        monkeypatch.setenv("FAKE_MQTTX_DIR", str(tmp_path))
        web = create_app(
            root=tmp_path, command=[sys.executable, FAKE], settings_dir=tmp_path
        ).test_client()
        response = web.post("/api/start", json=body)
        assert response.status_code == 412
        data = response.get_json()
        assert data["error"] == "data_root_not_set" and data["fix"]
        assert not (tmp_path / "subscribed.jsonl").exists()  # MQTTX never started

    def test_packets_are_in_mqtt_log_and_shutdown_aborts(self, rig, body):
        rig.web.post("/api/start", json=body)
        rig.script(f"topic: rms/dev/ac/{CLIENT}/status, qos: 0", '{"51":{}}', "")
        rig.wait_for("log", topic=f"rms/dev/ac/{CLIENT}/status")
        [folder] = sessions(rig.root, "RMS")
        assert '{"51":{}}' in (folder / "mqtt.log").read_text(encoding="utf-8")
        rig.parts["session"].shutdown("window closed")
        doc = json.loads((folder / "session.json").read_text("utf-8"))
        assert (doc["status"], doc["summary"]["reason"]) == ("aborted", "window closed")

    def test_mqtt_log_not_growing_is_logging_failed(self, rig, body, monkeypatch):
        monkeypatch.setenv("FAKE_MQTTX_WRITE", "no")
        monkeypatch.setattr(mqtt_session, "LOG_CHECK_EVERY", 2)
        rig.web.post("/api/start", json=body)
        for _ in range(4):
            rig.script(f"topic: rms/dev/ac/{CLIENT}/status, qos: 0", '{"51":{}}', "")
        message = rig.wait_for("error")
        assert message["line"].startswith("LOGGING FAILED: mqtt.log")
        assert (
            rig.web.get("/api/status")
            .get_json()["log_error"]
            .startswith("LOGGING FAILED")
        )
        [folder] = sessions(rig.root, "RMS")
        rig.web.post("/api/stop", json={})
        assert (
            json.loads((folder / "session.json").read_text("utf-8"))["status"]
            == "failed"
        )

    def test_an_unexpected_exit_restarts_it(self, rig, body):
        rig.web.post("/api/start", json=body)
        rig.wait_for("log", subscribed=True)
        rig.script("EXIT")
        message = rig.wait_for("reconnecting")
        assert "code 3" in message["msg"]
        rig.wait_for("reconnected")
        rig.wait_for("log", subscribed=True)
        assert len(rig.subscribed()) == 2
        assert rig.web.get("/api/status").get_json()["active"]

    def test_quota_exceeded_stops_without_retrying(self, rig, body):
        """Bench 2026-12-18: the charger held the certificate's one connection, and
        the logger retried every 8 s for ever."""
        rig.web.post("/api/start", json=body)
        rig.wait_for("log", subscribed=True)
        rig.script(
            "× Error: Connection refused: Quota exceeded",
            "× Connection closed",
            "EXIT",
        )
        message = rig.wait_for("error", timeout=15)
        while "Not retrying" not in message["line"]:
            message = rig.wait_for("error")
        assert "Quota exceeded" in message["line"]
        assert "certificate" in message["line"]
        rig.wait_for("stopped")
        time.sleep(0.2)
        assert len(rig.subscribed()) == 1
        assert not rig.web.get("/api/status").get_json()["active"]
        [folder] = sessions(rig.root, "RMS")
        doc = json.loads((folder / "session.json").read_text("utf-8"))
        assert doc["status"] == "failed"

    def test_stop_during_the_reconnect_wait_stays_stopped(
        self, tmp_path, monkeypatch, body, data_root
    ):
        slow = Rig(tmp_path, monkeypatch, delay=30)
        slow.web.post("/api/start", json=body)
        slow.wait_for("log", subscribed=True)
        slow.script("EXIT")
        slow.wait_for("reconnecting")
        slow.web.post("/api/stop", json={})
        slow.wait_for("stopped")
        time.sleep(0.2)
        assert len(slow.subscribed()) == 1
        assert not slow.web.get("/api/status").get_json()["active"]


class TestPublish:
    TOPIC = f"rms/ser/ac/{CLIENT}/ctrl.req"

    def test_needs_a_session(self, rig):
        response = rig.web.post(
            "/api/mqtt/publish", json={"topic": self.TOPIC, "payload": "{}"}
        )
        assert response.status_code == 400
        assert "start a session first" in response.get_json()["error"]

    def test_sends_exact_payload_with_the_session_certificates(self, rig, body):
        rig.web.post("/api/start", json=body)
        payload = '{"cmd":"reboot","note":"a b \\"c\\" & | < >"}'
        response = rig.web.post(
            "/api/mqtt/publish", json={"topic": self.TOPIC, "payload": payload}
        )
        assert response.get_json() == {"ok": True}
        arguments = rig.published()[0]
        assert arguments[arguments.index("-t") + 1] == self.TOPIC
        assert f"--message={payload}" in arguments
        assert arguments[arguments.index("--key") + 1] == body["key_path"]
        assert rig.wait_for("published")["topic"] == self.TOPIC

    def test_payload_starting_with_a_dash_stays_a_payload(self, rig, body):
        rig.web.post("/api/start", json=body)
        rig.web.post(
            "/api/mqtt/publish",
            json={"topic": self.TOPIC, "payload": "--insecure"},
        )
        assert "--message=--insecure" in rig.published()[0]
        assert "--insecure" not in rig.published()[0]

    def test_topic_required(self, rig, body):
        rig.web.post("/api/start", json=body)
        response = rig.web.post("/api/mqtt/publish", json={"payload": "{}"})
        assert response.get_json()["error"] == "topic required"

    @pytest.mark.parametrize(
        "topic",
        [
            "rms/ser/ac/OTHER|B42F03987C79/ctrl.req",
            f"rms/dev/ac/{CLIENT}/ctrl.req",
            f"rms/ser/ac/{CLIENT}/#",
            f"rms/ser/ac/{CLIENT}/a/b",
            f'rms/ser/ac/{CLIENT}/x" & calc',
            f"rms/ser/ac/{CLIENT}/",
            "--insecure",
        ],
    )
    def test_only_this_charger_can_be_addressed(self, rig, body, topic):  # CR-01
        rig.web.post("/api/start", json=body)
        response = rig.web.post(
            "/api/mqtt/publish", json={"topic": topic, "payload": "{}"}
        )
        assert response.status_code == 400
        assert rig.published() == []

    def test_mqttx_exiting_0_after_a_refused_connection_is_a_failure(
        self, rig, body, monkeypatch
    ):
        monkeypatch.setenv("FAKE_MQTTX_PUB", "refused")
        rig.web.post("/api/start", json=body)
        response = rig.web.post(
            "/api/mqtt/publish", json={"topic": self.TOPIC, "payload": "{}"}
        )
        assert response.status_code == 500
        assert "Not authorized" in response.get_json()["error"]

    def test_timeout(self, rig, body, monkeypatch):
        monkeypatch.setenv("FAKE_MQTTX_PUB", "hang")
        monkeypatch.setattr(mqtt_session, "PUBLISH_TIMEOUT_SEC", 0.5)
        rig.web.post("/api/start", json=body)
        response = rig.web.post(
            "/api/mqtt/publish", json={"topic": self.TOPIC, "payload": "{}"}
        )
        assert response.status_code == 504

    def test_one_at_a_time(self, rig, body):  # CR-08
        rig.web.post("/api/start", json=body)
        lock = rig.parts["session"]._publish_lock
        lock.acquire()
        try:
            response = rig.web.post(
                "/api/mqtt/publish", json={"topic": self.TOPIC, "payload": "{}"}
            )
        finally:
            lock.release()
        assert response.status_code == 429

    def test_too_long_for_a_command_line(self, rig, body):
        rig.web.post("/api/start", json=body)
        response = rig.web.post(
            "/api/mqtt/publish", json={"topic": self.TOPIC, "payload": "x" * 30_001}
        )
        assert response.status_code == 400
        assert rig.published() == []
