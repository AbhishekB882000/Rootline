# Rootline — Final Correction Plan

Companion to [01_Review_Report.md](01_Review_Report.md). Finding IDs refer to that report.
> **Changed by implementation (December 2026).** The boxes below are ticked where the work is done; the phase that did it is in brackets (reports in `docs/implementation/reports/`). Three decisions replaced parts of this plan:
> - **D1:** the Rootline agent (`agent/`, `127.0.0.1:47800`) is the only local API. The `server/api/*.ts` routes and `GET /api/health` in the tables below were not built; the agent's `/v1/...` API does that work ([04_Local_Agent_Design.md](04_Local_Agent_Design.md)).
> - **D2:** `server/serve.mjs` serves `dist/` only (static files, no `/api`).
> - **D3:** portal records live on disk in `{dataRoot}\portal\db.json`, read and written through the agent; browser storage is a read-only cache.
>
> Open boxes are owner actions (Phase 8) or items left for the next release.

Work top to bottom. A group is done only when every box in it is ticked and the matching acceptance steps in [03_Fresh_Machine_Acceptance_Test.md](03_Fresh_Machine_Acceptance_Test.md) pass.

## Group 1 — Must fix before commit

These stop secrets and machine state from entering git. Do them today, before any `git add`.

- [x] **B5-001** Add to `.gitignore`: `**/*_Certs/`, `**/*.key`, `**/*key*.txt`, `*.pem` (keep `!**/tests/fixtures/**`), `Test_Automation/**/*_settings.json`, `**/profiles.json`, `Test_Automation/EVAC Testing/config/*_installed.json`. *(Phase 0)*
- [x] **B5-001** Confirm with `git check-ignore -v "Test_Automation/EVAC Testing/Prod_RMS_Certs/mqtts_client_key.txt"`; it must print a matching rule. *(Phase 0)*
- [ ] **B5-001** Report to the RMS owner that the production client key has been in every `Package.bat` zip, and request revocation and re-issue. *(owner action, P8 8.1: confirm the re-issue)*
- [x] **A1-001** `git rm --cached Test_Automation/Load_Sim/load_sim_settings.json`, and add `load_sim_settings.defaults.json`. *(Phase 0)*
- [x] **B7-004** Commit the ~40 modified files in reviewed, topic-sized commits. Leave nothing untracked except ignored files. *(Phase 0)*
- [x] Install a pre-commit hook with `gitleaks protect --staged`. *(Phase 0 (`CONTRIBUTING.md`))*

## Group 2 — Must fix before build

These are the shared foundations. Every later fix depends on them.

### New shared modules to create

**Python:** `Test_Automation/_common/rootline_common/`, an installable package. Each tool's launcher runs `pip install -e ..\_common`.

| Module | Responsibility | Tests (in `_common/tests/`) |
|---|---|---|
| `config.py` | Load and validate `%APPDATA%\Rootline\config.json` (via `platformdirs.user_config_dir("Rootline", appauthor=False)`). Schema: `data_root`, `ports{}`, `certs_dir`, `roles{}`. Raises `ConfigError(field, reason, fix)`. | Missing file, bad JSON, wrong types, unknown keys warned. |
| `paths.py` | `install_dir()`, `user_config_dir()`, `user_log_dir()` (`%LOCALAPPDATA%\Rootline\logs`), `data_root()` (raises `DataRootNotSet`), `ensure_data_root()` (mkdir, write probe, ≥1 GB free, not inside `install_dir()`, logs "recreated", raises `DataRootUnavailable(path, reason)`, **never falls back**), `session_dir(tool, start)` → `{root}/{TOOL}/{YYYY-MM}/{stem}/`. | Not set, deleted then recreated, unplugged drive letter, read-only folder, inside the install dir, path with spaces and non-ASCII characters. |
| `timeutil.py` | `now()` → aware local `datetime` (`datetime.now().astimezone()`), `iso(dt)`. The only allowed clock. | Has an offset. |
| `naming.py` | `session_stem(tool, device, start)` → `TOOL_DEVICE_YYYY-MM-DD_HH-MM-SS_UTC+HHMM`, `unique(path)` (`_2`, `_3`, opened with `"x"`). | Illegal characters stripped, sortable, collision gives `_2`, no `:` anywhere. |
| `session.py` | `Session.start(tool, device_id)`: takes one `start` time, creates the folder, writes `session.json` `{status:"running", start, tool, device, operator, app_version, host}`, and appends to `{root}/sessions_index.json` (atomic tmp + `os.replace`, with `msvcrt.locking`). `.finish(status, summary)` writes end, duration and exit status. `.mark_failed(reason)`. A context manager whose `__exit__` writes `aborted` on exceptions. | Start twice in the same second, crash produces `aborted`, index updated atomically. |
| `lifecycle.py` | `install_shutdown(cb)`: SIGINT, SIGBREAK and the Win32 console control handler (close, logoff, shutdown). | Simulated signal calls `cb` once. |
| `applog.py` | `setup(tool)` adds a rotating file handler (5 MB × 5) in `user_log_dir()` plus a console handler. | A file is created. |
| `web.py` | `local_only(app)`: Host, Origin and JSON guard (the existing RMS/OCPP/DLB code, moved here). `error_response(exc)` returns an incident ID and never a traceback. | Evil Origin or Host gives 403. |
| `platform.py` | `open_folder(path)` for Windows, macOS and Linux. | — |

