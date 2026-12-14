"""Manual implementations: the engineer does the action when prompted (Done / Skip / Abort), or
types the reading. They are used when the instrument is set to 'manual' or its real driver
is not connected. The in-house EV emulator, RCD circuit and IO board will replace them as
drivers (see boards.py) without any test change."""
from __future__ import annotations

from pathlib import Path
from typing import Any

from ..core.errors import NotSupported
from .base import Driver, register


class ManualDriver(Driver):
    manual = True
    impl = "manual"

    def do(self, text: str) -> None:
        self.ask("prompt", text)

    def value(self, text: str, unit: str, var: str = "value") -> float:
        ans = self.ask("enter", text, unit=unit, fields=[var])
        try:
            return float(ans.get("value"))
        except (TypeError, ValueError):
            raise NotSupported(f"'{ans.get('value')}' is not a number") from None


@register("manual", "ui")
class ManualUi(ManualDriver):
    impl = "ui"

    def enter(self, var: str, unit: str, text: str) -> float:
        return self.value(text, unit, var)

    def enter_table(self, var: str, fields: list[str], unit: str, text: str = "") -> dict[str, float]:
        ans = self.ask("enter_table", text or f"Enter {var}", unit=unit, fields=[str(f) for f in fields])
        values = ans.get("values") or {}
        out = {}
        for f in fields:
            try:
                out[str(f)] = float(values.get(str(f)))
            except (TypeError, ValueError):
                raise NotSupported(f"{f}: '{values.get(str(f))}' is not a number") from None
        return out

    def confirm(self, var: str, text: str) -> bool:
        ans = self.ask("confirm", text, fields=[var])
        return str(ans.get("action", "")).lower() in ("yes", "done", "ok", "true")

    def choose(self, var: str, text: str, options: list[str]) -> str:
        ans = self.ask("choose", text, fields=[var], options=options)
        return str(ans.get("value", ""))


@register("ev", "manual")
class ManualEv(ManualDriver):
    STATES = {"A": "State A: unplug the EV / set the EV simulator to A (not connected)",
              "B": "State B: EV connected, not ready (CP 9 V)",
              "C": "State C: EV ready to charge (CP 6 V)",
              "D": "State D: ventilation required (CP 3 V)",
              "E": "State E: short CP to PE",
              "NO_DIODE": "Remove the EV simulator's diode (missing-diode fault)"}

    def __init__(self, run: Any, settings: dict[str, Any]) -> None:
        super().__init__(run, settings)
        self._state = "A"

    def set_state(self, state: str) -> None:
        self.do(f"EV simulator -> {self.STATES.get(str(state), str(state))}. Press Done when set.")
        self._state = str(state)

    @property
    def state(self) -> str:
        return self._state


@register("leak", "manual")
class ManualLeak(ManualDriver):
    def inject(self, kind: str, ma: float) -> None:
        self.do(f"Inject {ma:g} mA {str(kind).upper()} leakage on the RCD test circuit, then press Done "
                f"(the timing starts when you press Done).")

    def off(self) -> None:
        self.do("Remove the leakage injection, then press Done.")


@register("io", "manual")
class ManualIo(ManualDriver):
    def disconnect(self, what: str) -> None:
        self.do(f"Disconnect the {what.upper()} sensor (for the self-test fault), then press Done.")

    def restore(self) -> None:
        self.do("Put the bench back to normal: NTC, aux contact, PE, RCD line and house load restored; heat gun "
                "removed; EM4M RS485 reconnected; all phases closed; EPO released; Wi-Fi AP on; Ethernet cable in. "
                "Then press Done.")

    def ntc(self, mode: str) -> None:
        self.do(f"Make the NTC {'open circuit' if mode == 'open' else 'short circuit'}, then press Done.")

    def aux_short(self, on: bool) -> None:
        self.do("Short the relay aux (weld) contact, then press Done." if on else "Remove the aux contact short, then press Done.")

    def pe(self, state: str) -> None:
        self.do("Open the PE connection (MCB / link), then press Done." if state == "open" else "Reconnect PE, then press Done.")

    def rcd_line(self, level: str) -> None:
        self.do(f"Drive the RCD feedback line {level.upper()}, then press Done.")

    def house_load(self, amps: float) -> None:
        self.do(f"Set the house (non-charger) load to {amps:g} A, then press Done.")


