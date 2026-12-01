# EVAC Testing

R&D validation and test automation for the Exicom EVAC AC chargers (Spin Air HC / LC / NAND / GD,
Spin Free 13 / 16 / 32 A). Part of Rootline, under **Test Automation**.

The runner is **data-driven**: it executes `catalogue/test_catalogue.yaml` (120 tests, plus 184
rows generated per BLE command and per OCPP configuration key). Adding or changing a test means
editing the YAML; limits live in the catalogue or a profile, never in code.

* Never crashes: every test runs in a guarded worker with a timeout; any exception becomes that
  test's ERROR (traceback kept) and the run continues. A failed test never stops the run.
* Cleanup always runs (load to 0 A, EV to A, leakage off, IO restored, session stopped, changed
  settings restored), plus a safety **watchdog** (absolute current / temperature, lost links).
* Results are written after every test; an interrupted run can be **resumed**; **retest**
  failed/error, all or ticked tests – new attempts sit next to the originals.
* Every instrument has a real, a **manual** (engineer prompt) and a **sim** driver. A missing
  instrument falls back to manual, or the test is NOT RUN with the reason.
* Built-in **mock OCPP 1.6J CSMS** (ws/wss, security profiles 0/1/2, all feature profiles,
  scripted replies, malformed frames, dropped sockets, offline, HTTP firmware/diagnostics).
* Verdicts: PASS, FAIL, ERROR, SKIPPED, NOT RUN. Levels: A auto, S engineer prompt, M manual entry.

## Setup

Double-click `EVAC_Testing.bat` (or **Launch** on the Rootline card). The first run creates
`.venv` from `requirements.txt` (Python 3.11+, internet needed once) and opens
<http://127.0.0.1:5300>. Options: `evac_app.py --port 5301 --no-browser`,
`evac_app.py --validate` (check the catalogue), `evac_app.py --run PROFILE [--tests ID ...]`
(headless).

It reuses, read-only, the folders next to it: `Bluetooth` (command list, codec, GATT UUIDs),
`Load_Sim` (CAN load), `RMS` (MQTT session), `Energy Meter` (Modbus RTU + EM4M map). Without one,
its driver is unavailable (manual fallback or NOT RUN).

Bench software: VISA (NI-VISA or Keysight IO Libraries) for the scope; STM32CubeProgrammer
(`STM32_Programmer_CLI` on PATH, or its path in the profile); IXXAT VCI driver; MQTTX CLI for RMS
(`npm install -g mqttx`, as the RMS tool).

## Wiring (bench)

| Instrument | Connection | Profile key |
|---|---|---|
| UART log | USB-serial on the debug header, 115200 8N1, RX only | `instruments.uart.port` |
| BLE | PC adapter; charger name or address | `instruments.ble.address` / `name` |
| Reference meter | Selec EM4M-3P-C-100A on the **charger output**, RS485 9600 8N1, slave 1 | `instruments.modbus.port` |
| Load | AnyConvert 22 kW regen load on IXXAT CAN (125 kbit/s) | `instruments.load` |
| Scope | Keysight, CH1 = CP (×10 probe, to PE), CH2 = output voltage, CH3 = EPO input | `instruments.scope.resource` |
| Programmer | ST-Link V2 on SWD | `instruments.prog` |
| Mock CSMS | Charger and PC on the same network; PC IP as `public_host` (auto if blank) | `instruments.csms` |
| RMS | RMS broker URL/port + certificates (as the RMS tool) | `instruments.rms` |
| EV simulator, RCD circuit, IO board, mains switch, AC source | manual today (prompts) | `instruments.ev/leak/io/mains/acsrc.impl` |

Electrical safety is the operator's: the watchdog (`wd_current_abs_max_a`, `wd_temp_abs_max_c`,
`wd_link_loss_s`) switches the load off but does not isolate mains.

## Configuration (Configure page)

* **Profile**: load / save as (`profiles/*.json`). `default` is the bench template (charger facts
  null → those tests NOT RUN with the key named); `sim_dryrun` runs everything simulated.
* **Variant**: applies the catalogue's feature flags; tests that don't apply are greyed with the
  reason (and SKIPPED in a run).
