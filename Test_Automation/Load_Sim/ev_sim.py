"""EV Simulator: the load draws current the way a real EV does over a whole charge
(soft start, bulk, ramp-down or taper), from the vehicle data in EV_Sim.xlsx.

    UI:       Load_Sim window -> "EV Simulator" panel
    dry run:  py ev_sim.py --dry-run --vehicle TATA_TIAGO_EV_MR_3P3KW --charger single --rated 32 --factor 600

It IS the automatic load (auto_load.AutoLoad) with a different target: every tick it reads
the charger over BLE (the offered/dynamic rated current, voltages, measured AC currents),
updates the simulated battery, works out the EV's current from the profile (ev_profile.py) and
sends the equivalent DC current to the module, which must confirm it. All of the automatic
load's checks still apply (stale/invalid readings, BLE retries, module alarms, confirmations,
AC and DC over-current trips, OFF on any fault), and so does its recovery: after a fault, or a
restart of the app, the session goes on from the same SOC with a soft start (recovery.py).

  I_target   min(charger offer [10AC86 or the chosen rated-current command], vehicle limit,
             load hardware maximum); every command is clamped to it (decreases act at once)
  increases  ramped: at most (vehicle limit / FOLLOW_RAMP_S) A per second, so a raised offer
             or a resume is reached within FOLLOW_RAMP_S + one tick (< 5 s)
  offer < 6 A  the EV pauses (ramps to 0 A, holds, soft-starts again when offered >= 6 A)
  Pause/Stop and the end of the session ramp to 0 A over STOP_RAMP_S; faults and Power OFF
             switch the module OFF at once (as the automatic load does)

Not possible with this hardware: drawing on L1 only. The module has ONE DC set-point; which
phase(s) carry the charger's current depends on the wiring, not on this program. A 1-phase
OBC is simulated with the R-phase voltage and current only.
"""
from __future__ import annotations

import csv
from dataclasses import dataclass, field
import os
from pathlib import Path
import sys
import time
from typing import Any, Dict, List, Optional, TextIO

HERE = Path(__file__).resolve().parent
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))
import auto_load as AL  # noqa: E402
import ble_link  # noqa: E402
import ev_data  # noqa: E402
import ev_profile as P  # noqa: E402
import logfile  # noqa: E402
from datafiles import unique_stem  # noqa: E402
from rootline_common import timeutil  # noqa: E402
import recovery as R  # noqa: E402

STOP_RAMP_S = 2.0          # Pause / Stop / session end: to 0 A over this
FOLLOW_RAMP_S = 3.0        # a full-scale increase takes this long (spec: within 5 s)
SOC_SOURCES = ("measured", "commanded")
STATE_HEADER = "10AC67"    # charger (gun) state
PHASE_CONFIG_HEADER = "10AC56"
#: 10AC67 numbering of this firmware (operator, 2026-11-14). It replaces the Bluetooth ATE
#: library's labels for 10AC67, which follow another numbering. 8 is not used.
CHARGER_STATES = {1: "AVAILABLE", 2: "GUN_CONNECTED", 3: "PREPARING", 4: "CHARGING", 5: "FAULT",
                  6: "FINISHING", 7: "EVSE_SUSPENDED", 9: "EV_SUSPENDED", 10: "BOOTING",
                  11: "CHARGER_UNAVAILABLE", 12: "RESERVE"}
#: States in which the charger is not letting the EV charge: with "Follow charger state" on, the EV
#: pauses (ramps to 0 A, holds) until the state allows charging again. EV_SUSPENDED (9) is the
#: EV's own doing (us at 0 A) and must not keep us paused; GUN_CONNECTED / PREPARING come
#: before CHARGING. An unknown value is logged and does not pause.
STATE_CHARGE_OK = {2, 3, 4, 9}
STATE_PAUSE = {1, 5, 6, 7, 10, 11, 12}
STATE_RETRY_S = 10.0       # the charger state could not be read: try again after this
PLOT_POINTS = 600
CSV_COLUMNS = ["timestamp", "elapsed_real_s", "elapsed_sim_s", "soc_pct", "phase", "i_cmd_A",
               "i_meas_R_A", "i_meas_Y_A", "i_meas_B_A", "v_V", "kW", "kWh", "limiting_factor",
               "i_target_A", "charger_offer_A", "charger_state", "dc_setpoint_A", "dc_confirmed_A",
               "dc_measured_A"]


@dataclass(frozen=True)
class EvSettings:
    vehicle_id: str
    charger_phases: int                       # 1 or 3: the charger under test
    time_factor: float = 1
    soc_source: str = "measured"
    read_state: bool = True                   # read + log 10AC67 every tick
    follow_state: bool = True                 # ... and pause in STATE_PAUSE (FAULT, FINISHING, EVSE_SUSPENDED, ...)
    efficiency: float = 0.92                  # AC -> battery (Charge_Efficiency)
    profile: P.ProfileParams = field(default_factory=P.ProfileParams)
    tol: P.Tolerances = field(default_factory=P.Tolerances)

    def validate(self) -> "EvSettings":
        checks = (
            (bool(self.vehicle_id), "Choose a vehicle."),
            (self.charger_phases in (1, 3), "Select the charger configuration: single-phase or three-phase."),
            (self.time_factor in P.TIME_FACTORS, "Time factor must be 1x, 10x, 60x or 600x."),
            (self.soc_source in SOC_SOURCES, "SOC current source must be measured or commanded."),
            (0 < self.efficiency <= 1, "Charge efficiency must be above 0 and at most 1."),
            (0 < self.tol.accuracy_pct <= 50 and 0 < self.tol.accuracy_min_a <= 10,
             "Accuracy tolerance must be 0-50 % and 0-10 A."),
            (0 <= self.tol.rampup_margin_s <= 120, "Ramp-up margin must be 0-120 s."),
        )
        for ok, message in checks:
            if not ok:
                raise ValueError(message)
        self.profile.validate()
        return self


