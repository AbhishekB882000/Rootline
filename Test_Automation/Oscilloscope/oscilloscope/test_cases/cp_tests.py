"""The CP test catalogue CP-001 … CP-022 (docs/IEC61851_TEST_SPEC.md §6).

Clause references are "Annex A (TBV)" / "TBV" until checked against the standard (CLAUDE.md rule 8).
Tests that need an EV simulator, a controlled interruption or a contactor channel say so and return
NOT_TESTED when that setup isn't configured — they never pass on missing evidence.
"""
from __future__ import annotations

import math

import numpy as np

from oscilloscope.iec61851.cp_analysis import CpAnalysis
from oscilloscope.iec61851.current_advertisement import advertised_current
from oscilloscope.iec61851.limits import Limit
from oscilloscope.iec61851.state_detection import detect_state
from oscilloscope.measurements.core import MeasurementConfig, find_edges, levels
from oscilloscope.models.measurement import MeasurementResult, MeasurementSource, MeasurementStatus
from oscilloscope.models.test_result import TestStatus
from oscilloscope.models.waveform import Waveform
from oscilloscope.test_cases.base_test import CpTest, Outcome, TestContext, TestDefinition
from oscilloscope.test_cases.library import register


def _m(name: str, value: float | None, unit: str, ch: str, reason: str = "") -> MeasurementResult:
    if value is None or not math.isfinite(value):
        return MeasurementResult.invalid(name, unit, ch, reason or "not measurable")
    return MeasurementResult(name, float(value), unit, ch, MeasurementSource.SOFTWARE, MeasurementStatus.VALID)


def _cp_measurements(a: CpAnalysis, ch: str) -> tuple[MeasurementResult, ...]:
    p = a.pwm
    return (_m("V_HIGH", a.v_high, "V", ch), _m("V_LOW", a.v_low, "V", ch, "no PWM"),
            _m("FREQ", p.frequency, "Hz", ch, p.reason), _m("DUTY", p.duty_pct, "%", ch, p.reason))


def _with(outcome: Outcome, a: CpAnalysis, ch: str, **extra: object) -> Outcome:
    from dataclasses import replace
    return replace(outcome, measurements=_cp_measurements(a, ch), **extra)  # type: ignore[arg-type]


def _requires_pwm(a: CpAnalysis) -> Outcome | None:
    if not a.pwm_present:
        return Outcome(TestStatus.NOT_TESTED, "no PWM on the CP line (this test needs PWM active)")
    return None


# ---- levels ------------------------------------------------------------------------------------

@register
class CpPositiveVoltage(CpTest):
    definition = TestDefinition("CP-001", "CP positive voltage", "Positive plateau within the active state's window",
                                "Annex A (TBV)", "V_high", "within the expected state's window",
                                "EV simulator in a known state", extra_setup_required=True)

    def evaluate(self, ctx: TestContext, waveforms: list[dict[str, Waveform]]) -> Outcome:
        if not ctx.expected_state:
            return self.not_tested("set the expected CP state for CP-001")
        a = self.cp(ctx, waveforms[0])
        gate = self.quality_gate(a)
        if gate:
            return gate
        return _with(self.judge(a.v_high, ctx.limits.state_limit(ctx.expected_state), measured_name="V_high"),
                     a, ctx.cp_channel)


@register
class CpNegativeVoltage(CpTest):
    definition = TestDefinition("CP-002", "CP negative voltage", "Negative plateau of the PWM", "Annex A (TBV)",
                                "V_low", "−12 V ± 1 V", "PWM active")

    def evaluate(self, ctx: TestContext, waveforms: list[dict[str, Waveform]]) -> Outcome:
        a = self.cp(ctx, waveforms[0])
        gate = self.quality_gate(a) or _requires_pwm(a)
        if gate:
            return gate
        return _with(self.judge(a.v_low, ctx.limits["cp_negative_level"], measured_name="V_low"), a, ctx.cp_channel)


# ---- PWM timing ---------------------------------------------------------------------------------

class _PwmValue(CpTest):
    limit_key = ""
    quantity = ""

    def value(self, a: CpAnalysis) -> float | None:
        raise NotImplementedError

    def evaluate(self, ctx: TestContext, waveforms: list[dict[str, Waveform]]) -> Outcome:
        a = self.cp(ctx, waveforms[0])
        gate = self.quality_gate(a) or _requires_pwm(a)
        if gate:
            return gate
        if not a.pwm.valid:
            return self.not_tested(a.pwm.reason)
        out = self.judge(self.value(a), ctx.limits[self.limit_key], measured_name=self.quantity)
        warn = "; ".join(a.pwm.warnings)
        return _with(out, a, ctx.cp_channel, message="; ".join(x for x in (out.message, warn) if x))


