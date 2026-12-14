"""The test sequences. They run here rather than in the page, because browsers slow down
timers in background tabs and an overnight run mustn't depend on a tab staying open."""

from __future__ import annotations

import json
import logging
import threading
import time
import uuid
from datetime import datetime

from rootline_common import timeutil

from decoder.enums import CTRL_RESULT
from decoder.field_map import FIRMWARE_VERSION_KEY
from decoder.packet_decoder import flatten_obj
from decoder.protocol import parse_topic
from mqtt_session import SessionError

LOGGER = logging.getLogger("rms")

OFFLINE_PROMPT_SEC = 60
MAX_MQTT_LOG = 2000
MAX_SCREEN_LOG = 300
SYSINFO_REQUEST_EVERY_SEC = 30
HARD_RESET = 2  # The "type" of a ctrl.req
FTP_SOFTWARE_UPDATE = 5
BOOT_PACKETS = ("auth.req", "boot.req")
STEPS = (
    ("Wait for Online", "Waiting for AUTH"),
    ("Send Reboot", "ctrl.req → Remote Reboot"),
    ("Wait CTRL.CONF", "Confirming reboot"),
    ("Wait AUTH", "auth.req from device"),
    ("Wait SYSINFO", "sysinfo.conf"),
    ("Wait SETTINGS", "cfg.conf"),
    ("Collect STATUS", "N × status packets"),
)
_STEP_STATE = ("WAIT_ONLINE", "SEND_REBOOT", "WAIT_CTRL", "WAIT_AUTH", "WAIT_SYSINFO")
_STEP_STATE += ("WAIT_SETTINGS", "COLLECT_STATUS")


def _iso() -> str:
    """Stored in reports and events: ISO 8601 with the UTC offset [A3-005]."""
    return timeutil.iso(timeutil.now())


def _clock() -> str:
    return datetime.now().strftime("%H:%M:%S")  # display-only


def _parse(payload: str):
    try:
        return json.loads(payload)
    except ValueError:
        return None


def _result_code(entry: dict) -> int | None:
    """The result in a ctrl.conf. One with no result counts as accepted, as the original
    tool treated it. Anything unreadable is None, which counts as refused."""
    body = _parse(entry["payload"])
    if not isinstance(body, dict):
        return 0
    value = body.get("result", body.get("Result", 0))
    if isinstance(value, bool):
        return None
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def _result_text(code: int | None) -> str:
    return CTRL_RESULT.get(code, f"Unknown ({code})")


def _same_version(first, second) -> bool:
    """Chargers report V35.43.0.16, and a version is often entered as 35.43.0.16."""

    def normal(version) -> str:
        return str(version or "").strip().lstrip("Vv").strip().lower()

    return bool(normal(first)) and normal(first) == normal(second)


class _Stopped(Exception):
    """The user cancelled."""