def read_pilot_offer(ble: Any) -> Optional[float]:
    """HOOK, not implemented: the current the charger advertises on the control pilot.

    TODO: the library lists 10AC1D "Pilot-Advertised Rated Current" and 10AC1C "Control Pilot
    State & Duty Status", both with the type NOT confirmed (raw hex). Once their reply format
    is confirmed on the bench, decode it here and return amps; the EV simulator then follows
    min(this, the rated-current command). Until then it returns None (not used)."""
    return None


def _wall() -> str:
    return timeutil.now().strftime("%H:%M:%S")


class EvSimLoad(AL.AutoLoad):
    """One EV charge session (running or finished)."""

    rated_range = (0.0, AL.RATED_CURRENT_RANGE[1])   # the offer may drop to 0 A (charger pause)
    ac_trip_extra_a = 0.5                            # an EV at 0-1 A: don't trip on noise
    _ac_ref_name = "commanded"
    log_prefix = "EV simulator: "
    session_kind = "ev"

    def __init__(self, sim: Any, settings: AL.AutoSettings, ble: Any, definitions: Dict[str, Any],
                 vehicle: ev_data.Vehicle, ev: EvSettings, state_def: Any = None,
                 folder: Optional[Path] = None, restore: Optional[Dict[str, Any]] = None,
                 session_no: int = 1) -> None:
        super().__init__(sim, settings, ble, definitions, restore)
        self.session_no = session_no        # counts up with "repeat until stopped"
        self.vehicle, self.ev, self.state_def = vehicle, ev, state_def
        self.folder = Path(folder) if folder else sim.session_folder()     # the Rootline session folder
        self.n_phases = P.phases_used(vehicle.obc_phases, ev.charger_phases)
        self.vehicle_a = P.vehicle_limit(vehicle.max_a_per_phase, vehicle.max_a_on_1ph_charger, ev.charger_phases)
        self.soc = ev.profile.start_soc
        self.kwh = 0.0
        self.power_w = 0.0
        self.phase = "starting"
        self.cmd_a = 0.0
        self.meas_a: List[float] = []
        self.volts: List[float] = []
        self.i_target_a: Optional[float] = None
        self.hw_max_a: Optional[float] = None
        self.limiting = ""
        self.offer_a: Optional[float] = None
        self.offer_start_a: Optional[float] = None
        self.charger_state: Optional[int] = None
        self.charger_state_text = ""
        self.elapsed_real_s = 0.0
        self.elapsed_sim_s = 0.0
        self.paused = False                 # by the operator
        self.charger_paused = False         # offer < 6 A, or (follow_state) a pausing 10AC67 state
        self.stop_requested = False
        self.completing = False
        self._t0: Optional[float] = None
        self._last_tick = 0.0
        self._charge_t0 = 0.0               # (re)start of charging: the time-based ramp-up runs from here
        self._zero_ramp: Optional[tuple] = None   # (t0, from_a) while ramping to 0 A
        self._was_zero = False
        self._cmd_changed_at = 0.0
        self._end_after_send = False
        rampup_expected = (0.95 * ev.profile.rampup_time_s if ev.profile.rampup_mode == P.RAMPUP_TIME else None)
        self.tracker = P.VerdictTracker(ev.tol, rampup_expected)
        self.verdict: Optional[Dict[str, Any]] = None
        self.points: List[List[float]] = []
        self.csv_path = ""
        self.summary_path = ""
        self.pdf_path = ""
        self.pdf_error = ""
        self._csv: Optional[TextIO] = None
        self._writer: Any = None
        self.csv_errors = 0                 # rows not written [B3-001]
        self._csv_retry_at = 0.0
        self._state_retry_at = 0.0
        self._committed: Dict[str, Any] = {}
        if restore:
            self._restore(restore)

    # -- after a restart of the app ---------------------------------------------
    def _commit(self) -> None:
        """The battery, the clock and the files as of this completed tick, in one piece."""
        self._committed = {
            "soc": self.soc, "kwh": self.kwh, "elapsed_real_s": self.elapsed_real_s, "elapsed_sim_s": self.elapsed_sim_s,
            "phase": self.phase, "offer_a": self.offer_a, "offer_start_a": self.offer_start_a,
            "i_target_a": self.i_target_a, "limiting": self.limiting, "csv_path": self.csv_path,
            "summary_path": self.summary_path, "cycles": self.cycles, "overruns": self.overruns,
            "ble_retries": self.ble_retries}

    def progress(self) -> Dict[str, Any]:
        out = {**self._committed, "paused": self.paused, "recovery": self.recovery.export()}
        if self._committed:
            out.update(tracker=self.tracker.export(), points=[list(p) for p in self.points])
        return out

    def _restore(self, d: Dict[str, Any]) -> None:
        self.paused = bool(d.get("paused"))
        if "soc" not in d:                            # it had not got to its first tick
            return
        self.soc, self.kwh = float(d["soc"]), float(d["kwh"])
        self.elapsed_real_s, self.elapsed_sim_s = float(d["elapsed_real_s"]), float(d["elapsed_sim_s"])
        self.phase = str(d["phase"])
        self.offer_a, self.offer_start_a = d["offer_a"], d["offer_start_a"]
        self.i_target_a, self.limiting = d["i_target_a"], str(d["limiting"])
        self.csv_path, self.summary_path = str(d["csv_path"]), str(d["summary_path"])
        self.tracker.restore(d["tracker"])
        self.points = [list(p) for p in d["points"]]
        self._commit()

    def where(self) -> str:
        return f"session {self.session_no}, SOC {self.soc:.2f} %, {self.phase}"

    # -- operator controls (any thread) ---------------------------------------
    def pause(self) -> str:
        if not self.active:
            return "The EV simulator is not running."
        if self.paused:
            return "Already paused."
        self.paused = True
        return "Pausing: ramping to 0 A over 2 s, then holding."

    def resume(self) -> str:
        if not self.active:
            return "The EV simulator is not running."
        if not self.paused:
            return "Not paused."
        self.paused = False
        return "Resuming: soft start to the target current."

    def stop(self, soft: bool = True) -> None:
        """Soft: ramp to 0 A over STOP_RAMP_S, then module OFF. Hard (Power OFF, errors):
        module OFF at once. A soft stop that does not finish in time becomes hard."""
        if soft and self.powered and self._thread.is_alive() and not self._stop.is_set():
            self.stop_requested = True
            self._thread.join(timeout=STOP_RAMP_S + 3 * self.settings.interval_s + 2 * AL.CONFIRM_S + 2)
        super().stop()

    # -- the run ---------------------------------------------------------------
    def _run(self) -> None:
        try:
            super()._run()
        finally:
            self._finalize()

    def _cycle(self) -> Optional[Dict[str, Any]]:
        sample = super()._cycle()
        if sample is None:
            return None
        self._write_row(sample)
        if self._end_after_send:
            self._stop.set()
        return sample

    def _ending(self, fault: R.Fault) -> Optional[tuple]:
        if self.stop_requested:
            return "stopped", self._stopped_text()
        if self.completing and fault.category != R.CRITICAL:
            return "complete", f"Session complete: {self.soc:.2f} % SOC, {self.kwh:.3f} kWh delivered."
        return None

    def _on_interrupted(self, fault: R.Fault) -> None:
        what = {"can": "CAN lost", "restart": "Restarted"}.get(fault.cause, f"Fault, {fault.category}")
        self.tracker.event(_wall(), f"{what} ({fault.text}): module OFF, session held at 0 A, SOC frozen at "
                                    f"{self.soc:.2f} %.")
        self.tracker.interrupted()
        self.cmd_a, self.phase = 0.0, what
        self.meas_a, self.power_w = [], 0.0              # the module is OFF: no old readings on screen
        self._zero_ramp, self._was_zero = None, True     # the next tick soft-starts again

    def _on_resumed(self, fault: R.Fault) -> None:
        self.tracker.event(_wall(), f"{'CAN back' if fault.cause == 'can' else 'Recovered'} "
                                    f"({self.recovery.total_s:.0f} s held in total): module re-armed.")
        self._last_tick = time.monotonic()               # the held time adds no SOC
        self._cmd_changed_at = self._last_tick

    def _trip_reference(self, rated_a: float) -> Optional[float]:
        return self.cmd_a if self.powered else None

    def _target(self, rated_a: float, ac_amps: List[float], phase_volts: List[float],
                values: Dict[str, Any], now: float) -> Optional[float]:
        ev, s = self.ev, self.settings
        n = self.n_phases
        volts, meas = list(phase_volts[:n]), list(ac_amps[:n])
        if self._t0 is None:
            self._last_tick = self._charge_t0 = now
            self._t0 = now - self.elapsed_real_s          # 0 s, or where it was before a restart
            if self.csv_path:
                self._reopen_csv()
            else:
                self.offer_start_a = rated_a
                self._open_csv(rated_a)
        dt_real = max(0.0, now - self._last_tick)
        self._last_tick = now
        self.elapsed_real_s = now - self._t0
        self.volts, self.meas_a = volts, meas

        # 1. the battery, over the interval that just passed
        dt_sim = dt_real * ev.time_factor
        measured_w = P.phase_power_w(volts, meas)
        soc_w = measured_w if ev.soc_source == "measured" else P.phase_power_w(volts, [self.cmd_a] * n)
        before = self.soc
        self.soc, kwh_soc = P.soc_step(self.soc, soc_w, ev.efficiency, dt_sim, self.vehicle.battery_kwh_usable)
        if ev.soc_source == "measured":
            self.kwh += kwh_soc
        elif before < 100:
            self.kwh += measured_w * dt_sim / 3.6e6
        self.elapsed_sim_s += dt_sim
        self.power_w = measured_w

        # 2. what was measured against what was commanded (verdict), before the command changes
        settled = now - self._cmd_changed_at >= AL.SETTLE_S
        if self.i_target_a is not None:
            self.tracker.add(self.elapsed_real_s, self.phase, self.cmd_a, meas, self.i_target_a, settled)

        # 3. the charger
        self._follow_charger(rated_a)

        # 4. I_target = min(offer, vehicle, hardware)
        dc_v = values.get("dc_v")
        module_max = values.get("max_a") if isinstance(values.get("max_a"), float) and values["max_a"] > 0 else None
        dc_limit = s.current_limit_a if module_max is None else min(s.current_limit_a, module_max)
        self.hw_max_a = (P.hardware_max_ac(dc_limit, abs(dc_v), volts, s.power_factor, s.efficiency, s.aux_power_w)
                         if isinstance(dc_v, float) and abs(dc_v) > 0 else None)
        offer = rated_a
        pilot = read_pilot_offer(self.ble)
        if pilot is not None:
            offer = min(offer, pilot)
        target, why = P.i_target(offer, self.vehicle_a, self.hw_max_a)
        if target != self.i_target_a and self.i_target_a is not None and abs(target - self.i_target_a) >= 0.05:
            self._note(f"I_target {self.i_target_a:.2f} -> {target:.2f} A ({why}).")
        self.i_target_a, self.limiting = target, why

        # 5. the profile
        amps, phase = P.target_current(self.soc, now - self._charge_t0, target, ev.profile)
        if phase == P.COMPLETE and not self.completing:
            self.completing = True
            self._event(f"Battery full ({self.soc:.2f} %): session complete, ramping to 0 A.")

        # 6. pause / stop / end: ramp to 0 A; leaving a pause: soft start again
        want_zero = self.paused or self.charger_paused or self.stop_requested or self.completing
        if want_zero:
            if self._zero_ramp is None:
                self._zero_ramp = (now, self.cmd_a)
                if self.paused and not self.stop_requested and not self.completing:
                    self._event("Paused by the operator.")
                    self.tracker.interrupted()
                if self.stop_requested:
                    self._event("The app is closing: ramping to 0 A." if self.suspending else
                                "Stop requested by the operator: ramping to 0 A.")
            t0, from_a = self._zero_ramp
            amps = min(amps, from_a * max(0.0, 1.0 - (now - t0) / STOP_RAMP_S))
            phase = ("stopping" if self.stop_requested else P.COMPLETE if self.completing
                     else "paused" if self.paused else "paused (charger)")
        elif self._was_zero:
            self._zero_ramp = None
            self._charge_t0 = now
            amps, phase = P.target_current(self.soc, 0.0, target, ev.profile)
            self._event("Charging resumed (soft start).")
        self._was_zero = want_zero

        # 7. increases are ramped; the hard clamp is last
        max_up = max(self.vehicle_a, P.IEC_MIN_A) / FOLLOW_RAMP_S * dt_real
        amps = max(0.0, min(amps, self.cmd_a + max_up, target))
        if (self.stop_requested or self.completing) and amps <= 1e-9:
            if self.completing and not self.stop_requested:
                self._finish("complete", f"Session complete: {self.soc:.2f} % SOC, {self.kwh:.3f} kWh delivered.")
            else:
                self._finish("stopped", self._stopped_text() if self.suspending else
                             "Stopped by the operator (ramped to 0 A).")
            self._end_after_send = True
        if abs(amps - self.cmd_a) > 0.005:
            self._cmd_changed_at = now
        self.cmd_a, self.phase = amps, phase
        self._plot(self.soc, amps, max(meas) if meas else 0.0)
        return amps

    def _follow_charger(self, offer: float) -> None:
        if self.offer_a is not None and abs(offer - self.offer_a) >= 0.1:
            self._event(f"Charger offer changed {self.offer_a:g} -> {offer:g} A.")
        self.offer_a = offer
        reasons = []
        if offer < P.IEC_MIN_A:
            reasons.append(f"offer {offer:g} A is below {P.IEC_MIN_A:g} A")
        if (self.state_def is not None and (self.ev.read_state or self.ev.follow_state)
                and time.monotonic() >= self._state_retry_at):
            try:
                state = self.ble.read_int(self.state_def)
                text = CHARGER_STATES.get(state, f"unknown ({state})")
                if state != self.charger_state:
                    self._event(f"Charger state {STATE_HEADER}: "
                                + (f"{self.charger_state} {self.charger_state_text} -> " if self.charger_state is not None else "")
                                + f"{state} {text}.")
                self.charger_state, self.charger_state_text = state, text
            except ble_link.BleError as exc:
                # the last known state stays in force (it used to be given up for the rest of the run)
                if self._state_retry_at == 0.0:
                    self._event(f"Charger state ({STATE_HEADER}) could not be read; trying again every "
                                f"{STATE_RETRY_S:g} s: {exc}")
                self._state_retry_at = time.monotonic() + STATE_RETRY_S
            else:
                self._state_retry_at = 0.0
        if self.state_def is not None:
            if self.ev.follow_state and self.charger_state in STATE_PAUSE:
                reasons.append(f"charger state {self.charger_state} ({self.charger_state_text})")
        paused = bool(reasons)
        if paused and not self.charger_paused:
            self._event("Charger paused the session (" + "; ".join(reasons) + "): ramping to 0 A, holding.")
            self.tracker.interrupted()
        elif not paused and self.charger_paused:
            self._event(f"Charger offers {offer:g} A again: resuming.")
        self.charger_paused = paused

    # -- output ----------------------------------------------------------------
    def _event(self, text: str) -> None:
        self.tracker.event(_wall(), text)
        self._record(text)

    def _plot(self, soc: float, cmd: float, meas: float) -> None:
        self.points.append([round(soc, 3), round(cmd, 3), round(meas, 3)])
        if len(self.points) > 2 * PLOT_POINTS:
            self.points = self.points[::2]

    def _stem(self, rated_a: Optional[float]) -> str:
        rated = f"{rated_a:g}" if isinstance(rated_a, float) else "unknown"
        return unique_stem(self.folder, f"EVSim_{self.vehicle.vehicle_id}_{rated}A")    # the session gives the time

    def _open_csv(self, rated_a: float) -> None:
        try:
            self.folder.mkdir(parents=True, exist_ok=True)
            stem = self._stem(rated_a)
            self.csv_path = str(self.folder / f"{stem}.csv")
            self.summary_path = str(self.folder / f"{stem}_summary.txt")
            self._csv = open(self.csv_path, "x", newline="", encoding="utf-8")     # new: never over data
            self._writer = csv.writer(self._csv)
            self._writer.writerow(CSV_COLUMNS)
            self._csv.flush()
            self._write_summary()
        except OSError as exc:
            self._csv_failed(exc, f"Cannot write the run CSV in {self.folder}: {exc}. The run goes on "
                                  "and tries again every minute.")

    def _reopen_csv(self) -> None:
        """After a restart: go on in the same CSV (a power cut may have cut its last line short)."""
        try:
            path = Path(self.csv_path)
            path.parent.mkdir(parents=True, exist_ok=True)
            fresh = not path.is_file() or path.stat().st_size == 0
            cut = False
            if not fresh:
                with open(path, "rb") as f:
                    f.seek(-1, 2)
                    cut = f.read(1) != b"\n"
            self._csv = open(path, "a", newline="", encoding="utf-8")
            if cut:
                self._csv.write("\r\n")
            self._writer = csv.writer(self._csv)
            if fresh:
                self._writer.writerow(CSV_COLUMNS)
            self._csv.flush()
        except OSError as exc:
            self._csv_failed(exc, f"Cannot go on in {self.csv_path}: {exc}. The run goes on and tries "
                                  "again every minute.")

    def _csv_failed(self, exc: OSError, text: str) -> None:
        """LOGGING FAILED [B3-001]: counted, shown, the session marked failed; reopened once a minute."""
        self.csv_errors += 1
        first = self._csv_retry_at == 0.0
        logfile.write_failed("EV simulator CSV", exc)
        if first:
            self._event("LOGGING FAILED: " + text)
        if self._csv is not None:
            try:
                self._csv.close()
            except OSError:
                pass  # reviewed: the handle is already broken; the failure is counted above
        self._csv = self._writer = None
        self._csv_retry_at = time.monotonic() + 60.0

    def _write_row(self, sample: Dict[str, Any]) -> None:
        if self._writer is None:
            if not self.csv_path or time.monotonic() < self._csv_retry_at:
                if self.csv_path:
                    self.csv_errors += 1
                    logfile.write_lost("EV simulator CSV")
                return
            self._reopen_csv()                            # once a minute after a write error
            if self._writer is None:
                return
        meas = list(self.meas_a) + [""] * 3
        try:
            self._writer.writerow([
                timeutil.iso(timeutil.now()), round(self.elapsed_real_s, 3),
                round(self.elapsed_sim_s, 1), round(self.soc, 4), self.phase, round(self.cmd_a, 3),
                *[round(m, 3) if isinstance(m, float) else m for m in meas[:3]],
                round(self.volts[0], 2) if self.volts else "", round(self.power_w / 1000, 4), round(self.kwh, 5),
                self.limiting, round(self.i_target_a or 0.0, 3), self.offer_a,
                "" if self.charger_state is None else f"{self.charger_state} {self.charger_state_text}",
                sample.get("setpoint_a"), sample.get("confirmed_a"),
                abs(sample["measured_a"]) if isinstance(sample.get("measured_a"), float) else ""])
            self._csv.flush()
        except OSError as exc:
            self._csv_failed(exc, f"The run CSV {Path(self.csv_path).name} cannot be written: {exc}.")
            return
        except ValueError as exc:                         # a value the csv module can't write: this row only
            self.csv_errors += 1
            logfile.write_failed("EV simulator CSV", exc)
            return
        if self._csv_retry_at:
            self._csv_retry_at = 0.0
            logfile.write_ok("EV simulator CSV")

    def _finalize(self) -> None:
        v = self.vehicle
        self.verdict = self.tracker.result(
            complete=self.state == "complete", start_soc=self.ev.profile.start_soc, end_soc=self.soc,
            delivered_kwh=self.kwh, usable_kwh=v.battery_kwh_usable, efficiency=self.ev.efficiency,
            time_factor=self.ev.time_factor, est_full_h=v.est_full_charge_h, elapsed_real_s=self.elapsed_real_s,
            i_target_a=self.i_target_a or 0.0)
        if self._csv is not None:
            try:
                self._csv.close()
            except OSError as exc:
                self.csv_errors += 1
                logfile.write_failed("EV simulator CSV", exc)
            self._csv = self._writer = None
        if not self.summary_path:
            self.summary_path = str(self.folder / f"{self._stem(self.offer_start_a)}_summary.txt")
        self._write_summary()
        try:
            self._write_pdf()
        except Exception as exc:
            self.pdf_path, self.pdf_error = "", f"PDF summary failed: {type(exc).__name__}: {exc}"
        self._note(f"verdict {self.verdict['overall']}" + (f"; summary {self.summary_path}" if self.summary_path else "")
                   + (f"; PDF {self.pdf_path}" if self.pdf_path else f"; {self.pdf_error}" if self.pdf_error else ""))

    def _write_pdf(self) -> None:
        """<stem>_summary.pdf next to the CSV: vehicle, settings, verdict, events, charts."""
        import pdf_report as R
        if not self.summary_path:
            return
        path = self.summary_path[:-len(".txt")] + ".pdf" if self.summary_path.endswith(".txt") else self.summary_path + ".pdf"
        v, ev, s, p, r = self.vehicle, self.ev, self.settings, self.ev.profile, self.verdict or {}
        rep = R.Report(f"EV Simulator - {v.display_name}",
                       f"{v.vehicle_id}  ·  {'three' if ev.charger_phases == 3 else 'single'}-phase charger  ·  "
                       f"{ev.time_factor:g}x  ·  {self.state}")
        checks = r.get("checks", {})
        a, u, e = checks.get("accuracy", {}), checks.get("rampup", {}), checks.get("energy", {})
        rows = [("Bulk accuracy", a.get("verdict", "N/A"),
                 f"max {a['max_dev_a']} A, mean {a['mean_dev_a']} A over {a['samples']} samples; {a['tolerance']}; "
                 f"worst {a['worst']}" if a.get("samples") else a.get("worst", "")),
                ("Ramp-up to 95 %", u.get("verdict", "N/A"),
                 f"{u['actual_s']} s, expected {u['expected_s']} s, limit {u['limit_s']} s"
                 if u.get("actual_s") is not None else u.get("why", "")),
                ("Energy", e.get("verdict", "INFO"),
                 f"delivered {e.get('delivered_kwh')} kWh; expected {e.get('expected_kwh')} kWh for a full charge "
                 f"({e.get('diff_pct')} %), {e.get('expected_for_soc_reached_kwh')} kWh for the SOC reached")]
        if "duration" in checks:
            d = checks["duration"]
            rows.append(("Duration (1x)", "INFO", f"{d['actual_h']} h; Est_Full_Charge_h scaled {d['est_h']} h"))
        rep.verdict("Verdict", rows, overall=r.get("overall", ""))
        rep.table("Result", [
            ("Ended", f"{self.state}: {self.message} {self.outcome}"),
            ("SOC", f"{p.start_soc:g} % -> {self.soc:.2f} %"),
            ("Energy delivered", f"{self.kwh:.3f} kWh"),
            ("Elapsed", f"real {self.elapsed_real_s:.1f} s, simulated {self.elapsed_sim_s / 3600:.3f} h"),
            ("Last I_target", f"{self.i_target_a if self.i_target_a is not None else '-'} A ({self.limiting})"),
            ("Cycles / overruns / BLE retries", f"{self.cycles} / {self.overruns} / {self.ble_retries}"),
            ("CAN", self.can.summary()),
            ("Session no. / interruptions recovered", f"{self.session_no} / {self.recovery.faults_summary()}")])
        rep.table("Vehicle", [
            ("Vehicle", v.display_name), ("Vehicle_ID", v.vehicle_id),
            ("Onboard charger", f"{v.obc_kw:g} kW, {v.obc_phases}-phase ({v.obc_option})"),
            ("Battery", f"usable {v.battery_kwh_usable:g} kWh (gross {v.battery_kwh_gross if v.battery_kwh_gross is not None else '-'})"),
            ("Vehicle limit", f"{self.vehicle_a:g} A per phase"),
            ("Est_Full_Charge_h", f"{v.est_full_charge_h:g}"),
            ("Data quality", v.data_quality + (f" ({v.notes})" if v.notes else ""))])
        rep.table("Charger and settings", [
            ("Charger", f"{'three' if ev.charger_phases == 3 else 'single'}-phase; EV draws on {self.n_phases} phase(s)"),
            ("Rated current", f"{self.offer_start_a if self.offer_start_a is not None else '-'} A at start, from {s.rated_cmd}"),
            ("Time factor / SOC from", f"{ev.time_factor:g}x / {ev.soc_source} current"),
            ("Ramp-up", f"{p.rampup_mode}: {p.rampup_time_s:g} s real / to {p.rampup_end_soc:g} % SOC"),
            ("End of charge", f"taper from {p.taper_start_soc:g} % to {p.taper_end_fraction:g} x I_target" if p.taper
             else f"ramp-down from {p.rampdown_start_soc:g} % to 0 A"),
            ("Charge efficiency", f"{ev.efficiency:g}"),
            ("Charger state 10AC67", "followed (pauses in FAULT, FINISHING, EVSE_SUSPENDED, ...)" if ev.follow_state
             else "logged" if ev.read_state else "not read"),
            ("Load", f"interval {s.interval_s * 1000:g} ms, PF {s.power_factor:g}, efficiency {s.efficiency * 100:g} %, "
                     f"aux {s.aux_power_w:g} W, DC limit {s.current_limit_a:g} A, cut-off {s.cutoff_v:g} V, trip {s.trip_pct:g} %"),
            ("Tolerances", f"bulk ±{ev.tol.accuracy_pct:g} % or ±{ev.tol.accuracy_min_a:g} A; ramp-up margin {ev.tol.rampup_margin_s:g} s"),
            ("CSV", self.csv_path or "-")])
        data = R.read_csvs([self.csv_path]) if self.csv_path else []
        meas = [R.Series(f"measured {ph}", R.column_points(data, "soc_pct", f"i_meas_{ph}_A"))
                for ph in "RYB"[:self.n_phases]]
        rep.chart("Current against SOC", "SOC (%)", "A per phase",
                  [R.Series("commanded", R.column_points(data, "soc_pct", "i_cmd_A")), *meas])
        hours = lambda x: x / 3600  # noqa: E731
        rep.chart("SOC over simulated time", "simulated time (h)", "SOC (%)",
                  [R.Series("SOC", R.column_points(data, "elapsed_sim_s", "soc_pct", x_transform=hours))])
        rep.chart("Power over simulated time", "simulated time (h)", "kW",
                  [R.Series("power (measured)", R.column_points(data, "elapsed_sim_s", "kW", x_transform=hours))])
        rep.chart("Current over real time", "real time (s)", "A per phase",
                  [R.Series("commanded", R.column_points(data, "elapsed_real_s", "i_cmd_A")),
                   R.Series("I_target", R.column_points(data, "elapsed_real_s", "i_target_A")),
                   R.Series("charger offer", R.column_points(data, "elapsed_real_s", "charger_offer_A"))])
        rep.lines("Events (charger offer and state, pauses, end)",
                  [f"{x['time']}  {x['text']}" for x in r.get("events", [])])
        why = rep.save(path)
        self.pdf_path, self.pdf_error = ("", why) if why else (path, "")

    def summary_lines(self) -> List[str]:
        v, ev, s, p = self.vehicle, self.ev, self.settings, self.ev.profile
        lines = [
            "EV Simulator run", "",
            f"Vehicle_ID            {v.vehicle_id}",
            f"Vehicle               {v.display_name}",
            f"OBC                   {v.obc_kw:g} kW, {v.obc_phases}-phase ({v.obc_option})",
            f"Battery usable        {v.battery_kwh_usable:g} kWh (gross {v.battery_kwh_gross if v.battery_kwh_gross is not None else '-'})",
            f"Vehicle limit         {self.vehicle_a:g} A per phase "
            f"({'Max_A_per_phase' if ev.charger_phases == 3 else 'Max_A_on_1ph_Charger'})",
            f"Est_Full_Charge_h     {v.est_full_charge_h:g}",
            f"Data quality          {v.data_quality}" + (f"  ({v.notes})" if v.notes else ""),
            "",
            f"Charger               {'three' if ev.charger_phases == 3 else 'single'}-phase, "
            f"rated current from {s.rated_cmd}",
            f"Charger rated (start) {self.offer_start_a if self.offer_start_a is not None else '-'} A",
            f"Phases used by the EV {self.n_phases}",
            f"Time factor           {ev.time_factor:g}x",
            f"SOC current source    {ev.soc_source}",
            f"Charge efficiency     {ev.efficiency:g}",
            f"Start SOC             {p.start_soc:g} %",
            f"Ramp-up               {p.rampup_mode}: {p.rampup_time_s:g} s / to {p.rampup_end_soc:g} % SOC",
            "End of charge         " + (f"taper from {p.taper_start_soc:g} % to {p.taper_end_fraction:g} x I_target"
                                         if p.taper else f"ramp-down from {p.rampdown_start_soc:g} % to 0 A"),
            f"Charger state 10AC67  {'read and followed' if ev.follow_state else 'read and logged' if ev.read_state else 'not read'}",
            f"Load settings         interval {s.interval_s * 1000:g} ms, PF {s.power_factor:g}, efficiency "
            f"{s.efficiency * 100:g} %, aux {s.aux_power_w:g} W, DC limit {s.current_limit_a:g} A, cut-off {s.cutoff_v:g} V, "
            f"trip {s.trip_pct:g} %",
            f"Tolerances            bulk ±{ev.tol.accuracy_pct:g} % or ±{ev.tol.accuracy_min_a:g} A; ramp-up margin "
            f"{ev.tol.rampup_margin_s:g} s",
            f"CSV                   {self.csv_path or '-'}",
        ]
        if self.verdict is None:
            return lines + ["", "Run in progress."]
        r = self.verdict
        c = r["checks"]
        lines += ["", f"Result                {self.state}: {self.message}",
                  f"End SOC               {self.soc:.2f} %",
                  f"Elapsed               real {self.elapsed_real_s:.1f} s, simulated {self.elapsed_sim_s / 3600:.3f} h",
                  f"Last I_target         {self.i_target_a if self.i_target_a is not None else '-'} A ({self.limiting})",
                  f"CAN                   {self.can.summary()}",
                  f"Interruptions         {self.recovery.faults_summary()}",
                  "", f"VERDICT              {r['overall']}"]
        a = c["accuracy"]
        lines.append(f"  Bulk accuracy       {a['verdict']}"
                     + (f": max {a['max_dev_a']} A, mean {a['mean_dev_a']} A over {a['samples']} samples; "
                        f"{a['tolerance']}; worst {a['worst']}" if a["samples"] else f": {a['worst']}"))
        u = c["rampup"]
        lines.append(f"  Ramp-up to 95 %     {u['verdict']}"
                     + (f": {u['actual_s']} s, expected {u['expected_s']} s, limit {u['limit_s']} s"
                        if u["actual_s"] is not None else f": {u.get('why', '')}"))
        e = c["energy"]
        lines.append(f"  Energy              {e['verdict']}: delivered {e['delivered_kwh']} kWh, expected "
                     f"{e['expected_kwh']} kWh for a full charge ({e['diff_pct']} %), "
                     f"{e['expected_for_soc_reached_kwh']} kWh for the SOC reached")
        if "duration" in c:
            d = c["duration"]
            lines.append(f"  Duration (1x)       {d['verdict']}: {d['actual_h']} h, Est_Full_Charge_h scaled {d['est_h']} h")
        lines += ["", "Changes and interruptions (charger offer / state, pauses, end):"]
        lines += [f"  {x['time']}  {x['text']}" for x in r["events"]] or ["  none"]
        return lines

    def _write_summary(self) -> None:
        if not self.summary_path:
            return
        # Rewritten as the run goes: a new temporary file, then renamed over the old summary.
        path = Path(self.summary_path)
        tmp = path.with_name(path.name + ".tmp")
        try:
            tmp.unlink(missing_ok=True)
            with open(tmp, "x", encoding="utf-8") as f:
                f.write("\n".join(self.summary_lines()) + "\n")
            os.replace(tmp, path)
        except OSError as exc:
            logfile.write_failed("EV simulator summary", exc)

    # -- state -----------------------------------------------------------------
    def snapshot(self) -> Dict[str, Any]:
        snap = super().snapshot()
        v, ev = self.vehicle, self.ev
        remaining = P.remaining_sim_s(self.soc, v.battery_kwh_usable, ev.efficiency,
                                      self.power_w if ev.soc_source == "measured"
                                      else P.phase_power_w(self.volts, [self.cmd_a] * len(self.volts)))
        snap["ev"] = {
            "vehicle_id": v.vehicle_id, "display_name": v.display_name, "charger_phases": ev.charger_phases,
            "session_no": self.session_no,
            "n_phases": self.n_phases, "vehicle_a": self.vehicle_a, "soc": round(self.soc, 3), "phase": self.phase,
            "cmd_a": round(self.cmd_a, 3), "meas_a": [round(x, 3) for x in self.meas_a],
            "volts": [round(x, 2) for x in self.volts], "kw": round(self.power_w / 1000, 3), "kwh": round(self.kwh, 4),
            "elapsed_real_s": round(self.elapsed_real_s, 1), "elapsed_sim_s": round(self.elapsed_sim_s),
            "remaining_sim_s": None if remaining is None else round(remaining),
            "remaining_real_s": None if remaining is None else round(remaining / ev.time_factor),
            "i_target_a": self.i_target_a, "hw_max_a": None if self.hw_max_a is None else round(self.hw_max_a, 2),
            "limiting": self.limiting, "offer_a": self.offer_a, "time_factor": ev.time_factor,
            "soc_source": ev.soc_source, "paused": self.paused, "charger_paused": self.charger_paused,
            "charger_state": self.charger_state, "charger_state_text": self.charger_state_text,
            "events": [{"time": t, "text": x} for t, x in self.tracker.events[-12:]],
            "verdict": self.verdict, "csv": self.csv_path, "summary": self.summary_path,
            "pdf": self.pdf_path, "pdf_error": self.pdf_error, "csv_errors": self.csv_errors,
            "points": [list(p) for p in self.points]}
        return snap


