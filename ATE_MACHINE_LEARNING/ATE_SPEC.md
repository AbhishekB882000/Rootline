# EV Charger ATE: specification and test cases

Version 1.0, 16 December 2026

Labels used here:
- **Agreed**: confirmed by the project owner. Everything is Agreed unless marked otherwise.
- **Provisional**: a starting value chosen for now. Keep it in settings so it is easy to change.
- **Open**: still missing. Section 11 gives the default to use.

## 1. Goal

The operator connects a charger and presses start. The ATE identifies the charger, loads its limits, chooses the methods, runs the tests, judges the results and saves a report, with no other manual input.

## 2. Architecture

| Layer | Job |
|---|---|
| 1. Connections | Time limits, retries, health checks and safe state for every link |
| 2. Skills | Existing scripts, wrapped: start, stop, reset, set mode, read meter and so on |
| 3. Brain | Identifies the charger, picks methods, runs test cases, judges results. Rules only |
| 4. AI (later) | Explains unfamiliar failures, flags unusual chargers, turns typed commands into plans |

Build layers 1 to 3 first. Do not build layer 4 until the owner asks for it.

## 3. Connections

| Link | Used for |
|---|---|
| UART | Charger debug log. Independent proof of a restart |
| RS232 | RFID reader communication |
| RS485, external meter | Measures the charger **input**. Sees mains voltage all the time |
| RS485, internal meter | Meter inside the charger |
| RS485, IO card | Switches CP between 12V, 9V and 6V, and connects or disconnects the 12V supply |
| CAN | Regenerative load, when fitted |
| BLE | Charger commands and data |
| USB | DSO, for the CP waveform |
| MQTT | RMS |
| TCP | CMS |

Because the external meter is on the input, its voltage is **not** proof that the charger output is on.

## 4. Charger identification

1. Read the part number, software version and BLE MAC address.
2. Part number gives the rating. Each rating has its own part number.
3. Software version gives the Spin model.
4. BLE MAC address identifies the individual unit (Provisional: confirm that it is fixed).
5. Part number and software version do not match: stop and report "possible wrong firmware".
6. Unknown part number or version: stop and report it. Never guess limits.

Reading the software version over BLE already works in an existing independent script. Reuse it.

| Software version | Model |
|---|---|
| 35.32 | Spin LC |
| 35.24 | Spin HC |
| 35.39 | Spin NAND |
| 35.46 | Spin GD |

| Rating | Phase | Max current | CP PWM duty |
|---|---|---|---|
| 3.3 kW | Single | about 15 A | about 25% |
| 7.4 kW | Single | 32 A | about 53% |
| 11 kW | Three | 16 A | about 27% |
| 22 kW | Three | 32 A | about 53% |

PWM rule for this range: current (A) = duty (%) x 0.6.

Store part numbers, units and results in SQLite. Part numbers are entered once per type, not once per charger. R&D units have no rating label, so the database is the source for the rating.

## 5. Methods

### 5.1 Plug and charge mode (BLE)

| Purpose | ATE sends | Charger replies |
|---|---|---|
| Read mode | `10acad00` | `10acad0000000000` = plug and charge |
| | | `10acad0000000001` = start/stop |
| Set plug and charge | `10acad0100000000` | Not recorded yet |
| Set start/stop | `10acad0100000001` | Not recorded yet |

- A new mode takes effect **only after a reboot**.
- No reply or any other value: report "mode unknown". Never guess.

### 5.2 Available methods

| Action | Available now | Planned, keep disabled |
|---|---|---|
| Start, plug and charge mode | Starts by itself when the vehicle state is connected | |
| Start, start/stop mode | BLE, CMS | RFID, when the card fixture is ready |
| Stop command | BLE, CMS | |
| Reset command | BLE, CMS, RMS over MQTT | |
| Power-cut test | | Mains off/on. A separate test, never part of the random reset choice |

### 5.3 Choosing a method

1. Keep only the methods that are enabled and whose connections are healthy.
2. From those, keep the least used.
3. Pick one at random. Save the random seed, the options and the choice in the report.
4. No method left: the result is NOT_TESTED.
5. If the chosen method fails, record the failure. Another method may then be tried as a separate diagnostic step, but it never changes the first result.

Enabling a planned method must need only a settings change and its skill.

## 6. Connection and failure rules

These apply to every link. No link is trusted.

1. **Health check** before testing, using a real reply, not just an opened port.
2. **Time limit** on every message and every step.
3. **Retry** up to 3 times (Provisional), recording each retry.
4. **Give up safely**, naming the link that failed.
5. Commands that change something (start, stop, reset, set mode) are never blindly sent again. Check the charger's real state first.