* **Tests**: a tab per group, a tick per test; generated rows expand under BLE-02/03/04, OCPP-13.
* **Limits**: every catalogue limit with default, allowed range and source; values are validated.
* **Charger values (cfg)**: facts and test settings as JSON.
* **Instruments**: set everything up here.
  * **Connections** has a card each for UART, BLE, RS485 / Modbus, CAN load, scope, OCPP mock CSMS,
    RMS and ST-Link. Settings are dropdowns, with a **Scan** button where the PC can look them up:
    * COM ports.
    * Nearby BLE chargers, strongest signal first; picking one sets its address and name.
    * VISA instruments.
    * IXXAT channels.
    * The STM32CubeProgrammer CLI.
    * This PC's network address for the CSMS.
    * Meter models from the Energy Meter module.
  * **Type it in...** covers anything a scan can't find, such as a LAN scope typed as
    `TCPIP0::<ip>::INSTR`.
  * Each card shows whether it is ready, what is missing, and the last **Test connection** result.
  * **Bench actions** (EV simulator, leakage, IO board, mains, AC source) are done by the engineer
    when prompted, until the boards exist.
* **Run settings**: prompt timeout, waits, monitor settle time, `ocpp_during_run`, sim speed.

## Running

* **Start run** (bench mode) first opens **Before the run: connect the instruments**. It is
  optional and shows only the instruments with a connection that the ticked tests use:
  * UART, BLE, RS485 / Modbus, CAN load, scope, ST-Link, CSMS, RMS.
  * Each card has its port settings and **Test connection**.
  * UART and RS485 ports suggest the COM ports found on this PC.

  Choose **Start run**, **Skip and start** or **Cancel**. **Don't ask before every run** turns the
  dialog off; **Run settings → Instrument setup** turns it back on. Dry runs skip it. Edits apply to the run; **Save as** keeps them in the profile.
* **Live run**: current test and step, counts, Pause / Resume / Stop; UART (regex filter), BLE,
  OCPP and CAN/meter panes; live plots of current per phase, duty, NTC, power and energy.
* **Prompts** appear as a dialog with a countdown and either Done, a value / table, or Yes / No.
  The other buttons:
  * **Skip**: this test is SKIPPED.
  * **Abort test**: this test ends in ERROR and the run goes on.
  * **Abort run**: after a confirmation, the current test is cleaned up and every remaining test
    is NOT RUN.
* **Results**: every run with its verdict counts; open one for the verdict table, **Retest FAIL +
  ERROR / Retest all / Retest ticked**, **Resume** for an interrupted run, and the links below.

Each run: `Results\<Variant>\<Serial>\<YYYYMMDD_HHMMSS>\` with `results.csv` (ID, name, level,
limits, measured, verdict, timestamp, retest, attempt, reason...), `results.json`,
`report.pdf` and `report.html`, raw `uart.log`, `ble.log`, `ocpp.jsonl`, `can.log`, `scope\`,
`events.jsonl`, `profile.json`, `run_state.json`.

The report follows the Bluetooth ATE validation report layout (A4, header and footer on every
page):

1. Banner and **Automation Summary**: overall result, charger, mode, profile, times, folder.
2. **Test Statistics** tiles.
3. **Results by Group**.
4. **Test Verification History**: every attempt, with measured value, limit, result, attempt,
   duration and timestamp.
5. **Failures and Errors**: judges, failed steps, notes.
6. **Graphs**, drawn from each test's `plot:`.
7. **Complete Event Timeline**: test start and verdict, failed steps and judges, prompts, logs and
   alerts.
8. **Final Result** with the execution summary.

How the overall result is decided:

- **FAIL**: any test failed.
- **STOPPED**: no test failed, but the run was stopped.
- **INCOMPLETE**: no test failed, but a test ended in ERROR or was not run.
- **PASS**: anything else with at least one test passed.

Pass rate = passed / (passed + failed + errors). Tests that were not ticked are left out of the
report.

Dry run from the command line: `.venv\Scripts\python.exe tools\dryrun.py [--variant V] [--groups G] [--tests ID]`.

## Folder layout

```
EVAC Testing/
  EVAC_Testing.bat  evac_app.py  requirements.txt  README.md
  catalogue/test_catalogue.yaml        the tests (source of truth)
  config/                              data the code reads: BLE item map, BLE generation rules,
                                       OCPP config keys, UART patterns
  profiles/                            default.json (bench template), sim_dryrun.json
  evac/
    expr.py                            the step/judge mini-language (AST, no eval)
    catalogue.py  generation.py        load, validate, expand generate: rows
    profile.py  ble_items.py  uart_parser.py  clock.py  paths.py  util.py
    core/   runner.py (lifecycle, watchdog, monitor, retest, resume)  context.py  registry.py
            results.py  events.py  prompts.py  model.py  errors.py
    steps/  control, uart, ble, instrument, session, csms steps; judges, state judges, values
    drivers/ base.py (DriverSet, fallback)  sim.py  manual.py  boards.py  real_*.py  csms_driver.py
    ocpp/   csms.py (mock CSMS)  certs.py (test CAs)
    sim/    world.py (simulated charger)  charge_point.py (OCPP)  operator.py  bench.py
    report/ model.py (what the report shows)  pdf.py  html.py  plots.py
    web/    app.py  static/ (index.html, app.js, style.css: Exicom design system, light mode only,
            same tokens as RMS / OCPP md_files/03-design-system.md)
  tests_custom/                        complex steps/judges by name (prot, mtr, chg, ocpp, net, hmi)
  tests/                               unittest suite (+ fixtures/sample_uart_boot.log)
  tools/                               dryrun, validate_catalogue, show_result, automation_levels,
                                       extract_sample_log
  docs/                                DISCOVERY, ASSUMPTIONS, OPEN_ITEMS, ROOTLINE_INTEGRATION,
                                       DEVELOPER (questions to firmware), FIRMWARE_ALIGNMENT
                                       (what their answers changed), the brief and the info sheet
  validation.md                        the firmware team's answers (2026-11-30)
  Results/  logs/  certs/  sim_assets/ (created at run time)
