# SpinAir LC – Predictive Track-Temperature Derating

**Product:** SpinAir LC AC Charger (STM32H743, single phase, 32 A rated)  **Date:** 02 November 2026  **Status:** Implemented in LC firmware, validation in progress

---

## 1. Problem statement

The current-carrying PCB tracks are the hottest point in the charger. Their temperature depends on two things:

- **Ambient / board temperature**, which is the base heat level of the charger.
- **Joule heating from the charging current**, which grows with **I²** (R·I²). Going from 24 A to 30 A adds about 56 % more heat.

**The old derate** used only the board NTC sensor, with fixed thresholds and fixed percentage cuts. Its limitations were:

- The NTC is mounted away from the tracks and has a large thermal time constant (τ ≈ 70 min). It reads well below the track temperature and lags behind it.
- It does not account for current. At the same NTC reading, a track carrying 30 A is far hotter than one carrying 16 A.
- Fixed-step cuts either came too late or reduced the current more than necessary.

## 2. Track temperature model

The firmware now estimates the track temperature from the NTC reading and the measured current:

```
T_track = T_NTC + A + K · I² + C · (T_NTC,clamped − 60)

T_NTC,clamped = T_NTC limited to 55 … 69 °C
```

| Term | Meaning | Production value |
|---|---|---|
| T_NTC | Live board temperature from the NTC (°C) | measured |
| A | Fixed offset between NTC and track | **5.8 °C** (4.34 fitted + 1.5 safety margin) |
| K · I² | Self-heating of the track due to current | **K = 0.0442 °C/A²** |
| C · (T_NTC − 60) | Correction for how the NTC-to-track gap changes with temperature | **C = −0.1525** |

**Calibration:**
- **Charger and data:** the production (chamber) charger D12610577910033, hottest channel (Ch5), at 40 °C and 50 °C chamber ambient and 24 A and 30 A load. The model was fitted to the steady-state track temperatures from the logger.
- **Fit error:** about 0.01 °C on the calibration points.
- **Safety margin:** the extra 1.5 °C in A makes the model read about **+1.4 °C above the actual track temperature**, so any error is on the safe side.
- **Why a clamp:** it stops the correction term from extrapolating beyond the tested range.

**Contribution of current (K = 0.0442):**

| Current | K·I² heat rise |
|---|---|
| 16 A | 11.3 °C |
| 24 A | 25.5 °C |
| 30 A | 39.8 °C |
| 32 A | 45.3 °C |

At about 30 A, a 1 A step changes the track temperature by roughly **2.6 °C**. That is why the controller works in 1 A steps.

## 3. Current limit calculation

The model is solved backwards to find the highest current that keeps the track at the upper limit:

```
Offset    = A + C · (T_NTC,clamped − 60)
I_allowed = √( (T_upper − T_NTC − Offset) / K )
I_cap     = floor(I_allowed)          → offered to the car through the CP PWM duty
```

If `I_allowed` is at or above the rated current, no cap is applied.

**Control band:** T_lower = **95 °C**, T_upper = **100 °C**.

| Condition (checked every update interval) | Action |
|---|---|
| Predicted track at present cap `T_NTC + Offset + K·I_cap²` > T_upper, and the new cap is lower | **Reduce** to `floor(I_allowed)` |
| Track at measured current `T_NTC + Offset + K·I_meas²` < T_lower, and the new cap is higher | **Increase** to `floor(I_allowed)` |
| Otherwise | **Hold** |
| First decision of a charging session | Go directly to `floor(I_allowed)` |

- **Update interval:** 1 minutes by default, configurable from 1 to 5 minutes. Current changes are never closer together than 1 minute, so the car is not disturbed.
- **Why a band and not a single setpoint:** the 5 °C band (minimum 4 °C) gives hysteresis, so the current does not toggle back and forth by 1 A every interval.

### Worked example (from a live test)

Conditions: T_upper = 98 °C, T_NTC = 50.71 °C, present cap 30 A.

```
T_NTC,clamped = 55              (below the clamp range)
Offset        = 5.8 + (−0.1525 × (55 − 60))    = 6.56 °C
I_allowed     = √((98 − 50.71 − 6.56) / 0.0442) = 30.36 A  → cap 30 A
T_pred @30 A  = 50.71 + 6.56 + 0.0442 × 30²     = 97.05 °C ≤ 98   → HOLD
```

The cap steps down to 29 A once T_NTC goes above about **51.7 °C**.

## 4. NTC temperature measurement

**Signal path:**

1. The NTC is sampled by the ADC through DMA. Every 2 s, all the samples collected in that window are averaged into one ADC value.
2. That value is converted to °C with the Beta equation (β = 4000, T0 = 25 °C, 12-bit ADC). One ADC count ≈ 0.03 °C at operating temperature.
3. The hardware has a **1 µF RC filter** on the NTC input, so the signal is already free of noise.

**What changed:**

- The old firmware also took a 10-reading rolling average (about 20 s) on top of this. That has been removed, and the controller now uses the **latest 2 s reading**. This removes software lag, leaving only the sensor's own thermal lag.
- When the NTC reading changes slowly, that is the physical sensor. The firmware is not lagging.

**How the NTC reading affects the derate:**

| NTC reading | Room for current (example, T_upper = 100 °C) | Effect on current |
|---|---|---|
| 45 °C | I_allowed ≈ 33.1 A | Full rated current |
| 50 °C | I_allowed ≈ 31.3 A | Cap 31 A |
| 55 °C | I_allowed ≈ 29.5 A | Cap 29 A |
| 60 °C | I_allowed ≈ 27.8 A | Cap 27 A |

Each 1 °C rise in the NTC reading removes about 0.35 A of allowed current around this operating point.

## 5. Safety protections

| Protection | Trigger | Action |
|---|---|---|
| Over-temperature cut-off | `I_allowed` < 16 A on 2 consecutive updates | Stop charging and raise the **TEMPERATURE_HIGH** fault (latched) |
| NTC failure | NTC reading invalid for 2 minutes | Current capped at **16 A** |
| Bad configuration values | Any parameter set out of range | Firmware falls back to the default value |

## 6. Configuration (BLE, stored in EEPROM)

All parameters can be changed from the service app without a firmware update. They are kept after a power cycle and take effect within 30 s.

| BLE cmd | Parameter | Default | Valid range |
|---|---|---|---|
| 0x92 | Upper band limit T_upper | 100 °C | 60 – 130 °C |
| 0x93 | Lower band limit T_lower | 95 °C | ≥ 40 °C and ≥ 4 °C below T_upper |
| 0x94 | Update interval | 240 s | 60 – 300 s |
| 0x95 | Model parameters A / K / C | 5.8 / 0.0442 / −0.1525 | −20…40 / 0.01…0.2 / −1…1 |

Being able to change A, K and C lets one firmware image support different hardware builds. For example, the build with a thermal pad measured K ≈ 0.041, while the older build measured K ≈ 0.06.

## 7. Benefits

- **Direct control of the hottest point:** the firmware controls the track temperature itself, not a remote sensor reading.
- **Current is part of the decision:** the I² heating term is calculated, not ignored.
- **Highest safe current:** the cap is cut only as far as needed, in 1 A steps, so customers get faster charging.
- **Stable behaviour:** the band hysteresis and the minimum 1-minute spacing between changes avoid oscillation.
- **Tunable in the field:** the band, interval and model parameters can all be adjusted over BLE.

