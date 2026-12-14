"""Reference meter (Selec EM4M-3P-C-100A) over RS485 Modbus RTU at 9600.

Reused from the Energy Meter module (read-only): ``communication.modbus_rtu.transact`` (CRC,
exception and timeout handling), ``communication.transport.SerialTransport`` and the
manufacturer register map JSON. Values are decoded here from the map's data type, byte order
and word order."""
from __future__ import annotations

import json
import logging
import struct
from typing import Any

from .. import paths
from ..core.errors import InstrumentUnavailable, LinkError
from .base import Driver, register

log = logging.getLogger(__name__)

QUANTITIES = {
    "voltage": ["voltage_r", "voltage_y", "voltage_b"],
    "current": ["current_r", "current_y", "current_b"],
    "power": ["active_power_r", "active_power_y", "active_power_b"],
    "energy": ["energy_active_import"],
    "frequency": ["frequency"],
}


@register("modbus", "pymodbus")
class Em4mMeter(Driver):
    def __init__(self, run: Any, settings: dict[str, Any]) -> None:
        super().__init__(run, settings)
        self.port: Any = None
        self.regs: dict[str, dict[str, Any]] = {}
        self.slave = int(settings.get("slave") or 1)
        self._rtu: Any = None
        self.phases = 3 if run.flags.get("three_phase") else 1

    def open(self) -> None:
        if not paths.add_sibling("energy_meter"):
            raise InstrumentUnavailable("the Energy Meter module (Test_Automation/Energy Meter) is not present")
        try:
            from energy_meter.communication import modbus_rtu, transport  # type: ignore[import-not-found]
        except Exception as exc:
            raise InstrumentUnavailable(f"Energy Meter module import failed: {exc}") from None
        port = str(self.settings.get("port") or "").strip()
        if not port:
            raise InstrumentUnavailable("modbus: no COM port set in the profile")
        map_rel = str(self.settings.get("map") or "selec/EM4M-3P-C-100A.json")
        map_path = paths.SIBLINGS["energy_meter"] / "energy_meter" / "config" / "manufacturers" / map_rel
        try:
            data = json.loads(map_path.read_text(encoding="utf-8"))
        except (OSError, ValueError) as exc:
            raise InstrumentUnavailable(f"meter map {map_rel}: {exc}") from None
        self.regs = {r["parameter"]: r for r in data.get("registers", []) if r.get("enabled", True)}
        self._rtu = modbus_rtu
        self.port = transport.SerialTransport(port, int(self.settings.get("baud") or 9600), 8,
                                              str(self.settings.get("parity") or "N"), 1)
        self._read_param("voltage_r")            # proves the meter answers

    def close(self) -> None:
        if self.port is not None:
            try:
                self.port.close()
            except Exception:
                log.debug("closing is best effort: the device or handle may already be gone", exc_info=True)  # reviewed
        self.port = None

    def connected(self) -> bool:
        return self.port is not None

    def link_ok(self) -> bool:
        return self.connected()

    def _read_param(self, name: str) -> float:
        reg = self.regs.get(name)
        if reg is None:
            raise InstrumentUnavailable(f"the meter map has no '{name}'")
        with self.lock:
            ex = self._rtu.transact(self.port, self.slave, int(reg.get("function_code", 4)), int(str(reg["address"]), 0),
                                    int(reg.get("register_count", 2)), float(self.settings.get("timeout_s") or 1.0))
        if ex.result != "ok":
            raise LinkError(f"meter {name}: {ex.result} {ex.message}")
        words = ex.registers
        if reg.get("word_order", "big") == "little":
            words = list(reversed(words))
        raw = b"".join(int(w).to_bytes(2, "big" if reg.get("byte_order", "big") == "big" else "little") for w in words)
        dt = str(reg.get("data_type", "float32"))
        if dt == "float32":
            v = struct.unpack(">f", raw[:4])[0]
        elif dt in ("uint32", "int32"):
            v = int.from_bytes(raw[:4], "big", signed=dt == "int32")
        else:
            v = int.from_bytes(raw[:2], "big", signed=dt == "int16")
        v = float(v) * float(reg.get("scaling_factor", 1.0))
        unit = str(reg.get("unit", ""))
        if unit.lower() == "kw":
            v *= 1000.0
        return v

    def read(self, quantity: str) -> Any:
        names = QUANTITIES.get(str(quantity))
        if names is None:
            raise InstrumentUnavailable(f"meter quantity '{quantity}'")
        values = [self._read_param(n) for n in names[: (self.phases if len(names) == 3 else 1)]]
        self.publish("can", {"src": "meter", "q": quantity, "v": values})
        if quantity == "power":
            return sum(values)
        if len(names) == 1:
            return values[0]
        return values

    def live(self) -> dict[str, Any]:
        return {q: self.read(q) for q in ("voltage", "current", "power", "energy")}