```

## Adding a test

1. Add a row to `catalogue/test_catalogue.yaml`: `id, name, group, level`, optional `requires,
   instruments, depends_on, pre, steps, judge, cleanup, timeout_s, plot, kind, enabled_default`.
2. Use registered steps/judges (the UI's catalogue API lists the whole vocabulary:
   `GET /api/catalogue` → `vocabulary`); refer to limits as `limits.<key>` (add new keys under
   `limits:` with `default, unit, min, max, src`) and charger facts as `cfg.<key>`.
3. `.venv\Scripts\python.exe tools\validate_catalogue.py` – unknown steps, judges, functions,
   limit keys, flags or dependencies are reported by name; nothing crashes.
4. If a step is too complex for one line, write a function in `tests_custom/<group>.py`:

```python
from evac.core.registry import step, judge
from evac.steps.common import J

@step("my_step")                      # used in YAML as my_step(var, 5)
def my_step(ctx, var, seconds):
    ctx.sleep(seconds.value(ctx))      # args are lazy: .value(ctx), .ident, .text, .target(ctx)
    ctx.set(var, ctx.drv("modbus").read("current"))

@judge("my_judge")                    # used as my_judge(x, limits.some_key)
def my_judge(ctx, x, lim):
    v, l = ctx.num(x.value(ctx)), ctx.num(lim.value(ctx))
    return J(v <= l, v, f"<= {l}")
```

## Adding a driver (e.g. the EV emulator board)

1. In `evac/drivers/boards.py` replace the `NotBuilt` class for that instrument with a class
   implementing the same methods as its manual driver in `manual.py` (EV: `set_state(s)`,
   `state`; leak: `inject(kind, ma)`, `off()`; IO: `disconnect`, `restore`, `ntc`, `aux_short`,
   `pe`, `rcd_line`, `house_load`; mains: `cut`, `restore`, `cycle`).
2. `open()` connects and raises if it can't (the DriverSet then falls back to manual);
   `close()` never raises; `link_ok()` (optional) lets the watchdog watch it.
3. Select it in the profile: `instruments.ev.impl = "emulator_board"`. No test changes.

## Tests of this tool

```
.venv\Scripts\python.exe -m unittest discover -s tests
```

58 tests: UART parser (against the info sheet's sample log), expressions and catalogue
validation, judges and limit checks, runner crash / timeout / link-retry / cleanup / gates /
retest / resume, watchdog, the OCPP tests against the mock CSMS and the simulated charger, and
the firmware encodings, log records and UART lines from `validation.md`.

## Status (2026-12-01)

| | |
|---|---|
| Done | Catalogue loader + validation, generation, expression engine, runner lifecycle, watchdog, monitor/post tests, retest, resume, all steps and judges, real/manual/sim drivers, mock CSMS, simulated charger + charge point, web UI, HTML/PDF/CSV reports and raw logs, 58 unit tests, dry run on all 7 variants. Aligned with the firmware team's answers: `docs/FIRMWARE_ALIGNMENT.md` |
| Expected FAILs on hardware | The firmware findings in `docs/FIRMWARE_ALIGNMENT.md` §3 (EPO off by default, 17 A overcurrent trip, RCD filter vs IEC, no NTC check on three-phase, DataTransfer vendorId) |
| Not verified on hardware | Every real driver and the CSMS against a real charger (see `docs/OPEN_ITEMS.md`) |
| Open | Per-unit values, bench captures, OCPP CA install, Spin Air GD / Spin Free facts, in-house boards – `docs/OPEN_ITEMS.md` |
