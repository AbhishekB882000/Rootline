"""RMS over MQTT, through the RMS module.

Reused (read-only): ``RMS/mqtt_session.MqttSession`` and ``Hub`` (MQTTX CLI subscriber with TLS
certificates, auto-restart) and ``MqttSession.publish``. The PC subscribes to the charger's own
topics, ``rms/ser/ac/<client id>/#`` and ``rms/dev/ac/<client id>/#``, where the client ID is
``<system serial>|<BLE MAC>`` (BLE 0xE1). The subscription starts at ``open`` when the serial and
MAC are known from the profile, otherwise when a step calls ``subscribe`` with the values read
over BLE (TC_02).

Every packet is kept with its payload (``packets``) and written to ``rms.jsonl`` in the run folder,
so the cross-interface comparison (evac.sync) and the report can use it. ``request`` publishes a
server request (``trig.stat`` -> status, ``sysinfo.req`` -> sysinfo.conf, ``cfg.req`` -> cfg.conf).

RMS FOTA needs the server's command topic and payload, which the RMS module doesn't define: set
``fota_topic`` and ``fota_payload`` (with ``{url}``) in the profile, or the FOTA test is NOT RUN."""
from __future__ import annotations

import json
import logging
import re
import threading
import time
from pathlib import Path
from typing import Any

from .. import paths
from ..core.errors import InstrumentUnavailable, MissingConfig
from .base import Driver, register

log = logging.getLogger(__name__)

#: A packet with its payload: {t (run clock), wall, mono, topic, dir ('dev' | 'ser'), type, payload, fields}
Packet = dict[str, Any]
_TOPIC = re.compile(r"^rms/(dev|ser)/[^/]+/([^/]+)/(.+)$")


def flatten(value: Any, out: dict[str, Any] | None = None) -> dict[str, Any]:
    """The RMS payload's nested groups -> {'51.1.1': 225.3, ..., 'timestamp': ...}. Keys in the
    payload are already dotted ('51.1' holds '51.1.1'), so the leaf keys are the field keys."""
    out = {} if out is None else out
    if isinstance(value, dict):
        for k, v in value.items():
            if isinstance(v, (dict, list)):
                flatten(v, out)
            else:
                out[str(k)] = v
    elif isinstance(value, list):
        for v in value:
            flatten(v, out)
    return out


def parse_packet(topic: str, payload: Any) -> Packet:
    m = _TOPIC.match(str(topic))
    body: Any = payload
    if isinstance(payload, (str, bytes)):
        try:
            body = json.loads(payload)
        except ValueError:
            body = None
    return {"topic": str(topic), "dir": m.group(1) if m else "", "client_id": m.group(2) if m else "",
            "type": m.group(3) if m else "", "payload": payload if isinstance(payload, str) else json.dumps(payload),
            "fields": flatten(body) if body is not None else {}}


class RmsBase(Driver):
    """What TC_02 needs from RMS, shared by the real and the simulated driver."""

    def __init__(self, run: Any, settings: dict[str, Any]) -> None:
        super().__init__(run, settings)
        self.packets: list[Packet] = []
        self.errors: list[str] = []     # MQTTX errors seen (broker refused the login, publish failed...)
        self.ready = threading.Event()  # MQTTX confirmed the subscription (requests sent before it can be lost)
        self.client_id = ""
        self._lock = threading.Lock()
        self._log_path: Path | None = None
        self.log_write_errors = 0       # rms.jsonl lines not written [B3-001]

    # ---- packets ---------------------------------------------------------------
    def _store(self, topic: str, payload: Any) -> Packet:
        pkt = parse_packet(topic, payload)
        pkt.update(t=self.run.clock.now(), wall=self.run.clock.wall(), mono=time.monotonic())
        with self._lock:
            self.packets.append(pkt)
            path = self._log_path or ((self.run.run_dir / "rms.jsonl") if self.run.run_dir else None)
        if path is not None:
            try:
                with open(path, "a", encoding="utf-8") as fh:
                    fh.write(json.dumps({k: pkt[k] for k in ("t", "wall", "topic", "type", "payload")}) + "\n")
            except OSError as exc:
                self._log_failed(path, exc)
        self.publish("log", {"test": "rms", "text": f"MQTT {pkt['type'] or topic}"})
        return pkt

    def _log_failed(self, path: Path, exc: OSError) -> None:
        """LOGGING FAILED [B3-001]: counted, logged, shown in the run log, the session marked failed."""
        self.log_write_errors += 1
        if self.log_write_errors > 1:
            return
        reason = exc.strerror or str(exc)
        log.error("LOGGING FAILED: %s: %s", path, reason)
        self.publish("log", {"test": "rms", "text": f"LOGGING FAILED: {Path(path).name}: {reason}"})
        session = getattr(self.run, "rl_session", None)
        if session is not None:
            try:
                session.mark_failed(f"log write error: {Path(path).name}: {reason}")
            except OSError as exc2:
                log.error("could not record the failure in session.json: %s", exc2)

    def device_packets(self, msg_type: str | None = None, since_t: float | None = None) -> list[Packet]:
        with self._lock:
            return [p for p in self.packets if p["dir"] == "dev" and (msg_type is None or p["type"] == msg_type)
                    and (since_t is None or p["t"] >= since_t)]

    def latest(self, msg_type: str) -> Packet | None:
        got = self.device_packets(msg_type)
        return got[-1] if got else None

    def wait_packet(self, msg_type: str | None, since_t: float, timeout_s: float) -> Packet | None:
        """The first charger packet of msg_type (any type if None) at or after since_t."""
        end = self.run.clock.now() + timeout_s
        while True:
            got = self.device_packets(msg_type, since_t)
            if got:
                return got[0]
            if self.run.clock.now() >= end:
                return None
            self.sleep(0.25)

    # ---- old API (archived RMS tests) -----------------------------------------------
    def wait_connected(self, timeout_s: float) -> bool:
        if self.device_packets():
            return True
        return self.wait_packet(None, self.run.clock.now(), timeout_s) is not None

    def wait_telemetry(self, timeout_s: float) -> bool:
        return self.wait_packet(None, self.run.clock.now(), timeout_s) is not None


