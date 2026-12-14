# Assumptions

Where the brief, catalogue or info sheet left something open, the most reasonable answer was
taken and the build went on. Each is listed here so it can be checked and corrected. Most are
data (profile, `config/*.json`), not code.

## Inputs and scope

| # | Assumption |
|---|---|
| A-01 | `docs/EVAC_Test_Spec.md` was not supplied. The catalogue (fields, step vocabulary in the step/judge lines, comments) is the specification; the step and judge meanings below come from their names and use. |
| A-02 | Spec section 6.5 (folder layout) was not available; the layout in README.md was chosen. |
| A-03 | The brief's "wait for OK after Step 0 / each phase" was overridden by the user: everything was built in one session. |
| A-04 | ~~`test_catalogue.yaml` is not edited.~~ Superseded 2026-12-01: at the engineer's request the catalogue was corrected to the firmware team's answers (`validation.md`); every change is listed in `FIRMWARE_ALIGNMENT.md` §2 and marked with a `# Firmware D-xx` comment or `note:` in the YAML. |
| A-05 | Generated rows (`generate:`) are separate results: `BLE-02.0x1D`, `OCPP-13.HeartbeatInterval`. The template rows themselves are not run. "120 tests" = the 120 catalogue entries; with generation there are 300 runnable rows. |
| A-06 | Python 3.12 (as the other Rootline tools); raw OCPP-J framing over `websockets` instead of the `ocpp` package (fewer moving parts, full control over malformed frames); a small Modbus path reused from the Energy Meter module instead of `pymodbus`. |

## Verdicts and the lifecycle

| # | Assumption |
|---|---|
| A-10 | **SKIPPED** = not applicable to the variant (`requires`), a dependency did not PASS, or the engineer pressed Skip. **NOT RUN** = not ticked, missing cfg value / null limit, instrument unavailable with no manual driver, catalogue error, or the run was stopped. **ERROR** = exception, timeout, watchdog, prompt timeout, link error after retries, a judge value never measured. **FAIL** = a judge was false, or a step reported the charger did not do what was asked (e.g. charging did not start). |
| A-11 | A FAIL judge outranks an ERROR judge in the same test (verdict FAIL, with the error noted). |
| A-12 | Abort in a prompt aborts the **current test** (ERROR); Stop ends the run (current test NOT RUN, the rest NOT RUN). |
| A-13 | A test's timeout is raised automatically when its own steps declare a longer duration (e.g. CHG-01 records 10 min against the 120 s default); the result notes the raise. Otherwise CHG-01, CHG-02, MTR-04, OCPP-05 etc. could never pass. |
| A-14 | `kind: monitor` (CP-13) samples during every CP and CHG test, skipping 3 s after each EV state change (`run.monitor_settle_s`), and is judged at the end of the run. |
| A-15 | `kind: post` (PROT-18, CHG-09) runs after each test of its group that raised an alarm (PROT-18) or ended a session (CHG-09); results carry the trigger (`PROT-18 @PROT-01`). `alarms_raised_this_run` = the triggering test's alarms. Never triggered → NOT RUN. |
| A-16 | Cleanup runs the test's cleanup + catalogue defaults; instrument steps (load.off, ev.set_state(A), leak.off, io.restore) only for instruments the test used, so a manual bench isn't prompted after every test. A test with a `prompt()` also gets io.restore (the engineer changed the bench). Implicit restores: AC source back to nominal; CSMS back to its baseline (profile 0, scripts cleared, online) and OCPP changes undone (ChangeAvailability Operative, CancelReservation, ClearChargingProfile, ChangeConfiguration back to the value read before the change). |
| A-17 | `config.restore` writes back every BLE setting a test changed (value read before the first change). Provisioning writes (serial, MAC, calibration) are never restored. |
| A-18 | Link errors: the runner reconnects the instruments the test used and retries the test `retries_on_link_error` times. The watchdog also tries to reconnect a dropped link in the background and only trips if it stays down longer than `wd_link_loss_s`. Links are not watched while an outage is expected (mains switched, reset, FOTA). |
| A-19 | Watchdog temperature ignores readings outside −30…140 °C: an open/shorted NTC is a sensor fault (tested by PROT-11), not over-temperature. |
| A-21 | Report overall result (layout taken from the Bluetooth ATE validation report): FAIL if any test FAILed, else STOPPED if the engineer stopped the run, else INCOMPLETE if any ended in ERROR or NOT RUN, else PASS (at least one PASS). Counts use the newest attempt; pass rate = PASS / (PASS + FAIL + ERROR); tests not ticked are left out of the report. |
| A-20 | Resume: tests with a result are not repeated; the test in progress at the crash is re-run with the note "resumed after an interrupted run". |

