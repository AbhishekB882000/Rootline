# IEC 61851-1 Control Pilot Test Specification

> **Status of values in this document:** the figures below are the widely used values for
> IEC 61851-1 (Ed. 3.0, 2017, Annex A, CP function using PWM), given here as engineering
> defaults. **Every limit and clause reference is marked TBV (to be verified) until someone
> checks it against a licensed copy of the edition the project uses.** Set
> `verified: true` in `config/test_limits.yaml` only after that check.
>
> Oscilloscope measurements alone **do not** show compliance with IEC 61851-1. They
> characterise the CP signal only.

## 1. Limits configuration (`config/test_limits.yaml`)

Each limit must carry its provenance:

```yaml
edition: "IEC 61851-1:2017"
limits:
  cp_pwm_frequency:
    nominal: 1000.0      # Hz
    min: 980.0
    max: 1020.0
    unit: Hz
    type: normative      # normative | engineering
    clause: "Annex A (TBV)"
    verified: false
  cp_state_b_positive:
    nominal: 9.0
    min: 8.0
    max: 10.0
    unit: V
    type: normative
    clause: "Annex A (TBV)"
    verified: false
```

Reports print `UNVERIFIED LIMIT` next to any result evaluated against a limit with
`verified: false`.

`normative` means a requirement from the standard. `engineering` means a lab-chosen
margin or setting, such as signal-quality thresholds or stability windows.

## 2. CP states (EVSE-side measurement on CP, referenced to PE)

| State | Meaning | Positive level (nominal / default window) | Negative level | PWM |
|---|---|---|---|---|
| A | EV not connected | +12 V (11 – 13 V) | +12 V (DC, no PWM) or −12 V when oscillating* | Off (or on) |
| B | EV connected, not ready | +9 V (8 – 10 V) | −12 V when PWM | On / Off |
| C | EV ready, no ventilation required | +6 V (5 – 7 V) | −12 V | On |
| D | EV ready, ventilation required | +3 V (2 – 4 V) | −12 V | On |
| E | EVSE fault / CP shorted to PE | 0 V (−1 – +1 V) | 0 V | Off |
| F | EVSE not available | −12 V (−13 – −11 V) DC | −12 V | Off |

*Behaviour in State A with PWM depends on the edition and implementation (TBV). Negative
level default window: −12 V ± 1 V (TBV).

### Detection logic (`iec61851/cp_state_detection.py`)

1. Validate signal quality (section 5). If it fails, the state is `UNKNOWN (invalid signal)`.
2. Work out whether PWM is present (≥ 2 complete periods, with frequency in the plausible band).
3. Measure the positive plateau (V_high) and negative plateau (V_low) with histogram/mode
   levels, not raw max/min.
4. Map V_high to a state window. If it falls between windows, the result is
   `INDETERMINATE` with the nearest state.
5. State F vs DC −12 V: DC at −12 V with no PWM gives F.
6. State E vs open: 0 V needs confirmation that the probe is connected (a ground-lead
   check is recommended).
7. Confidence = how far V_high sits inside the window, normalised (0–1), plus the PWM
   validity flag.

**Measured vs inferred:** V_high, V_low, frequency and duty are *measured*. The state is
*inferred*. Show and report them separately.

**What a scope alone cannot establish:** the cause of a state (EV-side resistance values,
the presence of the diode, ventilation demand) and whether the EVSE contactor responds
correctly. Tests that need those must state the extra setup, such as an EV simulator with
switchable R2/R3 and diode, or contactor feedback on a second channel.

## 3. Duty cycle → advertised current (Ed. 3.0 values, TBV)

Do not use a single formula. Evaluate by region:

| Duty cycle D (%) | Interpretation | Formula |
|---|---|---|
| D < 3 | Not allowed (charging not permitted) | — |
| 3 ≤ D ≤ 7 | Digital communication required (5 % nominal); AC charging only via HLC | — |
| 7 < D < 8 | Not allowed | — |
| 8 ≤ D < 10 | 6 A | I = 6 A |
| 10 ≤ D ≤ 85 | Current | I = D × 0.6 A |
| 85 < D ≤ 96 | Current | I = (D − 64) × 2.5 A |
| 96 < D ≤ 97 | 80 A | I = 80 A |
| D > 97 | Not allowed | — |
| 100 % (DC, no PWM) | No PWM (State x1) | — |

Region edges should be configurable (`current_advertisement.regions`), and the source
edition should be shown in the report. EV-side tolerance on the interpreted current
(Ed. 3.0) is commonly cited as ±0.5 A (≤ 51 A) and ±1.5 A above (TBV). Duty-cycle
generator accuracy is commonly cited as ±0.5 % absolute (TBV).

Output:

```
Measured f, T, D | Region | Formula used | Advertised I | Expected I | Tolerance | Result
```