class _Sequence:
    """What both sequences share: a thread, a packet inbox and a way to wait on it."""

    def __init__(self, session, hub, field_map_source, config):
        self._session = session
        self._hub = hub
        self._field_map_source = field_map_source
        self._config = config
        self._lock = threading.Condition()
        self._cancelled = False
        self._seen: dict[str, dict] = {}
        self._mqtt_log: list[dict] = []
        self._sender_id: str | None = None
        self._thread = threading.Thread(target=self._guarded, daemon=True)
        self.running = False

    def start(self) -> None:
        self.running = True
        self._thread.start()

    def join(self, timeout=None) -> None:
        self._thread.join(timeout)

    def cancel(self) -> None:
        with self._lock:
            self._cancelled = True
            self._lock.notify_all()

    def _guarded(self) -> None:
        try:
            self._run()
        except Exception:
            LOGGER.exception("Automation failed")
            self._crashed()
        finally:
            with self._lock:
                self.state["finished_at"] = time.time()
            self.running = False
            self._publish_state()

    def _crashed(self) -> None:
        raise NotImplementedError

    def _run(self) -> None:
        raise NotImplementedError

    def _publish_state(self) -> None:
        raise NotImplementedError

    def on_packet(self, topic: str, payload: str) -> None:
        info = parse_topic(topic)
        entry = {
            "ts": _iso(),
            "at": time.monotonic(),
            "payload": payload,
            "topic": topic,
            "source": info.source,
        }
        with self._lock:
            self._mqtt_log.append(
                {
                    "ts": entry["ts"],
                    "direction": info.direction or "Unknown",
                    "topic": topic,
                    "payload": payload,
                }
            )
            del self._mqtt_log[:-MAX_MQTT_LOG]
            if info.msg_type != "ctrl.conf" or self._answers_us(payload):
                self._seen.setdefault(info.msg_type, entry)
            if info.source == "dev":
                self._seen.setdefault("__device__", entry)
            self._accept(info.msg_type, entry)
            self._lock.notify_all()

    def _answers_us(self, payload: str) -> bool:
        """False for a ctrl.conf answering someone else's command."""
        body = _parse(payload)
        answered = body.get("sender_id") if isinstance(body, dict) else None
        return not answered or answered == self._sender_id

    def _accept(self, msg_type: str, entry: dict) -> None:
        """Called with the lock held, for sequences that keep more than the first."""

    def _forget(self, *types: str) -> None:
        with self._lock:
            for name in types or list(self._seen):
                self._seen.pop(name, None)

    def _wait(self, types: tuple[str, ...], timeout: float) -> dict | None:
        """The first packet of any of these types, or None after the timeout."""
        end = time.monotonic() + timeout
        with self._lock:
            while True:
                if self._cancelled:
                    raise _Stopped
                for name in types:
                    if name in self._seen:
                        return self._seen[name]
                left = end - time.monotonic()
                if left <= 0:
                    return None
                self._lock.wait(left)

    def _pause(self, seconds: float) -> None:
        with self._lock:
            end = time.monotonic() + seconds
            while not self._cancelled:
                left = end - time.monotonic()
                if left <= 0:
                    return
                self._lock.wait(left)
        raise _Stopped

    def _topic(self, msg_type: str) -> str:
        return f"rms/ser/ac/{self._session.config().get('client_id', '')}/{msg_type}"

    def _send(self, msg_type: str, payload: str) -> str | None:
        """Returns the reason it failed, or None."""
        try:
            self._session.publish(self._topic(msg_type), payload, wait=True)
        except SessionError as error:
            return str(error)
        return None

    def _send_control(self, command: int, param: list | None = None) -> str | None:
        """Sends a ctrl.req. Ready for the answer first, because ctrl.conf can arrive
        before mqttx pub has exited."""
        body = {"sender_id": str(uuid.uuid4()), "type": command}
        if param:
            body["param"] = param
        with self._lock:
            self._sender_id = body["sender_id"]
            self._seen.pop("ctrl.conf", None)
        return self._send("ctrl.req", json.dumps(body, separators=(",", ":")))


