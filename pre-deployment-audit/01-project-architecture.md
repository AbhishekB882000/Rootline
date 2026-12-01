# 01. Project architecture (Phase 1: Discovery)

Audit date: 2026-11-24. Read-only. Every finding ID used here is defined in the report for its area (02 to 09).

## Scope and method

- **Read:**
  - all of `src/`, `server/`, `scripts/` and the root configuration;
  - the Python tools under `Test_Automation/` (three read-only review passes; their Critical and High claims were re-checked against the code).
- **Not read**, on purpose:
  - anything outside `D:\Automation\Rootline`;
  - log, capture, session and report folders (`logs/`, `Logs/`, `captures/`, `sessions/`, `reports/`, `csms_data/`), which hold private test data;
  - third-party code in `node_modules/` and `.venv/`, except to confirm framework behaviour where it matters (cited).
- **No git history.** There is no `.git` folder anywhere in the project and `git` is not installed on this PC. History cannot be checked for leaked secrets, and there is no record of who changed what (see DEP-001).

## 1. What the project is today

| Part | What it is | Where it runs |
|---|---|---|
| **Rootline portal** | React single-page app: tasks, issues, validation, production, field, knowledge base, tools, automation, learning | The engineer's browser. Served by the Vite **development** server started by `Rootline.bat` |
| **Portal data** | One JSON document in the browser's `localStorage` (`rootline.db.v1`) | Inside that one browser profile. Nothing is stored on a server |
| **Tool launcher** | `POST /api/tools/launch`, a Vite plugin that starts `.bat/.cmd/.exe` files on the PC running Vite | The engineer's PC (Windows only) |
| **Test tools** (8) | Python desktop and local-web tools that talk to chargers and lab equipment over BLE, USB-serial, RS485/Modbus, CAN, OCPP WebSocket and MQTT | The engineer's PC, with the hardware plugged in |

The portal was built as a **Phase 1 UI foundation** (CLAUDE.md "Phase 1 scope"). A real database, authentication and sync are explicitly out of scope. The code says so too: `src/services/dataService.ts:9` reads "until a real backend exists".

**What this means for the deployment goal.** "Available to many users over the internet" cannot mean sharing one set of records, because there is nothing on a server to share (ARCH-001). Hosting the build as it is would give every visitor their own empty, private portal stored in their own browser.

## 2. Languages, versions and tooling

### Portal

Installed versions come from `node_modules/*/package.json`.

| Item | Version | Source |
|---|---|---|
| Node.js (this PC) | 24.21.0 | `node --version` |
| Node.js required | 20.19+ or 22.12+ | `Rootline.bat:12`. Not declared in `package.json` (no `engines`) |
| TypeScript | 6.0.3 | strict mode: `tsconfig.app.json:17` |
| React / React DOM | 19.3.1 | |
| React Router | 8.5.0 | browser history routing: `src/app/router.tsx:22` |
| TanStack Query | 5.105.0 | `src/main.tsx:9-11` |
| Vite (with Rolldown 1.2.15) | 8.3.5 | `vite.config.ts` |
| Tailwind CSS | 4.3.3 | |
| Recharts | 3.10.1 | |
| ExcelJS | 4.4.0, pinned exactly | loaded lazily: `src/services/testWorkbook.ts:47` |
| lucide-react | 1.61.0 | |
| ESLint / typescript-eslint | 10.13.0 / 8.72.1 | `eslint.config.js` |
| tsx | 4.23.15 | runs `scripts/*.ts` |

The Python tools are described in §12.

### npm scripts (`package.json:6-13`)

| Script | Command | Writes |
|---|---|---|
| `dev` | `vite` | nothing |
| `build` | `tsc -b && vite build` | `dist/`, `node_modules/.tmp/*.tsbuildinfo` |
| `lint` | `eslint .` | nothing |
| `preview` | `vite preview` | nothing |
| `check:data` | `tsx … scripts/check-fixtures.ts` | nothing |
| `gen:workbook` | `tsx … scripts/generate-bundled-workbook.ts` | `src/data/acChargerWorkbook.ts` |

## 3. How it runs locally today

