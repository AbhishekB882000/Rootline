# Phase 2 report

Branch: `fix/phase-2-tools`, stacked on `fix/phase-1-foundation` (`b0e0002`). Nothing is pushed.

| Commit | What |
|---|---|
| `f098d09` | feat(common): `migrate_settings`, `migrate_certs`, `SessionFile` with counted write errors [A1-001, B3-001] |
| `07c42a6` | test(common): shared pytest fixtures for tool tests; ignore `*.migrated` |
| `64a2b4a` | feat(thermal): session CSV in the data root, workbook built at stop [A3-001, A1-001, A1-002, B4-001] |
| `4eda90c` | test(common): `temp_rootline()` for unittest suites |
| `35a2d92` | feat(serial): logging is a Rootline session [A1-001, A1-002, A3-004, A3-005, B3-001, B4-001] |
| `c5b4349` | feat(ev-sim): each connection is an EVSIM session [A1-001, A1-002, B3-001, B4-001] |
| `1c2a804` | feat(common): `close_stale()` ends a session a dead process left running |
| `c2460b2` | feat(scope): sessions are Rootline sessions [A1-001, A1-002, A3-004, B4-001] |
| `ac660cb` | feat(emeter): Connect starts a session; the Modbus log streams to its CSV [A3-003, A1-001, A1-002, B3-001, B4-001] |
| `3a41d66` | feat(common): `platform.pid_alive` [A3-002, B4-001] |
| `fe62253` | feat(cal): calibration records backed by Rootline sessions [A3-004, A3-005, A1-001, A1-002, B3-001, B4-001] |
| `69a18af` | feat(dlb): logging runs are sessions; `local_only` and data-folder endpoints [A3-004, A3-005, A1-001, A1-002, A4-001, B3-001, B4-001, B5-004] |
| `e270373` | feat(common): `migrate_settings(remap=...)` rewrites moved certificate paths [A1-001] |
| `19de614` | feat(rms): sessions with `mqtt.log`, settings in config, power plan in `run_dir` [B5-006, B4-001, B3-001, A1-001, A1-002, A3-005, A3-006, A4-001] |
| `ec1c9f2` | feat(ocpp): one session per charger connection [A3-002, A1-001, A1-002, B3-004, A2-003, B5-004, B5-005] |
| `eefd9e7` | feat(evac): every run is a session; nothing written in the program folder [A3-001, A1-001, A1-002, B3-001, B5-004, B5-005] |
| `fb63155` | feat(ble-ate): runs and exports as sessions, settings in config [A3-001, A3-006, A1-001, A1-002, B3-003] |
| `1911562` | feat(common): `Session.reopen` continues a session in its own folder [A3-002, B4-001] |
| `cf2325a` | feat(load-sim): bus logs, runs and recordings in one session [A3-002, B3-002, B3-001, A3-004, A1-001, A1-002, B4-001] |
| `822dbbe` | fix(evac): dry run and result viewer use the data root; RMS log errors counted [A3-001, A3-006, B3-001] |
| `800d950` | test(common): repo rules (2.3) and the reviewed silent excepts [A1-001, A1-002, A3-006, B3-003] |

## What exists now

