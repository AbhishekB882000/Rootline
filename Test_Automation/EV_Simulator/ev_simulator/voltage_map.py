"""Which relays give 12 V, 9 V and 6 V on the CP: ``config/voltage_map.json``.

``main.py`` switches relay bits only; it does not say which bits make which CP voltage. That
depends on how the EV simulator is wired to the card, so it lives here, filled in once from a
measurement and saved with ``verified`` set when the CP voltages were checked on a scope or meter.

A voltage with ``null`` is not set up: its button stays disabled. The EV simulator's relays are
every bit that is on in at least one voltage; switching to a voltage writes those bits and leaves
every other relay of the card as it is.
"""
from __future__ import annotations

import json
import os
import tempfile
from dataclasses import dataclass, field
from pathlib import Path

from ev_simulator.relay_card import RELAY_COUNT, bits_text

VOLTAGES = ("12V", "9V", "6V")
#: CP states the positive level stands for (IEC 61851-1, with the EV simulator's resistors)
CP_STATE = {"12V": "State A: EV not connected", "9V": "State B: EV connected, not ready",
            "6V": "State C: EV ready, charging"}


class VoltageMapError(ValueError):
    pass


@dataclass
class VoltageMap:
    states: dict[str, frozenset[int] | None] = field(default_factory=lambda: dict.fromkeys(VOLTAGES))
    verified: bool = False
    verified_note: str = ""
    on_failure: str | None = None          # a voltage to go back to when a switch fails; None: leave the relays

    def __post_init__(self) -> None:
        self.validate()

    def validate(self) -> None:
        if set(self.states) != set(VOLTAGES):
            raise VoltageMapError(f"The voltage map needs exactly {', '.join(VOLTAGES)}")
        seen: dict[int, str] = {}
        for v in VOLTAGES:
            bits = self.states[v]
            if bits is None:
                continue
            bad = [b for b in bits if not 0 <= b < RELAY_COUNT]
            if bad:
                raise VoltageMapError(f"{v}: relay bits must be 0 to {RELAY_COUNT - 1}, not {bad}")
            key = self.mask_of_bits(bits)
            if key in seen:
                raise VoltageMapError(f"{seen[key]} and {v} use the same relays ({bits_text(key)}). "
                                      "Each voltage needs its own relay setting.")
            seen[key] = v
        if self.on_failure is not None and self.mask(self.on_failure) is None:
            raise VoltageMapError(f"'On failure' is {self.on_failure}, which has no relays set")

    @staticmethod
    def mask_of_bits(bits: frozenset[int]) -> int:
        return sum(1 << b for b in bits)

    def mask(self, voltage: str) -> int | None:
        bits = self.states.get(voltage)
        return None if bits is None else self.mask_of_bits(bits)

    def is_set(self, voltage: str) -> bool:
        return self.states.get(voltage) is not None

    @property
    def used_mask(self) -> int:
        """The EV simulator's relays: every bit on in at least one voltage."""
        return self.mask_of_bits(frozenset().union(*(b for b in self.states.values() if b is not None)))

    @property
    def any_set(self) -> bool:
        return any(b is not None for b in self.states.values())

    def target(self, voltage: str, relays_now: int) -> int:
        """The whole register after switching to ``voltage``: the simulator's bits replaced, the rest kept."""
        mask = self.mask(voltage)
        if mask is None:
            raise VoltageMapError(f"No relays are set up for {voltage}. Set them in Voltage map.")
        return (relays_now & ~self.used_mask & 0xFFFF) | mask

    def voltage_of(self, relays: int) -> str | None:
        """Which set-up voltage these relays give, or None (another combination, or no map)."""
        if not self.any_set:
            return None
        mine = relays & self.used_mask
        return next((v for v in VOLTAGES if self.mask(v) == mine), None)

    # ---- file ---------------------------------------------------------------------------

    def to_json(self) -> dict:
        return {
            "_about": "Relay bits (0-15, as in main.py) that are ON for each CP voltage. null = not set up. "
                      "Set 'verified' only after measuring the CP voltage of each state.",
            "states": {v: (None if b is None else sorted(b)) for v, b in self.states.items()},
            "verified": self.verified,
            "verified_note": self.verified_note,
            "on_failure": self.on_failure,
        }

    @classmethod
    def from_json(cls, data: dict) -> VoltageMap:
        if not isinstance(data, dict) or not isinstance(data.get("states"), dict):
            raise VoltageMapError("voltage_map.json must have a 'states' object")
        states: dict[str, frozenset[int] | None] = {}
        for v in VOLTAGES:
            raw = data["states"].get(v)
            if raw is None:
                states[v] = None
            elif isinstance(raw, list) and all(isinstance(b, int) and not isinstance(b, bool) for b in raw):
                states[v] = frozenset(raw)
            else:
                raise VoltageMapError(f"{v}: expected a list of relay bit numbers or null, not {raw!r}")
        on_failure = data.get("on_failure")
        if on_failure is not None and on_failure not in VOLTAGES:
            raise VoltageMapError(f"on_failure must be one of {', '.join(VOLTAGES)} or null, not {on_failure!r}")
        return cls(states, bool(data.get("verified", False)), str(data.get("verified_note", "")), on_failure)


def load(path: Path) -> VoltageMap:
    """The saved map; an empty one when the file doesn't exist yet."""
    if not path.exists():
        return VoltageMap()
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise VoltageMapError(f"Could not read {path.name}: {exc}") from exc
    return VoltageMap.from_json(data)


def save(vmap: VoltageMap, path: Path) -> None:
    """Written atomically (temp file + replace), as the other tools write their settings."""
    vmap.validate()
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix=path.name, suffix=".tmp", dir=path.parent)
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as f:
            json.dump(vmap.to_json(), f, indent=2)
            f.write("\n")
        os.replace(tmp, path)
    except BaseException:
        if os.path.exists(tmp):
            os.unlink(tmp)
        raise
