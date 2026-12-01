"""The test sequences, with a scripted charger behind a stand-in session."""

import json
import threading
import time

import pytest

from automation.runner import ConnectionVerification, FirmwareBrownout
from config_store import DEFAULT_AUTOMATION_CONFIG
from mqtt_session import Hub, SessionError

CLIENT = "S1|B42F03987C79"


def dev(msg_type):
    return f"rms/dev/ac/{CLIENT}/{msg_type}"


class Charger:
    """Answers published messages the way a test wants, on another thread."""

    def __init__(self):
        self.sequence = None
        self.published = []
        self.fail_publish = None
        self.on_publish = {}
        self.version = "1.0.0"

    def config(self):
        return {"client_id": CLIENT, "serial": "S1", "mac": "B42F03987C79"}

    def publish(self, topic, payload, wait=False):
        if self.fail_publish:
            raise SessionError(self.fail_publish)
        msg_type = topic.rsplit("/", 1)[-1]
        self.published.append((msg_type, payload))
        reaction = self.on_publish.get(msg_type)
        if reaction:
            threading.Thread(target=reaction, args=(payload,), daemon=True).start()

    def send(self, msg_type, payload=None):
        self.sequence.on_packet(dev(msg_type), json.dumps(payload or {}))

    def sysinfo(self):
        self.send("sysinfo.conf", {"53": {"1": {"1": "S1", "2": self.version}}})


def config(**changes):
    timeouts = {
        name: 0.3
        for name in (
            "online_timeout_sec",
            "ctrl_conf_timeout_sec",
            "auth_timeout_sec",
            "sysinfo_timeout_sec",
            "settings_timeout_sec",
            "status_timeout_sec",
            "fw_confirm_timeout_sec",
            "fw_online_timeout_sec",
        )
    }
    return {
        **DEFAULT_AUTOMATION_CONFIG,
        **timeouts,
        "status_packet_count": 3,
        "status_interval_expected_sec": 0.05,
        "status_interval_tolerance_pct": 100,
        **changes,
    }


def field_map():
    return {"53.1.2": {"name": "Firmware Version", "unit": ""}}


def good_reboot(charger):
    def react(payload):
        charger.send("ctrl.conf")
        charger.send("auth.req", {"SN": "S1"})
        charger.sysinfo()
        charger.send("cfg.conf", {"52": {"1": {"2": 1}}})
        for _ in range(3):
            charger.send("status", {"51": {"1": {"1": 230}}})
            time.sleep(0.05)

    charger.on_publish["ctrl.req"] = react


def verification(charger, **changes):
    sequence = ConnectionVerification(charger, Hub(), field_map, config(**changes))
    charger.sequence = sequence
    return sequence


def online_soon(charger, msg_type="status"):
    threading.Timer(0.02, lambda: charger.send(msg_type)).start()


def finish(sequence):
    sequence.start()
    sequence.join(20)
    assert not sequence.running
    return sequence.snapshot()


