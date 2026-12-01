"""RMS over MQTT, through the RMS module.

Reused (read-only): ``RMS/mqtt_session.MqttSession`` and ``Hub`` (MQTTX CLI subscriber with TLS
certificates, auto-restart) and ``MqttSession.publish``. The charger counts as connected once
any packet arrives on its ``rms/dev/ac/<serial>|<mac>/#`` topics; telemetry = a packet after the
wait started. RMS FOTA needs the server's command topic and payload, which the RMS module
doesn't define: set ``fota_topic`` and ``fota_payload`` (with ``{url}``) in the profile, or the
FOTA test is NOT RUN."""
from __future__ import annotations

import logging
import threading
import time
from pathlib import Path
from typing import Any

from .. import paths
from ..core.errors import InstrumentUnavailable, MissingConfig
from .base import Driver, register

log = logging.getLogger(__name__)


@register("rms", "rootline_rms")
class RmsDriver(Driver):
    def __init__(self, run: Any, settings: dict[str, Any]) -> None:
        super().__init__(run, settings)
        self.session: Any = None
        self.packets: list[tuple[float, str]] = []
        self._lock = threading.Lock()

    def open(self) -> None:
        if not paths.add_sibling("rms"):
            raise InstrumentUnavailable("the RMS module is not present")
        try:
            import mqtt_session  # type: ignore[import-not-found]
        except Exception as exc:
            raise InstrumentUnavailable(f"RMS module import failed: {exc}") from None
        s = self.settings
        log_path = (self.run.run_dir or paths.RESULTS_DIR) / "rms_mqtt.log"
        body = {"rms_url": s.get("rms_url"), "rms_port": s.get("rms_port"), "ca_path": s.get("ca_path"),
                "cert_path": s.get("cert_path"), "key_path": s.get("key_path"),
                "mac_address": s.get("mac_address") or self.run.cfg.get("dut_mac"),
                "serial_number": self.run.cfg.get("dut_serial"), "log_file_path": str(Path(log_path).resolve())}
        hub = mqtt_session.Hub()
        self.session = mqtt_session.MqttSession(hub, on_packet=self._on_packet)
        try:
            self.session.start(body)
        except Exception as exc:          # SessionError: missing MQTTX, bad certificate paths...
            self.session = None
            raise InstrumentUnavailable(f"RMS session: {exc}") from None

    def _on_packet(self, topic: str, payload: str) -> None:
        with self._lock:
            self.packets.append((time.monotonic(), str(topic)))
        self.publish("log", {"test": "rms", "text": f"MQTT {topic}"})
        return None

    def close(self) -> None:
        if self.session is not None:
            try:
                self.session.stop()
            except Exception:
                pass
        self.session = None

    def connected(self) -> bool:
        return self.session is not None and self.session.is_active()

    def link_ok(self) -> bool:
        return self.connected()

    def _wait_packet(self, timeout_s: float) -> bool:
        t0 = time.monotonic()
        end = t0 + timeout_s
        while time.monotonic() < end:
            with self._lock:
                if any(t >= t0 for t, _ in self.packets):
                    return True
            self.sleep(0.5)
        return False

    def wait_connected(self, timeout_s: float) -> bool:
        with self._lock:
            if self.packets:
                return True
        return self._wait_packet(timeout_s)

    def wait_telemetry(self, timeout_s: float) -> bool:
        return self._wait_packet(timeout_s)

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
        ok = self._wait_packet(1800)
        return {"result": "published" if ok else "no_reply", "url": path}