## 4. Timing (TBV)

| Parameter | Commonly cited EVSE generator requirement | Notes |
|---|---|---|
| Rise time (10 %→90 %) | ≤ 2 µs | needs ≥ 10 MS/s; ≥ 50 MS/s recommended |
| Fall time (90 %→10 %) | ≤ 2 µs | same |
| Settling | ≤ 3 µs to 95 % of final value (TBV) | |
| Pulse width / period | derived from frequency + duty limits | |

Sequence timing, such as the delay from State C to contactor close or from PWM off to
contactor open, is defined in the standard's sequence tables (TBV). These tests need a
second channel on contactor or coil feedback.

## 5. Signal quality gate (engineering limits, run before every evaluation)

- Number of complete periods ≥ `min_periods` (default 5).
- Sample rate ≥ `min_samples_per_edge × 1/rise_time` for timing tests; otherwise
  timing is `NOT_TESTED: insufficient sampling rate`.
- No clipping: samples within the ADC range and not pinned at the rail for more than 1 %
  of the record.
- Noise: RMS on the plateaus ≤ `noise_max_v` (default 0.2 V). Measured on the settled part of each
  plateau (50–95 % of its width), so slow edges and the creep after them don't count as noise. The
  rise and fall time tests judge the edges.
- Bimodal histogram with clear high and low levels.
- Period jitter (std/mean) ≤ `jitter_max` (default 1 %).

If any check fails, the test is `NOT_TESTED` (insufficient data) or `ERROR` (acquisition
problem), and the reason is recorded. It is **never** `PASS`.

## 6. Test catalogue

Every test definition includes: ID, name, description, IEC reference (TBV), setup,
required channels, procedure, expected value, acceptance criteria, tolerance, measured
value, status, and waveform reference.

| ID | Name | Measured quantity | Expected / criteria (default) | Channels | Extra setup |
|---|---|---|---|---|---|
| CP-001 | CP positive voltage | V_high | within active-state window | CP | EV sim in known state |
| CP-002 | CP negative voltage | V_low | −12 V ± 1 V | CP | PWM active |
| CP-003 | CP frequency | f | 980–1020 Hz | CP | PWM active |
| CP-004 | CP duty cycle | D | setpoint ± 0.5 % abs | CP | known setpoint |
| CP-005 | PWM period | T | 0.980–1.020 ms | CP | |
| CP-006 | State A detection | V_high, PWM | 12 V window | CP | EV disconnected |
| CP-007 | State B detection | V_high | 9 V window | CP | EV sim R2 (TBV) |
| CP-008 | State C detection | V_high | 6 V window | CP | EV sim R2‖R3 |
| CP-009 | State D detection | V_high | 3 V window | CP | EV sim ventilation load |
| CP-010 | State E detection | V | 0 V window | CP | CP shorted to PE (controlled) |
| CP-011 | State F detection | V DC | −12 V window, no PWM | CP | EVSE fault/unavailable mode |
| CP-012 | State transition verification | state sequence | expected sequence observed | CP | EV sim switching, long record / segmented |
| CP-013 | Signal stability | σ(f), σ(D), σ(V_high) over N captures | ≤ engineering limits | CP | N ≥ 10 captures |
| CP-014 | PWM current advertisement | D → I | expected I ± tolerance | CP | configured max current |
| CP-015 | Positive pulse width | t_on | D·T ± tol | CP | |
| CP-016 | Negative pulse width | t_off | (1−D)·T ± tol | CP | |
| CP-017 | Rise time | t_r 10–90 % | ≤ 2 µs (TBV) | CP | high sample rate |
| CP-018 | Fall time | t_f 90–10 % | ≤ 2 µs (TBV) | CP | high sample rate |
| CP-019 | Signal interruption | detection of loss of PWM/levels | interruption detected and timed | CP | controlled interruption |
| CP-020 | Signal recovery | time to valid PWM after interruption | ≤ configured limit | CP | as above |
| CP-021 | Transition timing analysis | Δt between state edges / PWM on-off | per configured sequence limits (TBV) | CP (+ contactor ch) | 2nd channel recommended |
| CP-022 | Diode check waveform | negative level with/without EV diode | V_low ≈ −12 V with diode present; deviation flagged | CP | EV sim with diode bypass option |

Implement the tests as classes deriving from the app's existing base test (or from
`test_cases/base_test.py` if none exists), registered in a test library so new tests can
be added without touching the runner.

## 7. Results semantics

- `PASS`: valid signal **and** measured value within the acceptance criteria.
- `FAIL`: valid signal **and** measured value outside the criteria.
- `NOT_TESTED`: precondition not met (capability missing, insufficient data or sampling,
  user skipped).
- `ERROR`: communication, acquisition or processing failure.
- Each result stores `limit_verified: bool` and `origin: HARDWARE|SIMULATED`.