class ConnectionVerification(_Sequence):
    """Reboots the charger and checks it comes back and reports as it should."""

    def __init__(self, session, hub, field_map_source, config):
        super().__init__(session, hub, field_map_source, config)
        self.state = {
            "kind": "verification",
            "status": "RUNNING",
            "run": 0,
            "total_runs": int(config["test_run_count"]),
            "step": 0,
            "steps": [],
            "log": [],
            "prompt": None,
            "verdict": None,
            "summary": [],
            "report_count": 0,
            "started_at": time.time(),
        }
        # Kept apart from the state: they are large, and it goes out on every line.
        self.reports: list[dict] = []
        self._reset_steps()
        self._choice: str | None = None
        self._status_times: list[dict] = []
        self._collecting = False

    def _reset_steps(self) -> None:
        self.state["steps"] = [
            {"label": label, "sub": sub, "state": "pending", "elapsed": None}
            for label, sub in STEPS
        ]
        self.state["steps"][6][
            "sub"
        ] = f"{self._config['status_packet_count']} × status packets"

    def _publish_state(self) -> None:
        self._hub.broadcast({"type": "automation", "state": self.snapshot()})

    def snapshot(self) -> dict:
        with self._lock:
            state = json.loads(json.dumps(self.state))
        state["log"] = state["log"][-MAX_SCREEN_LOG:]
        state["running"] = self.running
        return state

    def report(self, index: int) -> dict | None:
        with self._lock:
            return self.reports[index] if 0 <= index < len(self.reports) else None

    def respond(self, choice: str) -> bool:
        with self._lock:
            if self.state["prompt"] is None:
                return False
            self._choice = choice
            self._lock.notify_all()
        return True

    def _accept(self, msg_type: str, entry: dict) -> None:
        # Only from the reboot on: a status sent before the charger went down would make
        # the reboot's gap look like a bad interval.
        if msg_type in BOOT_PACKETS and self._sender_id:
            self._collecting = True
        if msg_type == "status" and self._collecting:
            self._status_times.append(entry)

    # Reporting

    def _log(self, message: str, cls: str = "", state: str | None = None) -> None:
        step = self.state["step"]
        label = state or (_STEP_STATE[step - 1] if step else "START")
        with self._lock:
            self.state["log"].append(
                {"ts": _clock(), "state": label, "msg": message, "cls": cls}
            )
            self._timeline.append(
                {"ts": _iso(), "state": label, "event": message, "cls": cls}
            )
            del self.state["log"][:-1000]
        self._publish_state()

    def _enter(self, number: int) -> float:
        with self._lock:
            self.state["step"] = number
            self.state["steps"][number - 1]["state"] = "active"
        self._publish_state()
        return time.monotonic()

    def _finish(self, number: int, began: float, ok: bool) -> bool:
        with self._lock:
            step = self.state["steps"][number - 1]
            step["state"] = "done" if ok else "failed"
            step["elapsed"] = round(time.monotonic() - began, 1)
        self._publish_state()
        return ok

    def _crashed(self) -> None:
        with self._lock:
            self.state["status"] = "FAIL"
            self.state["verdict"] = "FAIL"
            self.state["summary"].append("The automation stopped on an internal error")

    # The sequence

    def _run(self) -> None:
        total = self.state["total_runs"]
        verdicts = []
        try:
            for number in range(1, total + 1):
                verdicts.append(self._one_run(number, total))
        except _Stopped:
            with self._lock:
                self.state["status"] = "FAIL"
                self.state["verdict"] = "FAIL"
                self.state["summary"].insert(0, "Cancelled by the user")
            return
        passed = all(verdicts)
        with self._lock:
            self.state["status"] = "PASS" if passed else "FAIL"
            self.state["verdict"] = "PASS" if passed else "FAIL"

    def _one_run(self, number: int, total: int) -> bool:
        config = self._config
        self._timeline: list[dict] = []
        self._status_times = []
        self._collecting = False
        with self._lock:
            self._mqtt_log = []
            self._seen = {}
            self._sender_id = None
            self.state["run"] = number
            self.state["step"] = 0
            self._reset_steps()
        started = _iso()
        results = dict.fromkeys(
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
            False,
        )
        failures: list[str] = []
        packets: dict = {}
        self._log(f"Run {number} of {total} started", state="START")

        began = self._enter(1)
        results["online"] = self._wait_online(config["online_timeout_sec"])
        self._finish(1, began, results["online"])
        if not results["online"]:
            failures.append("The charger did not come online")
            self._log("The charger did not come online", "fail")
            return self._complete(
                number, total, started, results, failures, packets, []
            )
        self._log("The charger is online", "pass")

        began = self._enter(2)
        self._forget()
        problem = self._send_control(HARD_RESET)
        results["rebootSent"] = problem is None
        self._finish(2, began, problem is None)
        if problem:
            failures.append(f"The reboot could not be sent: {problem}")
            self._log(failures[-1], "fail")
            return self._complete(
                number, total, started, results, failures, packets, []
            )
        self._log("Reboot sent", "pass")

        conf = self._expect(
            3, ("ctrl.conf",), config["ctrl_conf_timeout_sec"], "CTRL.CONF"
        )
        if conf is None:
            failures.append("No ctrl.conf: the reboot was not confirmed")
        else:
            code = _result_code(conf)
            results["ctrlConf"] = code == 0
            if code != 0:
                failures.append(f"ctrl.conf result {code}: {_result_text(code)}")
                self._log(failures[-1], "fail")
                with self._lock:
                    self.state["steps"][2]["state"] = "failed"

        for step, types, timeout, name, key in (
            (4, BOOT_PACKETS, "auth_timeout_sec", "AUTH", "auth"),
            (5, ("sysinfo.conf",), "sysinfo_timeout_sec", "SYSINFO", "sysinfo"),
            (6, ("cfg.conf",), "settings_timeout_sec", "SETTINGS", "settings"),
        ):
            entry = self._expect(step, types, config[timeout], name)
            results[key] = entry is not None
            if entry is None:
                failures.append(f"{name} did not arrive within {config[timeout]} s")
            else:
                packets[key] = {
                    "ts": entry["ts"],
                    "flat": flatten_obj(_parse(entry["payload"]) or {}),
                }

        status_packets = self._collect_status(results, failures)
        return self._complete(
            number, total, started, results, failures, packets, status_packets
        )

    def _wait_online(self, timeout: float) -> bool:
        # Any device packet proves it is online. The docs name only auth.req and
        # boot.req, but a charger that is already running sends neither until it's
        # rebooted, and the reboot only comes after this step.
        while True:
            if self._wait(("auth.req", "boot.req", "__device__"), timeout):
                return True
            with self._lock:
                self.state["prompt"] = {"seconds": OFFLINE_PROMPT_SEC}
                self._choice = None
            self._publish_state()
            self._log("Not online yet. Asking whether to wait longer", "warn")
            end = time.monotonic() + OFFLINE_PROMPT_SEC
            with self._lock:
                while self._choice is None and not self._cancelled:
                    if self._seen.get("__device__"):
                        self._choice = "wait"
                        break
                    left = end - time.monotonic()
                    if left <= 0:
                        break
                    self._lock.wait(left)
                choice = self._choice
                cancelled = self._cancelled
                self.state["prompt"] = None
            self._publish_state()
            if cancelled or choice == "abort":
                raise _Stopped
            if (
                choice != "wait"
            ):  # nobody answered: this run fails, and the next may pass
                return False

    def _expect(self, step, types, timeout, name) -> dict | None:
        began = self._enter(step)
        entry = self._wait(types, timeout)
        self._finish(step, began, entry is not None)
        if entry:
            self._log(f"{name} received", "pass")
        else:
            self._log(f"{name} did not arrive within {timeout} s", "fail")
        return entry

    def _collect_status(self, results, failures) -> list[dict]:
        config = self._config
        target = int(config["status_packet_count"])
        expected = float(config["status_interval_expected_sec"])
        tolerance = expected * float(config["status_interval_tolerance_pct"]) / 100
        began = self._enter(7)
        with self._lock:
            self._collecting = True  # In case the boot packet never came.
        count = 0
        while count < target:
            end = time.monotonic() + config["status_timeout_sec"]
            with self._lock:
                while len(self._status_times) <= count:
                    if self._cancelled:
                        raise _Stopped
                    left = end - time.monotonic()
                    if left <= 0:
                        break
                    self._lock.wait(left)
                arrived = len(self._status_times) > count
            if not arrived:
                failures.append(f"Only {count} of {target} status packets arrived")
                self._log(failures[-1], "fail")
                break
            count += 1
            self._log(f"Status packet {count} of {target}")

        status_packets = []
        intervals_ok = True
        previous = None
        with self._lock:
            collected = list(self._status_times[:target])
            self._collecting = False
        for entry in collected:
            interval_ms = None
            if previous is not None:
                interval_ms = round((entry["at"] - previous) * 1000)
                if abs(interval_ms / 1000 - expected) > tolerance:
                    intervals_ok = False
                    failures.append(
                        f"Status interval {interval_ms / 1000:.1f} s is outside "
                        f"{expected:g} s ±{config['status_interval_tolerance_pct']}%"
                    )
                    self._log(failures[-1], "fail")
            previous = entry["at"]
            status_packets.append(
                {
                    "ts": entry["ts"],
                    "flat": flatten_obj(_parse(entry["payload"]) or {}),
                    "interval_ms": interval_ms,
                }
            )
        results["status"] = bool(collected)
        results["fiveStatus"] = len(collected) >= target and intervals_ok
        self._finish(7, began, results["fiveStatus"])
        return status_packets

    def _complete(
        self, number, total, started, results, failures, packets, status_packets
    ) -> bool:
        passed = all(
            results[name]
            for name in (
                "online",
                "rebootSent",
                "auth",
                "sysinfo",
                "settings",
                "fiveStatus",
            )
        )
        config = self._config
        session = self._session.config()
        flat = (packets.get("sysinfo") or {}).get("flat", {})
        now = timeutil.now()
        with self._lock:
            mqtt_log = list(self._mqtt_log)
        report = {
            "charger_id": session.get("client_id", ""),
            "serial": session.get("serial", ""),
            "mac": session.get("mac", ""),
            "fw_version": str(flat.get(FIRMWARE_VERSION_KEY, "")),
            "sw_version": "",
            "test_date": now.strftime("%Y-%m-%d"),
            "test_time": f"{now:%H:%M:%S} {timeutil.utc_offset_tag(now)}",
            "run_number": number,
            "total_runs": total,
            "rms_version": "1.0",
            "start_ts": started,
            "status_packet_count_target": config["status_packet_count"],
            "status_interval_expected_sec": config["status_interval_expected_sec"],
            "status_interval_tolerance_pct": config["status_interval_tolerance_pct"],
            "results": results,
            "timeline": list(self._timeline),
            "mqtt_log": mqtt_log,
            "packets": packets,
            "status_packets": status_packets,
            "failures": failures,
            "field_map": self._field_map_source(),
            "verdict": "PASS" if passed else "FAIL",
        }
        word = "PASS" if passed else "FAIL"
        self._log(f"Run {number} of {total}: {word}", "pass" if passed else "fail")
        with self._lock:
            self.reports.append(report)
            self.state["report_count"] = len(self.reports)
            self.state["summary"].append(
                f"Run {number}: {word}"
                + (f" ({'; '.join(failures)})" if failures else "")
            )
        return passed


