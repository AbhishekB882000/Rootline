"""Calibration engine (no UI): measure, compare, correct the gains, repeat, verify.

It runs as a job of the Bluetooth tool's ``CommandService`` (ble_ate.command_function.service),
so frames go one at a time over the existing BLE link with its timeouts, retries, logging and
link-drop detection; Stop is ``service.cancel()``. The reference values come from a callable
(the Energy Meter's MeterService snapshot, valid readings only).

The correction (confirmed for this charger, see config/charger_map.json and Calibration.txt):

    new gain = old gain x reference / charger reading        (gain = unsigned 32-bit integer)

applied per parameter, limited to ``max_step_pct`` per write and ``max_total_pct`` from the
original gain, and damped when an adjustment overshoots or makes the error worse. Voltages are
corrected first, then currents, then active power (the charger's power reading can depend on its
voltage and current). Every write is read back. Overall PASS only after an independent final
measurement in which every selected, applicable parameter is within the accuracy.
"""
from __future__ import annotations

import datetime as _dt
import math
from collections.abc import Callable, Generator
from dataclasses import dataclass, field, replace
from enum import Enum
from typing import Any

from ble_ate.command_function import codec, operations
from ble_ate.command_function.registry import Registry
from ble_ate.command_function.service import CommandService, Job, LogEntry, Pause, Result

from .mapping import ChargerMap, Parameter

ACCURACY_PRESETS = (0.5, 1.0, 1.5, 2.0)


class Status(Enum):
    PENDING = "PENDING"
    MEASURING = "MEASURING"
    CALIBRATING = "CALIBRATING"
    PASS = "PASS"
    FAIL = "FAIL"
    NOT_VALID = "NOT VALID"          # reference too small for a meaningful % (e.g. no load current)
    NOT_APPLICABLE = "N/A"           # Y / B on a single-phase charger
    SKIPPED = "SKIPPED"              # its kind is not selected for this run
    ERROR = "ERROR"


class CalError(Exception):
    """Stops the run: no further gain is written."""


@dataclass(frozen=True)
class Settings:
    accuracy_pct: float = 1.0
    kinds: tuple[str, ...] = ("voltage", "current", "power")
    phases: str = "auto"                 # auto / single / three
    max_rounds: int = 10                 # correction rounds for the whole charger
    max_param_iterations: int = 6        # writes per parameter
    samples: int = 3                     # readings averaged per measurement
    sample_interval_s: float = 1.0
    settle_s: float = 3.0                # after writing gains, before measuring
    stability_pct: float = 1.0           # max spread of the samples (% of their mean)
    stable_retries: int = 3
    max_step_pct: float = 10.0           # max gain change in one write
    max_total_pct: float = 25.0          # max gain change from the original
    max_default_pct: float = 30.0        # no gain is written further than this from the factory default
    min_reference: tuple[tuple[str, float], ...] = ()   # kind -> minimum reference (else the map's default)

    def problems(self) -> list[str]:
        out = []
        if not 0.01 <= self.accuracy_pct <= 20:
            out.append("Accuracy must be between 0.01 % and 20 %.")
        if not self.kinds:
            out.append("Select at least one of voltage, current or active power.")
        if self.phases not in ("auto", "single", "three"):
            out.append("Phase configuration must be auto, single or three.")
        for name, low, high in (("max_rounds", 1, 100), ("max_param_iterations", 1, 50), ("samples", 1, 50),
                                ("stable_retries", 1, 20)):
            if not low <= getattr(self, name) <= high:
                out.append(f"{name} must be {low}..{high}.")
        for name, low, high in (("sample_interval_s", 0.1, 60), ("settle_s", 0, 600), ("stability_pct", 0.01, 50),
                                ("max_step_pct", 0.1, 50), ("max_total_pct", 0.1, 90), ("max_default_pct", 0.1, 90)):
            if not low <= getattr(self, name) <= high:
                out.append(f"{name} must be {low:g}..{high:g}.")
        if self.max_step_pct > self.max_total_pct:
            out.append("The per-write limit can't be larger than the total limit.")
        if any(v <= 0 for _k, v in self.min_reference):
            out.append("Minimum reference values must be positive.")
        return out


