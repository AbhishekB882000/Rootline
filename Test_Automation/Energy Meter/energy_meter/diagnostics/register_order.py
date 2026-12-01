"""Register order check (pure): which byte / word order makes this meter's replies make sense.

Some manuals (e.g. Selec EM4M-3P-C-100A, OP3170-V01) give the addresses and "Float" but not the
order of the two registers of a value. With the wrong order every float decodes to nonsense
(1e-40, 4e9 ...). This check takes the raw register words the meter actually sent and decodes
them in all four orders. Physical limits decide which order is right: the frequency of the
supply must be 40-70 Hz, a voltage 20-1000 V, a power factor within -1..1, and a value that is
not exactly zero can't be smaller than 1e-6 or larger than 1e9.

Nothing here is read from a document or guessed: the answer comes only from the meter's
replies. Registers whose words are all zero say nothing (0 decodes to 0 in every order) and are
ignored. Applying the result changes only ``byte_order`` / ``word_order`` in the model's JSON
file; the map stays unverified until the readings are compared with the meter's display.
"""
from __future__ import annotations

import datetime as _dt
import json
import math
import os
import shutil
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from ..config.loader import MeterConfig, Register
from ..decoders.register_decoder import DecodeError, Layout, decode

ORDERS = (("big", "big"), ("big", "little"), ("little", "big"), ("little", "little"))   # (byte, word)
TINY, HUGE = 1e-6, 1e9

#: parameter (or prefix) -> (low, high, weight). Higher weight = a stronger clue.
LIMITS: tuple[tuple[str, float, float, int], ...] = (
    ("frequency", 40.0, 70.0, 4),
    ("voltage_", 20.0, 1000.0, 3),
    ("power_factor", -1.0001, 1.0001, 2),
    ("current_", -5000.0, 5000.0, 1),
)


def _limits(parameter: str) -> tuple[float, float, int]:
    for prefix, low, high, weight in LIMITS:
        if parameter == prefix or parameter.startswith(prefix):
            return low, high, weight
    return -HUGE, HUGE, 1


@dataclass(frozen=True)
class Sample:
    parameter: str
    raw: tuple[int, ...]
    value: float | None
    plausible: bool


@dataclass(frozen=True)
class Candidate:
    byte_order: str
    word_order: str
    score: int                     # weights of the readings that make sense
    plausible: int                 # how many readings make sense
    informative: int               # how many readings were not all zero
    samples: tuple[Sample, ...]
    current: bool = False          # the order the map uses now

    @property
    def label(self) -> str:
        words = "high register first" if self.word_order == "big" else "low register first"
        bytes_ = "MSB first" if self.byte_order == "big" else "LSB first"
        return f"{words}, {bytes_} (word_order {self.word_order!r}, byte_order {self.byte_order!r})"

    def value(self, parameter: str) -> float | None:
        return next((s.value for s in self.samples if s.parameter == parameter), None)


@dataclass(frozen=True)
class Check:
    candidates: tuple[Candidate, ...]          # best first
    best: Candidate | None                     # None = no clear answer
    verdict: str                               # one sentence for the window
    current_is_best: bool = False
    clues: tuple[str, ...] = field(default_factory=tuple)

    def to_dict(self) -> dict[str, Any]:
        def cand(c: Candidate) -> dict[str, Any]:
            return {"byte_order": c.byte_order, "word_order": c.word_order, "label": c.label, "score": c.score,
                    "plausible": c.plausible, "informative": c.informative, "current": c.current,
                    "samples": [{"parameter": s.parameter, "raw": [f"0x{w:04X}" for w in s.raw],
                                 "value": s.value, "plausible": s.plausible} for s in c.samples]}
        return {"verdict": self.verdict, "best": cand(self.best) if self.best else None,
                "current_is_best": self.current_is_best, "clues": list(self.clues),
                "candidates": [cand(c) for c in self.candidates]}


def _try(reg: Register, words: list[int], byte_order: str, word_order: str) -> float | None:
    layout = Layout(reg.layout.data_type, byte_order, word_order)
    try:
        value = decode(words, layout, reg.scaling_factor, reg.unit_factor)
    except DecodeError:
        return None
    return value if math.isfinite(value) else None


def _plausible(parameter: str, value: float | None) -> bool:
    if value is None:
        return False
    low, high, _w = _limits(parameter)
    if value != 0 and not TINY <= abs(value) <= HUGE:
        return False
    return low <= value <= high