@register("mains", "manual")
class ManualMains(ManualDriver):
    def cut(self) -> None:
        self.do("Switch the charger's mains supply OFF, then press Done.")

    def restore(self) -> None:
        self.do("Switch the charger's mains supply ON, then press Done.")

    def cycle(self, off_s: float = 5.0) -> None:
        self.do(f"Power-cycle the charger: mains OFF, wait {off_s:g} s, mains ON. Press Done when it is back on.")


@register("acsrc", "manual")
class ManualAcsrc(ManualDriver):
    def ramp(self, direction: str, until: str, step_v: float = 1.0, dwell_s: float = 2.0) -> float:
        what = "trips" if until == "trip" else "recovers"
        return self.value(f"Ramp the AC source {direction} slowly until the charger {what}. Enter the voltage.", "V",
                          "v_trip" if until == "trip" else "v_recover")

    def nominal(self) -> None:
        self.do("Set the AC source back to 230 V, then press Done.")


@register("load", "manual")
class ManualLoad(ManualDriver):
    def set_current(self, amps: float, follow: bool = False) -> None:
        how = " (follow the charger's PWM)" if follow else ""
        self.do(f"Set the load to {amps:g} A{how}, then press Done.")

    def off(self) -> None:
        self.do("Set the load to 0 A / OFF, then press Done.")

    def set_phases(self, n: int) -> None:
        self.do(f"Wire the load for {n}-phase, then press Done.")

    def measured(self) -> list[float]:
        return []


@register("scope", "manual")
class ManualScope(ManualDriver):
    UNITS = {"mean": "V", "top": "V", "base": "V", "frequency": "Hz", "duty": "%", "rise_10_90": "us",
             "fall_10_90": "us"}

    def measure(self, channel: str, kind: str) -> float:
        return self.value(f"Measure the CP signal ({kind}) on the oscilloscope and enter it.", self.UNITS.get(kind, ""), kind)

    def capture(self, folder: Path, name: str) -> Path:
        self.do(f"Save a screenshot of the CP waveform as {name}.png in the run folder, then press Done.")
        return folder / f"{name}.png"

    def setup_cp(self) -> None:
        self.do("Set the scope for the CP: CH1 DC coupled, probe ratio matching the probe, 5 V/div, 200 us/div, "
                "edge trigger on CH1 at 0 V, AUTO sweep. Press Done when set.")

    def pwm_present(self) -> bool:
        ans = self.ask("confirm", "Is the CP oscillating (PWM on: square wave to -12 V) on the scope now?",
                       fields=["pwm"])
        return str(ans.get("action", "")).lower() in ("yes", "done", "ok", "true")

    #: snapshot fields the engineer reads off the scope (scope units)
    SNAP_FIELDS = [("top", "Top (V)"), ("base", "Base (V)"), ("vpp", "Vpp (V)"), ("duty", "Duty (%)"),
                   ("frequency", "Frequency (Hz)"), ("rise_us", "Rise 10-90 (us)"), ("fall_us", "Fall 90-10 (us)"),
                   ("pwidth_us", "+Width (us)"), ("nwidth_us", "-Width (us)")]

    def cp_snapshot(self, folder: Path, name: str) -> dict[str, Any]:
        from .. import waveform
        ans = self.ask("enter_table", f"Read the CP measurements off the scope and enter them (for a DC level, enter "
                                      f"Duty, Frequency, edges and widths as -1). Save a screenshot as {name}.png in "
                                      f"the run folder's scope\\ folder.",
                       unit="", fields=[label for _k, label in self.SNAP_FIELDS])
        raw = ans.get("values") or {}
        values: dict[str, Any] = {}
        for key, label in self.SNAP_FIELDS:
            v = waveform.clean(raw.get(label))
            values[key] = None if v is None or v < 0 and key not in ("top", "base", "mean") else v
        png = folder / f"{name}.png"
        return waveform.snapshot(values, png=png if png.is_file() else None)

    def arm(self, trigger: str, ch2: str = "") -> None:
        self.do(f"Arm the scope: single trigger on {trigger}, CH2 = {ch2}. Press Done when armed.")

    def delta(self, start: str, end: str) -> float:
        return self.value(f"Read the time from {start} to {end} on the scope and enter it in milliseconds.", "ms",
                          "delta_ms") / 1000.0