## Step and judge semantics

| # | Assumption |
|---|---|
| A-30 | `uart.capture` = latest match since the last boot (or since the last mains switch / prompt in the same test), waiting `run.step_timeout_s` if absent. If the port opened after the boot, PWR/PCB captures are ERROR "no boot captured – power-cycle the charger". |
| A-31 | `run_start.x` = the first value the same capture regex matched in the run's UART log. |
| A-32 | `x_ms` is derived from `x` (seconds) when only `x` was measured (CP-09/10, PROT-03, PROT-17). |
| A-33 | `observe(var, s)` returns `continued` (charged throughout, no fault), `resumed` (charging at the end after a fault/stop) or `stopped` (not charging at the end); if no session is active it first makes a charge attempt (the dependency's cleanup ended its session). cfg values `rcd_recovery_policy`, `phase_loss_behaviour`, `epo_latch_behaviour` use these words. |
| A-34 | `charger_behaviour` (PWR-07) = `resumed` if charging restarts on its own within `run.charging_wait_s` after the power returns, else `stopped`. `observed_behaviour` (CP-04) = `charging` / `stopped` from `i_out`. |
| A-35 | `measure_trip` measures from the fault (latest leakage injection or load setpoint) to the output switching off. Bench resolution is the current polling (~0.2 s) until the IO board drives a scope channel; the sim gives exact times. No trip → `inf` (FAIL). |
| A-36 | `oc_level(i)` = i + IEC margin (2 A ≤ 20 A, else `oc_margin_high_pct`) + `cfg.oc_overshoot_a` (0.5 A), so the load is just above the trip level and below the watchdog limit. |
| A-37 | `tol_by_point(normal, low)`: the low-current tolerance applies below 10 % of the variant's maximum current. |
| A-38 | Per-phase readings: `le/lt` use the highest phase, `ge/gt` the lowest, `in_tol/in_tol_pct` the phase furthest from nominal. |
| A-39 | `session.start(i)`: limit set over BLE (0x4F, not the EEPROM rated current), EV to B, authorise (BLE start/stop; else remote start; else plug & charge on variants without BLE), EV to C, load follows the PWM at i A, wait for charging. `load.set_current(x)` is a constant-current setpoint (does not follow the PWM). |
| A-40 | `csms.collect(Action, n)`: n ≤ 20 with one action = a count of messages; otherwise seconds. Without a limit, messages are gathered until the judges run. `csms.start` re-points the charger over BLE when the scheme changes (ws ↔ wss). With no password the CSMS doesn't ask for Basic auth. |
| A-41 | `session.start_by(rfid_or_remote)` sets `AuthorizeRemoteTxRequests=true` once, then remote-starts, so the scripted Authorize reply (OCPP-07) decides. `start_by(idTag=X)` = RemoteStartTransaction with that tag. |
| A-42 | OCPP-18: the reservation is consumed by the start with idTag A, so `CancelReservation` cancels a fresh reservation, and `wait_expiry` makes another short one (`run.reservation_expiry_s`) and waits for Available. |
| A-43 | OCPP-13: the CSMS keeps its BootNotification interval equal to an accepted HeartbeatInterval, as a consistent CSMS would, so the key can persist across the reboot. |
| A-44 | NET-04: `active_priority_list` = the variant's interfaces in `cfg.interface_priority` order without the last one (nothing to fail over to); interfaces are disabled cumulatively; `order_eq` checks the interface used after each failover. |
| A-45 | ~~Session energy (0x35) is treated as a counter.~~ Answered (D-54): 0x35 is the current / last session in 10 Wh steps and resets at each start; the value read after the stop is the session's energy. |
| A-46 | Charger calibration is done over BLE gains (as the Calibration tool does); the "modbus" instrument is the Selec EM4M reference meter on the charger output. For DLB, the house load is set through the IO board / engineer prompt. |
| A-47 | ~~UART lines assumed.~~ Answered (D-70…D-81): every guessed line was wrong and has been replaced by the firmware's own text; the few still to capture on a unit stay `verified: false` (wrong-password Wi-Fi reply, the current RCMU line). |
| A-48 | ~~BLE items assumed.~~ Answered (D-50…D-69): `config/ble_items.json` now carries the firmware encodings (`enc`); only 0x1C letters, 0xC3 on Ethernet and the log counts stay `verified: false`. |
| A-49 | Generated BLE-03 test value: mid-range if the sheet gives a range, else original × 1.05 (float) or toggled 0/1 (integer); overrides in `config/ble_generation.json`. BLE-04 fuzz data: NaN, ±inf, ±max float, values outside the range, garbage in padding bytes; PASS if each is rejected or leaves the value unchanged; the original is restored. |
| A-50 | `version_of(file)`: the a.b.c.d in the file name (sim images carry it in a header). |
| A-51 | CHG-04/05 methods, unless `cfg.start_methods` / `cfg.stop_methods` say otherwise: start = BLE, RFID, remote (where the variant has them), plug & charge only on variants without BLE; stop = BLE, RFID, remote, unplug. Remote stop waits for the session's own StartTransaction before sending RemoteStopTransaction. |
| A-52 | TC_01_Start_Stop_Session reads the rated current with BLE `10 AC 4F 00` (0x4F CHANGE_RATED_CURRENT_DYNAMIC, float A), as validation asked; validation.md calls 0x4F the overcurrent level, so `rated_current_dynamic` stays `verified: false` until a unit confirms it. The PWM duty is judged against IEC 61851-1 Table A.8 for that current (I / 0.6 up to 51 A). |
| A-53 | The IO card makes CP states A / B / C (12 / 9 / 6 V) only, with the relays in EV_Simulator's voltage map. OK = the relays read back as expected; the CP level itself comes from the scope capture after each switch. D, E and no-diode stay manual. |
| A-54 | A CP capture is one `:DIGitize` acquisition (AUTO sweep, so a DC level is acquired too) with the scope's own :MEASure values on it. PWM = Vpp ≥ 4 V with a valid frequency; on a DC level duty, frequency, edges and widths are reported as `-` (None), never 0 or 100. Edge times at 200 us/div are limited by the record's sample spacing. |

## Dry run (simulation)

| # | Assumption |
|---|---|
| A-60 | The simulated charger follows the firmware team's answers (lines, names, latching, the two temperature schemes, the overcurrent rule, the RCD filter and recovery, DLB 0 A, EPO disabled by default, DataTransfer), so a dry run shows the FAILs that documented behaviour causes (`FIRMWARE_ALIGNMENT.md` §3). Parameters are in `evac/sim/world.py FIRMWARE_DEFAULTS`, overridable in the profile's `sim.firmware`. They are **not** test limits. Module trip delays (RCD 1.2 s / 80 ms / 40 ms) are still sim values. |
| A-61 | The dry-run profile fills the per-unit values (temp_scheme, fw URLs, calibration, factory defaults) with simulated ones so every code path runs. Real profiles keep them null until known. |
| A-62 | Virtual time: 1000× by default, 100× NET, 200× BLE, 30× OCPP (real WebSocket traffic needs finer timing). |
| A-63 | Spin Free firmware versions in the dry run are placeholders (1.0.0.13/16/32); the info sheet doesn't list them. |
| A-64 | D-12 in the simulated charger (`pwm_after_auth`, on): the CP stays DC until a start is authorised and goes back to DC when the session stops. CP-02, CP-05, CP-06 (and PCB-03, which runs them) measure the PWM in state B without a start, so the dry run now predicts them as FAIL; on a charger that behaves as D-12 says they fail on the bench too. `sim.firmware.pwm_after_auth: false` in a profile restores the old simulation. |