class TestConnectionVerification:
    def test_a_clean_run_passes(self):
        charger = Charger()
        good_reboot(charger)
        sequence = verification(charger)
        online_soon(charger, "auth.req")
        state = finish(sequence)
        assert state["status"] == "PASS" and state["verdict"] == "PASS"
        assert [step["state"] for step in state["steps"]] == ["done"] * 7
        [(msg_type, payload)] = charger.published
        reboot = json.loads(payload)
        assert msg_type == "ctrl.req" and reboot["type"] == 2 and reboot["sender_id"]
        assert set(reboot) == {"sender_id", "type"}
        report = sequence.report(0)
        assert all(report["results"].values())
        assert report["fw_version"] == "1.0.0"
        assert report["packets"]["sysinfo"]["flat"]["53.1.2"] == "1.0.0"
        assert len(report["status_packets"]) == 3
        assert report["status_packets"][0]["interval_ms"] is None
        assert report["status_packets"][1]["interval_ms"] >= 0
        assert report["charger_id"] == CLIENT
        assert report["field_map"]["53.1.2"]["name"] == "Firmware Version"
        assert any("ctrl.conf" not in e["topic"] or e for e in report["mqtt_log"])

    def test_a_running_charger_counts_as_online_from_any_packet(self):
        charger = Charger()
        good_reboot(charger)
        sequence = verification(charger)
        online_soon(charger, "heartbeat")
        assert finish(sequence)["verdict"] == "PASS"

    def test_a_missing_ctrl_conf_does_not_fail_the_run(self):
        charger = Charger()

        def react(payload):
            charger.send("auth.req")
            charger.sysinfo()
            charger.send("cfg.conf")
            for _ in range(3):
                charger.send("status")
                time.sleep(0.05)

        charger.on_publish["ctrl.req"] = react
        sequence = verification(charger)
        online_soon(charger)
        state = finish(sequence)
        assert state["verdict"] == "PASS"
        assert state["steps"][2]["state"] == "failed"
        assert not sequence.report(0)["results"]["ctrlConf"]
        assert sequence.report(0)["failures"]

    @pytest.mark.parametrize(
        "missing,key,step",
        [
            ("auth.req", "auth", 3),
            ("sysinfo.conf", "sysinfo", 4),
            ("cfg.conf", "settings", 5),
        ],
    )
    def test_a_missing_packet_fails_and_the_rest_still_checked(
        self, missing, key, step
    ):
        charger = Charger()

        def react(payload):
            charger.send("ctrl.conf")
            for name in ("auth.req", "sysinfo.conf", "cfg.conf"):
                if name != missing:
                    charger.send(name)
            # Long enough to still be reporting once the missing packet's wait is over.
            while sequence.running:
                charger.send("status")
                time.sleep(0.05)

        charger.on_publish["ctrl.req"] = react
        sequence = verification(charger)
        online_soon(charger)
        state = finish(sequence)
        assert state["verdict"] == "FAIL"
        assert state["steps"][step]["state"] == "failed"
        report = sequence.report(0)
        assert not report["results"][key]
        assert report["results"]["fiveStatus"]

    def test_a_refused_reboot_is_recorded(self):
        charger = Charger()

        def react(payload):
            sender = json.loads(payload)["sender_id"]
            charger.send("ctrl.conf", {"sender_id": sender, "result": 4})

        charger.on_publish["ctrl.req"] = react
        sequence = verification(charger)
        online_soon(charger)
        state = finish(sequence)
        assert state["steps"][2]["state"] == "failed"
        report = sequence.report(0)
        assert not report["results"]["ctrlConf"]
        assert "ctrl.conf result 4: Unsupported" in report["failures"]

    def test_an_answer_to_someone_elses_command_is_ignored(self):
        charger = Charger()

        def react(payload):
            charger.send("ctrl.conf", {"sender_id": "another-tool", "result": 0})

        charger.on_publish["ctrl.req"] = react
        sequence = verification(charger)
        online_soon(charger)
        finish(sequence)
        assert not sequence.report(0)["results"]["ctrlConf"]
        assert "No ctrl.conf: the reboot was not confirmed" in (
            sequence.report(0)["failures"]
        )

    def test_a_status_from_before_the_reboot_is_not_counted(self):
        charger = Charger()

        def react(payload):
            sender = json.loads(payload)["sender_id"]
            # The last report before going down, then the gap of the reboot itself.
            charger.send("status", {"51": {"1": {"1": 1}}})
            charger.send("ctrl.conf", {"sender_id": sender, "result": 0})
            time.sleep(0.2)
            charger.send("auth.req")
            charger.sysinfo()
            charger.send("cfg.conf")
            for _ in range(3):
                charger.send("status", {"51": {"1": {"1": 230}}})
                time.sleep(0.05)

        charger.on_publish["ctrl.req"] = react
        sequence = verification(charger)
        online_soon(charger)
        assert finish(sequence)["verdict"] == "PASS"
        flats = [packet["flat"] for packet in sequence.report(0)["status_packets"]]
        assert all(flat["51.1.1"] == 230 for flat in flats)

    def test_an_auth_packet_before_the_reboot_does_not_start_the_count(self):
        charger = Charger()
        good_reboot(charger)
        sequence = verification(charger)
        online_soon(charger, "auth.req")
        threading.Timer(
            0.01, lambda: charger.send("status", {"51": {"1": {"1": 1}}})
        ).start()
        assert finish(sequence)["verdict"] == "PASS"

    def test_too_few_status_packets(self):
        charger = Charger()

        def react(payload):
            charger.send("ctrl.conf")
            charger.send("auth.req")
            charger.send("sysinfo.conf")
            charger.send("cfg.conf")
            charger.send("status")

        charger.on_publish["ctrl.req"] = react
        sequence = verification(charger)
        online_soon(charger)
        assert finish(sequence)["verdict"] == "FAIL"
        report = sequence.report(0)
        assert report["results"]["status"] and not report["results"]["fiveStatus"]
        assert any("Only 1 of 3" in failure for failure in report["failures"])

    def test_status_interval_outside_the_tolerance(self):
        charger = Charger()
        good_reboot(charger)
        sequence = verification(
            charger,
            status_interval_expected_sec=5,
            status_interval_tolerance_pct=10,
        )
        online_soon(charger)
        assert finish(sequence)["verdict"] == "FAIL"
        assert any("outside" in failure for failure in sequence.report(0)["failures"])

    def test_a_reboot_that_cannot_be_sent(self):
        charger = Charger()
        sequence = verification(charger)
        charger.fail_publish = "mqttx pub failed: refused"
        online_soon(charger)
        state = finish(sequence)
        assert state["verdict"] == "FAIL"
        assert not sequence.report(0)["results"]["rebootSent"]
        assert "refused" in sequence.report(0)["failures"][0]

    def test_every_run_is_recorded_separately(self):
        charger = Charger()
        good_reboot(charger)

        sequence = verification(charger, test_run_count=2, online_timeout_sec=5)
        original = sequence._one_run

        def run_with_online(number, total):
            online_soon(charger)
            return original(number, total)

        sequence._one_run = run_with_online
        state = finish(sequence)
        assert state["verdict"] == "PASS"
        assert state["report_count"] == 2
        assert sequence.report(0)["run_number"] == 1
        assert sequence.report(1)["run_number"] == 2
        assert sequence.report(2) is None
        assert sequence.report(-1) is None

    def test_a_failed_run_fails_the_whole_verdict(self):
        charger = Charger()
        calls = []

        def react(payload):
            calls.append(1)
            if len(calls) == 1:
                good_reboot_steps(charger)

        def good_reboot_steps(target):
            target.send("ctrl.conf")
            target.send("auth.req")
            target.send("sysinfo.conf")
            target.send("cfg.conf")
            for _ in range(3):
                target.send("status")
                time.sleep(0.05)

        charger.on_publish["ctrl.req"] = react
        sequence = verification(charger, test_run_count=2, online_timeout_sec=5)
        original = sequence._one_run

        def run_with_online(number, total):
            online_soon(charger)
            return original(number, total)

        sequence._one_run = run_with_online
        state = finish(sequence)
        assert state["verdict"] == "FAIL"
        assert sequence.report(0)["verdict"] == "PASS"
        assert sequence.report(1)["verdict"] == "FAIL"

    def wait_for_prompt(self, sequence):
        end = time.monotonic() + 5
        while time.monotonic() < end:
            if sequence.snapshot()["prompt"]:
                return
            time.sleep(0.01)
        raise AssertionError("The offline prompt never appeared")

    def test_offline_prompt_abort_ends_everything(self):
        charger = Charger()
        sequence = verification(charger, test_run_count=3)
        sequence.start()
        self.wait_for_prompt(sequence)
        assert sequence.respond("abort")
        sequence.join(5)
        state = sequence.snapshot()
        assert state["verdict"] == "FAIL"
        assert state["summary"][0] == "Cancelled by the user"
        assert state["report_count"] == 0
        assert charger.published == []

    def test_offline_prompt_wait_gives_it_longer(self):
        charger = Charger()
        good_reboot(charger)
        sequence = verification(charger)
        sequence.start()
        self.wait_for_prompt(sequence)
        sequence.respond("wait")
        charger.send("auth.req")
        sequence.join(10)
        assert sequence.snapshot()["verdict"] == "PASS"

    def test_a_charger_appearing_during_the_prompt_continues_the_run(self):
        charger = Charger()
        good_reboot(charger)
        sequence = verification(charger)
        sequence.start()
        self.wait_for_prompt(sequence)
        charger.send("status")
        sequence.join(10)
        assert sequence.snapshot()["verdict"] == "PASS"

    def test_unanswered_prompt_fails_the_run(self, monkeypatch):
        monkeypatch.setattr("automation.runner.OFFLINE_PROMPT_SEC", 0.1)
        charger = Charger()
        sequence = verification(charger)
        state = finish(sequence)
        assert state["verdict"] == "FAIL"
        assert state["steps"][0]["state"] == "failed"
        assert not sequence.report(0)["results"]["online"]
        assert charger.published == []

    def test_respond_with_no_prompt(self):
        assert not verification(Charger()).respond("wait")

    def test_cancel(self):
        charger = Charger()
        sequence = verification(charger, online_timeout_sec=30)
        sequence.start()
        time.sleep(0.05)
        sequence.cancel()
        sequence.join(5)
        assert not sequence.running
        assert sequence.snapshot()["verdict"] == "FAIL"

    def test_state_stays_small_however_long_the_run(self):
        charger = Charger()
        good_reboot(charger)
        sequence = verification(charger)
        online_soon(charger)
        finish(sequence)
        assert "reports" not in sequence.snapshot()


