# Phase 6 report

Branch: `fix/phase-6-robustness`, stacked on `fix/phase-5-network` (`d3805ab`), because `main` doesn't have Phases 1–5 yet. Nothing is pushed.

| Commit | What |
|---|---|
| `994e14a` | chore: remove legacy OCPP `Test_Ref` [B10-002] |
| `bd89162` | refactor(tools): log instead of print; every entry point requires Windows [B3-003, B1-003] |
| `fe8a891` | docs(tools): Windows 10/11 only and Python 3.12 in every README; `.nvmrc` 22.12 [B1-003] |
| `5f9ddda` | fix(load-sim): stop after 5 restarts in a row; `timeout` instead of `ping` [B4-002] |
| `57389d7` | fix(dlb): clear the terminal monitor with an ANSI code, not `os.system("cls")` [NIT] |
| `d0df0d5` | chore(lint): one root `ruff.toml` with T20, S110 and BLE001; flake8 retired [B3-003, B3-001] |
| `21e7e0e` | feat(portal): tool addresses from `config.json`, README table from `tools.json` [B9-002, B10-004] |
| `ce5e05c` | perf(portal): AC charger test library fetched when added, not bundled [B10-003] |
| `51d0c92` | test: wait for the event, not the order, in two flaky checks (OCPP tunnel log, Load_Sim latch) |

## Findings closed

| ID | Commit(s) |
|---|---|
| B4-002 (Load_Sim restart loop) | `5f9ddda` |
| B3-003 (`print` instead of logging) | `bd89162`, `d0df0d5` |
| B3-004 | Done in Phase 2: every tool has one session per logging start. Nothing was left for this phase. |
| B1-002 (`os.startfile`) | Done in Phase 2. `git grep os.startfile` finds only `rootline_common/platform.py`, and `test_repo_rules.py` enforces it. |
| B1-003 (Windows-only, Node pin) | `bd89162`, `fe8a891` |
| B10-002 (legacy code) | `994e14a` |
| B10-003 (workbook in the bundle) | `ce5e05c` |
| B9-002 (ports in portal text) | `21e7e0e`, `ce5e05c` |
| B10-004 (hand-maintained tool table) | `21e7e0e` |
| NITs (`ping -n 11`, `os.system("cls")`, `.flake8` ×2) | `5f9ddda`, `57389d7`, `d0df0d5` |

## What exists now

### 6.1 Load_Sim restart cap
- `Load_Sim.bat` counts restarts and stops after **5 in a row**. It then shows `Load_Sim stopped after 5 restarts in a row …` with the path of `%LOCALAPPDATA%\Rootline\Logs\LOAD-SIM.log`, and pauses.
- A run that lasted more than 10 minutes resets the count. The elapsed time comes from one PowerShell line (`[DateTimeOffset]::UtcNow.ToUnixTimeSeconds()`) before and after the run. There is no `%time%` arithmetic, and no run-file change was needed.
- The 10 s wait is `timeout /t 10 /nobreak`.
- I checked the loop in `cmd` with a stand-in that crashes at once: it printed restarts 1 to 5, then gave up.

### 6.2 `print` → logging
- **Web tools (DLB, OCPP, RMS, EVAC):** their console status lines go through logging. `applog` keeps a console handler, so the lines are still shown.
- **Before `applog.setup`:** messages are logged at warning or error level, which Python prints to stderr even with no handler.
- **Startup messages for missing sibling folders** (Calibration, EV Simulator) are `log.error` calls.
- **CLI output stays `print`, each with a reason:**
  - `ruff.toml` per-file ignores: the EV_Simulator `main.py` relay console, the DLB terminal monitor, Load_Sim console test scripts and bench scripts, `EVAC Testing/tools/*`, the OCPP examples and code generator, the OCPP test charger and the RMS fake MQTTX.
  - The Thermal Logger as a whole: a console tool whose prompts and live table are its interface.
  - Inline `# noqa: T201 - <reason>`: the EVAC `--validate` and headless output, the Load_Sim `--dry-run` report, and the readable config-error text in `ui.check_config`.

### 6.3 `except …: pass` (S110) and blind excepts (BLE001)
- **S110, all 48 sites.** Every one already had a `# reviewed:` reason from Phase 2, and **none is on a data write path**. Each now logs at debug with the traceback, in the form `log.debug("<reason>", exc_info=True)  # reviewed`. 14 modules gained a module logger for this.

  The sites, with their reasons:

