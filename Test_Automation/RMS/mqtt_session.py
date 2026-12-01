"""The MQTTX subprocess: starts it, reads it, restarts it, publishes through it."""

from __future__ import annotations

import json
import logging
import queue
import re
import shutil
import subprocess
import sys
import threading
from datetime import datetime
from pathlib import Path
from typing import Callable

LOGGER = logging.getLogger("rms")

# Long enough for a broker to drop an old connection, short enough to lose little data.
RECONNECT_DELAY_SEC = 8
PUBLISH_TIMEOUT_SEC = 10
STOP_WAIT_SEC = 5
MAX_PAYLOAD = 30_000  # a Windows command line can't hold much more than this
_REQUIRED = (
    "rms_url",
    "rms_port",
    "mac_address",
    "serial_number",
    "ca_path",
    "cert_path",
    "key_path",
    "log_file_path",
)
_HOST = re.compile(r"^[A-Za-z0-9][A-Za-z0-9.-]{0,252}$")
# Serial goes into MQTT topics, where / + # would change which charger is addressed.
_SERIAL = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$")
_MAC = re.compile(r"^[0-9A-F]{12}$")
_MSG_TYPE = re.compile(r"^[A-Za-z0-9._-]+$")
_ANSI = re.compile(r"\x1b\[[0-9;]*[A-Za-z]")
_PACKET_HEAD = re.compile(r"^topic: (\S+), qos: \d+")
_NPM_SHIM_SCRIPT = re.compile(r'"%dp0%\\([^"]+\.js)"')
_NOT_FOUND = "mqttx not found. Install it: npm install -g mqttx"


class SessionError(Exception):
    def __init__(self, message: str, status: int = 400):
        super().__init__(message)
        self.status = status


def now_ts() -> str:
    now = datetime.now()
    return now.strftime("%H:%M:%S.") + f"{now.microsecond // 1000:03d}"


def find_mqttx() -> list[str] | None:
    """The command that runs MQTTX, or None.

    npm installs a .cmd wrapper, and Windows runs a .cmd through cmd.exe even with
    shell=False. cmd.exe would read the | in a topic as a pipe and run the MAC address
    as a command, so the wrapper is skipped: Node runs MQTTX's script directly.
    """
    found = shutil.which("mqttx") or shutil.which("mqttx.cmd")
    if not found:
        return None
    path = Path(found)
    if path.suffix.lower() not in (".cmd", ".bat"):
        return [found]
    if path.suffix.lower() == ".cmd" and path.with_suffix(".exe").is_file():
        return [str(path.with_suffix(".exe"))]
    try:
        match = _NPM_SHIM_SCRIPT.search(
            path.read_text(encoding="utf-8", errors="ignore")
        )
    except OSError:
        return None
    if not match or not (path.parent / match.group(1)).is_file():
        return None
    bundled_node = path.parent / "node.exe"
    node = str(bundled_node) if bundled_node.is_file() else shutil.which("node")
    return [node, str(path.parent / match.group(1))] if node else None


def _creation_flags() -> dict:
    if sys.platform == "win32":
        return {"creationflags": subprocess.CREATE_NO_WINDOW}
    return {}


def validate_start(body: dict) -> dict:
    """The session config from a start request, or SessionError saying what's wrong."""
    missing = [k for k in _REQUIRED if not str(body.get(k, "")).strip()]
    if missing:
        raise SessionError(f"Missing fields: {', '.join(missing)}")
    try:
        port = int(str(body["rms_port"]).strip())
    except ValueError:
        port = 0
    if not 1 <= port <= 65535:
        raise SessionError("rms_port must be an integer 1-65535")
    host = str(body["rms_url"]).strip()
    if not _HOST.match(host):
        raise SessionError("rms_url must be a host name, without mqtts:// or a path")
    mac = re.sub(r"[:\-.]", "", str(body["mac_address"]).strip()).upper()
    if not _MAC.match(mac):
        raise SessionError("mac_address must be a 12-hex-character string")
    serial = str(body["serial_number"]).strip()
    if not _SERIAL.match(serial):
        raise SessionError(
            "serial_number can only have letters, digits, dots, dashes and underscores"
        )
    paths = {}
    for name in ("ca_path", "cert_path", "key_path"):
        paths[name] = str(body[name]).strip()
        if not Path(paths[name]).is_file():
            raise SessionError(f"{name}: no file at {paths[name]}")
    log_path = Path(str(body["log_file_path"]).strip())
    if log_path.is_dir() or not log_path.name or not log_path.is_absolute():
        raise SessionError("log_file_path must be the full path of a file")
    return {
        "client_id": f"{serial}|{mac}",
        "serial": serial,
        "mac": mac,
        "charger_type": "ac",
        "rms_url": host,
        "rms_port": port,
        **paths,
        "log_file_path": str(log_path),
    }