FIRMWARE = [
    {"url": "https://x/a.bin", "expectedVersion": "2.0.0"},
    {"url": "https://x/b.bin", "expectedVersion": "3.0.0"},
]


def brownout(charger, firmware=FIRMWARE, cycles=1, **changes):
    plan = {"firmware_list": firmware, "cycle_count": cycles}
    sequence = FirmwareBrownout(charger, Hub(), field_map, config(**changes), plan)
    charger.sequence = sequence
    return sequence


def good_updates(charger, wrong=(), prefix=""):
    charger.on_publish["sysinfo.req"] = lambda payload: charger.sysinfo()
    versions = {item["url"]: item["expectedVersion"] for item in FIRMWARE}

    def react(payload):
        body = json.loads(payload)
        requested = versions.get(body["param"][0], "2.0.0")
        charger.send("ctrl.conf", {"sender_id": body["sender_id"], "result": 0})
        charger.version = prefix + ("9.9.9" if requested in wrong else requested)
        charger.send("auth.req")

    charger.on_publish["ctrl.req"] = react


class TestFirmwareBrownout:
    def test_the_version_prefix_real_chargers_report_still_matches(self):
        charger = Charger()
        good_updates(charger, prefix="V")
        report = finish(brownout(charger))["report"]
        assert report["overall_result"] == "PASS"
        assert report["history"][0]["actual"] == "V2.0.0"

    def test_the_installed_version_is_found_despite_the_prefix(self):
        charger = Charger()
        charger.version = "V2.0.0"
        good_updates(charger, prefix="V")
        report = finish(brownout(charger))["report"]
        assert report["start_fw_idx"] == 1

    def test_a_refused_firmware_is_retried_then_failed(self):
        charger = Charger()
        charger.on_publish["sysinfo.req"] = lambda payload: charger.sysinfo()

        def react(payload):
            sender = json.loads(payload)["sender_id"]
            charger.send("ctrl.conf", {"sender_id": sender, "result": 3})

        charger.on_publish["ctrl.req"] = react
        state = finish(brownout(charger, firmware=FIRMWARE[:1], fw_retries=1))
        assert state["status"] == "FAIL"
        assert state["report"]["history"][0]["retries"] == 1
        assert any("refused it: Failed" in event["msg"] for event in state["events"])
        sent = [json.loads(p) for t, p in charger.published if t == "ctrl.req"]
        assert len(sent) == 2 and sent[0]["sender_id"] != sent[1]["sender_id"]

    def test_status_while_downloading_does_not_count_as_returned(self):
        charger = Charger()
        charger.on_publish["sysinfo.req"] = lambda payload: charger.sysinfo()

        def react(payload):
            sender = json.loads(payload)["sender_id"]
            charger.send("ctrl.conf", {"sender_id": sender, "result": 0})
            charger.send("status")

        charger.on_publish["ctrl.req"] = react
        state = finish(brownout(charger, firmware=FIRMWARE[:1], fw_retries=0))
        assert any("Not back online" in event["msg"] for event in state["events"])

    def test_every_firmware_is_installed_and_verified(self):
        charger = Charger()
        good_updates(charger)
        sequence = brownout(charger, cycles=2)
        state = finish(sequence)
        assert state["status"] == "PASS"
        report = state["report"]
        assert report["overall_result"] == "PASS"
        assert report["initial_version"] == "1.0.0"
        assert [entry["expected"] for entry in report["history"]] == [
            "2.0.0",
            "3.0.0",
            "2.0.0",
            "3.0.0",
        ]
        assert all(entry["result"] == "PASS" for entry in report["history"])
        sent = [json.loads(p) for t, p in charger.published if t == "ctrl.req"]
        assert sent[0]["type"] == 5 and sent[0]["param"] == ["https://x/a.bin"]
        assert len({message["sender_id"] for message in sent}) == 4

    def test_starts_after_the_version_already_installed(self):
        charger = Charger()
        charger.version = "2.0.0"
        good_updates(charger)
        sequence = brownout(charger)
        report = finish(sequence)["report"]
        assert report["start_fw_idx"] == 1
        assert [entry["expected"] for entry in report["history"]] == ["3.0.0", "2.0.0"]

    def test_wrong_version_is_retried_then_failed(self):
        charger = Charger()
        good_updates(charger, wrong=("2.0.0",))
        sequence = brownout(charger, fw_retries=1)
        state = finish(sequence)
        assert state["status"] == "FAIL"
        first = state["report"]["history"][0]
        assert first["result"] == "FAIL" and first["retries"] == 1
        assert first["actual"] == "9.9.9"
        # It carries on with the next firmware after a failure.
        assert state["report"]["history"][1]["result"] == "PASS"
        attempts = [p for t, p in charger.published if t == "ctrl.req"]
        assert len(attempts) == 3

    def test_a_retry_can_succeed(self):
        charger = Charger()
        good_updates(charger)
        original = charger.on_publish["ctrl.req"]
        calls = []

        def flaky(payload):
            calls.append(payload)
            if len(calls) > 1:
                original(payload)

        charger.on_publish["ctrl.req"] = flaky
        sequence = brownout(charger, firmware=FIRMWARE[:1], fw_retries=1)
        state = finish(sequence)
        assert state["status"] == "PASS"
        assert state["report"]["history"][0]["retries"] == 1

    def test_no_answer_and_no_return_fails(self):
        charger = Charger()
        charger.on_publish["sysinfo.req"] = lambda payload: charger.sysinfo()
        sequence = brownout(charger, firmware=FIRMWARE[:1], fw_retries=0)
        state = finish(sequence)
        assert state["status"] == "FAIL"
        assert any("may be downloading" in event["msg"] for event in state["events"])
        assert any("Not back online" in event["msg"] for event in state["events"])

    def test_no_answer_is_not_a_failure_if_the_charger_returns_updated(self):
        charger = Charger()
        charger.on_publish["sysinfo.req"] = lambda payload: charger.sysinfo()

        def react(payload):
            time.sleep(0.4)  # Longer than the wait for ctrl.conf.
            charger.version = "2.0.0"
            charger.send("auth.req")

        charger.on_publish["ctrl.req"] = react
        sequence = brownout(
            charger, firmware=FIRMWARE[:1], fw_retries=0, fw_online_timeout_sec=2
        )
        assert finish(sequence)["status"] == "PASS"

    def test_special_characters_in_a_url_keep_the_payload_valid(self):
        charger = Charger()
        good_updates(charger)
        firmware = [{"url": 'https://x/a"b\\c.bin', "expectedVersion": "2.0.0"}]
        finish(brownout(charger, firmware=firmware))
        sent = next(p for t, p in charger.published if t == "ctrl.req")
        assert json.loads(sent)["param"] == ['https://x/a"b\\c.bin']

    def test_stop(self):
        charger = Charger()
        sequence = brownout(charger, sysinfo_timeout_sec=30)
        sequence.start()
        time.sleep(0.05)
        sequence.cancel()
        sequence.join(5)
        state = sequence.snapshot()
        assert state["status"] == "STOPPED"
        assert state["report"]["overall_result"] == "STOPPED"