@register
class CpFrequency(_PwmValue):
    definition = TestDefinition("CP-003", "CP frequency", "PWM frequency", "Annex A (TBV)", "f", "980–1020 Hz",
                                "PWM active")
    limit_key, quantity = "cp_pwm_frequency", "frequency"

    def value(self, a: CpAnalysis) -> float | None:
        return a.pwm.frequency


@register
class CpPeriod(_PwmValue):
    definition = TestDefinition("CP-005", "PWM period", "PWM period", "Annex A (TBV)", "T", "0.980–1.020 ms",
                                "PWM active")
    limit_key, quantity = "cp_pwm_period", "period"

    def value(self, a: CpAnalysis) -> float | None:
        return a.pwm.period


@register
class CpDutyCycle(CpTest):
    definition = TestDefinition("CP-004", "CP duty cycle", "Duty cycle against the configured setpoint",
                                "Annex A (TBV)", "D", "setpoint ± 0.5 % abs", "known duty setpoint")

    def evaluate(self, ctx: TestContext, waveforms: list[dict[str, Waveform]]) -> Outcome:
        if ctx.duty_setpoint_pct is None:
            return self.not_tested("set the duty-cycle setpoint for CP-004")
        a = self.cp(ctx, waveforms[0])
        gate = self.quality_gate(a) or _requires_pwm(a)
        if gate:
            return gate
        if not a.pwm.valid or a.pwm.duty_pct is None:
            return self.not_tested(a.pwm.reason)
        lim = ctx.limits["cp_duty_accuracy"]
        deviation = a.pwm.duty_pct - ctx.duty_setpoint_pct
        status = TestStatus.PASS if lim.contains(deviation) else TestStatus.FAIL
        return _with(Outcome(status, "" if status is TestStatus.PASS else
                             f"duty {a.pwm.duty_pct:.3f} % deviates {deviation:+.3f} % from {ctx.duty_setpoint_pct:g} %",
                             measured=a.pwm.duty_pct, unit="%",
                             expected=f"{ctx.duty_setpoint_pct:g} % ({lim.min:+g} … {lim.max:+g} %)",
                             tolerance=f"[{lim.min:g}, {lim.max:g}] %", limit_verified=lim.verified),
                     a, ctx.cp_channel)


class _PulseWidth(CpTest):
    positive = True

    def evaluate(self, ctx: TestContext, waveforms: list[dict[str, Waveform]]) -> Outcome:
        a = self.cp(ctx, waveforms[0])
        gate = self.quality_gate(a) or _requires_pwm(a)
        if gate:
            return gate
        p = a.pwm
        if not p.valid or p.period is None or p.duty_pct is None or p.pos_width is None or p.neg_width is None:
            return self.not_tested(p.reason or "pulse widths not measurable")
        if ctx.duty_setpoint_pct is None:
            return self.not_tested(f"set the duty-cycle setpoint for {self.definition.test_id}")
        lim = ctx.limits["cp_duty_accuracy"]
        d = ctx.duty_setpoint_pct / 100 if self.positive else 1 - ctx.duty_setpoint_pct / 100
        expected = d * p.period
        tol = max(abs(lim.min), abs(lim.max)) / 100 * p.period
        measured = p.pos_width if self.positive else p.neg_width
        status = TestStatus.PASS if abs(measured - expected) <= tol else TestStatus.FAIL
        return _with(Outcome(status, "" if status is TestStatus.PASS else
                             f"{measured * 1e6:.2f} µs vs expected {expected * 1e6:.2f} µs ± {tol * 1e6:.2f} µs",
                             measured=measured, unit="s", expected=f"{expected * 1e6:.2f} µs",
                             tolerance=f"± {tol * 1e6:.2f} µs (duty accuracy)", limit_verified=lim.verified),
                     a, ctx.cp_channel)


@register
class CpPositivePulseWidth(_PulseWidth):
    definition = TestDefinition("CP-015", "Positive pulse width", "t_on against D·T", "Annex A (TBV)", "t_on",
                                "D·T ± duty accuracy", "known duty setpoint")
    positive = True


@register
class CpNegativePulseWidth(_PulseWidth):
    definition = TestDefinition("CP-016", "Negative pulse width", "t_off against (1−D)·T", "Annex A (TBV)", "t_off",
                                "(1−D)·T ± duty accuracy", "known duty setpoint")
    positive = False