**Node/TS (portal):**

| File | Responsibility |
|---|---|
| `src/config.ts` | `APP_VERSION`, `API_BASE` (`import.meta.env.VITE_API_BASE_URL ?? ''`), and the storage key names. These are the only constants used by services. |
| `src/lib/sessionHistory.ts` | A ring buffer of 2 metadata entries under `rootline.sessions.v1`. Wrapped in try/catch, versioned schema, reset on a bad schema, synced across tabs through the `storage` event, filled from `GET /api/sessions?limit=2`, and it never deletes files. Tests in `sessionHistory.test.ts` (vitest). |
| `src/lib/storage.ts` | `writeStored` returns `boolean`. A new `writeCritical()` throws `StorageWriteError`. |
| `server/serve.mjs` | The production static server for `dist/`, bound to `127.0.0.1:5173` with strict port, hosting `/api/tools/*`, `/api/db`, `/api/sessions` and `/api/data-root`. |
| `server/api/*.ts` | Launch by tool ID from `Test_Automation/tools.json`, a per-start token, an audit log, status, stop (`taskkill /T`), a data-root picker (PowerShell `FolderBrowserDialog`), and the disk DB with an atomic write and `.bak` rotation. |

### Fix items

- [x] **A1-003 / B10-001** Create `rootline_common` with tests (above). Add a CI grep that bans `APP_DIR / "logs"`, `datetime.now()` and `time.strftime(` outside `_common` (an allow-list for display-only code). *(Phase 1; the bans are `test_repo_rules.py`)*
- [x] **A5-001 (short term)** `vite.config.ts`: `server: { host: 'localhost', port: 5173, strictPort: true }`, plus the same under `preview`. Add the persist-failure banner (B9-001). Guard against corrupt data with a backup key and no auto-persist of seed data. Add the `storage` event listener. *(Phases 1 and 4: superseded by records on disk through the agent (D3))*
- [x] **B1-001** Add `engines` and `.nvmrc` (22). Use one Python version (3.12) in every launcher. Generate `requirements.lock` per tool and install with `--require-hashes`. *(Phase 1)*
- [x] **B1-004** Add `setlocal EnableExtensions` to every `.bat`. Better: generate the 3-line tool `.bat` files from `_common/launch_tool.cmd`. *(Phase 1: one launcher, `_common/launch_tool.cmd`)*
- [x] **B7-002** Add a `VERSION` file, `__APP_VERSION__` shown in the user menu, `CHANGELOG.md`, and git tags. *(Phases 1, 4 and 7)*
- [x] **B10-002** Remove or archive `Test_Automation/OCPP/Test_Ref/`. *(Phase 6)*
- [x] **B10-003** Move the bundled workbook to `public/data/*.json` and load it lazily. *(Phase 6)*

## Group 3 — Must fix before deployment (before anyone else installs it)

### Deployed portal (reported 2026-12-14)