class Hub:
    """One queue per WebSocket client."""

    MAX_QUEUED = 5000

    def __init__(self):
        self._lock = threading.Lock()
        self._clients: list[queue.Queue] = []

    def add(self) -> queue.Queue:
        client: queue.Queue = queue.Queue(maxsize=self.MAX_QUEUED)
        with self._lock:
            self._clients.append(client)
        return client

    def remove(self, client: queue.Queue) -> None:
        with self._lock:
            if client in self._clients:
                self._clients.remove(client)

    def broadcast(self, message: dict) -> None:
        with self._lock:
            clients = list(self._clients)
        for client in clients:
            try:
                client.put_nowait(message)
            except queue.Full:  # a stalled browser loses its oldest lines, not ours
                try:
                    client.get_nowait()
                    client.put_nowait(message)
                except (queue.Empty, queue.Full):
                    pass


class OutputParser:
    """Reads what MQTTX prints, as observed from MQTTX 1.10:

    topic: rms/dev/ac/SN|MAC/status, qos: 0
    {"51":{"1":{"1":230}}}
    Appended to file: C:\\path\\log.txt
    (blank line)
    """

    def __init__(self):
        self._topic: str | None = None
        self._body: list[str] = []

    def feed(self, raw: str) -> list[dict]:
        """Events: {"kind": "text"|"error"|"subscribed"|"packet", ...}"""
        line = _ANSI.sub("", raw).rstrip("\r\n")
        head = _PACKET_HEAD.match(line)
        if head:
            events = self._finish()
            self._topic = head.group(1)
            return events
        if self._topic is not None:
            if not line.strip() or line.startswith("Appended to file:"):
                return self._finish()
            self._body.append(line)
            return []
        return self._status(line)

    def flush(self) -> list[dict]:
        return self._finish()

    def _finish(self) -> list[dict]:
        if self._topic is None:
            return []
        event = {
            "kind": "packet",
            "topic": self._topic,
            "payload": "\n".join(self._body),
        }
        self._topic = None
        self._body = []
        return [event]

    @staticmethod
    def _status(line: str) -> list[dict]:
        text = line.strip()
        if not text:
            return []
        if text.startswith("×") or text.startswith("✖") or "Error:" in text:
            return [{"kind": "error", "text": text}]
        if "Subscribed to" in text:
            return [{"kind": "subscribed", "text": text}]
        return [{"kind": "text", "text": text}]