@dataclass(frozen=True)
class Reading:
    reference: float
    charger: float
    ref_spread_pct: float = 0.0
    chg_spread_pct: float = 0.0
    samples: int = 1

    @property
    def difference(self) -> float:
        return self.charger - self.reference

    @property
    def error_pct(self) -> float:
        return abs(self.charger - self.reference) / abs(self.reference) * 100 if self.reference else math.inf


def error_pct(charger: float, reference: float) -> float | None:
    """|charger - reference| / |reference| x 100; None when the reference is 0."""
    if reference == 0 or not math.isfinite(reference) or not math.isfinite(charger):
        return None
    return abs(charger - reference) / abs(reference) * 100


def next_gain(gain: int, reference: float, charger: float, *, damping: float = 1.0, max_step_pct: float = 10.0,
              original: int | None = None, max_total_pct: float = 25.0, gain_min: int = 1,
              gain_max: int = 0xFFFFFFFF, default: int | None = None,
              max_default_pct: float = 30.0) -> tuple[int, float]:
    """The next gain and the factor applied. Raises CalError when it can't be corrected safely."""
    if charger == 0 or not math.isfinite(charger) or not math.isfinite(reference):
        raise CalError("the charger reads 0 or an invalid number, so a gain factor can't be calculated")
    ratio = reference / charger
    if ratio <= 0:
        raise CalError("the charger and the meter read opposite signs (check the CT / wiring direction)")
    step = 1 + (ratio - 1) * damping
    limit = max_step_pct / 100
    step = min(max(step, 1 - limit), 1 + limit)
    new = round(gain * step)
    if new == gain:
        new = gain + (1 if step > 1 else -1)
    base = original if original else gain
    if abs(new / base - 1) * 100 > max_total_pct + 1e-9:
        raise CalError(f"the correction would move the gain {abs(new / base - 1) * 100:.1f} % from the original "
                       f"(limit {max_total_pct:g} %)")
    if default and abs(new / default - 1) * 100 > max_default_pct + 1e-9:
        raise CalError(f"the new gain 0x{new:08X} would be {abs(new / default - 1) * 100:.1f} % from the factory "
                       f"default 0x{default:08X} (limit {max_default_pct:g} %)")
    if not gain_min <= new <= gain_max:
        raise CalError(f"the new gain 0x{new:X} is outside 0x{gain_min:X}..0x{gain_max:X}")
    return new, step


def from_default_pct(gain: int | None, default: int | None) -> float | None:
    """How far a gain is from the factory default, in %."""
    return None if gain is None or not default else (gain / default - 1) * 100


@dataclass
class ParamState:
    param: Parameter
    status: Status = Status.PENDING
    applicable: bool = True
    selected: bool = True
    meter_param: str | None = None
    original_gain: int | None = None
    gain: int | None = None
    iterations: int = 0
    initial: Reading | None = None
    last: Reading | None = None
    final: Reading | None = None
    damping: float = 1.0
    worse_streak: int = 0
    gave_up: bool = False
    note: str = ""
    history: list[dict[str, Any]] = field(default_factory=list)

    @property
    def active(self) -> bool:
        return self.applicable and self.selected

    @property
    def error(self) -> float | None:
        return error_pct(self.last.charger, self.last.reference) if self.last else None


@dataclass
class RunState:
    status: str = "idle"                 # idle / running / paused / done / stopped / error
    result: str = ""                     # PASS / FAIL / STOPPED / ERROR (when finished)
    message: str = ""
    mode: str = "hardware"               # hardware / simulation
    verify_only: bool = False
    settings: Settings = Settings()
    single_phase: bool | None = None
    detected_phases: str = ""
    charger: dict[str, str] = field(default_factory=dict)
    meter: dict[str, str] = field(default_factory=dict)
    round: int = 0
    stage: str = ""
    current: str = ""
    started: _dt.datetime | None = None
    finished: _dt.datetime | None = None
    params: dict[str, ParamState] = field(default_factory=dict)
    other_gains: dict[str, dict[str, Any]] = field(default_factory=dict)   # read only: label, read, default
    log: list[tuple[_dt.datetime, str, str]] = field(default_factory=list)

    def active(self) -> list[ParamState]:
        return [s for s in self.params.values() if s.active]

    def counts(self) -> dict[str, int]:
        out = {s.value: 0 for s in Status}
        for s in self.params.values():
            out[s.status.value] += 1
        return out