class FirmwareBrownout(_Sequence):
    """Installs each firmware in turn across N cycles and checks each version."""

    def __init__(self, session, hub, field_map_source, config, plan):
        super().__init__(session, hub, field_map_source, config)
        self._plan = plan
        self.state = {
            "kind": "brownout",
            "status": "RUNNING",
            "cycle": 0,
            "cycles": plan["cycle_count"],
            "fw_position": 0,
            "fw_total": len(plan["firmware_list"]),
            "text": "Starting",
            "events": [],
            "report": None,
        }
        self._history: list[dict] = []
        self._initial_version = ""
        self._start_index = 0
        self._started_iso = _iso()
        self._started_at = time.monotonic()

    def _publish_state(self) -> None:
        self._hub.broadcast({"type": "brownout", "state": self.snapshot()})

    def snapshot(self) -> dict:
        with self._lock:
            state = json.loads(json.dumps(self.state))
        state["running"] = self.running
        return state

    def _event(self, kind: str, message: str) -> None:
        with self._lock:
            self.state["events"].append({"ts": _iso(), "type": kind, "msg": message})
            self.state["text"] = message
        self._publish_state()

    def _crashed(self) -> None:
        self._event("lerror", "The automation stopped on an internal error")
        self._conclude("FAIL")

    def _read_version(self, timeout: float) -> str | None:
        """Asks for sysinfo.conf until one arrives, and reads its firmware version."""
        end = time.monotonic() + timeout
        while True:
            self._forget("sysinfo.conf")
            problem = self._send("sysinfo.req", "{}")
            if problem:
                self._event("lwarn", f"sysinfo.req could not be sent: {problem}")
            left = end - time.monotonic()
            if left <= 0:
                return None
            entry = self._wait(("sysinfo.conf",), min(left, SYSINFO_REQUEST_EVERY_SEC))
            if entry:
                flat = flatten_obj(_parse(entry["payload"]) or {})
                value = flat.get(FIRMWARE_VERSION_KEY)
                return None if value is None else str(value)

    def _run(self) -> None:
        firmware = self._plan["firmware_list"]
        self._event("linfo", "Starting firmware brownout test")
        timeout = float(self._config["sysinfo_timeout_sec"])
        try:
            self._initial_version = self._read_version(timeout) or ""
            if self._initial_version:
                self._event("linfo", f"The charger is on {self._initial_version}")
            else:
                self._event("lwarn", "Could not read the starting firmware version")
            # Start after the installed version, so nothing is flashed over itself.
            for index, item in enumerate(firmware):
                if _same_version(item["expectedVersion"], self._initial_version):
                    self._start_index = (index + 1) % len(firmware)
                    break
            order = firmware[self._start_index :] + firmware[: self._start_index]
            for cycle in range(1, self._plan["cycle_count"] + 1):
                with self._lock:
                    self.state["cycle"] = cycle
                for position, item in enumerate(order, 1):
                    with self._lock:
                        self.state["fw_position"] = position
                    self._install(cycle, firmware.index(item), item)
        except _Stopped:
            self._event("lwarn", "Stopped by the user")
            self._conclude("STOPPED")
            return
        passed = bool(self._history) and all(
            entry["result"] == "PASS" for entry in self._history
        )
        self._conclude("PASS" if passed else "FAIL")

    def _install(self, cycle: int, index: int, item: dict) -> None:
        retries = int(self._config["fw_retries"])
        for attempt in range(retries + 1):
            actual, reason = self._attempt(item)
            passed = _same_version(actual, item["expectedVersion"])
            if passed or attempt == retries:
                self._history.append(
                    {
                        "cycle": cycle,
                        "fwIdx": index,
                        "url": item["url"],
                        "expected": item["expectedVersion"],
                        "actual": actual or "",
                        "result": "PASS" if passed else "FAIL",
                        "retries": attempt,
                        "ts": _iso(),
                    }
                )
                kind = "lsuccess" if passed else "lerror"
                detail = "" if passed else f" ({reason})"
                self._event(
                    kind,
                    f"Cycle {cycle}: {item['expectedVersion']} "
                    f"{'verified' if passed else 'FAILED'}{detail}",
                )
                return
            self._event("lwarn", f"{reason}. Retry {attempt + 1} of {retries}")

    def _attempt(self, item: dict) -> tuple[str | None, str]:
        config = self._config
        self._forget(*BOOT_PACKETS, "sysinfo.conf")
        self._event("linfo", f"Sending firmware for {item['expectedVersion']}")
        problem = self._send_control(FTP_SOFTWARE_UPDATE, [item["url"]])
        if problem:
            return None, f"The firmware request could not be sent: {problem}"
        timeout = config["fw_confirm_timeout_sec"]
        conf = self._wait(("ctrl.conf",), timeout)
        if conf is None:
            self._event(
                "lwarn",
                f"No ctrl.conf within {timeout} s. The charger may be downloading, "
                "so still waiting for it to return",
            )
        else:
            code = _result_code(conf)
            if code != 0:
                return None, f"The charger refused it: {_result_text(code)}"
            self._event("linfo", "Accepted. Waiting for the charger to return")
        # A boot packet, not any packet: the charger keeps reporting while it downloads.
        if not self._wait(BOOT_PACKETS, config["fw_online_timeout_sec"]):
            return None, f"Not back online within {config['fw_online_timeout_sec']} s"
        actual = self._read_version(float(config["sysinfo_timeout_sec"]))
        if actual is None:
            return None, "No firmware version in sysinfo.conf"
        if not _same_version(actual, item["expectedVersion"]):
            return actual, f"Expected {item['expectedVersion']}, found {actual}"
        return actual, ""

    def _conclude(self, overall: str) -> None:
        report = {
            "automation_name": "Firmware Brownout",
            "overall_result": overall,
            "start_time": self._started_iso,
            "end_time": _iso(),
            "duration_sec": round(time.monotonic() - self._started_at),
            "cycle_count": self._plan["cycle_count"],
            "firmware_list": self._plan["firmware_list"],
            "initial_version": self._initial_version,
            "start_fw_idx": self._start_index,
            "history": self._history,
            "events": [],
        }
        with self._lock:
            report["events"] = list(self.state["events"])
            self.state["status"] = overall
            self.state["report"] = report


