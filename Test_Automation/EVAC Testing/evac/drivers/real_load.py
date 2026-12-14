"""AnyConvert 22 kW regenerative load over CAN (IXXAT), through the Load_Sim module.

Reused (read-only): ``Load_Sim/smr_can.SMRBus``: ``open(interface, channel, addr)``,
``set_mode(MODE_INVERTER)``, ``power(on)``, ``set_current(amps)``, ``off_now()``,
``snapshot()``. ``follow=True`` makes the load track the charger's offered current
(duty x 0.6, read over BLE every second), as an EV would; otherwise it holds the setpoint."""
from __future__ import annotations

import logging
import threading
from typing import Any

from .. import paths
from ..core.errors import InstrumentUnavailable
from .base import Driver, register

log = logging.getLogger(__name__)


@register("load", "rootline_load_sim")
class LoadSimLoad(Driver):
    def __init__(self, run: Any, settings: dict[str, Any]) -> None:
        super().__init__(run, settings)
        self.bus: Any = None
        self.smr: Any = None
        self.setpoint = 0.0
        self.follow = False
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None

    def open(self) -> None:
        if not paths.add_sibling("load_sim"):
            raise InstrumentUnavailable("the Load_Sim module is not present")
        try:
            import smr_can  # type: ignore[import-not-found]
        except Exception as exc:
            raise InstrumentUnavailable(f"Load_Sim import failed: {exc}") from None
        self.smr = smr_can
        bus = smr_can.SMRBus("evac-load")
        bus.open(str(self.settings.get("interface") or "ixxat"), self.settings.get("channel", 0),
                 int(self.settings.get("address") or 0))
        self.bus = bus
        self._stop.clear()
        self._thread = threading.Thread(target=self._follow_loop, name="load-follow", daemon=True)
        self._thread.start()

    def close(self) -> None:
        self._stop.set()
        if self.bus is not None:
            try:
                self.bus.off_now()
            except Exception:
                log.debug("best-effort OFF at close: the load also drops on its own link timeout", exc_info=True)  # reviewed
            try:
                self.bus.close()
            except Exception:
                log.debug("closing is best effort: the device or handle may already be gone", exc_info=True)  # reviewed
        self.bus = None

    def connected(self) -> bool:
        if self.bus is None:
            return False
        try:
            return bool(self.bus.snapshot().get("answering", self.bus.connected))
        except Exception:
            return False

    def link_ok(self) -> bool:
        return self.connected()

    def _apply(self, amps: float) -> None:
        self.bus.set_mode(self.smr.MODE_INVERTER)
        self.bus.set_current(max(0.0, float(amps)))
        self.bus.power(amps > 0)
        self.publish("can", {"src": "load", "setpoint_a": round(amps, 2)})

    def set_current(self, amps: float, follow: bool = False) -> None:
        self.setpoint = float(amps)
        self.follow = bool(follow)
        self._apply(self.setpoint)

    def off(self) -> None:
        self.setpoint = 0.0
        self.follow = False
        if self.bus is not None:
            self.bus.off_now()
            self.publish("can", {"src": "load", "event": "off"})

    def set_phases(self, n: int) -> None:
        self.ask("prompt", f"Wire the load for {n}-phase, then press Done.")

    def measured(self) -> list[float]:
        try:
            snap = self.bus.snapshot()
            v = (snap.get("values") or {}).get("dc_a")
            return [float(v)] if isinstance(v, (int, float)) else []
        except Exception:
            return []

    def _follow_loop(self) -> None:
        while not self._stop.wait(1.0):
            if not self.follow or self.setpoint <= 0 or self.bus is None:
                continue
            try:
                ble = self.run.drivers.get("ble")
                duty = float(ble.read("duty"))
                offered = duty * 0.6 if 8 <= duty <= 85 else 0.0
                self._apply(min(self.setpoint, offered))
            except Exception as exc:
                log.debug("load follow: %s", exc)