| Site | Reason (now the debug message) |
|---|---|
| EVAC `evac/ble_items.py:55` | not in the Bluetooth ATE registry: the caller falls back to the built-in item |
| EVAC `evac/core/runner.py:303` | an optional meter reading: the check goes on with the values it has |
| EVAC `evac/core/runner.py:497` | no UART driver: nothing to reset |
| EVAC `evac/core/runner.py:508`, `:758` | best-effort load OFF in cleanup: the driver logs its own errors |
| EVAC `evac/drivers/base.py:142`, `:215`; `real_ev.py:113`; `real_load.py:56`; `real_meter.py:65`; `real_scope.py:61`; `real_uart.py:72`, `:84`; `csms_driver.py:218`; `ocpp/csms.py:307`, `:321`; `sim/charge_point.py:152` | closing is best effort: the device or handle may already be gone |
| EVAC `evac/drivers/csms_driver.py:201` | the tunnel process may have exited already |
| EVAC `evac/drivers/real_ble.py:38` | Bluetooth ATE not importable: the built-in UUIDs are used |
| EVAC `evac/drivers/real_ble.py:152` | disconnect at close: the link may already be gone |
| EVAC `evac/drivers/real_ble.py:654` | dropping a stale link: the next round connects afresh |
| EVAC `evac/drivers/real_load.py:52` | best-effort OFF at close: the load also drops on its own link timeout |
| EVAC `evac/drivers/real_rms.py:238` | stopping the RMS session at close: it ends itself when the run ends |
| EVAC `evac/drivers/real_scope.py:157` | restoring the timeout of a link that may be gone |
| EVAC `evac/ocpp/certs.py:45` | an unreadable or expiring test CA is made again below |
| EVAC `evac/ocpp/csms.py:376` | replacing the old connection: it may already be gone |
| EVAC `evac/steps/ble_steps.py:179`, `:210` | disconnect before a reboot: the link may already be down |
| EVAC `evac/steps/net_steps.py:707` | fire-and-forget request: the step checks the answer |
| EVAC `evac/uart_parser.py:185` | a listener error must not stop the UART reader |
| EVAC `tests_custom/net.py:38` | status read failed: it is polled again until the timeout |
| EVAC `tests_custom/ocpp.py:127` | the BLE version read is optional here: the OCPP value decides |
| EV_Simulator `main.py:58` | keep-alive read: a failure is retried 2 s later; the control loop reports real errors |
| Energy Meter `communication/transport.py:79`; Load_Sim `smr_can.py:338`, `usbcan_analyzer.py:159` | closing is best effort: the device or handle may already be gone |
| Energy Meter `services/meter_service.py:279` | a failing display callback must not stop polling |
| Load_Sim `auto_load.py:519`, `test_sequencer.py:258`, `recorder.py:68` | the note is for the screen log only |
| Load_Sim `ble_link.py:291`, `:342` | disconnect at close: the link may already be gone |
| Load_Sim `ble_link.py:330` | cleanup after a failed connect: that error is raised just below |
| Load_Sim `load_sim.py:771` | dropping a link that does not answer: the reconnect follows |
| Load_Sim `smr_can.py:334` | module OFF at close: the module also switches itself off after 10 s without frames |
| Load_Sim `smr_can.py:411` | the error is already in `last_error`: the note is for the screen only |
| Load_Sim `smr_can.py:584` | closing a failed bus: it is reopened next |
| Load_Sim `test_sequencer.py:282` | inverter mode at cleanup: the module is already OFF |

- **BLE001, 142 sites after the S110 change:**
  - **EVAC and Load_Sim:** exempted per folder in `ruff.toml`, with the reason written there. By design, every instrument or step error is caught at the step, driver or loop boundary and becomes that test's ERROR or a screen message, so a run never crashes ("Never crashes" in the EVAC README; the Load_Sim hardware loops). The handlers report the exception text.
  - **EV_Simulator `main.py`:** an interactive console that prints the error and goes on.
  - **Outside those, 5 sites:**
    - `Bluetooth/ble_ate/rootline.py:103`, `DLB/address_loader.py:156`, `OCPP/csms/tunnel.py:255` and `RMS/decoder/packet_decoder.py:186` carry `# noqa: BLE001 - <reason>`.
    - `RMS/tests/test_session.py:65` is narrowed to `queue.Empty`.
- **Ruff's default pyflakes rules found:**
  - 31 unused imports, removed;
  - 2 f-strings without placeholders, fixed;
  - an unused `w = self._ensure()` (the call is kept);
  - a missing `Waveform` import in an Oscilloscope test.

  `import can` in `load_sim_test.py` stays on purpose: it makes the script fail at once when python-can is missing.