Step = Generator[Any, Any, Any]


class Engine:
    def __init__(self, service: CommandService, registry: Registry, cmap: ChargerMap,
                 reference: Callable[[], dict[str, float]], meter_supported: set[str], settings: Settings, *,
                 mode: str = "hardware", charger: dict[str, str] | None = None, meter: dict[str, str] | None = None,
                 on_change: Callable[[RunState], None] = lambda s: None) -> None:
        self.service, self.registry, self.map = service, registry, cmap
        self.reference, self.meter_supported = reference, set(meter_supported)
        self.on_change = on_change
        self.paused = False
        self.state = RunState(mode=mode, settings=settings, charger=dict(charger or {}), meter=dict(meter or {}),
                              params={p.id: ParamState(p) for p in cmap.parameters})

    # ---- helpers ---------------------------------------------------------------------

    def log(self, level: str, text: str) -> None:
        self.state.log.append((_dt.datetime.now(), level, text))
        self._changed()

    def _changed(self) -> None:
        self.on_change(self.state)

    def _min_reference(self, kind: str) -> float:
        custom = dict(self.state.settings.min_reference)
        return custom.get(kind, self.map.kind(kind).min_reference)

    def _checkpoint(self) -> Step:
        """Pause is only honoured here: between requests, never inside a write + read-back."""
        if self.paused and self.state.status == "running":
            self.state.status = "paused"
            self.log("INFO", "Paused. Nothing is sent until Resume.")
        while self.paused:
            yield Pause(0.25)
        if self.state.status == "paused":
            self.state.status = "running"
            self.log("INFO", "Resumed.")

    def _get(self, code: int, sub: int, what: str) -> Step:
        command = self.registry.by_code(code, sub)
        entry: LogEntry = yield from self.service.exchange(command, "GET", codec.get_frame(code, sub))
        if not entry.result.good or entry.rx is None or len(entry.rx) < codec.FRAME_LEN:
            raise CalError(f"{what}: GET 0x{code:02X} failed: {entry.message or entry.result.value}")
        return entry.rx

    # ---- the run ------------------------------------------------------------------------

    def job(self, verify_only: bool = False) -> Job:
        st = self.state
        st.verify_only, st.status, st.started = verify_only, "running", _dt.datetime.now()
        st.message, st.result = "", ""
        cfg = st.settings
        try:
            if problems := cfg.problems():
                raise CalError(" ".join(problems))
            self.log("INFO", f"{'Accuracy check' if verify_only else 'Calibration'} started ({st.mode}); target "
                             f"±{cfg.accuracy_pct:g} %.")
            yield from self._identify()
            yield from self._read_gains("original")
            st.stage = "Initial measurement"
            initial = yield from self._measure()
            self._evaluate(initial, initial_run=True)
            if verify_only:
                return self._finish_verification(initial)
            while True:
                targets = self._targets()
                if not targets:
                    st.stage = "Final verification"
                    self.log("INFO", "Every parameter is within the accuracy: independent final measurement.")
                    yield Pause(cfg.sample_interval_s)
                    final = yield from self._measure()
                    self._evaluate(final)
                    if self._targets() and st.round < cfg.max_rounds:
                        self.log("WARNING", "The final measurement found parameters outside the accuracy again.")
                        continue
                    return (yield from self._finish(final))
                if st.round >= cfg.max_rounds:
                    st.stage = "Final measurement"
                    final = yield from self._measure()
                    self._evaluate(final)
                    st.message = f"Maximum of {cfg.max_rounds} rounds reached."
                    return (yield from self._finish(final))
                st.round += 1
                kind = self.map.kind(targets[0].param.kind)
                st.stage = f"Round {st.round}: {kind.title.lower()}"
                self.log("INFO", f"Round {st.round}: correcting {', '.join(t.param.label for t in targets)}.")
                before = {t.param.id: t.last for t in targets}
                for target in targets:
                    yield from self._checkpoint()
                    yield from self._correct(target)
                if cfg.settle_s:
                    self.log("INFO", f"Waiting {cfg.settle_s:g} s for the readings to settle.")
                    yield Pause(cfg.settle_s)
                measured = yield from self._measure()
                self._evaluate(measured)
                self._convergence(targets, before)
        except CalError as exc:
            return self._abort(str(exc))
        except GeneratorExit:
            self._stopped()
            raise

    def defaults_job(self) -> Job:
        """Writes the factory default gains of the applicable parameters (phases from the charger
        or Settings), each read back. The originals are read and saved first."""
        st = self.state
        st.status, st.started, st.stage = "running", _dt.datetime.now(), "Factory default gains"
        try:
            rx = yield from self._get(self.map.phase_code, self.map.phase_sub, "Phase configuration")
            value = rx[self.map.phase_byte]
            detected = ("single" if value == self.map.phase_single else
                        "three" if value == self.map.phase_three else "")
            chosen = st.settings.phases if st.settings.phases != "auto" else detected
            if not chosen:
                raise CalError(f"The charger's phase configuration reads 0x{value:02X}: choose it in Settings.")
            st.single_phase, st.detected_phases = chosen == "single", detected or f"0x{value:02X}"
            defaults = self.map.defaults(st.single_phase)
            for pid, ps in st.params.items():
                ps.applicable = pid in defaults
                ps.status = Status.PENDING if ps.applicable else Status.NOT_APPLICABLE
            yield from self._read_gains("original")
            for pid, gain in defaults.items():
                ps = st.params[pid]
                if ps.gain == gain:
                    ps.status = Status.PASS
                    self.log("INFO", f"{ps.param.label}: already at the factory default 0x{gain:08X}.")
                    continue
                yield from self._write(ps, gain, restore=True)
                ps.status = Status.PASS
            st.status, st.result, st.finished = "done", "RESTORED", _dt.datetime.now()
            st.message = (f"Factory default gains written and verified for {len(defaults)} parameter(s) "
                          f"({'single' if st.single_phase else 'three'} phase).")
            self.log("SUCCESS", st.message)
            return self.service._outcome(Result.OK, st.message)
        except CalError as exc:
            return self._abort(str(exc))
        except GeneratorExit:
            self._stopped()
            raise

    def restore_job(self, gains: dict[str, int]) -> Job:
        """Writes the given gains (normally the session's originals) back, each read back."""
        st = self.state
        st.status, st.started, st.stage = "running", _dt.datetime.now(), "Restore original gains"
        try:
            for pid, gain in gains.items():
                ps = st.params[pid]
                yield from self._write(ps, int(gain), restore=True)
            st.status, st.result, st.finished = "done", "RESTORED", _dt.datetime.now()
            st.message = f"Original gains written back and verified for {len(gains)} parameter(s)."
            self.log("SUCCESS", st.message)
            return self.service._outcome(Result.OK, st.message)
        except CalError as exc:
            return self._abort(str(exc))
        except GeneratorExit:
            self._stopped()
            raise

    # ---- steps ------------------------------------------------------------------------------

    def _identify(self) -> Step:
        st, cmap = self.state, self.map
        st.stage = "Identify charger"
        rx = yield from self._get(cmap.phase_code, cmap.phase_sub, "Phase configuration")
        value = rx[cmap.phase_byte]
        detected = "single" if value == cmap.phase_single else "three" if value == cmap.phase_three else ""
        st.detected_phases = detected or f"unknown (D{cmap.phase_byte} = 0x{value:02X})"
        self.log("INFO", f"Charger reports {st.detected_phases} phase (0x{cmap.phase_code:02X}).")
        wanted = st.settings.phases
        if wanted == "auto":
            if not detected:
                raise CalError(f"The charger's phase configuration reads D{cmap.phase_byte} = 0x{value:02X}, which "
                               f"is neither single nor three phase: choose it in Settings.")
            chosen = detected
        else:
            chosen = wanted
            if detected and detected != wanted:
                self.log("WARNING", f"Using {wanted} phase as selected, although the charger reports {detected}.")
        st.single_phase = chosen == "single"
        for pid, ps in st.params.items():
            ps.applicable = not st.single_phase or ps.param.phase == "R"
            ps.selected = ps.param.kind in st.settings.kinds
            ps.status = (Status.PENDING if ps.active else Status.NOT_APPLICABLE if not ps.applicable
                         else Status.SKIPPED)
            ps.meter_param = next((m for m in ps.param.meter_choices(st.single_phase) if m in self.meter_supported),
                                  None)
        missing = [ps.param.label for ps in st.active() if ps.meter_param is None]
        if missing:
            raise CalError(f"The selected energy meter doesn't provide a reference for {', '.join(missing)}: choose "
                           f"a meter that measures them, or don't select that kind.")
        for key, code in (("serial", cmap.serial_code), ("firmware", cmap.firmware_code)):
            if code is None or key in st.charger:
                continue
            try:
                st.charger[key] = yield from self._read_text(code)
            except CalError as exc:
                self.log("WARNING", f"Charger {key} not read: {exc}")
        for other in cmap.other_gains:            # read only: compared with the factory default, never written
            try:
                rx = yield from self._get(other.code, cmap.gain_get_sub, other.label)
            except CalError as exc:
                self.log("WARNING", f"{other.label} gain not read: {exc}")
                continue
            gain = cmap.decode_gain(rx[4:8])
            st.other_gains[other.id] = {"label": other.label, "command": f"0x{other.code:02X} {other.name}",
                                        "read": gain, "default": other.default_gain}
            if other.default_gain is not None:
                dev = from_default_pct(gain, other.default_gain)
                self.log("INFO" if gain == other.default_gain else "WARNING",
                         f"{other.label} gain (0x{other.code:02X}) = 0x{gain:08X}: "
                         + ("the factory default." if gain == other.default_gain else
                            f"{dev:+.2f} % from the factory default 0x{other.default_gain:08X} (not changed by the "
                            f"calibration)."))
        self._changed()

    def _read_text(self, code: int) -> Step:
        command = self.registry.by_code(code)
        subs = operations.ascii_get_subs(command) if command else []
        if subs:
            parts = []
            for sub in subs:
                parts.append((yield from self._get(code, sub, command.name)))
            return codec.join_ascii(parts).strip()
        rx = yield from self._get(code, command.get_options[0].value if command and command.get_options else 0,
                                  command.name if command else f"0x{code:02X}")
        return codec.decode_value(command, rx[3], rx).text if command else codec.to_hex(rx[4:8])

    def _read_gains(self, which: str) -> Step:
        st, cmap = self.state, self.map
        st.stage = "Read gains"
        for ps in st.active():
            p = ps.param
            rx = yield from self._get(p.gain_code, cmap.gain_get_sub, f"{p.label} gain")
            gain = cmap.decode_gain(rx[4:8])
            if not cmap.gain_min <= gain <= cmap.gain_max or gain == 0xFFFFFFFF:
                raise CalError(f"{p.label}: {p.gain_name} reads 0x{gain:08X}, which is not a valid gain. Nothing "
                               f"was written.")
            if which == "original":
                ps.original_gain = ps.gain = gain
            elif gain != ps.gain:
                raise CalError(f"{p.label}: {p.gain_name} reads 0x{gain:08X}, expected 0x{ps.gain:08X}.")
        if which == "original":
            limit = st.settings.max_default_pct
            parts = []
            for ps in st.active():
                dev = from_default_pct(ps.original_gain, ps.param.default_gain)
                parts.append(f"{ps.param.label} 0x{ps.original_gain:08X}" + ("" if dev is None else f" ({dev:+.2f} % "
                                                                               f"from default)"))
                if dev is not None and abs(dev) > limit:
                    self.log("WARNING", f"{ps.param.label}: the original gain 0x{ps.original_gain:08X} is {dev:+.1f} % "
                                        f"from the factory default 0x{ps.param.default_gain:08X} (limit {limit:g} %). "
                                        f"Corrections must bring it back within the limit; consider Factory defaults "
                                        f"first.")
            self.log("INFO", "Original gains: " + ", ".join(parts))
        self._changed()

    def _measure(self) -> Step:
        """Averages ``samples`` readings of every applicable parameter, charger and meter together."""
        st, cfg = self.state, self.state.settings
        params = [ps for ps in st.params.values() if ps.applicable]
        for ps in params:
            if ps.active and ps.status not in (Status.NOT_VALID,):
                ps.status = Status.MEASURING if ps.status in (Status.PENDING, Status.MEASURING) else ps.status
        self._changed()
        for attempt in range(1, cfg.stable_retries + 1):
            charger: dict[str, list[float]] = {ps.param.id: [] for ps in params}
            reference: dict[str, list[float]] = {ps.param.id: [] for ps in params}
            for n in range(cfg.samples):
                yield from self._checkpoint()
                if n:
                    yield Pause(cfg.sample_interval_s)
                before = self.reference()
                values = {}
                for ps in params:
                    st.current = ps.param.label
                    rx = yield from self._get(ps.param.reading_code, 0x00, f"{ps.param.label} reading")
                    value = self.map.decode_reading(rx[4:8])
                    if not math.isfinite(value):
                        raise CalError(f"{ps.param.label}: the charger sent {codec.to_hex(rx[4:8])}, not a number.")
                    values[ps.param.id] = value
                after = self.reference()
                for ps in params:
                    charger[ps.param.id].append(values[ps.param.id])
                    if ps.meter_param and ps.meter_param in before and ps.meter_param in after:
                        reference[ps.param.id].append((before[ps.meter_param] + after[ps.meter_param]) / 2
                                                      * ps.param.meter_factor)
            results: dict[str, Reading | None] = {}
            unstable = []
            for ps in params:
                ch, ref = charger[ps.param.id], reference[ps.param.id]
                if len(ref) < cfg.samples:
                    if ps.active:
                        raise CalError(f"The energy meter gave no valid {ps.meter_param} reading for {ps.param.label} "
                                       f"(stale, invalid or RS485 lost). Nothing more is written.")
                    results[ps.param.id] = None
                    continue
                reading = Reading(_mean(ref), _mean(ch), _spread(ref), _spread(ch), cfg.samples)
                results[ps.param.id] = reading
                big_enough = abs(reading.reference) >= self._min_reference(ps.param.kind)
                if ps.active and big_enough and max(reading.ref_spread_pct, reading.chg_spread_pct) > cfg.stability_pct:
                    unstable.append(f"{ps.param.label} (meter {reading.ref_spread_pct:.2f} %, charger "
                                    f"{reading.chg_spread_pct:.2f} %)")
            if not unstable:
                st.current = ""
                return results
            self.log("WARNING", f"Readings not stable (limit {cfg.stability_pct:g} %): {', '.join(unstable)}. "
                                f"Measuring again ({attempt}/{cfg.stable_retries}).")
        raise CalError(f"Readings stayed unstable after {cfg.stable_retries} attempts: {', '.join(unstable)}. "
                       f"Steady the source and load, or raise the stability tolerance.")

    def _evaluate(self, results: dict[str, Reading | None], initial_run: bool = False) -> None:
        st, cfg = self.state, self.state.settings
        for pid, reading in results.items():
            ps = st.params[pid]
            ps.last = reading
            if initial_run:
                ps.initial = reading
            if not ps.active:
                continue
            if reading is None:
                ps.status, ps.note = Status.ERROR, "no reference reading"
                continue
            minimum = self._min_reference(ps.param.kind)
            if abs(reading.reference) < minimum:
                unit = self.map.kind(ps.param.kind).unit
                ps.status = Status.NOT_VALID
                ps.note = (f"reference {reading.reference:.3g} {unit} is below the minimum {minimum:g} {unit}: "
                           f"{'apply a load' if ps.param.kind != 'voltage' else 'apply voltage'} to calibrate it")
                continue
            error = reading.error_pct
            if error <= cfg.accuracy_pct:
                ps.status, ps.note = Status.PASS, ""
            elif not ps.gave_up:
                ps.status = Status.FAIL
        self.log("INFO", "Measured: " + "; ".join(
            f"{ps.param.label} meter {ps.last.reference:.4g} charger {ps.last.charger:.4g} "
            f"error {ps.last.error_pct:.3f} %" for ps in st.active() if ps.last and ps.last.reference))

    def _targets(self) -> list[ParamState]:
        """Failing parameters of the first kind (voltage, current, power) that has any."""
        failing = [ps for ps in self.state.active() if ps.status is Status.FAIL and not ps.gave_up]
        if not failing:
            return []
        first = min(self.map.kind(ps.param.kind).order for ps in failing)
        blocked = [ps for ps in self.state.active() if ps.status in (Status.NOT_VALID, Status.ERROR)
                   and self.map.kind(ps.param.kind).order < first]
        if blocked:
            # e.g. a voltage can't be measured: correcting power on top of it would be guesswork
            for ps in failing:
                if self.map.kind(ps.param.kind).order > min(self.map.kind(b.param.kind).order for b in blocked):
                    ps.gave_up, ps.note = True, "not corrected: an earlier parameter could not be calibrated"
            failing = [ps for ps in failing if not ps.gave_up]
            if not failing:
                return []
            first = min(self.map.kind(ps.param.kind).order for ps in failing)
        return [ps for ps in failing if self.map.kind(ps.param.kind).order == first]

    def _correct(self, ps: ParamState) -> Step:
        cfg, cmap = self.state.settings, self.map
        if ps.iterations >= cfg.max_param_iterations:
            ps.gave_up, ps.status = True, Status.FAIL
            ps.note = f"not within ±{cfg.accuracy_pct:g} % after {ps.iterations} corrections"
            self.log("ERROR", f"{ps.param.label}: {ps.note}.")
            return
        reading = ps.last
        try:
            new, step = next_gain(ps.gain, reading.reference, reading.charger, damping=ps.damping,
                                  max_step_pct=cfg.max_step_pct, original=ps.original_gain,
                                  max_total_pct=cfg.max_total_pct, gain_min=cmap.gain_min, gain_max=cmap.gain_max,
                                  default=ps.param.default_gain, max_default_pct=cfg.max_default_pct)
        except CalError as exc:
            ps.gave_up, ps.status, ps.note = True, Status.FAIL, str(exc)
            self.log("ERROR", f"{ps.param.label}: not corrected: {exc}.")
            return
        ps.status = Status.CALIBRATING
        ps.iterations += 1
        self.state.current = ps.param.label
        self.log("INFO", f"{ps.param.label}: error {reading.error_pct:.3f} % (meter {reading.reference:.4g}, charger "
                         f"{reading.charger:.4g}); gain 0x{ps.gain:08X} x {step:.6f} = 0x{new:08X}"
                         f"{f' (damped x{ps.damping:g})' if ps.damping < 1 else ''}.")
        yield from self._write(ps, new, step=step, reading=reading)

    def _write(self, ps: ParamState, new: int, *, step: float | None = None, reading: Reading | None = None,
               restore: bool = False) -> Step:
        p, cmap = ps.param, self.map
        command = self.registry.by_code(p.gain_code, cmap.gain_set_sub)
        data = cmap.encode_gain(new)
        written: LogEntry = yield from self.service.exchange(command, "SET",
                                                             codec.build_frame(p.gain_code, cmap.gain_set_sub, data))
        if not written.result.good:
            raise CalError(f"{p.label}: SET {p.gain_name} 0x{new:08X} failed: {written.message or written.result.value}. "
                           f"Calibration stopped; nothing else was written.")
        rx = yield from self._get(p.gain_code, cmap.gain_get_sub, f"{p.label} gain read-back")
        if rx[4:8] != data:
            raise CalError(f"{p.label}: wrote {codec.to_hex(data)} to {p.gain_name}, read back {codec.to_hex(rx[4:8])}. "
                           f"Calibration stopped.")
        old, ps.gain = ps.gain, new
        ps.history.append({"time": _dt.datetime.now().isoformat(timespec="seconds"), "round": self.state.round,
                           "old_gain": old, "new_gain": new, "factor": step, "restore": restore,
                           "reference": reading.reference if reading else None,
                           "charger": reading.charger if reading else None,
                           "error_pct": reading.error_pct if reading else None})
        self.log("SUCCESS", f"{p.label}: {p.gain_name} = 0x{new:08X} written and read back"
                            f"{' (restored)' if restore else ''}.")

    def _convergence(self, targets: list[ParamState], before: dict[str, Reading | None]) -> None:
        cfg = self.state.settings
        for ps in targets:
            prev, now = before.get(ps.param.id), ps.last
            if ps.status is not Status.FAIL or prev is None or now is None or not now.reference:
                continue
            worse = now.error_pct > prev.error_pct
            overshoot = (prev.charger - prev.reference) * (now.charger - now.reference) < 0
            if worse or overshoot:
                ps.damping = max(0.125, ps.damping / 2)
            ps.worse_streak = ps.worse_streak + 1 if worse else 0
            if ps.worse_streak >= 2:
                ps.gave_up = True
                ps.note = (f"error grew twice in a row ({prev.error_pct:.3f} % -> {now.error_pct:.3f} %): the gain "
                           f"doesn't converge")
                self.log("ERROR", f"{ps.param.label}: {ps.note}. No more corrections for it.")
            elif ps.iterations >= cfg.max_param_iterations:
                ps.gave_up = True
                ps.note = f"not within ±{cfg.accuracy_pct:g} % after {ps.iterations} corrections"
                self.log("ERROR", f"{ps.param.label}: {ps.note}.")

    # ---- endings -------------------------------------------------------------------------------

    def _finish(self, final: dict[str, Reading | None]) -> Step:
        st = self.state
        for ps in st.active():
            ps.final = final.get(ps.param.id)
        yield from self._read_gains("verify")          # the charger holds the gains we think it does
        active = st.active()
        passed = [ps for ps in active if ps.status is Status.PASS]
        st.result = "PASS" if active and len(passed) == len(active) else "FAIL"
        failed = [f"{ps.param.label} ({ps.status.value}{': ' + ps.note if ps.note else ''})"
                  for ps in active if ps.status is not Status.PASS]
        text = (f"All {len(active)} parameters within ±{st.settings.accuracy_pct:g} % after final verification."
                if st.result == "PASS" else f"Not calibrated: {'; '.join(failed)}.")
        st.message = f"{st.message} {text}".strip()
        st.status, st.finished, st.stage, st.current = "done", _dt.datetime.now(), "Finished", ""
        self.log("SUCCESS" if st.result == "PASS" else "ERROR", f"Calibration {st.result}. {st.message}")
        return self.service._outcome(Result.OK if st.result == "PASS" else Result.VERIFY_FAIL, st.message)

    def _finish_verification(self, final: dict[str, Reading | None]) -> Any:
        st = self.state
        for ps in st.active():
            ps.final = final.get(ps.param.id)
        active = st.active()
        st.result = "PASS" if active and all(ps.status is Status.PASS for ps in active) else "FAIL"
        st.message = (f"Accuracy check: {sum(ps.status is Status.PASS for ps in active)} of {len(active)} within "
                      f"±{st.settings.accuracy_pct:g} %. No gain was changed.")
        st.status, st.finished, st.stage, st.current = "done", _dt.datetime.now(), "Finished", ""
        self.log("SUCCESS" if st.result == "PASS" else "WARNING", st.message)
        return self.service._outcome(Result.OK if st.result == "PASS" else Result.VERIFY_FAIL, st.message)

    def _abort(self, reason: str) -> Any:
        st = self.state
        st.status, st.result, st.finished, st.current = "error", "ERROR", _dt.datetime.now(), ""
        st.message = reason
        for ps in st.active():
            if ps.status in (Status.PENDING, Status.MEASURING, Status.CALIBRATING):
                ps.status = Status.ERROR
        self.log("ERROR", f"Stopped: {reason}")
        return self.service._outcome(Result.ERROR, reason)

    def _stopped(self) -> None:
        st = self.state
        st.status, st.result, st.finished, st.current = "stopped", "STOPPED", _dt.datetime.now(), ""
        st.message = "Stopped by the operator. Gains written so far stay on the charger (see the session record)."
        self.log("WARNING", st.message)


def _mean(values: list[float]) -> float:
    return sum(values) / len(values)


def _spread(values: list[float]) -> float:
    mean = _mean(values)
    return (max(values) - min(values)) / abs(mean) * 100 if mean else 0.0


__all__ = ["ACCURACY_PRESETS", "CalError", "Engine", "ParamState", "Reading", "RunState", "Settings", "Status",
           "error_pct", "from_default_pct", "next_gain", "replace"]
