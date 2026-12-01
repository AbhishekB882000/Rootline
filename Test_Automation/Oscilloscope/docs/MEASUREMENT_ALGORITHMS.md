# Measurement Algorithms

All functions are pure: `f(waveform: Waveform, cfg: MeasurementConfig) -> MeasurementResult`.
Units are SI. Every function returns `status=INVALID` with a reason instead of raising on
bad data.

## 1. Pre-processing (`waveform/waveform_processor.py`)

1. Convert to volts using the preamble: `v = (code − y_ref) · y_inc + y_orig` (names
   vary by vendor), then apply probe attenuation if the scope has not already applied it.
2. Optional low-pass or median filter (configurable, **off** by default for timing
   measurements). Record the filter used in the result metadata.
3. Run the quality checks (clipping, sample count, NaN) described in
   `IEC61851_TEST_SPEC.md` §5.

## 2. Levels: top and base

- Build a histogram of the samples (for example 256 bins). Top = mode of the upper half,
  Base = mode of the lower half. This is robust to overshoot and ringing.
- Fallback when the histogram is not bimodal: top = 95th percentile, base = 5th percentile,
  with a flag.
- CP use: V_high = top, V_low = base.

## 3. Voltage measurements (`voltage_measurements.py`)

| Parameter | Definition |
|---|---|
| Vmax / Vmin | `max(v)`, `min(v)` (raw extremes, include spikes) |
| Vpp | Vmax − Vmin |
| Vavg | mean over an **integer number of periods** when periodic, otherwise the whole record |
| Vrms | `sqrt(mean(v²))` over an integer number of periods |
| Amplitude | Top − Base |

## 4. Edge detection and timing (`timing_measurements.py`)

- Thresholds: low = base + 10 %·A, mid = base + 50 %·A, high = base + 90 %·A (configurable).
- **Hysteresis** comparator using the low and high thresholds to reject noise-induced
  false crossings.
- Crossing times use linear interpolation between adjacent samples to get sub-sample
  resolution.
- Rise time = t(high) − t(low) on rising edges. Fall time is the mirror. Report the
  mean, min, max and count over all complete edges.
- Validity: report as invalid when fewer than `min_samples_per_edge` (default 5) samples
  fall on the edge. That means the sample rate is too low.

## 5. Frequency, period, pulse widths, duty (`frequency_measurements.py`, `pwm_measurements.py`)

- Period = mean interval between consecutive mid-level rising crossings, using complete
  periods only. Frequency = 1 / period.
- Cross-check against the FFT peak (windowed). Disagreement > 1 % gives a warning.
- +Width = falling(mid) − preceding rising(mid). −Width = period − +width.
- Duty = +width / period × 100 % (average over all complete periods, with std reported).
- Phase difference (CHx vs CHy) = (t_rise_y − t_rise_x) / T × 360°, with matched periods
  required.

## 6. CP-specific analysis (`iec61851/cp_analysis.py`)

- Uses §2 levels and §5 PWM. Adds: stability (std of f, D, V_high across N captures),
  variation (max − min), and segment-wise state detection for transition analysis
  (sliding window ≥ 2 periods).
- Interruptions: gaps with no edges for more than `k × T` (default k = 3) are reported as
  an interruption with start time and duration.

## 7. Instrument vs software

When the instrument supports the matching built-in measurement, both values are shown:

| Parameter | Software | Instrument | Δ | Agreement |
|---|---|---|---|---|

Pass/fail always uses the **software** value from the stored raw samples, so every verdict
can be traced to the stored data. The instrument value is for cross-checking only. A
difference above `agreement_tol` raises a warning in the session log.

## 8. Test vectors (`tests/`)

Synthetic waveforms with values derived analytically (not from the algorithm under test):

- PWM at 980, 1000, 1020 Hz; duty 5, 10, 16, 25, 50, 85, 90, 96 %; levels ±12/9/6/3 V.
- Finite rise and fall (1 µs, 2 µs, 5 µs) built from linear ramps of known length.
- Added Gaussian noise (σ = 0.05, 0.2, 0.5 V) with expected tolerance bands.
- Invalid cases: flat line, clipped, < 2 periods, NaN, too-low sample rate, DC −12 V (State F).
- Check expected values against an independent reference (hand calculation or a separate
  implementation) and record that in the test docstring.