| Link lost | Action |
|---|---|
| IO card or external meter | Go to safe state and end the run as ATE_ERROR |
| CAN while the load draws current | Stop charging immediately, using CP 6V to 9V, then safe state |
| BLE, CMS or RMS | Skip tests that need it as NOT_TESTED, and continue |
| UART or DSO | Continue. Checks that depend on it become NOT_VERIFIED |

If a link is lost during a step, the report must say whether the ATE side or the charger side looks responsible, or that this is unknown. Repeated BLE drops can be a real charger fault.

**Safe state**, attempted in this order, with each step running even if the one before fails:
1. Regenerative load current to zero, if fitted.
2. Stop charging.
3. CP to 12V.
4. Save logs and the report.

The PC can hang, so the IO card should also go to CP 12V by itself when it stops hearing from the PC. This needs IO card firmware support (Planned).

This software does not replace hardware protection such as the E-stop, overcurrent protection and earth leakage protection.

## 7. Results

| Result | Meaning |
|---|---|
| PASS | All required proof is present and within limits |
| FAIL | The charger did not meet a limit |
| NOT_VERIFIED | The step was accepted, but required proof could not be measured |
| NOT_TESTED | Skipped because something needed was unavailable |
| ATE_ERROR | The test equipment failed. This says nothing about the charger |

The overall result is PASS only when every required test is PASS. Otherwise show the counts of each result.

## 8. Load types

| Load | How it is known | Proof of charging |
|---|---|---|
| Regenerative | Replies on CAN. The script sets the current after charging starts | Input current reaches about the set value |
| Fixed resistive | Station setting `resistive_load_fitted`. No communication | Input current reaches about the resistor's rated value |
| No load | No CAN, and the setting is off | None available. Result is NOT_VERIFIED: "start accepted, output not verified" |

CP at 6V is **not** proof of charging, because the IO card sets it. The charger's own response is the PWM on CP.
A resistive load is fitted but no current flows: FAIL, with "check charger relay and load wiring".

## 9. Test cases

| ID | Do | Expect | Limit | Check with |
|---|---|---|---|---|
| TC01 Health | Check every link | Each gives a real reply | Per-link time limit | All links |
| TC02 Identify | Read part number, version, MAC | Known and matching | Exact match | BLE, database |
| TC03 Read mode | Send `10acad00` | One of the two valid replies | Exact match | BLE |
| TC04 PWM | Connect the vehicle state and read CP when PWM is active | Duty matches the rating | +/-2 percentage points (Provisional) | DSO |
| TC05 Plug and charge start | Mode 0. CP 12V to 9V to 6V | Charging starts by itself | Current within 5 s (Provisional) | External meter, CAN if fitted |
| TC06 No unauthorised start | Mode 1. CP 12V to 9V to 6V, send no start command | No charging | No charging current for 10 s (Provisional) | External meter. Without a load: NOT_VERIFIED |
| TC07 Commanded start | Mode 1. Start by BLE or CMS | Charging starts | Current within 5 s (Provisional) | External meter, CAN if fitted |
| TC08 Commanded stop | While charging, stop by BLE or CMS | Current falls to standby level | 5 s (Provisional) | External meter |
| TC09 Vehicle stops | While charging, CP 6V to 9V | Current stops by itself | 5 s (Provisional, see note) | External meter |
| TC10 Unplugged | While charging, CP to 12V | Current stops by itself | 5 s (Provisional, see note) | External meter |
| TC11 Reset | Reset by BLE, CMS or RMS | Boot line appears, then a valid reply to `10acad00` | Boot line within 20 s. Reply within 60 s of the boot line (Provisional) | UART, BLE |
| TC12 Mode change | Set the other mode, reset, read again | The new mode is reported | Exact match | BLE, UART |
| TC13 Restore | Set delivery mode, reset by a different method, read again | Delivery mode is reported | Exact match | BLE, UART |

Notes:
- The 5 s limit starts at the later of the start command and CP reaching 6V.
- TC09 and TC10: IEC 61851-1 requires a much faster switch-off. The external meter is too slow to prove it, so the report must say "stopped, switch-off time not verified" until a fast isolated current measurement exists.
- TC09 (CP 6V to 9V stops the current) has been seen working on a real charger.
- TC08 to TC10 need current, so they are NOT_VERIFIED without a load.
- TC11, when the mode was not changed before the reset, must show the same mode before and after.
- TC12: boot line seen but old mode still reported means "reset worked, setting was not saved".
- Save the actual time and value for every check, not only the result.