def check(config: MeterConfig, raw: Mapping[str, Iterable[int]]) -> Check:
    """``raw``: parameter -> the register words last received for it (MeterService.raw_readings)."""
    regs = [r for r in config.registers if r.enabled and r.available and r.layout.registers >= 2]
    words = {r.parameter: list(raw.get(r.parameter) or []) for r in regs}
    usable = [r for r in regs if len(words[r.parameter]) == r.layout.registers and any(words[r.parameter])]
    current = {(r.layout.byte_order, r.layout.word_order) for r in regs}
    candidates: list[Candidate] = []
    for byte_order, word_order in ORDERS:
        samples, score, good = [], 0, 0
        for reg in usable:
            value = _try(reg, words[reg.parameter], byte_order, word_order)
            ok = _plausible(reg.parameter, value)
            samples.append(Sample(reg.parameter, tuple(words[reg.parameter]), value, ok))
            if ok:
                good += 1
                score += _limits(reg.parameter)[2]
        candidates.append(Candidate(byte_order, word_order, score, good, len(usable), tuple(samples),
                                    current == {(byte_order, word_order)}))
    candidates.sort(key=lambda c: (-c.score, not c.current))
    if not usable:
        return Check(tuple(candidates), None, "No multi-register value with data has been received yet: connect "
                                              "to the meter, wait for a few cycles and check again.")
    best, second = candidates[0], candidates[1]
    clues = tuple(f"{p}: " + "; ".join(f"word {c.word_order} / byte {c.byte_order} = {_fmt(c.value(p))}"
                                        for c in candidates)
                  for p in ("frequency", "voltage_r", "current_r", "active_power")
                  if any(s.parameter == p for s in best.samples))
    freq_seen = any(s.parameter == "frequency" for s in best.samples)
    freq_ok = any(s.parameter == "frequency" and s.plausible for s in best.samples)
    if best.score == second.score:
        return Check(tuple(candidates), None, "No single order fits better than the others (the readings may be "
                                              "too few or all zero). Put voltage on the meter and check again.",
                     clues=clues)
    if freq_seen and not freq_ok:
        return Check(tuple(candidates), None, "No order gives a frequency of 40-70 Hz: the addresses or the "
                                              "function code may be wrong, not only the order. See the raw words.",
                     clues=clues)
    if best.plausible < max(1, (best.informative + 1) // 2):
        return Check(tuple(candidates), None, f"Even the best order makes sense for only {best.plausible} of "
                                              f"{best.informative} readings: the map may be wrong beyond the order.",
                     clues=clues)
    if best.current:
        verdict = (f"The map's order is right: {best.plausible} of {best.informative} readings make sense"
                   f"{_freq(best)}.")
    else:
        verdict = (f"Use {best.label}: {best.plausible} of {best.informative} readings make sense{_freq(best)}, "
                   f"against {second.plausible} with the next best order.")
    return Check(tuple(candidates), best, verdict, best.current, clues)


def _fmt(value: float | None) -> str:
    return "-" if value is None else f"{value:.6g}"


def _freq(c: Candidate) -> str:
    hz = c.value("frequency")
    return f" (frequency {hz:.2f} Hz)" if hz is not None and _plausible("frequency", hz) else ""


# ---- applying the result ------------------------------------------------------------

def apply(config: MeterConfig, byte_order: str, word_order: str, evidence: str) -> Path:
    """Sets byte_order on every register and word_order on multi-register ones in the model's JSON
    (a .bak copy is kept), and notes the evidence. The verification status is not changed.
    Returns the backup path. Raises OSError / ValueError."""
    if (byte_order, word_order) not in ORDERS:
        raise ValueError("byte_order and word_order must be 'big' or 'little'.")
    path = Path(config.path)
    doc = json.loads(path.read_text(encoding="utf-8"))
    changed = 0
    for reg in doc.get("registers", []):
        count = int(reg.get("register_count", 1))
        if reg.get("byte_order") != byte_order:
            reg["byte_order"] = byte_order
            changed += 1
        if count >= 2 and reg.get("word_order") != word_order:
            reg["word_order"] = word_order
            changed += 1
    stamp = _dt.date.today().isoformat()
    verification = doc.setdefault("verification", {})
    note = (f"{stamp}: register order set to word_order '{word_order}', byte_order '{byte_order}' by the window's "
            f"register order check on a connected meter ({evidence}). Compare with the meter's display before "
            f"setting status to 'verified'.")
    verification["notes"] = (verification.get("notes", "").rstrip() + " " + note).strip()
    backup = path.with_suffix(".json.bak")
    shutil.copyfile(path, backup)
    tmp = path.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(doc, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    os.replace(tmp, path)
    return backup