@register("rms", "rootline_rms")
class RmsDriver(RmsBase):
    def __init__(self, run: Any, settings: dict[str, Any]) -> None:
        super().__init__(run, settings)
        self.session: Any = None
        self._module: Any = None

    def cert_files(self) -> dict[str, Path]:
        """The three certificate files of the profile, resolved (relative paths are relative to the
        Rootline certificate folder, certs_dir()). Raises MissingConfig naming what is missing."""
        out: dict[str, Path] = {}
        for key, label in (("ca_path", "root CA"), ("cert_path", "client certificate"), ("key_path", "client key")):
            p = paths.resolve_cert(self.settings.get(key))
            if p is None:
                raise MissingConfig(f"rms: the {label} file is not set (instruments.rms.{key})")
            if not p.is_file():
                raise MissingConfig(f"rms: the {label} file is not found: {p}")
            out[key] = p
        return out

    def open(self) -> None:
        if not paths.add_sibling("rms"):
            raise InstrumentUnavailable("the RMS module is not present")
        try:
            import mqtt_session  # type: ignore[import-not-found]
        except Exception as exc:
            raise InstrumentUnavailable(f"RMS module import failed: {exc}") from None
        self._module = mqtt_session
        if not str(self.settings.get("rms_url") or "").strip():
            raise InstrumentUnavailable("rms: the broker URL is not set (instruments.rms.rms_url)")
        try:
            self.cert_files()
        except MissingConfig as exc:
            raise InstrumentUnavailable(str(exc)) from None
        if not mqtt_session.find_mqttx():
            raise InstrumentUnavailable("rms: MQTTX CLI not found (install Node.js, then: npm install -g mqttx)")
        serial = str(self.run.cfg.get("dut_serial") or "")
        mac = str(self.settings.get("mac_address") or self.run.cfg.get("dut_mac") or "")
        if serial and mac:
            self.subscribe(serial, mac)

    def subscribe(self, serial: str, mac: str) -> str:
        """Start (or restart) the subscription for client ID '<serial>|<MAC>'. Returns the client ID."""
        mac_hex = re.sub(r"[:\-.]", "", str(mac)).upper()
        client_id = f"{serial}|{mac_hex}"
        if self.session is not None and self.client_id == client_id:
            return client_id
        self.close()
        files = self.cert_files()
        if self.run.run_dir is None:
            raise InstrumentUnavailable("rms: no run folder (the RMS log is kept only in a run)")
        run_dir = self.run.run_dir
        self._log_path = Path(run_dir) / "rms.jsonl"
        # The RMS module records its own session (mqtt.log) in {dataRoot}\\RMS; its folder is noted
        # in this run's log below.
        body = {"rms_url": self.settings.get("rms_url"), "rms_port": self.settings.get("rms_port") or 8883,
                "ca_path": str(files["ca_path"]), "cert_path": str(files["cert_path"]), "key_path": str(files["key_path"]),
                "mac_address": mac_hex, "serial_number": serial}
        hub = self._module.Hub()
        feed = hub.add()

        def watch_errors() -> None:
            while self.session is not None or not self.client_id:
                try:
                    msg = feed.get(timeout=1.0)
                except Exception:
                    continue
                text = str(msg.get("line") or msg.get("msg") or "")
                if msg.get("subscribed"):
                    self.ready.set()
                    log.info("RMS MQTTX: subscribed")
                if msg.get("type") == "error" or "error" in text.lower() or "refused" in text.lower():
                    self.errors.append(text)
                    log.warning("RMS MQTTX: %s", text)

        self.ready.clear()
        self.session = self._module.MqttSession(hub, on_packet=self._on_packet)
        threading.Thread(target=watch_errors, name="rms-errors", daemon=True).start()
        try:
            self.session.start(body)
        except Exception as exc:          # SessionError: bad serial / MAC, missing MQTTX, certificate paths...
            self.session = None
            raise InstrumentUnavailable(f"RMS session: {exc}") from None
        self.client_id = client_id
        log.info("RMS: subscribed to rms/+/ac/%s/# on %s:%s", client_id, body["rms_url"], body["rms_port"])
        folder = getattr(self.session, "session_folder", lambda: None)()
        if folder is not None:
            self.run.publish("log", {"level": "info", "text": f"RMS: MQTTX log (mqtt.log) in the RMS session {folder}"})
        return client_id

    def _on_packet(self, topic: str, payload: str) -> None:
        self._store(topic, payload)
        return None

    def close(self) -> None:
        if self.session is not None:
            try:
                self.session.stop()
            except Exception:
                log.debug("stopping the RMS session at close: it ends itself when the run ends", exc_info=True)  # reviewed
        self.session = None

    def connected(self) -> bool:
        return self.session is not None and self.session.is_active()

    def link_ok(self) -> bool:
        return self.session is None or self.connected()

    def request(self, msg_type: str, payload: Any = None, wait: bool = True) -> None:
        """Publish a server request to the charger: rms/ser/ac/<client id>/<msg_type>."""
        if self.session is None:
            raise MissingConfig("RMS: not subscribed yet (the client ID is read over BLE first)")
        body = payload if payload is not None else ({"cfgs": []} if msg_type == "cfg.req" else {})
        topic = f"rms/ser/ac/{self.client_id}/{msg_type}"
        if wait:
            self.session.publish(topic, body, wait=True)
        else:
            def go() -> None:
                try:
                    self.session.publish(topic, body, wait=True)
                    log.info("RMS: %s published", msg_type)
                except Exception as exc:
                    self.errors.append(f"{msg_type} not published: {exc}")
                    log.warning("RMS: %s not published: %s", msg_type, exc)
            threading.Thread(target=go, name=f"rms-{msg_type}", daemon=True).start()

    def wait_ready(self, timeout_s: float) -> bool:
        """True once MQTTX reports the subscription (or at once if it cannot tell)."""
        return self.ready.wait(timeout_s)

    def describe(self) -> str:
        where = f"{self.settings.get('rms_url')}:{self.settings.get('rms_port') or 8883}"
        return f"rms: {where}" + (f", subscribed to {self.client_id}" if self.client_id else ", MQTTX and certificates found")

    # Firmware D-84: the server publishes on rms/ser/ac/<serial>|<MAC>/ctrl.req; type 3 or 5 = firmware,
    # param = [ftp URL]; the charger answers on rms/dev/ac/<serial>|<MAC>/ctrl.conf (result 0 = accepted).
    DEFAULT_TOPIC = "rms/ser/ac/{serial}|{mac}/ctrl.req"
    DEFAULT_PAYLOAD = '{"sender_id":"evac","type":5,"param":["{url}"]}'

    def fota(self, path: str) -> dict[str, Any]:
        serial = str(self.run.cfg.get("dut_serial") or "")
        mac = str(self.settings.get("mac_address") or self.run.cfg.get("dut_mac") or "")
        if not serial or not mac:
            raise MissingConfig("RMS FOTA: cfg.dut_serial and instruments.rms.mac_address (or cfg.dut_mac) name the topic")
        if "://" not in path:
            raise MissingConfig("RMS FOTA needs an ftp://user:password@host/path URL (cfg.fw_good_url / fw_short_url): "
                                "the charger only downloads over FTP")
        topic = str(self.settings.get("fota_topic") or self.DEFAULT_TOPIC).replace("{serial}", serial).replace("{mac}", mac)
        payload = str(self.settings.get("fota_payload") or self.DEFAULT_PAYLOAD).replace("{url}", path)
        self.session.publish(topic, payload, wait=True)
        ok = self.wait_packet(None, self.run.clock.now(), 1800) is not None
        return {"result": "published" if ok else "no_reply", "url": path}