class MqttSession:
    def __init__(
        self,
        hub: Hub,
        on_packet: Callable[[str, str], dict | None] | None = None,
        guard=None,
        command: list[str] | None = None,
        reconnect_delay: float = RECONNECT_DELAY_SEC,
    ):
        self._hub = hub
        self._on_packet = on_packet or (lambda topic, payload: None)
        self._guard = guard
        self._command = command
        self._reconnect_delay = reconnect_delay
        self._lock = threading.RLock()
        self._publish_lock = threading.Lock()
        self._process: subprocess.Popen | None = None
        self._config: dict = {}
        self._wanted = False
        self._started: datetime | None = None
        self._stop_event = threading.Event()

    # What the routes ask

    def is_active(self) -> bool:
        with self._lock:
            return self._wanted

    def config(self) -> dict:
        with self._lock:
            return dict(self._config)

    def status(self) -> dict:
        with self._lock:
            uptime = ""
            if self._wanted and self._started:
                seconds = int((datetime.now() - self._started).total_seconds())
                hours, rest = divmod(seconds, 3600)
                uptime = f"{hours:02d}:{rest // 60:02d}:{rest % 60:02d}"
            return {
                "active": self._wanted,
                "pid": self._process.pid if self._process else None,
                "uptime": uptime,
            }

    # Lifecycle

    def _executable(self) -> list[str]:
        command = self._command or find_mqttx()
        if not command:
            raise SessionError(_NOT_FOUND, 500)
        return list(command)

    def _tls_arguments(self) -> list[str]:
        config = self._config
        return [
            "-l",
            "mqtts",
            "-h",
            config["rms_url"],
            "-p",
            str(config["rms_port"]),
            "--ca",
            config["ca_path"],
            "--cert",
            config["cert_path"],
            "--key",
            config["key_path"],
        ]

    def _spawn(self) -> subprocess.Popen:
        client_id = self._config["client_id"]
        return subprocess.Popen(
            [
                *self._executable(),
                "sub",
                *self._tls_arguments(),
                "-t",
                f"rms/ser/ac/{client_id}/#",
                "-t",
                f"rms/dev/ac/{client_id}/#",
                "--file-write",
                self._config["log_file_path"],
            ],
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            stdin=subprocess.DEVNULL,
            **_creation_flags(),
        )

    def start(self, body: dict) -> int:
        config = validate_start(body)
        with self._lock:
            if self._wanted:
                raise SessionError("Session already active")
            self._executable()
            try:
                Path(config["log_file_path"]).parent.mkdir(parents=True, exist_ok=True)
            except OSError as error:
                raise SessionError(f"log_file_path: {error}") from error
            self._config = config
            try:
                process = self._spawn()
            except OSError as error:
                self._config = {}
                raise SessionError(str(error), 500) from error
            self._process = process
            self._wanted = True
            self._started = datetime.now()
            self._stop_event = threading.Event()
            threading.Thread(
                target=self._watch,
                args=(process, self._stop_event),
                daemon=True,
                name="mqttx",
            ).start()
        if self._guard:
            self._guard.activate()
        self._hub.broadcast(
            {"type": "started", "pid": process.pid, "cmd": "mqttx sub", "ts": now_ts()}
        )
        return process.pid

    def stop(self) -> None:
        with self._lock:
            if not self._wanted:
                raise SessionError("No active session")
            self._wanted = False
            self._stop_event.set()
            process = self._process
            self._process = None
            self._config = {}
            self._started = None
        if self._guard:
            self._guard.restore()
        code = self._terminate(process)
        self._hub.broadcast({"type": "stopped", "code": code})

    @staticmethod
    def _terminate(process: subprocess.Popen | None) -> int:
        if process is None:
            return 0
        process.terminate()
        try:
            process.wait(timeout=STOP_WAIT_SEC)
        except subprocess.TimeoutExpired:
            process.kill()
            process.wait(timeout=STOP_WAIT_SEC)
        return 0

    def shutdown(self) -> None:
        """For process exit: leaves no MQTTX behind and the power plan restored."""
        try:
            if self.is_active():
                self.stop()
        except SessionError:
            pass
        if self._guard:
            self._guard.restore()

    # Reading and restarting

    def _read(self, process: subprocess.Popen) -> None:
        parser = OutputParser()
        assert process.stdout is not None
        for raw in iter(process.stdout.readline, b""):
            for event in parser.feed(raw.decode("utf-8", errors="replace")):
                self._publish_event(event)
        for event in parser.flush():
            self._publish_event(event)

    def _publish_event(self, event: dict) -> None:
        ts = now_ts()
        kind = event["kind"]
        if kind == "packet":
            topic, payload = event["topic"], event["payload"]
            try:
                packet = self._on_packet(topic, payload)
            except Exception:
                LOGGER.exception("Could not process a packet from %s", topic)
                packet = None
            self._hub.broadcast(
                {
                    "type": "log",
                    "line": f"{topic} {payload}",
                    "ts": ts,
                    "topic": topic,
                    "payload": payload,
                    "packet": packet,
                }
            )
        elif kind == "error":
            self._hub.broadcast({"type": "error", "line": event["text"], "ts": ts})
        else:
            message = {"type": "log", "line": event["text"], "ts": ts, "sys": True}
            if kind == "subscribed":
                message["subscribed"] = True
            self._hub.broadcast(message)

    def _watch(self, process: subprocess.Popen, stop: threading.Event) -> None:
        while True:
            try:
                self._read(process)
                code = process.wait()
            except Exception:
                LOGGER.exception("Lost the MQTTX output")
                code = -1
            with self._lock:
                wanted = self._wanted and not stop.is_set()
            if not wanted:
                return
            self._hub.broadcast(
                {
                    "type": "reconnecting",
                    "msg": f"MQTTX exited (code {code}). Reconnecting in "
                    f"{self._reconnect_delay:g} s...",
                    "ts": now_ts()[:8],
                }
            )
            if stop.wait(self._reconnect_delay):
                return
            with self._lock:
                if not self._wanted or stop.is_set():
                    return
                try:
                    process = self._spawn()
                except (OSError, SessionError) as error:
                    self._process = None
                    self._wanted = False
                    self._started = None
                    failure = str(error)
                else:
                    self._process = process
                    failure = None
            if failure:
                if self._guard:
                    self._guard.restore()
                self._hub.broadcast(
                    {
                        "type": "error",
                        "line": f"Could not restart MQTTX: {failure}",
                        "ts": now_ts(),
                    }
                )
                self._hub.broadcast({"type": "stopped", "code": code})
                return
            self._hub.broadcast(
                {"type": "reconnected", "msg": "MQTTX restarted", "ts": now_ts()[:8]}
            )

    # Publishing

    def valid_topic(self, topic: str) -> bool:
        """Only this session's charger, so a slip can't command another one."""
        prefix = f"rms/ser/ac/{self._config.get('client_id', '')}/"
        rest = topic[len(prefix) :] if topic.startswith(prefix) else ""
        return bool(_MSG_TYPE.match(rest))

    def publish(self, topic: str, payload, wait: bool = False) -> None:
        """Raises SessionError on failure. wait=False refuses if one is in flight."""
        if not self._publish_lock.acquire(blocking=wait):
            raise SessionError("A publish is already in progress", 429)
        try:
            self._publish(topic, payload)
        finally:
            self._publish_lock.release()

    def _publish(self, topic: str, payload) -> None:
        with self._lock:
            if not self._wanted:
                raise SessionError("No active session — start a session first")
            if not topic:
                raise SessionError("topic required")
            if not self.valid_topic(topic):
                raise SessionError(
                    f"topic must be rms/ser/ac/{self._config['client_id']}/<type>"
                )
            tls = self._tls_arguments()
        text = payload if isinstance(payload, str) else json.dumps(payload)
        if len(text) > MAX_PAYLOAD:
            raise SessionError(f"payload is over {MAX_PAYLOAD} characters")
        try:
            result = subprocess.run(
                # The = form, so a payload starting with - can't be read as an option.
                [*self._executable(), "pub", *tls, "-t", topic, f"--message={text}"],
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                stdin=subprocess.DEVNULL,
                timeout=PUBLISH_TIMEOUT_SEC,
                **_creation_flags(),
            )
        except subprocess.TimeoutExpired as error:
            raise SessionError("Publish timeout (10 s)", 504) from error
        except OSError as error:
            raise SessionError(f"mqttx pub failed: {error}", 500) from error
        # MQTTX exits 0 even when it can't connect, so only its own words count.
        output = _ANSI.sub("", result.stdout.decode("utf-8", errors="replace"))
        if "Message published" not in output:
            reasons = [
                line.strip() for line in output.splitlines() if "rror" in line
            ] or ["no confirmation from MQTTX"]
            raise SessionError(f"mqttx pub failed: {reasons[0]}", 500)
        self._hub.broadcast({"type": "published", "topic": topic, "ts": now_ts()[:8]})