Every tool writes test data only to `{dataRoot}\{CODE}\{YYYY-MM}\{CODE}_{DEVICE}_{date}_{time}_UTC+HHMM\`. Each session has a `session.json` and an entry in `sessions_index.json`. A session starts at Start, Connect or Record, not when the app opens (D6).

| Tool (code) | Session starts at | Device | Ends as |
|---|---|---|---|
| Thermal Logger (THERMAL) | start of logging | `MW100-<ip>` | Ctrl+C → completed; console close, logoff or shutdown → aborted, with a readable CSV |
| Load_Sim (LOAD-SIM) | Connect, Start test or Record | `SMR<addr>-<iface><chan>`, or `NA` | idle again → completed; app closed → aborted; write error → failed |
| OCPP CSMS (OCPP) | WebSocket accept | charge-point ID | close code 1000 → completed; any other code → failed; CSMS closed → aborted |
| RMS (RMS) | Start | charger serial | Stop → completed; MQTTX can't be restarted → failed; exit → aborted |
| Energy Meter (EMETER) | Connect | `<port>-A<slave>` | Disconnect → completed; port error → failed; window closed → aborted |
| DLB Monitor (DLB) | Start logging | COM port | Stop or Disconnect → completed; port lost → failed; closed → aborted |
| EVAC Testing (EVAC) | Run start | charger serial | done → completed; stopped or closed → aborted; run error or log write error → failed |
| Bluetooth ATE (BLE-ATE) | Start test (Brownout, No Ack, All Command); each export is its own short session | BLE device | stopped → aborted; fatal error → failed; otherwise completed |
| Serial Debug (SERIAL) | Start Logging (optional label added to the stem) | COM port | Stop → completed; window closed or logoff → aborted; write error → failed |
| Calibration (CAL) | job start (calibration, check, restore, factory defaults) | charger BLE address (`SIM` in simulation) | PASS, FAIL or RESTORED → completed; ERROR → failed; STOPPED or closed → aborted |
| Oscilloscope (SCOPE) | New Test Session | `<model>-<serial>` | COMPLETED → completed; STOPPED or ABORTED → aborted |
| EV Simulator (EVSIM) | Connect | `NA` | Disconnect → completed (failed if the card stopped answering); connect failure → failed; closed → aborted |

Common to all 12 tools:

- **No data folder.** Nothing starts and nothing is written.
  - GUI tools ask for a folder.
  - Web tools answer `412 data_root_not_set` with the fix, and their page offers "Choose data folder" (`POST /api/data-root/pick`, `local_only`).
  - Console runs exit 3.
- **Settings** live in `%APPDATA%\Rootline\config.json` under `tools.<CODE>`. The old file is migrated once and renamed `*.migrated`. Paths that point inside the program folder are dropped, or remapped into `certs_dir()` for certificates.
  - Edited lists such as profiles, voltage maps and command lists go to `%APPDATA%\Rootline\<CODE>\`. The shipped copies stay read-only.
- **Certificates** (EVAC, RMS) are copied to `certs_dir()`. The originals are never deleted, and the user is told to remove them.
- **Write errors** go through `SessionFile` or the same pattern. They are counted, logged and shown in red as "LOGGING FAILED: <reason>". The first one marks the session failed, and the file is retried once a minute. No silent `pass`.
- **Data files** open with `"x"` or `"a"` on a file the session created. Exports use `naming.unique()`, so nothing is overwritten.
- **Stored times** come from `timeutil` (ISO 8601 with offset). Clock reads used only for display are marked `# display-only`.
- **Every entry point** calls `applog.setup`, `lifecycle.install_shutdown` (an open session is aborted on close, logoff or shutdown) and `runinfo.register`. Web tools add `POST /api/shutdown`.
- **Web tools** (OCPP, RMS, DLB, EVAC) use `rootline_common.web.local_only` and `error_response`.

## Decisions taken in this phase

