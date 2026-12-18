"""SIMULATION ONLY: one simulated device per link, with fault injection.

Faults let the tests drive every failure path of the connection layer:
- fail_next(kind, count): "no_reply", "port", "garbled", "hang", or "lost_reply"
  (the command takes effect but its reply is lost).
- unplug() / replug(): the ATE's adapter or cable is gone (PortError).
- go_silent() / speak(): the far end stops answering, so every call hangs until
  its time limit.
"""

from __future__ import annotations

import threading
import time
from collections import deque
from typing import Any, Callable

from ..connections.errors import BadReply, NoReply, PortError
from .world import READ_MODE, SimWorld

FAULTS = {"no_reply", "port", "garbled", "hang", "lost_reply"}
HANG_S = 60.0


class SimDevice:
    link = "sim"

    def __init__(self, world: SimWorld) -> None:
        self.world = world
        self.is_open = False
        self.unplugged = False
        self.calls: list[str] = []
        self._faults: deque[str] = deque()
        self._silent = threading.Event()
        self._hanging: list[threading.Event] = []
        self._lock = threading.Lock()

    # ---- fault injection ----------------------------------------------------------
    def fail_next(self, kind: str, count: int = 1) -> None:
        if kind not in FAULTS:
            raise ValueError(f"unknown fault {kind!r}")
        self._faults.extend([kind] * count)

    def unplug(self) -> None:
        self.unplugged = True

    def replug(self) -> None:
        self.unplugged = False

    def go_silent(self) -> None:
        self._silent.set()

    def speak(self) -> None:
        self._silent.clear()
        self._release_hanging()

    def _release_hanging(self) -> None:
        with self._lock:
            hanging, self._hanging = self._hanging, []
        for event in hanging:
            event.set()

    # ---- lifecycle ------------------------------------------------------------------
    def open(self) -> None:
        if self.unplugged:
            raise PortError(self.link, "SIM: adapter not found")
        self.is_open = True

    def close(self) -> None:
        self.is_open = False
        self._release_hanging()  # let any hanging call finish

    # ---- one message ----------------------------------------------------------------
    def _io(self, what: str, fn: Callable[[], Any]) -> Any:
        with self._lock:
            self.calls.append(what)
            fault = self._faults.popleft() if self._faults else ""
        if self.unplugged or fault == "port":
            raise PortError(self.link, f"{what}: SIM: port error")
        if not self.is_open:
            raise PortError(self.link, f"{what}: SIM: port not open")
        if self._silent.is_set() or fault == "hang":
            self._hang()
            raise NoReply(self.link, f"{what}: SIM: no answer (hung)")
        if fault == "no_reply":
            raise NoReply(self.link, f"{what}: SIM: no reply")
        if fault == "garbled":
            raise BadReply(self.link, f"{what}: SIM: garbled reply")
        value = fn()
        if fault == "lost_reply":
            raise NoReply(
                self.link, f"{what}: SIM: reply lost (the command did take effect)"
            )
        return value

    def _hang(self) -> None:
        event = threading.Event()
        with self._lock:
            self._hanging.append(event)
        event.wait(HANG_S)


class SimUart(SimDevice):
    """Charger debug log (read only). Healthy = a log line arrives."""

    link = "uart"

    def __init__(self, world: SimWorld) -> None:
        super().__init__(world)
        self._last_beat = time.monotonic()

    def ping(self) -> str:
        return self._io("next line", self._next_line)

    def read_lines(self) -> list[str]:
        return self._io("read lines", self._drain)

    def _next_line(self) -> str:
        deadline = time.monotonic() + HANG_S
        while time.monotonic() < deadline:
            lines = self._drain()
            if lines:
                return lines[-1]
            time.sleep(self.world.heartbeat_s / 4)
        raise NoReply(self.link, "SIM: no log line")

    def _drain(self) -> list[str]:
        c = self.world.charger
        with c.lock:
            now = time.monotonic()
            if c.booted and now - self._last_beat >= self.world.heartbeat_s:
                c.uart_lines.append(f"SIM status: Gun State -> {c.gun_state()}")
                self._last_beat = now
            lines, c.uart_lines[:] = list(c.uart_lines), []
        return lines


class SimBle(SimDevice):
    """BLE to the charger. Health = a valid reply to the read-mode frame.

    exchange() sends a raw frame (spec 5.1 frames); read_item() / action() use
    the item names of EVAC ble_items.json, as EVAC's real BLE driver does."""

    link = "ble"

    def ping(self) -> str:
        return self.exchange(READ_MODE)

    def exchange(self, frame_hex: str) -> str:
        return self._io(
            f"frame {frame_hex}",
            lambda: self._reply(
                self.world.charger.ble(frame_hex), f"frame {frame_hex}"
            ),
        )

    def read_item(self, item: str) -> Any:
        return self._io(
            f"read {item}",
            lambda: self._reply(self.world.charger.ble_read(item), f"read {item}"),
        )

    def action(self, item: str) -> None:
        def run() -> None:
            if not self.world.charger.ble_action(item):
                raise NoReply(self.link, f"SIM: no reply to action {item}")

        self._io(f"action {item}", run)

    def _reply(self, value: Any, what: str) -> Any:
        if value is None:
            raise NoReply(self.link, f"SIM: no reply to {what}")
        return value


