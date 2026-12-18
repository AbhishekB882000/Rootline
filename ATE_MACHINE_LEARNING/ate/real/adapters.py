"""Real device adapters: the ATE device interface (ate/skills/interfaces.py) on
top of EVAC's real drivers, which wrap the existing stand-alone tools.

NOT RUN ON HARDWARE YET. They are checked against fake drivers only. Use them
only when the user asks for a real-hardware run in that session (CLAUDE.md);
the Bench also refuses real mode unless allow_real=True.
"""

from __future__ import annotations

import json
import time
import uuid
from typing import Any

from ..connections.errors import NoReply, PortError
from .evac_shim import EvacRun, evac_import

LOOP_LIMIT_S = 120.0  # an inner wait that the link's time limit cannot stop by itself


class EvacAdapter:
    """One EVAC driver behind the ATE device interface."""

    link = ""
    module = ""
    cls = ""

    def __init__(
        self, run: EvacRun | None, settings: dict[str, Any], driver: Any = None
    ) -> None:
        self.settings = dict(settings)
        self.run = run
        self.drv = driver if driver is not None else self._make(run)

    def _make(self, run: EvacRun | None) -> Any:
        cls = getattr(evac_import(f"evac.drivers.{self.module}"), self.cls)
        return cls(run, self.settings)

    def open(self) -> None:
        try:
            self.drv.open()
        # EVAC raises its own errors (InstrumentUnavailable...) or the port's: all
        # mean the ATE side could not reach its adapter.
        except Exception as exc:  # noqa: BLE001
            raise PortError(self.link, f"{type(exc).__name__}: {exc}") from exc

    def close(self) -> None:
        self.drv.close()


class IoCardReal(EvacAdapter):
    """EV_Simulator IO card, through EVAC real_ev.IoCardEv (CP states A/B/C)."""

    link, module, cls = "io_card", "real_ev", "IoCardEv"
    STATE = {"12V": "A", "9V": "B", "6V": "C"}

    def ping(self) -> str:
        return self.read_cp()

    def set_cp(self, level: str) -> None:
        self.drv.set_state(self.STATE[level])

    def read_cp(self) -> str:
        result = self.drv.sim.read_state()
        if not result.ok:
            raise NoReply(
                self.link, f"IO card: {result.message} {result.error}".strip()
            )
        level = self.drv.sim.voltage_of(result.relays_after)
        if level is None:
            raise NoReply(
                self.link, f"IO card relays {result.relays_after} are no CP level"
            )
        return str(level)

    def set_supply(self, on: bool) -> None:
        result = self.drv.sim.set_relay(int(self.settings.get("supply_relay", 0)), on)
        if not result.ok:
            raise NoReply(self.link, f"IO card supply: {result.message}")

    def read_supply(self) -> bool:
        result = self.drv.sim.read_state()
        if not result.ok:
            raise NoReply(self.link, f"IO card: {result.message}")
        return bool(
            (int(result.relays_after) >> int(self.settings.get("supply_relay", 0))) & 1
        )


class ExtMeterReal(EvacAdapter):
    """Selec EM4M over Modbus RTU (Energy Meter tool), through EVAC real_meter."""

    link, module, cls = "ext_meter", "real_meter", "Em4mMeter"

    def ping(self) -> dict[str, list[float]]:
        return self.read()

    def read(self) -> dict[str, list[float]]:
        def phases(value: Any) -> list[float]:
            return [float(v) for v in (value if isinstance(value, list) else [value])]

        return {
            "voltage_v": phases(self.drv.read("voltage")),
            "current_a": phases(self.drv.read("current")),
        }


class LoadReal(EvacAdapter):
    """Regenerative load on CAN (Load_Sim SMRBus), through EVAC real_load."""

    link, module, cls = "can_load", "real_load", "LoadSimLoad"

    def ping(self) -> dict[str, Any]:
        if not self.drv.connected():
            raise NoReply(self.link, "the load module does not answer on CAN")
        return {"set_a": self.drv.setpoint, "measured_a": self.drv.measured()}

    def set_current(self, amps: float) -> None:
        self.drv.set_current(amps)

    def off(self) -> None:
        self.drv.off()

    def read_set_current(self) -> float:
        """The set-point the ATE sent (the module's reply confirms it in smr_can)."""
        return float(self.drv.setpoint)

    def read_current(self) -> float:
        values = self.drv.measured()
        if not values:
            raise NoReply(self.link, "no current reading from the load module")
        return max(float(v) for v in values)


class BleReal(EvacAdapter):
    """BLE to the charger (Bluetooth tool, bleak), through EVAC real_ble.BleakBle."""

    link, module, cls = "ble", "real_ble", "BleakBle"

    def ping(self) -> str:
        return self.exchange("10acad00")

    def exchange(self, frame_hex: str) -> str:
        frame = bytes.fromhex(frame_hex)
        if len(frame) == 4:  # a GET is 8 bytes on the air, as EVAC builds it
            frame += bytes(4)
        return bytes(self.drv.exchange(frame)).hex()

    def read_item(self, item: str) -> Any:
        return self.drv.read(item)

    def action(self, item: str) -> None:
        self.drv.action(item)