class AutomationManager:
    """Runs one sequence at a time and passes it the packets."""

    def __init__(self, session_source, hub, field_map_source):
        self._session_source = session_source
        self._hub = hub
        self._field_map_source = field_map_source
        self._lock = threading.Lock()
        self.verification: ConnectionVerification | None = None
        self.brownout: FirmwareBrownout | None = None

    def on_packet(self, topic: str, payload: str) -> None:
        for sequence in (self.verification, self.brownout):
            if sequence and sequence.running:
                sequence.on_packet(topic, payload)

    def _check_can_start(self) -> None:
        if not self._session_source().is_active():
            raise SessionError("No active session — start a session first")
        for sequence in (self.verification, self.brownout):
            if sequence and sequence.running:
                raise SessionError("An automation is already running", 409)

    def start_verification(self, config: dict) -> None:
        with self._lock:
            self._check_can_start()
            self.verification = ConnectionVerification(
                self._session_source(), self._hub, self._field_map_source, config
            )
            self.verification.start()

    def start_brownout(self, config: dict, plan: dict) -> None:
        with self._lock:
            self._check_can_start()
            self.brownout = FirmwareBrownout(
                self._session_source(), self._hub, self._field_map_source, config, plan
            )
            self.brownout.start()

    def stop_all(self) -> None:
        for sequence in (self.verification, self.brownout):
            if sequence and sequence.running:
                sequence.cancel()