class SimIoCard(SimDevice):
    """RS485 IO card: CP 12V / 9V / 6V and the 12V supply."""

    link = "io_card"
    LEVELS = ("12V", "9V", "6V")

    def __init__(self, world: SimWorld) -> None:
        super().__init__(world)
        self.supply_on = True

    def ping(self) -> str:
        return self.read_cp()

    def read_cp(self) -> str:
        return self._io("read CP", lambda: self.world.charger.cp)

    def set_cp(self, level: str) -> None:
        if level not in self.LEVELS:
            raise ValueError(f"CP level {level!r} is not one of {self.LEVELS}")
        self._io(f"set CP {level}", lambda: self.world.charger.set_cp(level))

    def set_supply(self, on: bool) -> None:
        self._io(
            f"supply {'on' if on else 'off'}", lambda: setattr(self, "supply_on", on)
        )

    def read_supply(self) -> bool:
        return self._io("read supply", lambda: self.supply_on)


class SimExtMeter(SimDevice):
    """RS485 external meter on the charger INPUT: sees mains voltage all the time."""

    link = "ext_meter"

    def ping(self) -> dict[str, list[float]]:
        return self.read()

    def read(self) -> dict[str, list[float]]:
        w = self.world
        return self._io(
            "read",
            lambda: {
                "voltage_v": w.input_voltage_v(),
                "current_a": w.input_current_a(),
            },
        )


class SimIntMeter(SimDevice):
    """RS485 meter inside the charger. No existing script talks to it yet, so the
    reply is a SIM PLACEHOLDER, not a real register map."""

    link = "int_meter"

    def ping(self) -> dict[str, Any]:
        return self.read()

    def read(self) -> dict[str, Any]:
        return self._io(
            "read",
            lambda: {"SIM_PLACEHOLDER": True, "current_a": self.world.load_current_a()},
        )


class SimCanLoad(SimDevice):
    """CAN regenerative load. Only a regenerative load answers on CAN (spec 8)."""

    link = "can_load"

    def ping(self) -> dict[str, float]:
        return self._io(
            "status",
            lambda: {
                "set_a": self.world.load_set_a,
                "measured_a": self.world.load_current_a(),
            },
        )

    def set_current(self, amps: float) -> None:
        self._io(
            f"set current {amps:g} A",
            lambda: setattr(self.world, "load_set_a", float(amps)),
        )

    def off(self) -> None:
        self._io("off", lambda: setattr(self.world, "load_set_a", 0.0))

    def read_set_current(self) -> float:
        return self._io("read set current", lambda: self.world.load_set_a)

    def read_current(self) -> float:
        return self._io("read current", self.world.load_current_a)

    def _io(self, what: str, fn: Any) -> Any:
        if self.world.load_kind != "regen":
            fn = self._no_can
        return super()._io(what, fn)

    def _no_can(self) -> None:
        raise NoReply(self.link, "SIM: no regenerative load answers on CAN")


class SimDso(SimDevice):
    """USB oscilloscope on CP. Health = an identity reply (*IDN?, standard SCPI)."""

    link = "dso"

    def ping(self) -> str:
        return self._io("*IDN?", lambda: "SIM,DSO,SIM-0000,0.0")

    def read_duty(self) -> float | None:
        """CP PWM duty in %, or None when there is no PWM."""
        return self._io("CP duty", self.world.charger.pwm_duty)


class SimRms(SimDevice):
    """MQTT to RMS. Health = a packet from the charger reached the broker."""

    link = "rms"

    def ping(self) -> str:
        return self._io(
            "latest packet",
            lambda: self._reply(
                "SIM status packet" if self.world.charger.booted else None
            ),
        )

    def control(self, ctrl_type: int) -> dict[str, Any]:
        """A ctrl.req of this type; returns the charger's ctrl.conf."""
        return self._io(
            f"ctrl.req type {ctrl_type}",
            lambda: self._reply(self.world.charger.rms_control(ctrl_type)),
        )

    def _reply(self, value: Any) -> Any:
        # The charger answers before it reboots: a reset's reply still arrives.
        if value is None:
            raise NoReply(self.link, "SIM: the charger is not on the broker")
        return value


class SimCms(SimDevice):
    """TCP to the CMS (OCPP 1.6). Health = the charger is connected to the CSMS."""

    link = "cms"

    def ping(self) -> str:
        return self._io(
            "connection",
            lambda: self._reply(
                "SIM charger connected" if self.world.charger.booted else None
            ),
        )

    def send(self, action: str, payload: dict[str, Any]) -> dict[str, Any]:
        return self._io(
            action, lambda: self._reply(self.world.charger.ocpp(action, payload))
        )

    def active_transaction(self) -> int | None:
        def latest() -> int | None:
            active = self.world.charger.active_transactions()
            return max(active) if active else None

        return self._io("active transaction", latest)

    def _reply(self, value: Any) -> Any:
        if value is None:
            raise NoReply(self.link, "SIM: the charger is not connected to the CSMS")
        return value


class SimRfid(SimDevice):
    """RS232 RFID reader. Planned: no card fixture yet, and no existing script
    knows its protocol. SIM PLACEHOLDER reply only."""

    link = "rfid"

    def ping(self) -> str:
        return self._io("status", lambda: "SIM_PLACEHOLDER rfid reader")


DEVICE_TYPES: dict[str, type[SimDevice]] = {
    cls.link: cls
    for cls in (
        SimUart,
        SimBle,
        SimIoCard,
        SimExtMeter,
        SimIntMeter,
        SimCanLoad,
        SimDso,
        SimRms,
        SimCms,
        SimRfid,
    )
}


def make_devices(
    world: SimWorld, names: list[str] | None = None
) -> dict[str, SimDevice]:
    """One simulated device per link name in settings."""
    wanted = names if names is not None else list(DEVICE_TYPES)
    return {name: DEVICE_TYPES[name](world) for name in wanted if name in DEVICE_TYPES}