class _EdgeTime(CpTest):
    rising = True
    limit_key = ""

    def evaluate(self, ctx: TestContext, waveforms: list[dict[str, Waveform]]) -> Outcome:
        a = self.cp(ctx, waveforms[0])
        gate = self.quality_gate(a) or _requires_pwm(a)
        if gate:
            return gate
        e = a.rise if self.rising else a.fall
        if not e.valid:
            return self.not_tested(e.reason)
        out = self.judge(e.maximum, ctx.limits[self.limit_key], measured_name="edge time")
        from dataclasses import replace
        return replace(out, measurements=(_m("RISE" if self.rising else "FALL", e.mean, "s", ctx.cp_channel),),
                       message=out.message or f"mean {e.mean * 1e6:.3f} µs over {e.count} edges (worst used)")  # type: ignore[operator]


@register
class CpRiseTime(_EdgeTime):
    definition = TestDefinition("CP-017", "Rise time", "10–90 % rise time (worst edge)", "Annex A (TBV)", "t_r",
                                "≤ 2 µs", "≥ 10 MS/s, ≥ 50 MS/s recommended")
    rising, limit_key = True, "cp_rise_time"


@register
class CpFallTime(_EdgeTime):
    definition = TestDefinition("CP-018", "Fall time", "90–10 % fall time (worst edge)", "Annex A (TBV)", "t_f",
                                "≤ 2 µs", "≥ 10 MS/s, ≥ 50 MS/s recommended")
    rising, limit_key = False, "cp_fall_time"


# ---- states -----------------------------------------------------------------------------------

class _StateTest(CpTest):
    state = "A"

    def evaluate(self, ctx: TestContext, waveforms: list[dict[str, Waveform]]) -> Outcome:
        a = self.cp(ctx, waveforms[0])
        gate = self.quality_gate(a)
        if gate:
            return gate
        result = detect_state(a, ctx.limits)
        lim = ctx.limits.state_limit(self.state)
        if self.state == "F" and a.pwm_present:
            return _with(Outcome(TestStatus.FAIL, "PWM present; state F has no PWM", measured=a.v_high, unit="V",
                                 expected=f"state F: {lim.criterion}, no PWM", limit_verified=lim.verified),
                         a, ctx.cp_channel)
        status = TestStatus.PASS if result.state == self.state else TestStatus.FAIL
        message = (f"detected {result.state} (confidence {result.confidence:.2f}); measured {a.v_high:.3f} V"
                   + (f"; {result.reason}" if result.reason else ""))
        return _with(Outcome(status, message, measured=a.v_high, unit="V", expected=f"state {self.state}: {lim.criterion}",
                             tolerance=lim.criterion, limit_verified=lim.verified), a, ctx.cp_channel)


def _state_test(test_id: str, state: str, setup: str) -> type[_StateTest]:
    lim_text = {"A": "12 V window", "B": "9 V window", "C": "6 V window", "D": "3 V window", "E": "0 V window",
                "F": "−12 V window, no PWM"}[state]
    cls = type(f"CpState{state}", (_StateTest,), {
        "state": state,
        "definition": TestDefinition(test_id, f"State {state} detection", f"Inferred CP state is {state}",
                                     "Annex A (TBV)", "V_high, PWM", lim_text, setup, extra_setup_required=True)})
    return register(cls)


_state_test("CP-006", "A", "EV disconnected")
_state_test("CP-007", "B", "EV simulator R2 (TBV)")
_state_test("CP-008", "C", "EV simulator R2‖R3")
_state_test("CP-009", "D", "EV simulator ventilation load")
_state_test("CP-010", "E", "CP shorted to PE (controlled)")
_state_test("CP-011", "F", "EVSE fault / unavailable mode")


# ---- multi-capture ----------------------------------------------------------------------------

@register
class CpStateTransitions(CpTest):
    definition = TestDefinition("CP-012", "State transition verification", "Expected state sequence is observed",
                                "Annex A (TBV)", "state sequence", "expected sequence observed in order",
                                "EV simulator switching during the capture window", extra_setup_required=True)

    def capture_count(self, ctx: TestContext) -> int:
        return int(ctx.limits.eng("transition_captures"))

    def precondition(self, ctx: TestContext) -> str | None:
        return None if len(ctx.expected_sequence) >= 2 else "set the expected state sequence (e.g. A,B,C) for CP-012"

    def evaluate(self, ctx: TestContext, waveforms: list[dict[str, Waveform]]) -> Outcome:
        observed: list[str] = []
        for capture in waveforms:
            r = detect_state(self.cp(ctx, capture), ctx.limits)
            if r.known and (not observed or observed[-1] != r.state):
                observed.append(r.state)
        if not observed:
            return self.not_tested("no capture had a valid, recognisable state")
        it = iter(observed)
        found = all(s in it for s in ctx.expected_sequence)          # ordered subsequence
        status = TestStatus.PASS if found else TestStatus.FAIL
        return Outcome(status, f"observed {'→'.join(observed)}", measured=float(len(observed)), unit="states",
                       expected="→".join(ctx.expected_sequence), tolerance="ordered subsequence",
                       limit_verified=all(ctx.limits.state_limit(s).verified for s in ctx.expected_sequence))