### 6.4 Cross-platform
- `platform.require_windows("<tool name>")` runs right before `check_config()` in all 13 entry points (12 tools plus the DLB desktop GUI). Off Windows it exits with code 5 and the message "… runs on Windows 10/11 only".
- Every tool README now opens with "Runs on **Windows 10/11 only** (Python 3.12) …".
  - Bluetooth no longer claims Linux and macOS support.
  - Serial no longer says Python 3.11+.
- **Node:** `.nvmrc` = `22.12`. `Rootline.bat` already required 22.12 or newer, and `package.json` `engines` says `>=22.12 <23`. The README now says 22.12 or newer.
- `os.startfile`: nothing left to do (see B1-002 above).

### 6.5 Legacy code
- I took the default and deleted `Test_Automation/OCPP/Test_Ref/` (16 files) in its own commit. Git history keeps it. That also removed the only `* - Copy.py` file.
- `git ls-files "* - Copy*"` prints nothing. The plan's `git ls-files "*Copy*"` still matches `src/components/ui/CopyText.tsx`, a real component, so I used the `" - Copy"` pattern that the finding means.

### 6.6 Workbook out of the bundle
- `npm run gen:workbook` now writes `public/data/ac-charger-workbook.json` (171 kB). I checked its output is byte-identical to the data in the old `src/data/acChargerWorkbook.ts`, which is deleted.
- `applyBundledWorkbook()` fetches the JSON only when the library still has to be added: never before on this PC, and no "Imported …" activity entry. The result is cached in memory. A failed fetch adds nothing and is retried next time.
- The release server already serves `.json`. `public/` is copied into `dist/`, and `git archive` includes it.

| Chunk (`vite build`) | Before | After |
|---|---|---|
| `PageHeader-*.js` (shared, loaded on every page; held the workbook) | 287.10 kB (65.16 kB gzip) | **128.68 kB (42.65 kB gzip)** |
| `index-*.js` (entry) | 247.17 kB | 247.17 kB |
| `data/ac-charger-workbook.json` | in the JS | 170.7 kB, fetched once |

- **Not done as written: "seeding no longer copies the workbook into the records DB; records reference workbook items by ID".** The library is still copied once into the records, as before. See Decisions.

