# Claude Code prompt – EVAC Testing module for Rootline

> Before running: export the test specification doc as Markdown and save it as
> `D:\Automation\Rootline\Test_Automation\EVAC Testing\docs\EVAC_Test_Spec.md`.
> Also save `EVAC_Charger_Info_Sheet.xlsx` in the same `docs` folder,
> and `test_catalogue.yaml` in `D:\Automation\Rootline\Test_Automation\EVAC Testing\catalogue\`.

---

You are building **EVAC Testing**, an R&D validation and test-automation module for our EV AC chargers. It goes inside our existing Rootline web dashboard, under **Test Automation**.

## 1. Read these first (do not change them)

| What | Path |
|---|---|
| Test specification (human view; section 6 defines the fields, step vocabulary, judge functions and lifecycle) | `D:\Automation\Rootline\Test_Automation\EVAC Testing\docs\EVAC_Test_Spec.md` |
| **Test catalogue: what the runner executes** (120 tests, variants, named limits, instruments) | `D:\Automation\Rootline\Test_Automation\EVAC Testing\catalogue\test_catalogue.yaml` |
| Charger variants and interface details | `D:\Automation\Rootline\Test_Automation\EVAC Testing\docs\EVAC_Charger_Info_Sheet.xlsx` |
| BLE command set, OCPP URL config, provisioning, calibration, FOTA | `D:\Automation\Rootline\Test_Automation\Bluetooth` |
| CAN load control (AnyConvert 22 kW regen load via IXXAT) | `D:\Automation\Rootline\Test_Automation\Load_Sim` |
| RMS (MQTT) and RMS FOTA | `D:\Automation\Rootline\Test_Automation\RMS` |
| Existing Rootline test modules (structure, registration, UI, shared utilities) | `D:\Automation\Rootline\Test_Automation\` (all other folders) and the Rootline root |

**Step 0, before you write any code:** explore the folders above and give me a short report covering:
1. How a test module is registered in the Rootline dashboard: backend framework, routes, menu entry, how live logs reach the UI.
2. The shared utilities that already exist (serial, logging, reports, database) and which of them you will reuse.
3. The full BLE command list you found, mapped to the BLE-xx / PRG-xx / OCPP-xx tests that need each one.
4. How Load_Sim and RMS are called, and the functions you will import.
5. Any test in the spec that you cannot implement with what exists, and what is missing.

Wait for my OK on this report before you build.

## 2. Hard requirements

0. **The runner is data-driven.** It loads `test_catalogue.yaml` and follows the lifecycle in spec section 6.4. Implement the step vocabulary (6.2) and judge functions (6.3) as a registry of Python functions. A step that is too complex for one YAML line becomes a named function in `tests_custom\`. Never hard-code a test outside the catalogue. Adding or changing a test should only mean editing the YAML. Validate the YAML on load and show any unknown step, judge or limit key clearly.

1. **Never crash.** Every test runs in its own guarded wrapper with a timeout. Any exception makes that one test ERROR (traceback logged), and the run continues. Wrap the UI/backend entry points too.
2. **Continue on failure.** A failed test never stops the run.
3. **Retest options at the end:** retest failed and error tests only, retest all, or retest selected tests. Retest results are stored alongside the originals, never over them.
4. **Failsafe:**
   - Each test's cleanup step always runs: load to 0 A, stop the session, EV simulator to state A, restore any changed config.
   - A safety watchdog thread stops the load and alerts the engineer if current or temperature goes above an absolute limit, or if the link to the charger is lost.
   - Serial, BLE, CAN and WebSocket links reconnect automatically before a test is marked ERROR.
   - Results are written to disk after every test, and a run can be resumed after a crash.
5. **Configuration window:**
   - Tick or untick each test, and edit every limit and threshold, with values validated.
   - Variant selector: applies the feature flags from spec section 2 and greys out tests that don't apply, showing the reason.
   - Instrument settings (COM ports, VISA address, CAN channel, Wi-Fi, OCPP port and security profile, firmware paths), each with a "test connection" button.
   - Save and load named profiles as JSON.
6. **Visible to the R&D engineer:** live UART log (filterable), BLE traffic, OCPP message trace, CAN/load values, and the current test and step. Live plots of current per phase, PWM duty, NTC temperature, power and energy.
7. **Reports per run** in `Results\<Variant>\<Serial>\<YYYYMMDD_HHMMSS>\`:
   - Raw logs: UART, BLE, OCPP JSON, CAN, scope captures.
   - `results.csv`: ID, name, level, limits, measured value, verdict, timestamp, retest flag.
   - An HTML summary (PDF export as well), with pass/fail by group and graphs wherever the data allows.
8. **Verdicts:** PASS, FAIL, ERROR, SKIPPED, NOT RUN.
9. **Automation levels** as in the spec: A = auto, S = engineer prompt (Done / Skip / Abort buttons and a timeout), M = manual entry. Put every instrument behind a driver interface with a *manual* implementation, so the in-house EV emulator, RCD circuit and IO board can be added later as drivers without changing any test code.

## 3. Interfaces and suggested libraries

- **UART log:** 115200 8N1, log output only. Write a tolerant parser: lines arrive split and interleaved between tasks, and they carry `#exicom:[` prefixes. Key patterns: `Gun PWM State ->`, `Gun State ->`, `TRACK_TEMP :`, `CURRENT SOFTWARE VERSION`, `Module Initialization`, `BOOT: reset cause`, `Relay Switching Count`, `EEPROM_WRITE_COUNT`. (`pyserial`)
- **BLE:** PC built-in adapter. Reuse the Bluetooth module (otherwise `bleak`).
- **RS485 Modbus RTU at 9600:** charger calibration and the Selec EM4M reference/grid meter. (`pymodbus`)
- **CAN load:** reuse Load_Sim (`python-can` with the `ixxat` interface).
- **Oscilloscope (Keysight):** SCPI over VISA, for CP amplitude, frequency, duty cycle, rise time and event timing. (`pyvisa`)
- **Programmer:** `STM32_Programmer_CLI` over ST-Link V2 SWD. Check the exit code and the verify result.
- **Mock OCPP 1.6J CSMS:** built into the module (`ocpp` + `websockets`).
  - Support security profiles 0, 1 and 2, on both ws:// and wss://. For wss://, generate a self-signed test CA.
  - Support every feature profile: Core, FirmwareManagement, LocalAuthListManagement, Reservation, SmartCharging, RemoteTrigger.
  - Serve the firmware files and accept diagnostics uploads over HTTP.
  - The OCPP tests must be able to script the CSMS responses: Accepted, Pending or Rejected, malformed frames, and dropped connections.
- **RMS:** reuse the RMS module.

## 4. Build order

Deliver one phase at a time. After each phase, show a short demo run (simulated drivers are fine where hardware isn't connected) and wait for my OK.

1. Framework: Rootline registration, config window, test runner (guarded wrapper, cleanup, watchdog, resume, retest), driver interfaces with manual and simulated implementations, and reporting.
2. UART parser, plus the PWR and PRG tests.
3. CP and CHG tests (scope + load + EV simulator prompts), and the MTR tests.
4. PROT, GUN, HV and HMI tests.
5. BLE tests, generated from the Bluetooth command list.
6. Mock CSMS and all OCPP tests.
7. NET, RMS and FOTA tests, and the PCB stage tests.

## 5. Rules

- Do not modify existing Rootline modules. If a change is needed, propose it to me first.
- Keep all limits in config, never hard-coded. The spec's limits are the defaults.
- Write unit tests for the parser, the limit checks and the runner (crash, timeout and retest paths).
- Keep a `README.md` in `EVAC Testing` describing setup, wiring, how to add a driver and how to add a test.