### Run order

1. TC01, TC02, TC03.
2. In the current mode, TC04, then the start test for that mode (TC05, or TC06 then TC07).
3. Stop tests TC08, TC09 and TC10, restarting charging before each.
4. TC12, with its reset also counting as TC11.
5. In the new mode, the start test for that mode.
6. TC13. If the charger is already in delivery mode, skip the set command and do only what is still needed.
7. Safe state and report.

## 10. Failure explanations (rules, not AI)

| What the ATE sees | Likely cause to report |
|---|---|
| Start accepted, PWM correct, no current with a load | Charger relay or load wiring |
| Start accepted, no PWM | CP circuit or firmware |
| BLE start fails, CMS start works | BLE side, not the power side |
| Boot line seen, no reply to `10acad00` | Stuck during startup, or BLE not up |
| No boot line within 20 s | Reset not carried out, or UART problem |
| Current continues after stop | Possible stuck relay. Go to safe state and warn the operator |
| PWM does not match the rating | Wrong database entry, wrong charger setting, or PWM fault |

Present these as likely causes, not as certain ones.

## 11. Open items and the default to use

| Item | Default until it is given |
|---|---|
| Exact first UART line after reset (expected to be similar to "starting bootloader") | Case-insensitive match on `bootloader`, in settings |
| Part number list with rating and Spin model | Empty table. Use made-up entries only in simulation, clearly marked |
| Delivery mode | Restore the mode the charger arrived in |
| Reply to the set-mode commands | Do not judge the reply. Confirm by reading the mode after reboot |
| CP order for a commanded start | 12V, 9V, start command, 6V |
| Whether BLE/CMS stop works in plug and charge mode | Run TC08 only in start/stop mode. Use CP to stop in mode 0 |
| BLE/CMS/RMS start, stop and reset message formats | Take them from the existing scripts. Never invent them |
| Standby current level | Measure before start. Treat current as stopped when within 0.5 A of it (Provisional) |
| Current tolerance | +/-5% of the set or rated value (Provisional) |
| Voltage and energy accuracy limits | Record the values, do not judge |
| Electrical safety tests (earth leakage, overcurrent, earth continuity and others) | Not designed yet. Do not invent them. List as NOT_TESTED in the report |

## 12. Planned hardware

1. RFID card fixture.
2. Automated mains off/on.
3. Output voltage sensing: isolated from mains, covering all three phases. It completes the no-load tests and adds a stuck-relay check before start and after stop.
4. Fast isolated current measurement on the DSO, to time TC09 and TC10.
5. IO card watchdog (section 6).

## 13. Assumptions

Add choices made during development here, one line each, with the date.