| What | Command | Address |
|---|---|---|
| Portal | `Rootline.bat` → `node node_modules\vite\bin\vite.js --open` (`Rootline.bat:34`) | `http://localhost:5173` (Vite's default, listening on localhost only; the next free port if 5173 is taken). No port or host is set in `vite.config.ts` |
| First run | `Rootline.bat:21-30` runs `npm install` when `node_modules` doesn't work | npm registry |
| Each tool | its own `.bat` in its folder, or **Launch** in the portal | see §12 |
| Zip for a colleague | `Package.bat` | writes `..\Rootline_<date>.zip` |

## 4. Directory structure

| Path | Responsibility |
|---|---|
| `src/app/router.tsx` | routes. Each module is lazy-loaded; `/<module>/:id` opens a record |
| `src/components/` | shared UI. `layout/` is the shell, top bar, sidebar, user menu and command palette; `ui/` holds badges, panels, forms and modals; `records/` holds the detail-page building blocks |
| `src/features/<module>/` | the module pages: dashboard, tasks, issues, validation, production, field, knowledge, tools, automation, energy-meter, learning, not-found |
| `src/services/` | the data access layer. `db.ts` is the store and its persistence; there is one service per entity; `dataService.ts` does backup, restore and erase; `toolsService.ts` makes the launch call; `testWorkbook.ts` and `validationExcelService.ts` handle Excel |
| `src/data/` | `seed.ts` (empty collections plus 8 built-in tool records) and `acChargerWorkbook.ts` (8,298 generated lines; the AC charger test library added once per browser) |
| `src/types/` | the data model |
| `src/lib/` | helpers: storage wrappers, URL params, formatting, entity paths |
| `server/toolLauncher.ts` | the only server-side code: the launch endpoint, as a Vite plugin |
| `scripts/` | `check-fixtures.ts` (link integrity) and `generate-bundled-workbook.ts` |
| `public/` | logos and favicon |
| `Test_Automation/<Tool>/` | one self-contained Python tool per folder, each with its own `.venv`, `.bat`, README and tests |

Size, excluding dependencies, logs and captures:

| Area | Lines |
|---|---|
| `src/` | ≈21.7k (8.3k of it is the generated workbook) |
| Bluetooth | 34.4k |
| OCPP | 56.1k |
| RMS | 9.9k |
| Energy Meter | 7.3k |
| Load_Sim | 6.9k |
| Serial | 6.1k |
| DLB | 5.3k |
| Calibration | 3.2k |

## 5. How the parts talk to each other

```mermaid
flowchart LR
  subgraph Browser["Engineer's browser"]
    UI["Rootline SPA<br/>React + TanStack Query"]
    LS[("localStorage<br/>rootline.db.v1")]
    UI <--> |"services/db.ts<br/>whole store saved on every change"| LS
  end
  subgraph PC["Engineer's Windows PC"]
    VITE["Vite dev server :5173<br/>(serves the SPA)"]
    LAUNCH["POST /api/tools/launch<br/>server/toolLauncher.ts"]
    TOOLS["Python tools<br/>(.bat → .venv python)"]
    VITE --- LAUNCH
    LAUNCH -->|"spawn cmd.exe /c tool.bat"| TOOLS
  end
  UI -->|"HTTP (same origin)"| VITE
  UI -->|"fetch JSON"| LAUNCH
  UI -.->|"Open dashboard link<br/>http://127.0.0.1:5000/5100/5200"| TOOLS
  TOOLS -->|"BLE"| CH["Charger"]
  TOOLS -->|"USB-serial / RS485 Modbus / CAN"| LAB["Meters, load module,<br/>serial debug ports"]
  CH -->|"OCPP WebSocket ws://"| TOOLS
  TOOLS -->|"MQTT over TLS via MQTTX CLI"| BROKER["RMS MQTT broker<br/>(external)"]
  UI -.->|"fonts"| GF["fonts.googleapis.com"]
```

There are no background jobs or schedulers in the portal. The only timer is the save debounce (`src/services/db.ts:150-154`). The tools' threads and timers are covered in §12.

## 6. Database

### Portal

- **Technology:** browser `localStorage` (synchronous key/value strings, roughly 5 MB per origin depending on the browser). There is no server database.
- **Main document:** `rootline.db.v1` (`src/services/db.ts:46`). It holds the whole store as one JSON object with 12 arrays: `tasks`, `issues`, `testPlans`, `testSuites`, `testCases`, `testExecutions`, `fieldCases`, `productionCases`, `knowledge`, `tools`, `automationScripts` and `activity` (`db.ts:26-41`).
- **Other keys:**
  - `rootline.user`: the display name (`db.ts:177`);
  - `rootline.theme` (`src/theme/themeContext.ts:7`, `index.html:15`);
  - `rootline.sidebar` (`AppShell.tsx:8`);
  - `rootline.issues.savedFilters` (`SavedFilters.tsx:12`);
  - `rootline.builtInTools.removed` and `rootline.builtInTools.hiddenApplied` (`db.ts:77-79`);
  - `rootline.bundled.acCharger` (`db.ts:167`).
- **Schema:**
  - TypeScript interfaces in `src/types/`. Every record has `id`, `createdAt`, `updatedAt` and `links: EntityRef[]` (`src/types/common.ts:38-43`).
  - Records point to each other with `{type, id}` references, kept in both directions by application code (`db.ts:263-269`, `linksService.ts:77-90`).
  - Parent/child is stored twice: `TestPlan.suiteIds`, `TestSuite.planId` and `caseIds`, `TestCase.suiteId`, `TestExecution.caseId/planId/issueId` (`src/types/validation.ts`).
  - Human keys such as ISS-3 come from max+1 over the collection (`db.ts:227-230`). Internal ids come from a per-tab counter (`db.ts:220-224`).
- **Constraints:** none are enforced by storage. Integrity relies on service code and on `scripts/check-fixtures.ts`, which only checks the seed and the bundled workbook, not users' data.
- **Migrations:** none. The key has a `v1` suffix, but no code reads or upgrades another version. Loading checks only that the known keys are arrays (`db.ts:56-60`) and shallow-merges over the empty seed (`db.ts:68`). See DB-003 and DB-004.
- **Backup:** manual JSON export and import from the user menu (`src/components/layout/UserMenu.tsx:44-67`, `src/services/dataService.ts:16-33`). Nothing is automatic.

The tools' file-based data is covered in §12.

## 7. API endpoints

### Portal

| Method | Path | Handler | Auth | Authz | Input validation | Rate limited |
|---|---|---|---|---|---|---|
| POST | `/api/tools/launch` (prefix match) | `server/toolLauncher.ts:61-92` | **no** | **no**. Only an Origin=Host check when an Origin header is present (`:94-104`) | partial: JSON ≤ 8 KB, `.bat/.cmd/.exe` only, inside the project folder or `ROOTLINE_LAUNCH_ROOTS` (`:75-87`) | **no** |
| GET | `/*` (static files and SPA) | the Vite dev/preview server | no | no | n/a | no |

The endpoint is registered on both the dev server and the preview server (`server/toolLauncher.ts:52-57`). See SEC-001.

The tools' endpoints are covered in §12.

## 8. Authentication and authorization

**Portal:** there is none.
- The "user" is a free-text name stored in the browser (`db.ts:177-191`), changed from the user menu (`UserMenu.tsx:77-80`).
- That name is stamped on activity events (`db.ts:238`), test executions (`validationService.ts:213`) and release sign-off (`validationService.ts:597`).
- The default name is the **Windows login of the PC that ran the build**, baked into the bundle at build time (`vite.config.ts:10`). It was confirmed in a production build made for this audit. See SEC-002 and SEC-003.

The tools are covered in §12.

## 9. Environment variables

There is no `.env` or `.env.example` file in the project.

| Name | Used in | In `.env.example` | Secret |
|---|---|---|---|
| `ROOTLINE_LAUNCH_ROOTS` | `server/toolLauncher.ts:49`: extra folders the launcher may start programs from | no (the file doesn't exist) | no, but it widens SEC-001 |
| `USERNAME` / `USER` | `vite.config.ts:10`, read at **build** time and baked into the bundle | no | no, but it is personal data (SEC-003) |

The tools' variables are covered in §12.

## 10. Third-party services, files and logging

- **Third-party services (portal):**
  - Google Fonts, loaded on every page (`index.html:8-10`);
  - the npm registry at install time (`Rootline.bat:24`).
  - The tools' external services are covered in §12.
- **File storage and uploads (portal):**
  - Nothing is uploaded to a server.
  - Backups are downloaded and uploaded as JSON in the browser (`UserMenu.tsx:44-67`).
  - Excel test workbooks are read and written in the browser with ExcelJS (`src/services/testWorkbook.ts`, `src/features/validation/ExcelActions.tsx:229`).
  - Issue "evidence" is metadata only (name, kind, note: `src/types/issue.ts:9-15`). No files are stored, so logs and screenshots attached to an issue live somewhere else.
- **Logging and error handling (portal):**
  - Service errors come back as rejected promises, which TanStack Query shows inline.
  - There is no error boundary: React Router's default error page shows the raw message and stack (CODE-001).
  - Nothing is reported anywhere (MON-001).
  - The launcher writes one `console.log` line per launch to the Vite console (`server/toolLauncher.ts:90`).

## 11. Unused files, duplication, hardcoded configuration and weaknesses

- **Unreferenced files:**
  - `exicom-logo.webp` and `spin-logo.jfif` in the root are source images; nothing references them;
  - `public/exicom-logo.png` is copied into every build, but only the white logo and `spin-logo.png` are used (`src/components/layout/Topbar.tsx:27`, `index.html:5-6`).
- **Duplicated type:** `LaunchResponse` (`server/toolLauncher.ts:30-33`) and `LaunchResult` (`src/services/toolsService.ts:26-29`) describe the same response separately.
- **Hardcoded configuration:**
  - The built-in tools' `location` and `launcher` (`src/data/seed.ts:29-158`) are reset on every load (`db.ts:137-139`).
  - The tools' local dashboard addresses are written into their usage text (`src/data/seed.ts:69, 85, 101`).
  - The full list is in 06.
- **Architectural weaknesses** (detailed in the area reports):
  - no backend and no shared data (ARCH-001);
  - a launcher tied to the PC running Vite (ARCH-002);
  - storage that silently stops saving, or overwrites itself across tabs (DB-001, DB-002);
  - no schema versioning (DB-003);
  - no tests, CI or version control (TEST-001, DEP-001, DEP-002).

## 12. Python tools (Test_Automation)

All eight are Windows tools, started by a `.bat` file. Each `.bat` checks its `.venv` and, if an import fails, deletes the venv and reinstalls it from PyPI. After that it runs the tool's Python entry point.

### 12.1 Overview

| Tool | Stack | Hardware or peer | Listens on | Talks to |
|---|---|---|---|---|
| **Bluetooth ATE** | PySide6, bleak on an asyncio thread | BLE adapter and charger | nothing | BLE only |
| **Calibration** | PySide6; reuses the Bluetooth and Energy Meter packages through `sys.path` (`calibration/paths.py:25-34`) | BLE, plus a USB-RS485 meter | nothing | BLE, Modbus RTU |
| **Energy Meter** | pywebview (WebView2), pyserial | USB-RS485 converter and meter | nothing (page loaded as a string, `energy_meter/app.py:338`) | Modbus RTU; Google Fonts |
| **Load_Sim** | pywebview, python-can, bleak | CAN adapter (IXXAT by default), 22 kW module, BLE | nothing (`load_sim.py:14`) | CAN, BLE; Google Fonts |
| **Serial Debug** | PySide6 with QtSerialPort | USB-serial port | nothing | serial only |
| **DLB Monitor** | Flask-SocketIO on the Werkzeug dev server (`allow_unsafe_werkzeug=True`, `DLB/app.py:237`) | RS-485 COM port | **127.0.0.1:5000** (`DLB/app.py:21-22`) | serial; Google Fonts |
| **OCPP Test CSMS** | Flask on the Werkzeug dev server, plus websockets 13 on an asyncio thread | chargers over the network | screen on **127.0.0.1:5100** (`csms/__main__.py:25-26,108`); chargers on **0.0.0.0:9091**, `ws://` only (`csms/server.py:28,206`) | the **bore.pub** public relay over plain TCP when "public address" is on (`csms/tunnel.py:42-43`) |
| **RMS Logger** | Flask with flask-sock on the Werkzeug dev server; MQTTX CLI subprocesses | none (it changes the Windows power plan, `power.py:94-135`) | **127.0.0.1:5200** (`RMS/app.py:33-35,445`) | the RMS MQTT broker over mutual TLS through MQTTX (`mqtt_session.py:274-309`); Google Fonts |

### 12.2 Persistence

All of it is files inside each tool's folder. There is no database.

| Tool | Writes |
|---|---|
| Bluetooth | `data/commands.json`, `data/brownout*.json` (temp file + replace); `logs/ble_ate.log` (2 MB × 3); `reports/*.pdf` and `*_Trace_*.log` (no size cap) |
| Calibration | `sessions/calibration_<id>.json` (rewritten after every change); `reports/*.csv` and `*.pdf`; `calibration_settings.json`; `logs/calibration.log` |
| Energy Meter | `energy_meter_settings.json`; `logs/modbus_log_*.csv` and `measurements_*.json`. "Apply register order" rewrites the shipped map JSON and keeps one `.bak` |
| Load_Sim | `load_sim_settings.json`; logs and CSVs in `logs/` (100 MB parts, 3 GB cap, 1 GB free-space guard: `logfile.py:28-33`); PDF summaries |
| Serial | `data/serial_settings.json` (not atomic); `logs/serial_debug.log` (rotating); `captures/*.log`, `.raw` and `_report.pdf` |
| DLB | `settings.json`; `Logs/dlb_log_*.txt` and `.csv` (no rotation) |
| OCPP | `csms_data/settings.json` (temp file + replace); `logs/<charger>_<date>.log` and `logs/network <date>.log`, which grow forever (DB-010); `logs/csms.log` (rotating) |
| RMS | `profiles.json` (absolute certificate paths), `settings_config.json`, `automation_config.json`, `power_restore.json`; `logs/rms_logger.log` (rotating); MQTTX traffic log at any path the client sends (SEC-015) |

### 12.3 Network endpoints of the tools

None of these has authentication, an authorization check or rate limiting. Each page is protected only by a Host/Origin gate, and the gate applies only to the HTTP routes:
- OCPP: `csms/web.py:44-52`
- RMS: `RMS/app.py:109-117`
- DLB: `DLB/app.py:50-58`

| Tool | Method | Path | Handler | Auth | Authz | Validation | Rate limited |
|---|---|---|---|---|---|---|---|
| OCPP | WS upgrade | `ws://<host>:9091/<ChargePointId>` (any path) | `csms/server.py:283-352` | **no** (the Basic password is ignored, `:49-58`) | no | partial: ID format, 1 MiB, schema per message | no (256-station cap only) |
| OCPP | OCPP CALLs (Boot, MeterValues, TransactionEvent…) | over that socket | `csms/stations.py:107-353` | no | no | JSON schema; `multiplier` unbounded (SEC-007) | no |
| OCPP | GET | `/`, `/api/overview`, `/api/network`, `/api/stations/<id>`, `/api/stations/<id>/frames`, `/api/catalog/<v>`, `/api/schema/<v>/<action>` | `csms/web.py:54-179` | no | no | partial | no |
| OCPP | POST | `/api/stations/<id>/commands` (UpdateFirmware, SetNetworkProfile, InstallCertificate, Reset, …; schema check can be skipped) | `csms/web.py:151-168` | no | no | partial | no |
| OCPP | POST | `/api/public` (opens the internet tunnel), `/api/public/test` | `csms/web.py:79-116` | no | no | yes | no |
| OCPP | GET / POST | `/api/settings` | `csms/web.py:181-200` | no | no | yes | no |
| OCPP | POST | `/api/network/clear`, `/api/stations/<id>/frames/clear`, `/api/stations/<id>/forget`, `/api/logs/open` (`os.startfile` on the host) | `csms/web.py:122-209` | no | no | partial | no |
| RMS | WS | `/ws/logs` | `RMS/app.py:123` | no | no | Origin checked | no |
| RMS | POST | `/api/start` (certificate paths and any absolute log path), `/api/stop` | `RMS/app.py:142-146` | no | no | partial | no |
| RMS | POST | `/api/mqtt/publish` (reset, firmware, factory reset to the charger) | `RMS/app.py:156` | no | no | partial: topic limited to this charger | one in flight |
| RMS | POST | `/api/automation/start`, `/cancel`, `/respond`; `/api/firmware-brownout/start`, `/stop` | `RMS/app.py:259-318` | no | no | partial | no |
| RMS | GET / POST / DELETE | `/api/profiles`, `/api/settings-config`, `/api/automation-config`, `/api/decode`, `/api/browse-file`, `/api/save-file`, report generation | `RMS/app.py:164-360` | no | no | partial (no body size cap) | no |
| DLB | POST | `/api/connect` (port string passed to `serial_for_url`), `/api/disconnect` | `DLB/app.py:71-81` | no | no | partial (SEC-016) | no |
| DLB | GET / POST | `/api/settings` (`log_folder` can be any path) | `DLB/app.py:84-98` | no | no | partial | no |
| DLB | POST / PUT / DELETE | `/api/commands…`, including `/send` and `/start` (transmit on the DLB bus) | `DLB/app.py:138-183` | no | no | partial: no minimum interval (CODE-018) | no |
| DLB | POST | `/api/log/start`, `/stop`, `/open` (`os.startfile`), `/api/clear`, `/api/watch_dir` | `DLB/app.py:105-132` | no | no | n/a | no |
| DLB | Socket.IO | `connect`, `request_status` | `DLB/app.py:189-196` | no | no | the Host gate does not apply (SEC-024) | no |

The pywebview bridges of Energy Meter (`energy_meter/app.py:252-332`) and Load_Sim (`load_sim.py:616-771`) are not network endpoints. They can still reach any file path and any CAN interface (SEC-021).

### 12.4 Environment variables used by the tools

| Name | Used in | Secret |
|---|---|---|
| `ROOTLINE_BLE_ATE_DIR` | `Load_Sim/ble_link.py:29`: where to find the Bluetooth package | no |
| `CSMS_HOST`, `CSMS_PORT` | OCPP `examples/*/central_system.py` | no |
| `FLASK_DEBUG` | read implicitly by Flask's `app.run` in OCPP, RMS and DLB (Likely) | no, but it must never be set on a host |
| `TEMP` | `Load_Sim/usbcan_analyzer.py:178` (self-test only) | no |
| `FAKE_MQTTX_DIR`, `FAKE_MQTTX_PUB` | RMS tests only (`tests/fake_mqttx.py:16,20`) | no |

Credentials are **files**, not variables:
- the RMS MQTT client certificates and private keys in `Test_Automation/RMS/example_certs/` (SEC-014);
- `csms_data/settings.json` `id_tags` for OCPP.

### 12.5 Third-party services the tools use

- **RMS MQTT broker:** production, UAT and Dev environments; the host is in `profiles.json`.
- **MQTTX CLI:** a global npm install.
- **bore.pub:** a free public TCP relay with no account and no SLA (OCPP).
- **PyPI:** each venv is rebuilt from it on first run.
- **Google Fonts.**
- **Charger-side firmware and FTP hosts:** contacted by the charger, not by the tools.

## 13. Architecture findings

Severity: Critical, High, Medium, Low. Evidence: Confirmed, Likely, Unverified risk.

### ARCH-001: No backend and no shared data. Every browser is its own private database

- **Where:**
  - `src/services/db.ts:46,145-154` (the store is one `localStorage` document);
  - `src/services/dataService.ts:9` ("until a real backend exists");
  - CLAUDE.md "Phase 1 scope" (database, authentication and sync are out of scope).
- **Issue:** All records, including tasks, issues, test plans, sign-offs and the activity history, live only in the browser profile that created them. There is no server API and no database.
- **Why it matters:** The goal is "many users over the internet". If the current build is hosted, each user gets a separate, empty portal. Nobody sees anyone else's issues or test results, and nothing is backed up centrally.
- **Impact:**
  - The core purpose of a shared team workspace cannot work.
  - Data is lost whenever a browser profile is cleared or replaced (DB-001, DB-002, DB-005).
- **Recommended fix:**
  - Add a small backend (one API service plus one relational database, for example PostgreSQL) behind the existing service layer.
  - The services already return promises and route all access through `src/services/*`, so components should not need to change. That was the design intent.
  - Add authentication (SEC-002) at the same time.
- **Severity:** High (a broken core feature for the stated goal); it blocks deployment. **Evidence:** Confirmed.

### ARCH-002: Tool launching only works on the PC that runs the Vite server

- **Where:**
  - `server/toolLauncher.ts:1-12` (its design notes), `:52-57` (a Vite dev/preview plugin), `:76` (Windows only), `:165-178` (starts the program on the server machine);
  - `src/services/toolsService.ts:133-150`.
- **Issue:** "Launch" asks the web server to start a program on the machine where the web server runs.
- **Why it matters:** Once the portal is hosted, that machine is the server, not the engineer's PC. A launch would either fail (static hosting, a non-Windows server) or start a GUI tool on the server (SEC-001).
- **Impact:** The Launch buttons in Test Automation, Tools and Energy Meter cannot work for remote users. If the plugin is reachable, it is a remote program-launch endpoint.
- **Recommended fix:** Decide on the model:
  - **(a)** The hosted portal only links and documents. The tools are installed and started on each workstation, either from their `.bat` files or from a small local helper.
  - **(b)** The local `Rootline.bat` mode stays as a separate "workstation edition" that keeps the launcher.
  - Either way, the plugin must not be part of any server that others can reach.
- **Severity:** High. **Evidence:** Confirmed.

### ARCH-003: The test tools are local, single-user Windows hardware applications

- **Where:**
  - BLE through WinRT: `Bluetooth/ble_ate/ble_controller.py:514-544`;
  - COM ports: `DLB/serial_manager.py:65`, `Serial/serial_dbg/link.py:80-91`, `Energy Meter` MeterService;
  - CAN: `Load_Sim/load_sim.py:58`;
  - desktop dialogs: `RMS/dialogs.py:26-59`;
  - power plan: `RMS/power.py:94-135`;
  - `os.startfile`: `OCPP/csms/web.py:202-209`, `DLB/logger.py:81-84`, `Energy Meter/energy_meter/app.py:329`, `Load_Sim/load_sim.py:768`;
  - single global sessions: `RMS/app.py:93-95`, `DLB/app.py:29`.
- **Issue:** Every tool assumes it runs on the bench PC with the adapters plugged in, with one operator, and with a desktop to open dialogs and folders on.
- **Why it matters:** These tools cannot be "made available over the internet" by hosting them. A hosted copy would open the server's ports and windows, and every user would share one session.
- **Impact:** Any plan that puts the tools on a server fails or becomes a security risk (SEC-010, SEC-015).
- **Recommended fix:**
  - Keep them as workstation software. Distribute a versioned installer or zip with pinned dependencies (DEP-009).
  - The portal stays the shared system of record and links to the local tools.
  - Only the OCPP CSMS is a candidate for hosting, and it needs its own redesign first (ARCH-004).
- **Severity:** High. **Evidence:** Confirmed.

### ARCH-004: The OCPP test CSMS is built for one desktop operator, not as a service

- **Where:** `OCPP/csms/__main__.py`:
  - `:22-26`: data and logs inside the app folder; screen bound to loopback;
  - `:70-75`: a second start reuses the first;
  - `:81`: the WebSocket bind address can't be configured;
  - `:102-108`: opens a browser on the host; Werkzeug dev server.
  - Also `csms/state.py:23` (one shared namespace capped at 256 chargers) and `OCPP_CSMS.bat:30-34` (console ending in `pause`).
- **Issue:** It runs as a desktop program. State is in memory and on local files. There is one shared charger list and settings for everyone, and no service mode.
- **Why it matters:** This is the one tool people may want online (chargers on SIM connect to it). As built, it cannot be run safely as a shared, always-on service.
- **Impact:**
  - Operators interfere with each other.
  - State is lost on a restart.
  - It is exposed together with SEC-006 to SEC-011.
- **Recommended fix:** If it must be hosted:
  - a headless service with configuration from the environment;
  - a production ASGI/WSGI server behind a TLS proxy (`wss://`);
  - authentication for chargers (Security Profile 2/3) and operators;
  - persistent storage;
  - per-team isolation.
  - Otherwise, keep it on the test LAN only.
- **Severity:** High (if it is meant to be hosted). **Evidence:** Confirmed.

### ARCH-005: The tools are coupled through sibling folders and user-editable data

- **Where:**
  - `Calibration/calibration/paths.py:12-34` and `Load_Sim/ble_link.py:29-60` add `../Bluetooth` and `../Energy Meter` to `sys.path`;
  - `Load_Sim/ble_link.py:104-140` reads the Bluetooth tool's editable `data/commands.json`.
- **Issue:** Calibration and Load_Sim import another tool's source tree, each through its own venv with its own versions of bleak and winrt (3.0.2/4.0.3, 3.1.0/4.2.0 and 3.1.0/4.1.0). Load_Sim also depends on command strings that a user can edit in the Bluetooth tool's Commands dialog.
- **Why it matters:** Changing one tool can silently break another. Editing a command in Bluetooth stops Load_Sim's automatic load.
- **Impact:** Hard-to-trace breakage after updates or user edits.
- **Recommended fix:** Package the shared BLE and meter code as one versioned library with pinned dependencies, and ship protocol definitions as read-only package data.
- **Severity:** Medium. **Evidence:** Confirmed.

### ARCH-006: The tools write next to their own code

- **Where:**
  - `Load_Sim/logfile.py:167-169` creates the log folder on every state poll (`load_sim.py:613`);
  - `Bluetooth/ble_ate/…/brownout_dialog.py:530` and `Calibration/calibration/ui/window.py:971` call `mkdir` with no guard;
  - `Energy Meter/energy_meter/diagnostics/register_order.py:175-203` rewrites the shipped register maps.
- **Issue:** Settings, logs, sessions and reports go into the tool folder. Some writes have no guard.
- **Why it matters:** An install into a protected folder (Program Files) or onto a read-only share breaks the tools. Load_Sim's `Bridge.state` would raise on every poll, blinding the UI while a load run continues.
- **Impact:** Tool crashes or a blind UI when installed the normal way. Shipped configuration also changes on the user's PC.
- **Recommended fix:** Write user data to `%LOCALAPPDATA%\Rootline\<tool>`. Treat shipped maps as read-only and keep overrides separately.
- **Severity:** Medium (High once the tools are installed read-only). **Evidence:** Confirmed code; impact Likely.

### ARCH-007: Duplicated code across the tools

- **Where:**
  - Three BLE request/response engines: `Bluetooth/ble_ate/commands/runner.py:81-222`, `ble_ate/command_function/service.py:142-511`, `Load_Sim/ble_link.py:183-362`.
  - Seven atomic-JSON writers, for example `Bluetooth/…/store.py:96-101`, `Energy Meter/…/app.py:33-39` and `Load_Sim/load_sim.py:90-95`.
  - Three sets of PDF helpers.
  - Duplicated local-only gates: `RMS/app.py:97-117,387-400` and `DLB/app.py:45-58,201-212`.
  - Three Docklight log parsers.
  - Near-identical `.bat` venv bootstrappers in all eight tools.
  - Within the portal: `LaunchResponse` (`server/toolLauncher.ts:30-33`) and `LaunchResult` (`src/services/toolsService.ts:26-29`).
- **Why it matters:** A fix in one copy doesn't reach the others. Settings writers already behave differently (DB-015).
- **Impact:** Maintenance cost and inconsistent behaviour.
- **Recommended fix:** A shared, Qt-free core library for BLE, serial, settings, PDF and logging, and one shared launcher script.
- **Severity:** Low. **Evidence:** Confirmed.

### ARCH-008: Out-of-date tool documentation

- **Where:**
  - `RMS/md_files/09-integrations-and-config.md:63-66` and `07-api.md:3` describe port 5000, a 0.0.0.0 bind and no authentication. The code binds 127.0.0.1:5200.
  - `DLB/MD_Files/*` give `D:\Automation\DLB` paths.
  - `OCPP/README.md:83` gives a simulator command that uses the wrong port (CODE-007).
- **Why it matters:** Operators and future maintainers configure the system from these documents.
- **Impact:** Misconfiguration. It also hides the real exposure.
- **Recommended fix:** Correct the documents with each change, and generate API documentation from code where possible.
- **Severity:** Low. **Evidence:** Confirmed.