@register
class CpStability(CpTest):
    definition = TestDefinition("CP-013", "Signal stability", "σ of f, D and V_high over N captures",
                                "n/a (engineering)", "σ(f), σ(D), σ(V_high)", "≤ engineering limits", "N ≥ 10 captures")

    def capture_count(self, ctx: TestContext) -> int:
        return int(ctx.limits.eng("stability_captures"))

    def evaluate(self, ctx: TestContext, waveforms: list[dict[str, Waveform]]) -> Outcome:
        analyses = [self.cp(ctx, c) for c in waveforms]
        bad = [a for a in analyses if not a.quality.ok or not a.pwm.valid]
        if bad:
            return self.not_tested(f"{len(bad)} of {len(analyses)} captures failed the quality gate: "
                                   + "; ".join(bad[0].quality.reasons or (bad[0].pwm.reason,)))
        f = np.array([a.pwm.frequency for a in analyses], dtype=float)
        d = np.array([a.pwm.duty_pct for a in analyses], dtype=float)
        vh = np.array([a.v_high for a in analyses], dtype=float)
        eng = ctx.limits.engineering
        checks = [("σ(f)", float(f.std()), eng["stability_freq_std_hz"], "Hz"),
                  ("σ(D)", float(d.std()), eng["stability_duty_std_pct"], "%"),
                  ("σ(V_high)", float(vh.std()), eng["stability_v_high_std_v"], "V")]
        failing = [f"{n} = {v:.4g} {u} > {lim:g} {u}" for n, v, lim, u in checks if v > lim]
        ratio = max(v / lim for _, v, lim, _ in checks)
        return Outcome(TestStatus.FAIL if failing else TestStatus.PASS,
                       "; ".join(failing) or "; ".join(f"{n} = {v:.4g} {u}" for n, v, _, u in checks),
                       measured=ratio, unit="× limit", expected="every σ ≤ its engineering limit",
                       tolerance="engineering", limit_verified=False,
                       measurements=(_m("FREQ_STD", float(f.std()), "Hz", ctx.cp_channel),
                                     _m("DUTY_STD", float(d.std()), "%", ctx.cp_channel),
                                     _m("V_HIGH_STD", float(vh.std()), "V", ctx.cp_channel)))


# ---- current advertisement --------------------------------------------------------------------

@register
class CpCurrentAdvertisement(CpTest):
    definition = TestDefinition("CP-014", "PWM current advertisement", "Duty cycle → advertised current by region",
                                "Annex A (TBV)", "D → I", "expected I ± tolerance", "configured max current")

    def evaluate(self, ctx: TestContext, waveforms: list[dict[str, Waveform]]) -> Outcome:
        if ctx.expected_current_a is None:
            return self.not_tested("set the expected advertised current for CP-014")
        a = self.cp(ctx, waveforms[0])
        gate = self.quality_gate(a) or _requires_pwm(a)
        if gate:
            return gate
        if not a.pwm.valid or a.pwm.duty_pct is None:
            return self.not_tested(a.pwm.reason)
        adv = advertised_current(a.pwm.duty_pct, ctx.limits)
        tol = ctx.limits.tolerance_for(ctx.expected_current_a)
        base = dict(expected=f"{ctx.expected_current_a:g} A", tolerance=f"± {tol:g} A", unit="A",
                    limit_verified=adv.verified,
                    measurements=_cp_measurements(a, ctx.cp_channel))
        if adv.current_a is None:
            return Outcome(TestStatus.FAIL, f"duty {a.pwm.duty_pct:.2f} % is in region '{adv.region}' (no current "
                           "advertised)", measured=0.0, **base)  # type: ignore[arg-type]
        status = TestStatus.PASS if abs(adv.current_a - ctx.expected_current_a) <= tol else TestStatus.FAIL
        return Outcome(status, f"D = {a.pwm.duty_pct:.3f} % → {adv.region}: {adv.formula} = {adv.current_a:.2f} A",
                       measured=adv.current_a, **base)  # type: ignore[arg-type]


