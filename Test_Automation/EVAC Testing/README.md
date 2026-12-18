# EVAC Testing

Runs on **Windows 10/11 only** (Python 3.12). On another OS it stops with a message saying so.

R&D validation and test automation for the Exicom EVAC AC chargers (Spin Air HC / LC / NAND / GD,
Spin Free 13 / 16 / 32 A). Part of Rootline, under **Test Automation**.

The runner is **data-driven**: it executes `catalogue/test_catalogue.yaml`. Since 2026-12-10 it holds
only the new test cases, added one by one (TC_01_Start_Stop_Session and TC_02_Start_Stop_Session_Online_RMS_OCPP so far). The earlier 120 tests
(and the 184 rows they generated per BLE command and OCPP key) are kept unchanged in
`catalogue/archive/test_catalogue_full_2026-12-10.yaml`; copy an entry back to use it again. Adding or changing a test means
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
`Load_Sim` (CAN load), `RMS` (MQTT session), `Energy Meter` (Modbus RTU + EM4M map), `EV_Simulator`
(IO card relays and voltage map). Without one,
its driver is unavailable (manual fallback or NOT RUN).

Bench software: VISA (NI-VISA or Keysight IO Libraries) for the scope; STM32CubeProgrammer
(`STM32_Programmer_CLI` on PATH, or its path in the profile); IXXAT VCI driver; MQTTX CLI for RMS
(`npm install -g mqttx`, as the RMS tool).

## Wiring (bench)