# -- dry run: the real code path against a fake module and a fake charger ------
def dry_run(vehicle_id: str, charger: str, rated_a: float, factor: float = 600, start_soc: float = 0.0,
            taper: bool = False, rampup_mode: str = P.RAMPUP_TIME, xlsx: Optional[str] = None,
            out: Optional[str] = None, interval_ms: int = 500, verbose: bool = True) -> Dict[str, Any]:
    """Runs a whole session on a python-can virtual bus (fake BEG module) with a fake charger,
    through LoadSim.ev_start() exactly as the window does. Returns the final snapshot.

    Its own Rootline config in a temporary folder (the real config and settings are never
    touched); the session lands in ``out`` (a data folder), default a temporary folder."""
    import tempfile
    import load_sim as L
    import sim_fakes as F
    from rootline_common import config as rl_config
    from rootline_common import paths as rl_paths

    tmp = Path(tempfile.mkdtemp(prefix="ev_dry_run_"))
    folder = Path(out).resolve() if out else tmp / "data"
    old_cfg, old_state = os.environ.get(rl_paths.CONFIG_DIR_ENV), L.STATE_DIR
    os.environ[rl_paths.CONFIG_DIR_ENV] = str(tmp / "config")
    rl_config.set_data_root(folder, actor="EV simulator dry run")
    L.STATE_DIR = tmp / "state"
    if verbose:
        print(f"Session folder under {folder / L.CODE}")  # noqa: T201 - dry run (--dry-run): the console report is the output
    channel = f"ev_dry_{os.getpid()}_{time.time_ns()}"
    module = F.FakeModule(channel)
    module.start()
    ble = F.FakeBle()
    ble.values["10AC86"] = float(rated_a)
    ble.values["10AC56"] = 3 if charger == "three" else 1
    sim = None
    try:
        sim = L.LoadSim(ble_factory=lambda on_state=None: ble, ev_xlsx=xlsx)
        if sim.ev_catalogue.error:
            raise SystemExit(sim.ev_catalogue.error)
        vehicle = sim.ev_catalogue.get(vehicle_id)
        if vehicle is None:
            raise SystemExit(f"Vehicle_ID {vehicle_id} is not in {sim.ev_catalogue.path} (or Include is not Y).")
        used = P.phases_used(vehicle.obc_phases, 3 if charger == "three" else 1)
        F.charger_follows(module, ble, used)
        ok, msg = sim.connect("virtual", channel, "00")
        if not ok:
            raise SystemExit(msg)
        if not F.wait(lambda: sim.bus.snapshot()["answering"] and isinstance(sim.bus.values.get("max_a"), float)
                      and isinstance(sim.bus.values.get("dc_v"), float), 10):
            raise SystemExit("The fake module did not answer.")
        raw = {**dict(L.DEFAULTS["auto"]), "phases": charger, "interval_ms": interval_ms,
               "vehicle_id": vehicle_id, "time_factor": factor, "start_soc": start_soc, "taper": taper,
               "rampup_mode": rampup_mode}
        ok, msg = sim.ev_start(raw)
        if verbose:
            print(msg)  # noqa: T201 - dry run (--dry-run): the console report is the output
        if not ok:
            raise SystemExit(msg)
        last_print = 0.0
        while sim.ev._thread.is_alive():              # until the verdict, summary and PDF are written
            time.sleep(0.25)
            if verbose and time.monotonic() - last_print > 5:
                last_print = time.monotonic()
                e = sim.ev.snapshot()["ev"]
                print(f"  {e['elapsed_real_s']:6.1f} s  SOC {e['soc']:6.2f} %  {e['phase']:<10} "  # noqa: T201 - dry run (--dry-run): the console report is the output
                      f"cmd {e['cmd_a']:6.2f} A  meas {'/'.join(f'{m:.2f}' for m in e['meas_a']) or '-'} A  "
                      f"{e['kw']:.2f} kW  {e['limiting']}")
        snap = sim.ev.snapshot()
        if verbose:
            print("\n".join(sim.ev.summary_lines()))  # noqa: T201 - dry run (--dry-run): the console report is the output
        return snap
    finally:
        if sim is not None:
            sim.stop_all()
        module.stop = True
        L.STATE_DIR = old_state
        if old_cfg is None:
            os.environ.pop(rl_paths.CONFIG_DIR_ENV, None)
        else:
            os.environ[rl_paths.CONFIG_DIR_ENV] = old_cfg