### 6.7 Text from the manifest and config
- **Agent:** `GET /v1/tools` gains `webUrl` for web tools, read from `config.json` ports, whether the tool is running or not (tested).
- **Tool page, How to Start:** shows that address and "Logs, reports and sessions: In your Rootline data folder → `<CODE>`" for every tool in `tools.json`.
- **`seed.ts`:** the built-in usage texts no longer name ports or `Test_Automation\…\logs` folders.
- **Existing installs:** `db.ts` replaces a saved built-in usage text only if it still names `127.0.0.1:<port>` or a `Test_Automation\` path. Text a user wrote stays.
- **README table:**
  - `tools.json` entries gain `requires`, added to `shared/tools.schema.json` as optional.
  - `scripts/gen-readme-tools.mjs` writes the README tool table between `<!-- tools:start -->` and `<!-- tools:end -->` (name with README link, how it opens, what else it needs).
  - `npm run gen:readme` and `npm run check:readme` were added. `--check` exits 1 when the table is stale (for Phase 7 CI).
- **README intro:** "five test tools" became "the test tools … (listed below)". The generated block states the count (12).
- **Stale README sections rewritten:**
  - Records are now on disk, not in the browser.
  - `Package.bat` now zips what git tracks, into `dist-release\`.
  - `ROOTLINE_LAUNCH_ROOTS` was removed; it no longer exists, since the agent launches only `tools.json` entries.

### 6.8 Small items
- **One root `ruff.toml`** (88 columns; excludes `.venv` and the vendored `OCPP/ocpp/**`) replaces the two `.flake8` files.
  - pycodestyle (E/W) stays on for OCPP and RMS, the only tools that had flake8. Phase 5's OCPP code was reformatted to 88 columns with `ruff format`; the older files were already black-clean.
  - The other tools get pyflakes plus the Phase 6 rules. Reformatting them is out of scope.
- **Ruff as the dev dependency:** `ruff` replaces `flake8` in the OCPP and RMS dev requirements and OCPP's `pyproject.toml`. It is an optional `lint` extra in `_common`, and the READMEs name it.
- **DLB terminal monitor:** `print("\033[2J\033[H", end="")`, with `os.system("")` once at startup to turn on VT mode.
- **Bind rule (Phase 5):** the `reviewed-bind` marker may now sit on any line of a call, because `ruff format` moved one.

## Verify results

| Command | Result |
|---|---|
| `ruff check Test_Automation` (root `ruff.toml`) | pass: All checks passed |
| `_common` `pytest` | pass: 94 |
| Thermal `pytest` / Serial / EV_Simulator / Oscilloscope / Energy Meter / Calibration / DLB / Bluetooth (`unittest`) | pass: 5 / 64 / 31 / 175 / 66 / 39 / 91 / 156 |
| RMS `pytest` | pass: 264. One full run had a timing failure in `test_an_auth_packet_before_the_reboot_does_not_start_the_count` (a 10 ms timer) while a build ran in parallel; `test_automation.py` then passed 3 of 3. |
| OCPP `pytest` | pass: 507, after fixing a race in `test_the_log_follows_a_charger_through_the_public_address` (it now waits for "CP001 disconnected" as well as for the relay's close; the two are logged on different threads). Before the fix it failed in 2 of 4 full runs. |
| EVAC `unittest` | pass: 225 |
| Load_Sim `load_sim_test.py`, `ev_sim_test.py`, `rootline_session_test.py` | pass: ALL PASSED in each |
| Load_Sim `recovery_test.py` | pass: ALL PASSED in 4 runs out of 4 after the fix. Before it, "the latch is on disk" failed about 1 run in 2, **also on the code before this phase** (a clean worktree of `d3805ab`: one fail, one pass). The latch is set in memory just before `on_latch` writes the session file; the test now waits for the file. |
| `npm run build` | pass (chunk sizes above) |
| `npm run lint`, `npm run check:data`, `npm run check:readme` | pass |
| `npx vitest run` | pass: 30 (3 new in `bundledWorkbook.test.ts`) |
| `npm run test:agent` | pass: 49 (`webUrl` asserted in `tools.test.mjs`) |
| `git ls-files "* - Copy*"` | nothing |

## Acceptance steps from 03

None apply to this phase directly.

## Needs bench check

- **Load_Sim restart cap:** kill `load_sim` five times during an active run. The window should say it stopped after 5 restarts and point to `LOAD-SIM.log`. A run that lasts over 10 minutes should reset the count.
- **DLB terminal monitor** (`dlb_monitor.py` on a live log): the screen clears and redraws in a Windows Terminal and in the old console host.

## Found, not fixed

- **Still flaky under load:**
  - RMS `test_an_auth_packet_before_the_reboot_does_not_start_the_count` (a 10 ms timer);
  - EVAC `CsmsUploadsNeedARun` (Phase 5 report).

  Both pass when re-run. Phase 7 CI should give them retries, or they should wait on events instead of timers. The OCPP tunnel test and the Load_Sim latch check were fixed in this phase.
- **Long lines:** pycodestyle (line length) is not enforced outside OCPP and RMS. About 430 lines are over 120 columns, most of them in EVAC and Load_Sim.
- **Workbook description:** the EVAC tool description in `seed.ts` still says "120 catalogue tests". Since 2026-12-10 the catalogue holds only the new test cases (EVAC README). That is product text for the owner to confirm, not a port or a path.

## Decisions taken

| Decision | Reason |
|---|---|
| The AC charger library is still copied once into the records; only its data source moved out of the bundle | Its cases are editable records that executions, issues and the Excel round-trip refer to by record ID. Read-only references would need a data-model change across Validation, which is beyond a cleanup phase. The bundle saving, the point of B10-003, is achieved. |
| BLE001 is exempted per folder for EVAC and Load_Sim instead of 130 inline comments | Catching every error at the boundary is the documented design of both tools, so one written reason covers each. |
| E/W stay limited to OCPP and RMS | They were the only tools under flake8. Reformatting ten tools would hide the Phase 6 changes in noise. |
| Console tools keep `print` (per-file ignore with a reason) | For them, the console is the user interface; log lines with timestamps would make it worse. |
| `Test_Ref` deleted rather than archived | The phase default. Git history keeps it, and nobody asked to keep it visible. |
| `require_windows` sits next to `check_config`, after logging starts | One place per entry point. Nothing before it uses a Windows-only API. |
| Commits use the branch's existing author (`Abhishek1 <abhishek1@exicom.in>`) through `git -c` | No git identity is configured on this PC (as in Phase 5). |