- [x] **B2-004 step 1** Add `GET /api/health` → `{launcher: true, version}` in the Vite plugin and in `serve.mjs`. Add `toolsService.launcherAvailable()` with a 2 s timeout. On a host without the launcher, disable Launch and show "Launching tools works only in the local portal on the test PC. Double-click Rootline.bat there, then open http://localhost:5173." Treat 404, 405 and non-JSON answers as "no launcher here". *(Phases 3 and 4: changed by implementation, the agent's `/v1/health` and the five agent states (D1))*
- [ ] **B2-004 step 3 / A2-002** Before the hosted URL is shared with anyone: put Cloudflare Access (or SSO) in front of it, and tell users that hosted records and local records are separate until the server store exists. *(the actor part in Phase 4; Cloudflare Access is an owner action, P8 8.2. Records are no longer separate: hosted and local use the same disk store through the agent)*
- [x] **B2-004 step 2 (required: owner decision 2026-12-14, engineers must launch from the hosted URL)** Build the Rootline local agent per [04_Local_Agent_Design.md](04_Local_Agent_Design.md): bound to 127.0.0.1 only, CORS for the exact hosted origin, Private/Local Network Access handling, pairing token, launch by tool ID, status/stop, audit log. Step 1's hosted-mode message stays as the "agent not running / not paired" state. *(Phase 3)*

### Security

- [x] **B5-002** Sanitise the EVAC mock CSMS upload (basename, `safe_name`, resolve check, size cap, `"xb"`, token path). Add the regression tests from the finding. *(Phase 0)*
- [x] **B5-003 / A2-001** Both CSMS: bind to the chosen adapter by default, add a charger-ID allow-list, optional OCPP Basic auth, and a random tunnel path. *(Phase 5)*
- [x] **A2-003 / B5-004** `rootline_common.web.local_only` in EVAC (and refactor RMS, OCPP and DLB to use it). *(Phases 0 and 2)*
- [x] **A2-004** Launcher accepts a tool ID only, through the `tools.json` manifest, with a token and `audit.log`. *(Phase 3 (the agent))*
- [x] **A2-002** Actor = Windows account, never the previous record's actor. Local `roles.json`. Erase, import, launcher edits and data-root changes require admin. *(Phases 3 and 4)*
- [x] **B5-005** No tracebacks in EVAC responses. *(Phases 0 and 2)*
- [x] **B5-006** Remove `log_file_path` from the RMS API; the path is derived from the session. *(Phase 2)*
- [x] **B6-002** Safe defaults. Decide and document DLB `allow_unsafe_werkzeug`. *(Phase 5: DLB stays on Werkzeug, 127.0.0.1 only)*

### Data folder, naming and sessions (Part A)

- [x] **A4-001** Every tool calls `ensure_data_root()` before writing anything. GUI tools show a blocking "Choose data folder" dialog. The portal launch returns `412 data_root_not_set` and the setup dialog uses the Node-side folder picker. An admin-only Settings screen changes the folder, with an audit entry. *(Phases 2, 3 and 4)*
- [x] **A1-001** Move per-user settings to `%APPDATA%\Rootline\<tool>\settings.json`, with a one-time migration from the old files. *(Phase 2)*
- [x] **A1-002** Remove the silent fallbacks in Serial (`main_window.py:240-242`) and Load_Sim (`load_sim.py:192-194`). *(Phase 2)*
- [x] **A3-001** Thermal Logger: a session CSV named at start, line-buffered; xlsx built at stop with an atomic replace; console-close handler. *(Phase 2)*
- [x] **A3-002** Load_Sim, OCPP CSMS, RMS: session-scoped files in `session_dir()`. Per-day rolling files only inside the session folder. *(Phase 2)*
- [x] **A3-003** Energy Meter: stream to the session CSV from Connect. *(Phase 2)*
- [x] **A3-004 / A3-005** Every tool uses `timeutil.now()` once per session and `naming.session_stem`. *(Phase 2)*
- [x] **A3-006** `naming.unique` for Bluetooth exports. *(Phase 2)*
- [x] **A5-002** Every tool uses `Session`. The portal shows the last 2 sessions from `/api/sessions`. *(Phases 2 to 4: from the agent's `/v1/sessions`)*
- [x] **A5-001 (full)** Disk-backed portal DB at `<dataRoot>/portal/db.json`, with localStorage as a cache only. *(Phases 3 and 4)*
- [x] **A5-003** Daily automatic portal backup (keep 14). *(Phase 3)*

### Robustness

- [x] **B3-001** Load_Sim write errors are counted and shown, and mark the session failed. Ruff S110 is on, with an allow-list for the other 45 sites, each reviewed. *(Phases 2 and 6)*
- [x] **B3-002** The size cap applies only inside the current session; deletions are recorded. *(Phase 2)*
- [x] **B4-001** `lifecycle.install_shutdown` in every tool. RMS power-plan restore on next start. *(Phase 2)*
- [x] **B4-002** Load_Sim restart cap (5). *(Phase 6)*
- [x] **B4-003 / B2-002** Portal tool status and Stop (`taskkill /T`, graceful first). Fetch timeout of 10 s. *(Phases 3 and 4)*
- [x] **B2-001** Production portal = `npm run build` + `node server/serve.mjs`. Rootline.bat uses `npm ci`. *(Phase 4)*
- [x] **B2-003** Configurable ports, a clear message on a busy port, and each tool registers its actual URL. *(Phases 2, 3 and 6)*

### Release mechanics

- [x] **B7-003** `Package.bat` → `git archive`. Release zips are built only by CI from a tag. *(Phases 0 and 7)*
- [x] **B7-001** CI: `npm ci`, `tsc -b`, `eslint`, `vite build`, `vitest`, `ruff`, `pytest` (windows + ubuntu), `gitleaks`, `npm audit --audit-level=high`, `pip-audit`. *(Phase 7 (first GitHub run: owner))*
- [x] **B8-001 / B8-002** Tests for all of `rootline_common`, `sessionHistory`, and the config validator, running in the CI matrix. *(Phase 7)*
- [x] **B6-001** `.env.example` and the config schema validated at startup. *(Phases 1 and 5)*
- [ ] Run [03_Fresh_Machine_Acceptance_Test.md](03_Fresh_Machine_Acceptance_Test.md) on a clean PC, signed off by an engineer other than the author. *(owner and a non-author tester, P8 8.3)*

## Group 4 — Next iteration

- [x] **B1-002** `platform.open_folder`. State "Windows only" per tool in the README. *(Phase 6)*
- [x] **B3-003** `print` → `logging` (ruff T20) outside CLI tables. *(Phase 6)*
- [x] **B3-004** OCPP: one log handle per session. *(Phase 2)*
- [x] **B9-002 / B10-004** Generate the tool descriptions and the README table from `tools.json`. *(Phase 6)*
- [x] **A1-004** Find cloudflared through `ProgramFiles` environment variables plus a config override. *(Phase 5)*
- [x] **B1-003** Node ≥ 22.12 only. *(Phase 6)*
- [ ] NITs from the report. *(the ones listed in the Phase 6 report; the rest are not done)*
- [ ] Future-risk items R4 (shared server store) and R10 (hosted architecture) as design documents, before anyone proposes Cloudflare hosting. *(not done: next release (P8 8.9))*

## Files that must be refactored to use the new modules

| File | Change |
|---|---|
| `Test_Automation/Bluetooth/ble_ate/config.py:68,150-152`, `command_function/settings.py:16` | Paths from `rootline_common.paths`; reports go into the session dir. |
| `Test_Automation/Bluetooth/ble_ate/brownout/runner.py:115,520`, `brownout/report.py:361`, `command_function/ui/*` | `Session` + `naming`. |
| `Test_Automation/Calibration/calibration/paths.py`, `session.py:82-88` | `paths` + `Session`. |
| `Test_Automation/DLB/dlb_monitor.py:17`, `logger.py:37-52`, `app.py:21,50-58,237` | `paths`, `naming`, `Session`, `web.local_only`. |
| `Test_Automation/EVAC Testing/evac/paths.py`, `core/results.py:33-43`, `ocpp/csms.py:55,510-528`, `web/app.py`, `drivers/csms_driver.py:30,70-84`, `profile.py:31` | `paths`, `Session` (keep the collision logic, move it into `naming.unique`), the upload fix, `web.local_only`, bind and tunnel changes. |
| `Test_Automation/EV_Simulator/ev_simulator/paths.py` | `paths`. |
| `Test_Automation/Energy Meter/energy_meter/paths.py`, `app.py:229,239` | `paths` + session streaming. |
| `Test_Automation/Load_Sim/logfile.py`, `recorder.py:33,40`, `ev_sim.py:421`, `test_sequencer.py:130`, `load_sim.py:64,192-194`, `Load_Sim.bat:9-15` | `paths`, `Session`, error surfacing, cap scope, restart cap. |
| `Test_Automation/OCPP/csms/__main__.py:23-25`, `state.py:326-375`, `server.py:230`, `web.py:52-60` | `paths`, per-session logs, bind, `web.local_only`. |
| `Test_Automation/Oscilloscope/oscilloscope/paths.py` | `paths` + `Session`. |
| `Test_Automation/RMS/app.py:33,109-117`, `mqtt_session.py:117-128,318`, `power.py`, `profiles.json` | `paths`, `Session`, remove `log_file_path`, power-plan restore, profiles moved to the user config. |
| `Test_Automation/Serial/serial_dbg/config.py`, `ui/main_window.py:240-258` | `paths`, no fallback, `Session`. |
| `Test_Automation/Thermal_Logger/thermal_logger.py:31,175-247,286,341` | `paths`, CSV session file, `lifecycle`. |
| `server/toolLauncher.ts` → `server/api/*.ts` + `server/serve.mjs` | Launch by ID, token, audit, status/stop, data root, disk DB, `GET /api/health` (B2-004). |
| `src/services/toolsService.ts:133-151`, `src/features/tools/ToolsPage.tsx` | `launcherAvailable()`, hosted-mode message, Launch disabled when there is no launcher (B2-004). |
| `src/services/db.ts`, `src/lib/storage.ts`, `src/services/toolsService.ts`, `src/components/layout/UserMenu.tsx`, `vite.config.ts`, `Rootline.bat`, `Package.bat`, `.gitignore`, `package.json` | As listed in groups 1–3. |
