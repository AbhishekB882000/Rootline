"""Simulation mode: a simulated charger on the BLE side and a matching simulated meter.

The simulated charger answers the same frames the real one does (gains as uint32, readings as
big-endian floats, phase count in 0x56 D7). Its gains start at the factory defaults from the
calibration map, and its readings follow its gains:

    reading = true value x (gain / correct gain)

so a gain that is off by +3 % reads 3 % high. The simulated meter (energy_meter.simulator) is
built from the selected meter's register map with the same true values, so the whole path,
register decoding included, runs as it would on hardware. Nothing reaches a real charger.

Faults for testing: unstable readings, a rejected gain write, a read-back mismatch, a link drop
after N frames, and a gain that has no effect (never converges).
"""
from __future__ import annotations

import random
import struct
from collections.abc import Callable
from dataclasses import dataclass, field

from .mapping import ChargerMap

NOMINAL_GAIN = 0x00400000

TRUE_VALUES = {"R": (230.4, 16.02, 0.985), "Y": (229.1, 15.87, 0.982), "B": (231.7, 16.21, 0.979)}   # V, A, PF
#: How far each parameter's starting gain is off (fraction): readings are this much high or low.
DEFAULT_ERRORS = {"voltage_r": 0.032, "voltage_y": -0.021, "voltage_b": 0.015, "current_r": -0.045,
                  "current_y": 0.027, "current_b": 0.008, "power_r": 0.052, "power_y": -0.034, "power_b": 0.019}
FAULTS = ("", "unstable", "reject_write", "readback_mismatch", "disconnect", "no_effect", "no_load")


def true_values(phase: str, no_load: bool = False) -> dict[str, float]:
    v, i, pf = TRUE_VALUES[phase]
    i = 0.0 if no_load else i
    return {"voltage": v, "current": i, "power": v * i * pf}


def meter_values(single_phase: bool, no_load: bool = False) -> dict[str, float]:
    """The same true values in the energy meter's standard units (V, A, kW), for SimulatedMeter."""
    out: dict[str, float] = {}
    total = 0.0
    for phase in ("R",) if single_phase else ("R", "Y", "B"):
        t = true_values(phase, no_load)
        p = phase.lower()
        out[f"voltage_{p}"], out[f"current_{p}"], out[f"active_power_{p}"] = t["voltage"], t["current"], t["power"] / 1000
        total += t["power"] / 1000
    out["active_power"] = total
    out["frequency"] = 50.0
    return out


@dataclass
class SimulatedCharger:
    cmap: ChargerMap
    single_phase: bool = False
    errors: dict[str, float] = field(default_factory=lambda: dict(DEFAULT_ERRORS))
    fault: str = ""
    disconnect_after: int = 40
    noise_pct: float = 0.0
    seed: int = 1

    def __post_init__(self) -> None:
        # it starts at the factory default gains; the correct gain is off from that by ``errors``
        self.defaults = {p.id: p.default_gain or NOMINAL_GAIN for p in self.cmap.parameters}
        self.gains = dict(self.defaults)
        self.correct = {pid: round(g / (1 + self.errors.get(pid, 0.0))) for pid, g in self.defaults.items()}
        self.other = {o.code: o.default_gain or NOMINAL_GAIN for o in self.cmap.other_gains}
        self.frames = 0
        self.writes: list[tuple[str, int]] = []
        self._random = random.Random(self.seed)
        self.on_disconnect: Callable[[], None] = lambda: None
        self._by_reading = {p.reading_code: p for p in self.cmap.parameters}
        self._by_gain = {p.gain_code: p for p in self.cmap.parameters}

    def reading(self, pid: str) -> float:
        p = self.cmap.by_id(pid)
        if self.single_phase and p.phase != "R":
            return 0.0
        true = true_values(p.phase, self.fault == "no_load")[p.kind]
        gain = self.defaults[pid] if self.fault == "no_effect" else self.gains[pid]
        value = true * gain / self.correct[pid]
        noise = 3.0 if self.fault == "unstable" else self.noise_pct
        if noise:
            value *= 1 + self._random.uniform(-noise, noise) / 100
        return value

    def respond(self, frame: bytes) -> bytes | None:
        """The reply to one 8-byte frame (None = no reply)."""
        self.frames += 1
        if self.fault == "disconnect" and self.frames > self.disconnect_after:
            self.on_disconnect()
            return None
        code, sub, data = frame[2], frame[3], frame[4:8]
        head = frame[:4]
        cmap = self.cmap
        if code == cmap.phase_code:
            reply = bytearray(4)
            reply[cmap.phase_byte - 4] = cmap.phase_single if self.single_phase else cmap.phase_three
            return head + bytes(reply)
        if code in self._by_reading:
            return head + struct.pack(">f", self.reading(self._by_reading[code].id))
        if code in self._by_gain:
            p = self._by_gain[code]
            if sub == cmap.gain_get_sub:
                gain = self.gains[p.id]
                if self.fault == "readback_mismatch" and self.writes:
                    gain ^= 0x10
                return head + cmap.encode_gain(gain)
            if sub == cmap.gain_set_sub:
                if self.fault == "reject_write":
                    return head + b"\xFF" * 4
                self.gains[p.id] = cmap.decode_gain(data)
                self.writes.append((p.id, self.gains[p.id]))
                return frame
        if code in self.other and sub == cmap.gain_get_sub:
            return head + cmap.encode_gain(self.other[code])
        if cmap.serial_code is not None and code == cmap.serial_code:
            text = b"SIMCHG000000001".ljust(16, b"\0")
            return head + text[(sub >> 4) * 4:(sub >> 4) * 4 + 4]
        if cmap.firmware_code is not None and code == cmap.firmware_code:
            return head + bytes((0, 2, 4, 1))
        return frame


__all__ = ["DEFAULT_ERRORS", "FAULTS", "NOMINAL_GAIN", "SimulatedCharger", "meter_values", "true_values"]
