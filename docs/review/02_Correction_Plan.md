# Rootline — Final Correction Plan

Companion to [01_Review_Report.md](01_Review_Report.md). Finding IDs refer to that report.
Work top to bottom. A group is done only when every box in it is ticked and the matching acceptance steps in [03_Fresh_Machine_Acceptance_Test.md](03_Fresh_Machine_Acceptance_Test.md) pass.

## Group 1 — Must fix before commit

These stop secrets and machine state from entering git. Do them today, before any `git add`.

- [ ] **B5-001** Add to `.gitignore`: `**/*_Certs/`, `**/*.key`, `**/*key*.txt`, `*.pem` (keep `!**/tests/fixtures/**`), `Test_Automation/**/*_settings.json`, `**/profiles.json`, `Test_Automation/EVAC Testing/config/*_installed.json`.
- [ ] **B5-001** Confirm with `git check-ignore -v "Test_Automation/EVAC Testing/Prod_RMS_Certs/mqtts_client_key.txt"`; it must print a matching rule.
- [ ] **B5-001** Report to the RMS owner that the production client key has been in every `Package.bat` zip, and request revocation and re-issue.
- [ ] **A1-001** `git rm --cached Test_Automation/Load_Sim/load_sim_settings.json`, and add `load_sim_settings.defaults.json`.
- [ ] **B7-004** Commit the ~40 modified files in reviewed, topic-sized commits. Leave nothing untracked except ignored files.
- [ ] Install a pre-commit hook with `gitleaks protect --staged`.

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

- [ ] **A1-003 / B10-001** Create `rootline_common` with tests (above). Add a CI grep that bans `APP_DIR / "logs"`, `datetime.now()` and `time.strftime(` outside `_common` (an allow-list for display-only code).
- [ ] **A5-001 (short term)** `vite.config.ts`: `server: { host: 'localhost', port: 5173, strictPort: true }`, plus the same under `preview`. Add the persist-failure banner (B9-001). Guard against corrupt data with a backup key and no auto-persist of seed data. Add the `storage` event listener.
- [ ] **B1-001** Add `engines` and `.nvmrc` (22). Use one Python version (3.12) in every launcher. Generate `requirements.lock` per tool and install with `--require-hashes`.
- [ ] **B1-004** Add `setlocal EnableExtensions` to every `.bat`. Better: generate the 3-line tool `.bat` files from `_common/launch_tool.cmd`.
- [ ] **B7-002** Add a `VERSION` file, `__APP_VERSION__` shown in the user menu, `CHANGELOG.md`, and git tags.
- [ ] **B10-002** Remove or archive `Test_Automation/OCPP/Test_Ref/`.
- [ ] **B10-003** Move the bundled workbook to `public/data/*.json` and load it lazily.

## Group 3 — Must fix before deployment (before anyone else installs it)

### Deployed portal (reported 2026-12-14)

- [ ] **B2-004 step 1** Add `GET /api/health` → `{launcher: true, version}` in the Vite plugin and in `serve.mjs`. Add `toolsService.launcherAvailable()` with a 2 s timeout. On a host without the launcher, disable Launch and show "Launching tools works only in the local portal on the test PC. Double-click Rootline.bat there, then open http://localhost:5173." Treat 404, 405 and non-JSON answers as "no launcher here".
- [ ] **B2-004 step 3 / A2-002** Before the hosted URL is shared with anyone: put Cloudflare Access (or SSO) in front of it, and tell users that hosted records and local records are separate until the server store exists.
- [ ] **B2-004 step 2 (required: owner decision 2026-12-14, engineers must launch from the hosted URL)** Build the Rootline local agent per [04_Local_Agent_Design.md](04_Local_Agent_Design.md): bound to 127.0.0.1 only, CORS for the exact hosted origin, Private/Local Network Access handling, pairing token, launch by tool ID, status/stop, audit log. Step 1's hosted-mode message stays as the "agent not running / not paired" state.

### Security