def main(argv: Optional[List[str]] = None) -> int:
    import argparse
    ap = argparse.ArgumentParser(description="EV Simulator dry run (fake module + fake charger, no hardware).")
    ap.add_argument("--dry-run", action="store_true", required=True, help="the only mode from the command line")
    ap.add_argument("--vehicle", required=True, help="Vehicle_ID from EV_Sim.xlsx")
    ap.add_argument("--charger", choices=("single", "three"), required=True)
    ap.add_argument("--rated", type=float, default=32.0, help="charger rated current, A (default 32)")
    ap.add_argument("--factor", type=float, choices=P.TIME_FACTORS, default=600)
    ap.add_argument("--start-soc", type=float, default=0.0)
    ap.add_argument("--taper", action="store_true", help="realistic taper from 95 %%")
    ap.add_argument("--ramp", choices=P.RAMPUP_MODES, default=P.RAMPUP_TIME)
    ap.add_argument("--xlsx", help="vehicle data (default EV_Sim.xlsx next to this script)")
    ap.add_argument("--out", help="data folder for the session (default: a temporary folder)")
    a = ap.parse_args(argv)
    snap = dry_run(a.vehicle, a.charger, a.rated, a.factor, a.start_soc, a.taper, a.ramp, a.xlsx, a.out)
    return 0 if snap["ev"]["verdict"] and snap["ev"]["verdict"]["overall"] == "PASS" else 1


if __name__ == "__main__":
    sys.exit(main())