| Decision | Why |
|---|---|
| **Load_Sim:** one session spans everything from Connect until the tool is idle again (no test, no recording, no EV sim, not connected). Recording alone, with no test, is its own session. | Bus logs, test CSVs, EV-sim files and recordings from one bench run belong together. A session per file would scatter one run across folders. |
| **Load_Sim:** a run resumed after a crash, power cut or restart reopens its **own** session (new `Session.reopen`). If another session is already open, the run's files continue in the old folder and both sessions get a note. A run that is not resumed has its session closed as aborted. | 48 h runs survive restarts today. Starting a new folder on resume would split one test's data. `reopen` keeps the id, start and any recorded failure, and lists the previous ending in `reopened[]`. |
| **Load_Sim:** losing the CAN device does not end the session. | The app reconnects by itself. The loss is recorded in `events.log`. |
| **Load_Sim:** event lines written while no session is open are held (up to 500) and written into the next session's `events.log`. They always go to the app log too. | The old single log folder caught them; now nothing is lost and nothing goes to the program folder. |
| **Load_Sim:** the CSV "time" columns keep their old format; only the source is now `timeutil`. | The existing reports and PDF parse them. A format change would be a behaviour change. |
| **Load_Sim:** the 3 GB cap counts only `bus_NNN.log` and `raw_<port>_NNN.log` in the current session. Removed parts are listed in `session.json` `notes.rotatedOut`. The low-disk notice goes only to the app log. | As B3-002 asks. The notice no longer uses the write path that is failing. |
| **Thermal:** a channel change mid-session continues in `{stem}_part2.csv` in the same session. | As the work list says. |
| **Serial:** a write error stops logging (red LOGGING FAILED, session failed). It does not retry. | A capture with holes is worse than a capture that clearly stopped. The operator restarts it. |
| **SCOPE:** the session starts at New Test Session, not at the first capture after Connect. | The tool already has an explicit session step with an ID, an SQLite store and reports. Rootline wraps that step, so its data model is unchanged. |
| **EMETER:** the CSV keeps the meter's register order. | It is measurement logic (Ground rule 1). |
| **CAL:** device = BLE address. Records from before 1.0 stay listed and restorable from the old folder, read-only (`# legacy-read-only`). | A restore may need a record made before this change. |
| **DLB:** the old log folder becomes the read-only "Read log folder" for Docklight logs. | It is an input the engineer chooses, not tool output. |
| **RMS:** MQTTX writes `mqtt.log` itself, so RMS detects a write failure by checking that the file grows every 20 packets. | RMS has no handle on MQTTX's writes. |
| **RMS:** the power-plan backup is `run_dir()\rms_powerplan.json`. A backup left by a run that died (or the old `power_restore.json`) is restored on start, and the user is told. | B4-001 as written. **Needs bench check** (below). |
| **OCPP:** no usable data folder → the charger connection is refused with the reason, which shows in "Refused connections". OCA verdicts live in `%APPDATA%\Rootline\OCPP\oca`. | Accepting a charger with nowhere to log would lose its messages silently. |
| **EVAC:** resume and retest reuse the run folder. RMS logs from a run are a sub-folder of its session. Shipped `sim_assets` stay read-only. Old `Results\` folders are no longer listed. | One run, one folder. Old results stay on disk, untouched. |
| **BLE-ATE:** command-log export, configuration snapshot and BLE_APP values are one-shot sessions of their own. The shipped `ble_command_function.json` stays read-only; an edited copy lives in `%APPDATA%\Rootline\BLE-ATE`. | No Save-As dialog that could point into the program folder. No more `_empty` names (A3-006). |
| **Repo rules:** the path rule matches program-folder bases (`APP_DIR`, `APP`, `HERE`, `ROOT`, `Path(__file__).parent`, …) joined with `logs`, `Results`, `sessions`, `reports` or `captures`. It does not match a bare `/ "reports"`. | `session.dir / "reports"` is legitimate. The literal pattern flagged it. A line that only *reads* an old folder may carry `# legacy-read-only`. |
| **Repo rules:** 55 `except …: pass` sites were reviewed and annotated `# reviewed: <reason>` rather than changed. | They are UI-close, optional-probe and best-effort cleanup paths. None of them hides a data write; the data writes were all moved to counted errors above. |

## Verify results

All suites were run against a private config folder (`ROOTLINE_CONFIG_DIR`) and a temporary data root containing spaces, `&` and an accent.