- [ ] **B5-002** Sanitise the EVAC mock CSMS upload (basename, `safe_name`, resolve check, size cap, `"xb"`, token path). Add the regression tests from the finding.
- [ ] **B5-003 / A2-001** Both CSMS: bind to the chosen adapter by default, add a charger-ID allow-list, optional OCPP Basic auth, and a random tunnel path.
- [ ] **A2-003 / B5-004** `rootline_common.web.local_only` in EVAC (and refactor RMS, OCPP and DLB to use it).
- [ ] **A2-004** Launcher accepts a tool ID only, through the `tools.json` manifest, with a token and `audit.log`.
- [ ] **A2-002** Actor = Windows account, never the previous record's actor. Local `roles.json`. Erase, import, launcher edits and data-root changes require admin.
- [ ] **B5-005** No tracebacks in EVAC responses.
- [ ] **B5-006** Remove `log_file_path` from the RMS API; the path is derived from the session.
- [ ] **B6-002** Safe defaults. Decide and document DLB `allow_unsafe_werkzeug`.

### Data folder, naming and sessions (Part A)

- [ ] **A4-001** Every tool calls `ensure_data_root()` before writing anything. GUI tools show a blocking "Choose data folder" dialog. The portal launch returns `412 data_root_not_set` and the setup dialog uses the Node-side folder picker. An admin-only Settings screen changes the folder, with an audit entry.
- [ ] **A1-001** Move per-user settings to `%APPDATA%\Rootline\<tool>\settings.json`, with a one-time migration from the old files.
- [ ] **A1-002** Remove the silent fallbacks in Serial (`main_window.py:240-242`) and Load_Sim (`load_sim.py:192-194`).
- [ ] **A3-001** Thermal Logger: a session CSV named at start, line-buffered; xlsx built at stop with an atomic replace; console-close handler.
- [ ] **A3-002** Load_Sim, OCPP CSMS, RMS: session-scoped files in `session_dir()`. Per-day rolling files only inside the session folder.
- [ ] **A3-003** Energy Meter: stream to the session CSV from Connect.
- [ ] **A3-004 / A3-005** Every tool uses `timeutil.now()` once per session and `naming.session_stem`.
- [ ] **A3-006** `naming.unique` for Bluetooth exports.
- [ ] **A5-002** Every tool uses `Session`. The portal shows the last 2 sessions from `/api/sessions`.
- [ ] **A5-001 (full)** Disk-backed portal DB at `<dataRoot>/portal/db.json`, with localStorage as a cache only.
- [ ] **A5-003** Daily automatic portal backup (keep 14).

### Robustness

- [ ] **B3-001** Load_Sim write errors are counted and shown, and mark the session failed. Ruff S110 is on, with an allow-list for the other 45 sites, each reviewed.
- [ ] **B3-002** The size cap applies only inside the current session; deletions are recorded.
- [ ] **B4-001** `lifecycle.install_shutdown` in every tool. RMS power-plan restore on next start.
- [ ] **B4-002** Load_Sim restart cap (5).
- [ ] **B4-003 / B2-002** Portal tool status and Stop (`taskkill /T`, graceful first). Fetch timeout of 10 s.
- [ ] **B2-001** Production portal = `npm run build` + `node server/serve.mjs`. Rootline.bat uses `npm ci`.
- [ ] **B2-003** Configurable ports, a clear message on a busy port, and each tool registers its actual URL.

### Release mechanics

- [ ] **B7-003** `Package.bat` → `git archive`. Release zips are built only by CI from a tag.
- [ ] **B7-001** CI: `npm ci`, `tsc -b`, `eslint`, `vite build`, `vitest`, `ruff`, `pytest` (windows + ubuntu), `gitleaks`, `npm audit --audit-level=high`, `pip-audit`.
- [ ] **B8-001 / B8-002** Tests for all of `rootline_common`, `sessionHistory`, and the config validator, running in the CI matrix.
- [ ] **B6-001** `.env.example` and the config schema validated at startup.
- [ ] Run [03_Fresh_Machine_Acceptance_Test.md](03_Fresh_Machine_Acceptance_Test.md) on a clean PC, signed off by an engineer other than the author.

## Group 4 — Next iteration

- [ ] **B1-002** `platform.open_folder`. State "Windows only" per tool in the README.
- [ ] **B3-003** `print` → `logging` (ruff T20) outside CLI tables.
- [ ] **B3-004** OCPP: one log handle per session.
- [ ] **B9-002 / B10-004** Generate the tool descriptions and the README table from `tools.json`.
- [ ] **A1-004** Find cloudflared through `ProgramFiles` environment variables plus a config override.
- [ ] **B1-003** Node ≥ 22.12 only.
- [ ] NITs from the report.
- [ ] Future-risk items R4 (shared server store) and R10 (hosted architecture) as design documents, before anyone proposes Cloudflare hosting.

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