# ---- interruption, recovery, transition timing, diode ------------------------------------------

@register
class CpInterruption(CpTest):
    definition = TestDefinition("CP-019", "Signal interruption", "Loss of PWM is detected and timed", "TBV",
                                "interruption start and duration", "interruption detected and timed",
                                "controlled interruption during the capture", extra_setup_required=True)

    def precondition(self, ctx: TestContext) -> str | None:
        return None if ctx.interruption_expected else "enable 'Controlled interruption' and interrupt the CP during capture"

    def evaluate(self, ctx: TestContext, waveforms: list[dict[str, Waveform]]) -> Outcome:
        a = self.cp(ctx, waveforms[0])
        if not a.pwm_present:
            return self.not_tested("no PWM before/after the interruption in the record")
        if not a.interruptions:
            return self.not_tested("no interruption observed during the capture window")
        gap = a.interruptions[0]
        return Outcome(TestStatus.PASS, f"interruption at {gap.start * 1e3:.3f} ms lasting {gap.duration * 1e3:.3f} ms",
                       measured=gap.duration, unit="s", expected="interruption detected", tolerance="—",
                       limit_verified=False)


@register
class CpRecovery(CpTest):
    definition = TestDefinition("CP-020", "Signal recovery", "Time to valid PWM after an interruption", "TBV",
                                "recovery time", "≤ configured limit", "controlled interruption", extra_setup_required=True)

    def precondition(self, ctx: TestContext) -> str | None:
        return None if ctx.interruption_expected else "enable 'Controlled interruption' and interrupt the CP during capture"

    def evaluate(self, ctx: TestContext, waveforms: list[dict[str, Waveform]]) -> Outcome:
        a = self.cp(ctx, waveforms[0])
        if not a.interruptions:
            return self.not_tested("no interruption observed during the capture window")
        return self.judge(a.interruptions[0].duration, ctx.limits["cp_recovery_time"], measured_name="recovery time")


@register
class CpTransitionTiming(CpTest):
    definition = TestDefinition("CP-021", "Transition timing analysis", "Δt from the CP edge to the contactor edge",
                                "sequence tables (TBV)", "Δt", "per configured sequence limit",
                                "second channel on contactor feedback", channels=("CP", "CONTACTOR"),
                                extra_setup_required=True)
    needs_contactor = True

    def evaluate(self, ctx: TestContext, waveforms: list[dict[str, Waveform]]) -> Outcome:
        assert ctx.contactor_channel
        cap = waveforms[0]
        cp_wf, k_wf = cap[ctx.cp_channel], cap.get(ctx.contactor_channel)
        if k_wf is None:
            return self.not_tested(f"{ctx.contactor_channel} was not captured")
        cfg = MeasurementConfig()
        cp_lv, k_lv = levels(cp_wf.samples), levels(k_wf.samples)
        k_edges = find_edges(k_wf.times(), k_wf.samples, k_lv, cfg) if k_lv.bimodal else []
        if not k_edges:
            return self.not_tested("no edge on the contactor channel during the capture")
        cp_edges = find_edges(cp_wf.times(), cp_wf.samples, cp_lv, cfg) if cp_lv.bimodal else []
        before = [e.t_mid for e in cp_edges if e.t_mid <= k_edges[0].t_mid]
        if not before:
            return self.not_tested("no CP edge before the contactor edge")
        delay = k_edges[0].t_mid - before[-1]
        return self.judge(delay, ctx.limits["cp_transition_delay"], measured_name="transition delay")


@register
class CpDiodeCheck(CpTest):
    definition = TestDefinition("CP-022", "Diode check waveform", "Negative level with the EV diode present",
                                "Annex A (TBV)", "V_low", "≈ −12 V with diode present; deviation flagged",
                                "EV simulator with diode (bypass option)", extra_setup_required=True)

    def evaluate(self, ctx: TestContext, waveforms: list[dict[str, Waveform]]) -> Outcome:
        a = self.cp(ctx, waveforms[0])
        gate = self.quality_gate(a) or _requires_pwm(a)
        if gate:
            return gate
        lim: Limit = ctx.limits["cp_negative_level"]
        out = self.judge(a.v_low, lim, measured_name="V_low")
        if out.status is TestStatus.FAIL:
            from dataclasses import replace
            out = replace(out, message=out.message + " (deviation: check the EV-side diode)")
        return _with(out, a, ctx.cp_channel)