| Check | Result |
|---|---|
| `_common`: `pytest -q` (includes `test_repo_rules.py`, 19 tests) | pass: **79 passed** |
| Thermal Logger: `pytest -q` | pass: 5 passed |
| Serial: `unittest` | pass: 64 |
| EV Simulator: `unittest` | pass: 31 |
| Oscilloscope: `unittest` | pass: 175 |
| Energy Meter: `unittest` | pass: 66 |
| Calibration: `unittest` | pass: 39 |
| DLB: `unittest` | pass: 91 |
| RMS: `pytest -q` | pass: 264 passed |
| OCPP: `pytest -q` | pass: 503 passed |
| EVAC: `unittest` | pass: 208 |
| Bluetooth ATE: `unittest` | pass: 156 (see the timing flake below) |
| Load_Sim: `load_sim_test.py`, `ev_sim_test.py`, `recovery_test.py`, `rootline_session_test.py` | pass: ALL PASSED in each. `rootline_session_test.py` passed 3 times in a row. |
| Load_Sim, simulated end to end (`rootline_session_test.py`) | pass, for each of the following: migration of the old settings and session file; connect, test and disconnect in one session; recording alone; no data root (nothing written); injected write errors (counted, LOGGING FAILED, session failed, retried); the per-session size cap; and the program folder listing unchanged. |
| Load_Sim crash recovery (`recovery_test.py`) | pass: a killed run reopens its own session (bus log, events and CSV in one folder). |
| EVAC `tools/dryrun.py --out <tmp>` | pass: a full simulated run wrote a session under `<tmp>\EVAC\…` |
| Data root deleted → recreated and logged; drive missing → `DataRootUnavailable`, nothing written | pass (`_common` tests) |
| The real `%APPDATA%\Rootline` and the tools' existing per-PC files are untouched by the test runs (timestamps checked before and after) | pass |
| No local paths or user names in committed files | pass |

**Known flaky test (existed before this phase):** Bluetooth `test_no_ack_session.AckSessionGapTest.test_a_fast_ack_waits_out_the_gap` failed once: 0.0199 s measured against 0.02 s expected. This is Windows timer resolution. It was left alone because it is OTA protocol timing (Ground rule 1). Phase 7 CI should give it a tolerance.

## Needs bench check

Manual session runs with real devices, or the tools' own simulators in their GUI, need a PC with the hardware. For each tool:

1. Start a session.
2. Stop it.
3. Check the folder, the name, `session.json` and the `sessions_index.json` entry.

Specifically:

- **Thermal Logger:** close the console window mid-run. Check that the status is `aborted`, the CSV is readable and the `.xlsx` is built.
- **RMS:**
  - Kill the process while a run has changed the Windows power plan.
  - Start RMS again: the plan must be restored and the message shown.
  - Also check that MQTTX's file-growth check does not raise a false LOGGING FAILED on a quiet broker.
- **Load_Sim:**
  - Do a 1–2 h run on the CAN adapter with Record on.
  - Unplug the adapter and plug it back in: same session, with the event logged.
  - Fill a small USB drive used as the data root: LOGGING FAILED shown, the session marked failed, and logging resumes after space is freed.
- **OCPP:** connect a real charger. Check that `ocpp_messages.log` and `network.log` appear, and the status after a normal close and after pulling the network cable.
- **Oscilloscope, Serial, DLB, Energy Meter, Calibration, EV Simulator, Bluetooth ATE:** one session each on the bench device.
- **Migration on a real PC:** on a PC that has old settings files, start each tool once. Check that the values carried over into `config.json`, the old files are renamed `*.migrated`, and certificates are copied, not moved.

## Known gaps, left for later phases

- Most `print` calls remain. Only lines touched in this phase moved to the app log; Phase 6 does the rest.
- The portal's own Settings page for the data root comes with Phases 3–4. Until then, each tool's "Choose data folder" sets it.
- `allow_unsafe_werkzeug` (DLB) is left for Phase 5.
- `Load_Sim/ble_policy_check.bat` still has LF line endings in git (Phase 6).
- The repo-rules `open(... "w")` check is a heuristic on names (`session`, `folder`, …). A write to a data path under another variable name would not be caught; code review still applies.

## Done when

- [x] No tool writes anything under its install folder. The repo-rules test passes, and the tool tests compare a listing of the program folder before and after (`testing.snapshot`). Bench runs still to confirm on hardware.
- [x] All 12 tools create session folders with start-time, timezone-aware stems and update `sessions_index.json` (tool tests). The manual check per tool **needs bench check**.
- [x] Deleting the data root → recreated on the next session; an unplugged drive → hard error, nothing written elsewhere (`_common` tests).
- [x] Settings and certificates migrated to `%APPDATA%\Rootline`, and the old files renamed `*.migrated` (tool tests). A real-PC migration **needs bench check**.
- [ ] RMS power plan restored after a kill: done and unit-tested; **needs bench check** on Windows. Load_Sim write errors are visible and fail the session: done and tested.