| Instrument | Connection | Profile key |
|---|---|---|
| UART log | USB-serial on the debug header, 115200 8N1, RX only | `instruments.uart.port` |
| BLE | PC adapter; charger name or address | `instruments.ble.address` / `name` |
| Energy meter (**RS485 #2**) | Selec EM4M-3P-C-100A on the **charger output**, RS485 9600 8N1, slave 1, on its own USB-RS485 converter | `instruments.modbus.port` |
| Load | AnyConvert 22 kW regen load on IXXAT CAN (125 kbit/s) | `instruments.load` |
| Scope | Keysight, CH1 = CP (×10 probe, to PE), CH2 = output voltage, CH3 = EPO input | `instruments.scope.resource` |
| Programmer | ST-Link V2 on SWD | `instruments.prog` |
| Mock CSMS | Charger and PC on the same network; PC IP as `public_host` (auto if blank) | `instruments.csms` |
| RMS | RMS broker URL/port + certificates (as the RMS tool) | `instruments.rms` |
| IO card (**RS485 #1**) | Custom RS485 relay card on its own USB-RS485 converter, Modbus RTU 9600 8N1, slave 0x70, through the `EV_Simulator` tool; which relays give 12 / 9 / 6 V is its **Voltage map**. The card turns every relay off after ~15 s without a Modbus request (measured 2026-12-10), so the driver sends a keep-alive every 2 s and alerts the run if the relays change by themselves | `instruments.ev` (`impl: rootline_ev_simulator`, `port`) |
| RCD circuit, IO board, mains switch, AC source | manual today (prompts) | `instruments.leak/io/mains/acsrc.impl` |

Electrical safety is the operator's: the watchdog (`wd_current_abs_max_a`, `wd_temp_abs_max_c`,
`wd_link_loss_s`) switches the load off but does not isolate mains.

## Configuration (Configure page)

* **Profile**: load / save as. Saved profiles go to `%APPDATA%\Rootline\EVAC\profiles\`; the shipped
  ones in `profiles/*.json` are read only, and a saved profile with the same name is used instead. `default` is the bench template (charger facts
  null → those tests NOT RUN with the key named); `sim_dryrun` runs everything simulated.
* **Variant**: applies the catalogue's feature flags; tests that don't apply are greyed with the
  reason (and SKIPPED in a run).
* **Tests**: a tab per group, a tick per test; generated rows expand under BLE-02/03/04, OCPP-13.
* **Limits**: every catalogue limit with default, allowed range and source; values are validated.
* **Charger values (cfg)**: facts and test settings as JSON.
* **Instruments**: set everything up here.
  * **RS485 connections** comes first: the two RS485 buses, each with its own USB-RS485 converter and
    COM port. #1 is the IO card that switches the EV state (connection type RS485, the default; Manual = prompt me),
    #2 is the energy meter. A COM port set on two of IO card, energy meter and UART is shown in red, marked
    "in use" in the pickers, and stops a bench run.
  * **Other connections** has a card each for UART, BLE, CAN load, scope, OCPP mock CSMS, RMS and ST-Link. Settings are dropdowns, with a **Scan** button where the PC can look them up:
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

### Where are my files?

In your Rootline data folder: `{dataRoot}\EVAC\<YYYY-MM>\<session>\`. Set or change it in the portal under Settings.

* **One run = one Rootline session**, named after the charger serial and the start time, for example
  `EVAC_SN1234_2026-12-14_09-30-05_UTC+0530`. Its `session.json` says `completed` when the run ends,
  `aborted` when it is stopped or EVAC is closed during it, and `failed` when the run breaks or a raw
  log can't be written (disk full, drive gone). FAIL verdicts are results: the session is still `completed`.
* **No data folder set:** Start says so and offers **Choose data folder**; nothing is written anywhere.
* **Open folder** (Results tab) opens a run's folder. Charger uploads to the mock CSMS go to its `uploads\`.
* **A run left running** when EVAC was killed is listed as `failed`. **Resume** continues it in the same folder.
* **Certificates** (the RMS client files, the generated wss:// test CAs) are in `%APPDATA%\Rootline\certs\`.
  Relative certificate paths in a profile (e.g. `Prod_RMS_Certs/mqtts_rootca_cert.txt`) are read from there.
* **The EVAC log** is `%LOCALAPPDATA%\Rootline\Logs\EVAC.log`.
* **When EVAC uses the RMS instrument,** the RMS module records its own session (`mqtt.log`) in
  `{dataRoot}\RMS\…`. The run log names that folder.
* **Older versions** wrote `Results\`, `logs\`, `certs\` and `config\rms_certs_installed.json` in the
  program folder. On the first start, `*_Certs` folders are copied to `%APPDATA%\Rootline\certs\` (delete the
  originals afterwards) and the certificate record moves to `config.json` (the old file is renamed
  `*.migrated`). Old runs in `Results\` are left as they are and are no longer listed: move them into your data folder if you need them.

Each run folder holds `results.csv` (ID, name, level,
limits, measured, verdict, timestamp, retest, attempt, reason..., error_nature, possible_cause,
rectification), `results.json`,
`report.pdf` and `report.html`, raw `uart.log`, `ble.log`, `ocpp.jsonl`, `can.log`, `scope\`,
`events.jsonl`, `profile.json`, `run_state.json`.

The report follows the Bluetooth ATE validation report layout (A4, header and footer on every
page):

1. Banner and **Automation Summary**: overall result, charger, mode, profile, times, folder.
2. **Test Statistics** tiles.
3. **Results by Group**.
4. **Test Verification History**: every attempt, with measured value, limit, result, attempt,
   duration and timestamp.
5. **Test Descriptions**: what each test checks, from its `description:`.
6. **CP Sequence** (tests with `scope.cp_capture`, such as TC_01): capture table, waveforms, step log,
   UART / BLE log summary.
7. **Cross-Interface Data Sync** (TC_02, from `sync.json`): summary counts, connectivity, the
   configuration written over BLE and read back, the certificates, identity (Reference / BLE / OCPP /
   RMS / Result), one table per sequence step, session events and clock offsets, and every
   discrepancy with its nature, cause and rectification.
8. **Failures, Errors and Tests Not Run**: for each problem a table with the **Nature of error**, the **Possible cause** and the **Required rectification**, then judges, failed steps and notes.
9. **Observations**: tests that passed but recorded something to look at (`ctx.observe`), with the
   same three parts.
10. **Graphs**, drawn from each test's `plot:`.
11. **Complete Event Timeline**: test start and verdict, failed steps and judges, prompts, logs and
   alerts.
12. **Final Result** with the execution summary.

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
  profiles/                            default.json (bench template), sim_dryrun.json (read only)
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
  sim_assets/                          simulated firmware images (shipped; a missing one is made
                                       again by a simulated run). Test data never goes here: see
                                       "Where are my files?"
```

## TC_01_Start_Stop_Session (group SEQ)

Set up on **Instruments**: UART (serial log), IO card (RS485 #1 COM port), scope (VISA) and
BLE (charger). The sequence, with a CP capture after every state change and PWM on/off:

1. Read the rated current over BLE (`10 AC 4F 00`, float A); IO card to **12 V** (state A).
2. IO card to **9 V** (state B): DC, no PWM yet.
3. BLE **start** (0x3C); wait for the PWM: **9 V PWM**.
4. IO card to **6 V** (state C): **6 V PWM**, charging.
5. BLE **stop**; wait for the PWM to stop: **6 V DC**.
6. IO card to **9 V**, then 7. to **12 V**.

**Session mode:** EVAC asks the charger whether it needs a start and a stop, once per test, with BLE
GET `10 AC AD 00`:

- Reply `10 AC AD 00 00 00 00 00` (D7 = 0): the charger is **plug & play**. EVAC sends no start or
  stop. The PWM comes on at the plug-in and goes off at the unplug.
- Reply `10 AC AD 00 00 00 00 01` (D7 = 1): the charger is in **start / stop** mode. EVAC sends the
  BLE start and the BLE stop as listed above.

The charger's answer overrides `cfg.session_mode`. If the two disagree, the result records a note.
`cfg.session_mode` (`auto`, `start_stop` or `plug_and_play`) is used only when BLE does not answer
0xAD. If it is also empty, EVAC uses `start_stop`.

Each capture stores top, base, Vpp, mean, duty, frequency, rise, fall, +width and -width, the record as
`scope\TC_01_Start_Stop_Session_NN_<step>.csv` and the scope screen as `.png`. Judged: levels per
IEC 61851-1 Table A.4, PWM present only in steps 3–4, duty = rated current / 0.6 (± `cp_duty_tol_abs_pct`),
1 kHz ± 0.5 %, edges ≤ `cp_edge_max_us`, PWM on/off within `seq_pwm_wait_s`. The report adds a
**CP Sequence** section: the capture table, every waveform, the step log and a summary of the UART and
BLE logs while the test ran.

## TC_02_Start_Stop_Session_Online_RMS_OCPP (group SEQ)

TC_01 with the charger online on OCPP and RMS, and every value compared across BLE, OCPP and RMS.
TC_01 stays the baseline: TC_02's steps contain `use(TC_01_Start_Stop_Session)`, which the catalogue
replaces with TC_01's own steps (and adds its instruments), so TC_01 is never copied or changed.

Set up on **Instruments**: everything TC_01 needs, plus **OCPP mock CSMS**, **RMS** (broker URL, port
and the three certificate files for this charger's client ID, e.g. `Prod_RMS_Certs/…`, read from
`%APPDATA%\Rootline\certs\`) and **PC mobile
hotspot**. Profile values: `cfg.hotspot_ssid` / `hotspot_password` (empty = keep the hotspot's current
ones), `cfg.hotspot_band` (`2.4` by default: the charger's Wi-Fi is 2.4 GHz; this changes the PC's
hotspot setting), `cfg.ocpp_cpid` (empty = the charger's own ID, else its serial).

**Network mode** (`cfg.net_mode`):

- `wifi` (default): the charger joins this PC's hotspot; OCPP goes to the mock CSMS on `192.168.137.1`.
- `sim`: the charger stays on its SIM. The hotspot is not used and the charger's Wi-Fi is not
  written. OCPP and RMS both go over cellular. The mock CSMS on this PC needs an address the
  charger can reach from the internet:
  - `cfg.ocpp_public_url` (`ws://…` or `wss://…`, a port forward to this PC's port 9000), or
  - empty: EVAC starts a Cloudflare quick tunnel (no account) and gives the charger
    `wss://<random>.trycloudflare.com/ocpp`. Install cloudflared once:
    `winget install --id Cloudflare.cloudflared`. The tunnel output is in the run's `tunnel.log`
    and the tunnel closes when the run ends. Only the charger under test (its serial and charge
    point ID) is accepted; the address is new for every run. There is no secret path: the firmware
    ignores the OCPP path setting and always dials `/ocpp/<charge point ID>`.
    EVAC gives the charger the new address only once public DNS resolves it (up to 5 min, checked
    over HTTPS with Google and Cloudflare DNS). A charger that asks too early gets "not found", and
    its mobile operator can keep that answer for minutes (bench 2026-12-16: 3 min of `Host name
    resolution failed` in the UART log, so TC_02 missed its 180 s OCPP wait).

  The tunnel is TLS (`wss`): the charger firmware must accept the tunnel's public certificate. If it
  does not, OCPP never connects; use a `ws://` port forward instead. The OCPP server name must fit
  in 0x64 (64 characters with `wss://`).

Choose the network in **Configure > Instruments > OCPP network (Wi-Fi / SIM)**, or in the pre-run
setup dialog. The choice is saved as `cfg.net_mode` in the profile. Only the selected network runs:

- A test declares what it needs per network in the catalogue, under `network:`. For example, TC_02
  has `wifi: {requires: [wifi], instruments: [net]}` and `sim: {requires: [lte]}`. The runner uses
  only the entry for the selected mode. A test that lists only one mode is **SKIPPED** in the other,
  and the reason says which network the run is on.
- In `sim` mode:
  - The hotspot instrument is not opened, and `net.hotspot_on` does nothing.
  - No Wi-Fi credentials are written.
  - BLE `wifi_status` is never read.
  - The sync report has no `wifi_link` row.
- In `wifi` mode:
  - `gsm_status` and the `cell_link` row are left out.
  - The rows in `config/sync_map.json` carry `net_modes`.
- An unknown `cfg.net_mode` marks the test NOT RUN.

0. `ble.reboot`: every TC_02 starts from a fresh boot.
   - EVAC sends the BLE soft reset `10 AC 3B 01 01 00 00 00` (0x3B), never the factory reset.
   - It waits for the application start in the UART log, when the UART is connected.
   - Then it waits for BLE to answer again, up to `limits.net_reboot_wait_s` (180 s).
1. `net.prepare`: in `wifi` mode, turn on the Windows mobile hotspot (`net.hotspot_on`; needs an
   internet connection to share), so the CSMS address becomes `192.168.137.1`. In `sim` mode, set
   up the public OCPP address.
2. `net.identify` + `rms.subscribe`: read serial, MAC and the RMS client ID (`serial|MAC`, 0xE1) over
   BLE. The PC does not log in to the RMS broker yet (see step 5).
3. `csms.start`, `net.configure`: write over BLE and read back the Wi-Fi SSID / password, the OCPP
   URL / port / path / CPID, the RMS URL (0xDD) and port (0xDE), and enable RMS.
4. `rms.install_certs`: client key, client certificate, then root CA, over BLE (the FOTA transfer
   protocol, ARM `10 AC 41 02/03/04`). The charger reboots after the CA.
   - Sent only the **first time** to a charger. `config.json` (`tools.EVAC.rms_certs_installed`) records, per client
     ID, a SHA-256 hash of the three files.
   - Later runs with the same files skip the install and the reboot. A reboot leaves a stale session
     on the broker and the charger is refused (`Connect failed (522)`) for minutes.
   - Changed files are sent again. To force a resend, set `cfg.rms_certs_reinstall: true`.
5. `net.wait_online`: Wi-Fi joined (BLE 0x74 D6 and the hotspot's client list), or in `sim` mode
   cellular up (BLE 0x74 D7, or OCPP status 2 = over GSM), then OCPP
   BootNotification (a charger that reconnects without rebooting sends none: after 10 s of other OCPP
   traffic EVAC sends TriggerMessage(BootNotification) once; if it still sends none, OCPP counts as
   online with a note), then RMS:
   - EVAC waits for the charger to report RMS connected (BLE `rms_online` = 1).
   - Only then does the PC start its own listener on `rms/+/ac/<client_id>/#`, so the charger logs in
     to the broker first.
   - EVAC waits until MQTTX confirms the subscription, because a request sent before that is lost.
   - Then EVAC requests over RMS:
     - `sysinfo.req`, up to 3 times. Serial, MAC, firmware, bootloader and rated current come from it.
       The charger's own `sysinfo.conf` at connect usually arrives before the PC listens.
     - `cfg.req`, up to 2 times.
     - status, once.

   The PC and the charger use the same client certificate. If the broker refuses the PC
   (`Quota exceeded`), the RMS row says so. That is a test setup problem, not the charger's: the RMS
   values are not compared, and TC_02 ends as ERROR (judge `setup_ok`), not FAIL, unless something
   else fails. The fix is a monitoring certificate of EVAC's own in `instruments.rms`.
   Each step's BLE / OCPP / RMS reading waits for the charger to settle first. The limits are in
   `config/sync_map.json` `session`:
   - After an IO card change: at least `ev_settle_s` (3 s).
   - After a BLE start or stop: until the status changes. If it is Finishing (RMS 5, held about 5 s),
     until the state after it. At most `settle_max_s` + `finishing_hold_s`.
   - An unanswered `trig.stat` is sent once more.
   - An RMS packet sent before the step's state change is never compared.
6. `sync.begin`, TC_01's sequence (at every step BLE, OCPP via TriggerMessage and RMS via `trig.stat`
   are read at the same moment), `sync.compare`.

What is compared is in `config/sync_map.json` (which field of each interface, how it is normalised,
tolerances); correct a key there, not in code. Judged: `sync_comm_failures`, `sync_config_errors`,
`sync_mismatches` and `sync_missing` all 0. Each problem is also an observation with its cause and
rectification. The run keeps `sync.json`, `ocpp.jsonl` and `rms.jsonl`.

After the run the charger's OCPP server is restored (below); Wi-Fi and RMS settings stay, and the
hotspot stays on.

**Firewall** (`wifi` mode; the tunnel needs no inbound rule): the charger reaches the mock CSMS on this PC through the hotspot, which Windows treats
as a Public network. Allow Python (the `.venv`) on Public networks, or open TCP port 9000 inbound,
otherwise OCPP never connects.

## OCPP server setting during a run

A test that starts the mock CSMS (`csms.start`) points the charger at it over BLE if it doesn't already
point there. The charger's own OCPP server setting is saved once and written back when the run ends
(not after each test, which sent the charger back to its own CSMS between OCPP tests).

## Adding a test

1. Add a row to `catalogue/test_catalogue.yaml` (an archived entry is a good starting point): `id, name, group, level`,
   **`description`**, optional `requires, instruments, depends_on, pre, steps, judge, cleanup, timeout_s, plot, kind,
   enabled_default, ref, note`.

   **Every test needs a `description`** (the catalogue warns when one is missing). Write it so that someone who
   has not seen the test understands it: what is tested (function, parameter or operation), how (the sequence
   and instruments), what is measured, and what a pass means. See TC_01. It is shown on the Tests tab, in
   the report's Test Descriptions section, and above every failure of the test.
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

### Error reporting: nature, cause, rectification

Every FAIL, ERROR and NOT RUN (other than "not selected") carries a diagnosis with three parts:
**Nature of error** (what went wrong), **Possible cause** (why) and **Required rectification** (what to
correct). It is shown on the Results tab, in the live log, in `results.csv` and in the report. It comes
from, in order:

1. The step that raised the error, when it knows the cause:
   `raise EvacError("relay K3 did not close", cause="...", fix="...")`.
2. The rules in `evac/diagnosis.py` (`RULES`), matched on the error text. These cover the bench's known
   failure modes: COM port in use, IO card not answering, BLE not found, scope clipped, missing cfg,
   null limit, timeout, and others. Add a rule there when a new failure keeps coming back.
3. A general fallback for the verdict. A judge FAIL always lists each measured value against its limit.

A problem seen while the test goes on (the test may still pass) is recorded with
`ctx.observe(nature, cause, fix)`. One example is the PWM not turning on within the wait time.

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

112 tests. They check the engine against the archived full catalogue, plus one check that the live
catalogue loads clean: UART parser (against the info sheet's sample log), expressions and catalogue
validation, judges and limit checks, runner crash / timeout / link-retry / cleanup / gates /
retest / resume, watchdog, the OCPP tests against the mock CSMS and the simulated charger, and
the firmware encodings, log records and UART lines from `validation.md`, and TC_01 (IO card driver
with a fake card, CP snapshots, the whole sequence on the simulator and its report section), and TC_02
(cross-interface comparison and normalisation, the OCPP trigger window, `use()` expansion, the RMS BLE
items, the hotspot script's output, and the sync report section).

## Status (2026-12-01)

| | |
|---|---|
| Done | Catalogue loader + validation, generation, expression engine, runner lifecycle, watchdog, monitor/post tests, retest, resume, all steps and judges, real/manual/sim drivers, mock CSMS, simulated charger + charge point, web UI, HTML/PDF/CSV reports and raw logs, 58 unit tests, dry run on all 7 variants. Aligned with the firmware team's answers: `docs/FIRMWARE_ALIGNMENT.md` |
| Expected FAILs on hardware | The firmware findings in `docs/FIRMWARE_ALIGNMENT.md` §3 (EPO off by default, 17 A overcurrent trip, RCD filter vs IEC, no NTC check on three-phase, DataTransfer vendorId) |
| Not verified on hardware | Every real driver and the CSMS against a real charger (see `docs/OPEN_ITEMS.md`) |
| Open | Per-unit values, bench captures, OCPP CA install, Spin Air GD / Spin Free facts, in-house boards – `docs/OPEN_ITEMS.md` |