class UartReal(EvacAdapter):
    """Charger debug log (pyserial), through EVAC real_uart.SerialUart."""

    link, module, cls = "uart", "real_uart", "SerialUart"

    def ping(self) -> str:
        end = time.monotonic() + LOOP_LIMIT_S
        while time.monotonic() < end:
            lines = self.read_lines()
            if lines:
                return lines[-1]
            time.sleep(0.05)
        raise NoReply(self.link, "no log line")

    def read_lines(self) -> list[str]:
        queue = self.run.uart_lines if self.run is not None else []
        lines = list(queue)
        if self.run is not None:
            self.run.uart_lines.clear()
        return lines


class DsoReal(EvacAdapter):
    """Keysight oscilloscope over VISA (Oscilloscope tool), through EVAC real_scope."""

    link, module, cls = "dso", "real_scope", "KeysightScope"

    def ping(self) -> str:
        return str(self.drv._q("*IDN?"))

    def read_duty(self) -> float | None:
        if not self.drv.pwm_present():
            return None
        return float(self.drv.measure("cp", "duty"))


class RmsReal(EvacAdapter):
    """RMS over MQTT (RMS tool, MQTTX), through EVAC real_rms.RmsDriver.

    Needs the charger's serial and BLE MAC (settings) to subscribe to its topics."""

    link, module, cls = "rms", "real_rms", "RmsDriver"

    def open(self) -> None:
        super().open()
        serial, mac = self.settings.get("serial"), self.settings.get("mac_address")
        if serial and mac and not self.drv.connected():
            self.drv.subscribe(str(serial), str(mac))

    def missing(self) -> list[str]:
        return [k for k in ("serial", "mac_address") if not self.settings.get(k)]

    def ping(self) -> str:
        if self.missing():
            raise PortError(
                self.link,
                f"RMS not usable: set {' and '.join(self.missing())} in settings",
            )
        if not self.drv.connected():
            raise NoReply(self.link, "MQTT session is not running")
        wait_s = float(self.settings.get("packet_wait_s", 65))
        pkt = self.drv.wait_packet(None, self.drv.run.clock.now() - wait_s, wait_s)
        if pkt is None:
            raise NoReply(self.link, f"no packet from the charger within {wait_s:g} s")
        return str(pkt.get("type") or pkt.get("topic"))

    def control(self, ctrl_type: int) -> dict[str, Any]:
        since = self.drv.run.clock.now()
        self.drv.request(
            "ctrl.req", {"sender_id": str(uuid.uuid4()), "type": ctrl_type}
        )
        wait_s = float(self.settings.get("ctrl_wait_s", 30))
        pkt = self.drv.wait_packet("ctrl.conf", since, wait_s)
        if pkt is None:
            raise NoReply(self.link, f"no ctrl.conf within {wait_s:g} s")
        body = json.loads(pkt["payload"]) if isinstance(pkt["payload"], str) else {}
        # RMS automation/runner.py: a ctrl.conf with no result counts as accepted
        return {"result": body.get("result", body.get("Result", 0)), "raw": body}


class CmsReal(EvacAdapter):
    """EVAC's own OCPP 1.6 CSMS (ocpp/csms.py MockCsms), through csms_driver.

    The charger must already be pointed at this CSMS (EVAC net.configure)."""

    link, module, cls = "cms", "csms_driver", "BuiltinCsms"

    def open(self) -> None:
        super().open()
        server = self.drv.server
        if not server.connected() and self.settings.get("start_server", True):
            server.start(
                str(self.settings.get("scheme", "ws")),
                int(self.settings.get("security_profile", 0)),
            )
        server.allow(*self.settings.get("charge_point_ids", []))

    def ping(self) -> str:
        if not self.drv.server.connected():
            raise NoReply(self.link, "the charger is not connected to the CSMS")
        return "connected"

    def send(self, action: str, payload: dict[str, Any]) -> dict[str, Any]:
        return dict(
            self.drv.server.send(
                action, payload, float(self.settings.get("reply_wait_s", 30))
            )
        )

    def active_transaction(self) -> int | None:
        active = [
            tx for tx, v in self.drv.server.transactions.items() if "stop" not in v
        ]
        return max(active) if active else None


ADAPTERS: dict[str, type[EvacAdapter]] = {
    a.link: a
    for a in (
        IoCardReal,
        ExtMeterReal,
        LoadReal,
        BleReal,
        UartReal,
        DsoReal,
        RmsReal,
        CmsReal,
    )
}
NO_SCRIPT = {"int_meter": "no existing RS485 script", "rfid": "planned, no script"}


def make_real_devices(link_settings: dict[str, Any], run: EvacRun) -> dict[str, Any]:
    """Real adapters for the links that have a script. Links without one get no
    device, so the Bench keeps them disabled (NOT_TESTED / NOT_VERIFIED)."""
    devices = {}
    for name, ls in link_settings.items():
        adapter = ADAPTERS.get(name)
        if adapter is not None and ls.enabled:
            devices[name] = adapter(run, dict(ls.extra.get("real", {})))
    return devices