- 2026-12-16: The existing scripts are in `Test_Automation/`. SKILLS_MAP.md shows which one each skill wraps.
- 2026-12-16: Time limits (Provisional, in `settings/connections.json`): 2 s per message, 3 s per health check, 0.5 s between retries, 3 s per safe-state step.
- 2026-12-16: Health replies: UART, a log line arrives. BLE, a reply to `10acad00`. DSO, `*IDN?`. Other links, a read from the device.
- 2026-12-16: Safe state "stop charging" means CP 6V to 9V on the IO card, as a vehicle that stops. It works in both modes. No BLE or CMS stop is sent in safe state.
- 2026-12-16: CAN lost while the load draws current: the run ends as ATE_ERROR after the safe state. CAN lost with no current: the run continues and load-dependent checks become NOT_VERIFIED.
- 2026-12-16: Internal meter (RS485) lost: continue, NOT_VERIFIED. RFID (RS232) lost: NOT_TESTED. RFID stays disabled while it is planned.
- 2026-12-16: Responsible side: an ATE port or adapter error means the ATE side. No reply or a garbled reply means the ATE side for ATE equipment, and unknown for a charger link. After 3 drops (Provisional) with a healthy adapter, it means the charger side.
- 2026-12-16: After a failed command the ATE reads the real state. It sends again only if that state shows the command did not take effect. If the state is unknown it does not send again. One unconfirmed command does not mark the link lost: the failure is recorded, and a health check decides (changed the same day, with the skills layer).
- 2026-12-16: The three RS485 devices are separate links. Whether they share one bus is not confirmed.
- 2026-12-16: Charger commands (start, stop, reset, set mode, over BLE, CMS or RMS) are sent once and never resent by the skills layer. The brain checks the outcome from independent proof.
- 2026-12-16: BLE skills use EVAC `ble_items.json` item names: `fw_version`, `mac`, `charger_state`, `start`, `stop` and `soft_reset`. Settings refuse any name that is not in that file.
- 2026-12-16: The part number is read with the Bluetooth sheet's GET `10 AC 4D` frame. The reply is decoded from hex to ASCII (confirmed by the owner the same day): the bytes after each frame's 4-byte header are joined and only printable characters are kept, as in `Bluetooth/ble_ate` `join_ascii`. A reply with no readable text gives no part number, so the run stops as unknown. The raw reply is kept in the note.
- 2026-12-16: CMS uses the OCPP 1.6 payloads that EVAC builds. The idTag is `ATE_TEST` (confirmed by the owner the same day), the connector is 1 and the reset type is Soft (all in `settings/skills.json`). RMS reset is a ctrl.req of type 2 (Hard Reset), and result 0 means accepted.
- 2026-12-16: The input current is the highest phase current from the external meter. Standby current is the mean of 5 readings (Provisional).
- 2026-12-16: A UART line is timed when it is collected (every 0.05 s). `mark()` before a reset makes sure an older boot line is never taken as the new one.
- 2026-12-16: Settings mode `sim` is the default. Any other mode also needs `allow_real=True`, given only when the user asks for real hardware.
- 2026-12-16: TC01 link failure: an ATE-side fault or an ATE-owned link gives ATE_ERROR. A charger-side fault gives FAIL. Unknown gives NOT_VERIFIED.
- 2026-12-16: TC02: an unknown part number or software version gives NOT_TESTED and the run stops. A version that does not match the part number gives FAIL "possible wrong firmware".
- 2026-12-16: TC08 in mode 0 (arrival) is NOT_TESTED and not required. Electrical safety tests are listed as NOT_TESTED and not required until their hardware exists.
- 2026-12-16: Method use is counted per action across all runs on the station (SQLite). A tie between least-used methods is broken by a seeded random choice, and every choice is recorded.
- 2026-12-16: The regen load test current defaults to the rating's max current (`regen_test_current_a` null in `settings/limits.json`). The load current is set right after the start trigger.
- 2026-12-16: TC04 in mode 1 with no PWM before start is measured again after the start command, in TC07.
- 2026-12-16: TC13 uses a reset method different from TC12. If none is usable, any usable method is used and the result carries a note.
- 2026-12-16: When a command's reply is lost but current still flows, the start counts as PASS with a note. No current gives NOT_TESTED.
- 2026-12-16: A stuck relay (current after stop) gives FAIL, ends the run in the safe state, and warns the operator.
- 2026-12-16: Provisional: `pwm_wait_s` 5 s and `cp_step_s` 1 s (pause after each CP change outside a timed trigger).
- 2026-12-16: The report (`report.json` and `report.txt`) has a `run_result` field. It is ATE_ERROR when a lost link ended the run.
- 2026-12-16: Real adapters (`ate/real/`) wrap the EVAC drivers. They are tested only with fake drivers, never on hardware. Their settings are the `real` block of each link.
- 2026-12-16: IO card supply relay 0 ("simulator ON" in EV_Simulator) is the 12V supply on/off. Confirmed by the owner the same day.
- 2026-12-16: RMS health waits up to 70 s (one status packet every 65 s), with 1 retry (Provisional). RMS needs the charger serial and MAC in settings. Until both are set, the RMS health check fails on the ATE side and RMS tests are NOT_TESTED (confirmed by the owner the same day).
- 2026-12-16: For CMS tests the charger must already point at the ATE's CSMS (port 9000, `ws`). The ATE does not change the charger's CMS address.
- 2026-12-16: The simulated CLI run uses its own database `runs/sim_ate.sqlite` with a part number marked SIMULATED, so it never mixes with `data/ate.sqlite`.

## 14. Change log

| Date | Change |
|---|---|
| 2026-12-16 | Version 1.0, from the design discussion |
| 2026-12-16 | Layer 1 (connections) built with simulated devices. Skills map added. Assumptions recorded in section 13 |
| 2026-12-16 | Layer 2 (skills) built with simulated devices. An unconfirmed command no longer marks its link lost |
| 2026-12-16 | Layer 3 (brain) built: run order, method chooser, results, SQLite store, failure rules, report and CLI. Real adapters written for the EVAC drivers, not run on hardware. Assumptions recorded in section 13 |
| 2026-12-16 | Owner answers: part number decoded hex to ASCII; IO card relay 0 is the 12V supply; idTag `ATE_TEST` accepted; RMS stays unusable until the charger serial and MAC are set |
