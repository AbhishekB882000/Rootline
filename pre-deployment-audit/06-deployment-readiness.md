# 06. Deployment readiness (Phase 6)

## Where the project stands

| Topic | Today | Ready for an internet deployment? |
|---|---|---|
| **Production build** | `npm run build` (`tsc -b && vite build`) works. In this audit the type-check and `vite build` both passed (`vite build` to a scratch folder), with one warning: the lazy exceljs chunk is over 500 kB. In normal use the portal runs on the **dev server**, not on a build (`Rootline.bat:34`) | partly: the build is fine; nothing serves it |
| **Dev vs prod differences** | No environment-specific configuration: there is no `import.meta.env` in `src/` (searched). <br>• `vite.config.ts:10` bakes the build PC's login into the bundle (SEC-003). <br>• The simulated 80 ms latency also ships to production (PERF-003). <br>• The launcher plugin exists only in dev and preview (`server/toolLauncher.ts:52-57`), so a static build has no Launch backend | no |
| **Environment variables** | No `.env`, no `.env.example`. The only runtime variable is `ROOTLINE_LAUNCH_ROOTS` (`server/toolLauncher.ts:49`). There are no secrets because there is no backend | n/a today; a backend needs it (see the recommended architecture) |
| **Frontend hosting** | Not set up. The app uses browser history routing (`createBrowserRouter`, `src/app/router.tsx:22`), so the server must return `index.html` for unknown paths (DEP-003) | no |
| **Backend hosting** | There is no backend (ARCH-001) | no |
| **DNS, HTTPS, SSL** | Nothing configured | no |
| **Reverse proxy, web server** | Nothing configured | no |
| **Database hosting** | No database (04) | no |
| **Static assets, file storage** | `public/` (3 logos) is copied into `dist/`, and fonts come from Google (`index.html:8-10`). Issue "evidence" stores no files (`src/types/issue.ts:9-15`), so there is no file storage | static only |
| **API base URL** | Only relative `/api/tools/launch` (`src/services/toolsService.ts:24`). There is no base-URL setting | needs one once a backend exists (same-origin `/api` recommended) |
| **CORS for the production domain** | None needed today. With the recommended same-origin layout (`/` and `/api` on one host), CORS stays off | n/a |
| **Ports and firewall** | Portal on 5173 (localhost); DLB 5000, OCPP screen 5100 and RMS 5200 on loopback; the **OCPP charger port 9091 on all interfaces** (the seed text tells users to allow it through Windows Firewall, `src/data/seed.ts:85`); bore.pub 7835 outbound | no plan |
| **Start-up and process management** | Console windows (`Rootline.bat`, each tool's `.bat`, ending in `pause`). No service manager, no restart on crash | no |
| **Graceful shutdown** | Portal: n/a (static). The OCPP CSMS stops its loop when the window closes (`csms/server.py:227-230`). The other tools stop when their windows close | n/a for a static portal |
| **Docker** | none | — |
| **CI/CD** | none (DEP-002) | no |
| **Production logging** | Portal: none (MON-001). Tools: local files | no |
| **Health checks** | none (MON-003) | no |
| **Migrations at deploy time** | none, because there is no database. Browser-data shape changes are dangerous today (DB-003) | no |
| **Rollback** | No version control (DEP-001) and no versioned build artifacts. `dist/` is overwritten in place. `Package.bat` writes a zip named after the date and overwrites a same-day zip (`Package.bat:12,30`, `-Force`) | no |

## Findings

### DEP-001: No version control

- **Where:** There is no `.git` folder anywhere in the project, and `git` is not on PATH (checked). Distribution is a zip (`Package.bat`).
- **Why it matters:** Without history there is:
  - no code review;
  - no record of what changed between versions;
  - no tagged release to roll back to;
  - no way to check whether secrets were ever committed;
  - no base for CI/CD.
- **Impact:** Every deployment is unrepeatable, and a bad release can't be undone reliably.
- **Recommended fix:**
  - Create a git repository with a `.gitignore` that excludes `node_modules`, `dist`, `.venv`, logs, captures, sessions, reports, settings files and every certificate or key (see SEC-014).
  - Host it in a private remote.
  - Protect the main branch and tag releases.
  - **Remove the keys before the first commit.**
- **Severity:** High. **Evidence:** Confirmed.

### DEP-002: No CI/CD

- **Where:** No pipeline files of any kind in the project. Lint, type-check, `check:data` and the tool test suites run only when someone runs them by hand. They all passed in this audit (08).
- **Impact:** Regressions and secrets can reach a release unnoticed, and deployments are manual.
- **Recommended fix:** A pipeline that, on every push:
  - runs `npm ci`, lint, type-check, `check:data`, the future portal tests, every tool's test suite on Windows runners, `npm audit` and `pip-audit`, and a secret scanner;
  - then builds versioned artifacts (portal `dist/` and tool packages);
  - deploys from tags.
- **Severity:** Medium. **Evidence:** Confirmed.

### DEP-003: No production hosting configuration, and no SPA fallback

- **Where:**
  - the only servers are Vite dev and preview (`package.json:7,10`, `Rootline.bat:34`);
  - there is no web-server or reverse-proxy configuration, no Dockerfile and no TLS setup;
  - routes are history-based (`src/app/router.tsx:22-39`), with deep links such as `/issues/iss-1002`.
- **Impact:**
  - A plain static upload returns 404 for every deep link and every page refresh.
  - The tempting shortcut of `vite preview --host` exposes the launcher (SEC-001).
- **Recommended fix:** Serve `dist/` from a real web server or static host with:
  - a history fallback to `index.html`;
  - `Cache-Control: immutable` on `/assets/*` and `no-cache` on `index.html` (CODE-002);
  - gzip or brotli;
  - the headers from SEC-005;
  - TLS.
- **Severity:** High. **Evidence:** Confirmed.

### DEP-004: Installs are not reproducible

- **Where:**
  - `Rootline.bat:24` runs `npm install`, not `npm ci`, whenever `node_modules` doesn't work. That can rewrite `package-lock.json` and resolve newer versions.
  - Dependencies use caret ranges (`package.json:15-40`).
  - There is no `engines` field. Vite 8 needs Node 20.19+ or 22.12+, which only `Rootline.bat:12` enforces.
- **Impact:** Different machines and builds run different dependency versions, and "works on my PC" failures follow.
- **Recommended fix:** Use `npm ci` everywhere, add `"engines": {"node": ">=20.19"}` with `engine-strict`, and commit the lock file.
- **Severity:** Medium. **Evidence:** Confirmed.

### DEP-005: npm audit reports moderate advisories

- **Where:** `npm audit` (run in this audit): 11 moderate, 0 high, 0 critical.
  - `exceljs@4.4.0` (runtime, lazy-loaded) depends on `uuid` below 11.1.1 (GHSA-w5hq-g745-h8pq). npm's only offered fix is downgrading to exceljs 3.4.0, which is semver-major.
  - The rest come through `eslint` and `typescript-eslint` → `minimatch` 7–11.0.0 (GHSA-g3hv-75wg-m249). These are development tooling only.
- **Impact:** Low. The uuid advisory concerns calling v3/v5/v6 with a caller-supplied buffer. Whether ExcelJS uses that path was not verified; dev-only issues don't ship.
- **Recommended fix:** Update eslint and typescript-eslint (the fixes are available as minor updates). For exceljs, add an `overrides` entry forcing `uuid@^11.1.1` once compatibility is tested, or evaluate a maintained alternative.
- **Severity:** Low. **Evidence:** Confirmed (scanner output).

### DEP-006: Outdated packages

- **Where:** `npm outdated` (run in this audit) lists patch and minor updates:
  - vite 8.3.5 → 8.3.8
  - react-router 8.5.0 → 8.5.2
  - @tanstack/react-query 5.105.0 → 5.108.4
  - recharts 3.10.1 → 3.11.1
  - lucide-react 1.61.0 → 1.79.0
  - tailwindcss and @tailwindcss/vite 4.3.3 → 4.3.5
  - @vitejs/plugin-react 6.1.2 → 6.3.0
  - eslint 10.13.0 → 10.15.0
  - typescript-eslint 8.72.1 → 8.74.0
  - TypeScript 7.0.2 is available as a major update.
- **Recommended fix:** Update within ranges on a schedule, with CI (DEP-002).
- **Severity:** Low. **Evidence:** Confirmed.

### DEP-007: The tooling is Windows-only

- **Where:**
  - `.bat` launchers for everything;
  - `server/toolLauncher.ts:76` returns 501 when not on Windows, and `:170` uses `cmd.exe`;
  - `Package.bat` uses robocopy and PowerShell;
  - the tools need WinRT BLE and Windows drivers (ARCH-003).
- **Impact:** Typical Linux servers and CI runners can't run the launch path or the packaging. The static portal itself is OS-independent.
- **Recommended fix:** Build the portal on any OS in CI. Package the tools in a Windows CI job. Drop the launcher from server deployments (ARCH-002).
- **Severity:** Medium. **Evidence:** Confirmed.

### DEP-008: The OCPP CSMS is tied to the websockets 13 legacy API

- **Where:**
  - `Test_Automation/OCPP/csms/server.py:13-15,102-195` subclasses `websockets.legacy.server.WebSocketServerProtocol`;
  - it also uses `create_protocol` (`:251`) and `websocket.path` (`:290`);
  - pins: `requirements-dev.txt:2` (`<14`) and `pyproject.toml:23`.
- **Impact:** Security and bug fixes in newer websockets releases can't be adopted without a rewrite. The legacy API is deprecated from 14 onward (from memory).
- **Recommended fix:** Port to `websockets.asyncio.server`.
- **Severity:** Medium. **Evidence:** Confirmed.

### DEP-009: Python dependencies are unpinned, and venvs are rebuilt from PyPI

- **Where:**
  - every `requirements*.txt` and OCPP's `pyproject.toml` uses ranges or lower bounds only, with no lock file and no hashes (review passes: OCPP `pyproject.toml:15-27`; RMS, DLB and Serial `requirements.txt`; Bluetooth, Calibration, Energy Meter and Load_Sim `requirements.txt`);
  - each `.bat` deletes and rebuilds `.venv` from PyPI whenever an import check fails (for example `Bluetooth/Bluetooth.bat:22-27`, `OCPP/OCPP_CSMS.bat:6,24-27`);
  - OCPP declares its runtime needs (flask, websockets) only in the dev group, and a missing *pytest* triggers a full rebuild;
  - MQTTX is a global npm install with no pinned version (`RMS/RMS_Launch.bat:7`), and its output is parsed by wording (`RMS/mqtt_session.py:167-173,516-522`);
  - bleak and winrt versions already differ between tools that share code (ARCH-005).
- **Impact:** Two engineers' benches run different code, a PyPI release can break a tool overnight, and supply-chain exposure grows.
- **Recommended fix:** Lock files with hashes (pip-tools or uv) per tool, or one shared lock; an offline wheelhouse in the package; pin MQTTX, or replace it with paho-mqtt; separate runtime and dev dependencies.
- **Severity:** Medium. **Evidence:** Confirmed.

### DEP-010: Python advisories (scanned on 2026-11-25)

- **How it was scanned:** `pip-audit` 2.10.1 from a scratch environment, against each venv's exact `pip freeze --all` list, run with `--no-deps --disable-pip`.
- **Where:**
  - **pip 25.0.1 in all eight venvs.** Six advisories (CVE-2025-8869, CVE-2026-1703, CVE-2026-3219, CVE-2026-6357, CVE-2026-8643, CVE-2026-13346), all fixed by pip 26.2. pip runs unattended whenever a `.bat` rebuilds a venv from PyPI (DEP-009).
  - **pytest 8.4.2 in the OCPP and RMS venvs:** CVE-2025-71176, fixed in 9.0.3. These are dev tools living in runtime venvs.
  - **No advisories in any runtime library.**
  - **Outside the scan's reach:**
    - the Qt 5.15.2 binaries bundled in the DLB venv's `PyQt5_Qt5`, which the DLB web app doesn't use although `DLB_Testing_Launch.bat:6` requires it;
    - openpyxl reading workbooks without `defusedxml`.
- **Recommended fix:**
  - Upgrade pip in every venv, and pin it in the bootstrap step.
  - Move pytest and other dev tools out of the runtime venvs.
  - Drop PyQt5 from the DLB launcher check.
  - Install `defusedxml`.
  - Run `pip-audit` in CI (DEP-002).
- **Severity:** Low. **Evidence:** Confirmed (scanner output).

### DEP-011: Unused heavy dependencies and unused files

- **Where:**
  - the PySide6 meta-package in the Bluetooth, Calibration and Serial venvs pulls Addons, WebEngine and PDF, none of which are imported (review passes);
  - DLB requires PyQt5 (above);
  - the unreferenced root images `exicom-logo.webp` and `spin-logo.jfif`;
  - `public/exicom-logo.png` is copied into every build but never used (`Topbar.tsx:27` uses the white logo).
- **Recommended fix:** Use `PySide6-Essentials`, and remove the unused files.
- **Severity:** Low. **Evidence:** Confirmed.

## Every hardcoded localhost, IP address, port, dev URL and machine-specific path

### Portal and root

| File:line | Value | Note |
|---|---|---|
| `vite.config.ts:10` | `process.env.USERNAME` / `USER` at **build** time | baked into the bundle (SEC-003) |
| `Rootline.bat:34` | `vite --open` → `http://localhost:5173` (Vite default) | dev server used as the runtime |
| `Rootline.bat:12` | Node 20.19+ / 22.12+ gate | |
| `src/data/seed.ts:69` | `http://127.0.0.1:5000` | DLB dashboard (usage text) |
| `src/data/seed.ts:85` | `http://127.0.0.1:5100` | OCPP screen (usage text) |
| `src/data/seed.ts:101` | `http://127.0.0.1:5200` | RMS screen (usage text) |
| `src/data/seed.ts:39,55,71,87,103,119,135,151` | `Test_Automation\\<Tool>` | relative Windows paths (the built-in tool locations) |
| `src/data/seed.ts:41,57,73,89,105,121,137,153` | `<Tool>.bat` | Windows launchers |
| `src/features/tools/ToolFormDialog.tsx:86` | `http://localhost:8000/` | example in a form hint |
| `server/toolLauncher.ts:19`, `src/services/toolsService.ts:24` | `/api/tools/launch` | the same constant in two places |
| `server/toolLauncher.ts:76,170` | `win32` check, `cmd.exe` | Windows-only |
| `index.html:8-10` | `fonts.googleapis.com`, `fonts.gstatic.com` | third party |
| `Package.bat:10,12` | `%TEMP%\Rootline_package`; zip written to the parent folder | |
| `Package.bat:17-26` | tool-specific exclusion paths | must be kept in step by hand (SEC-023) |

### Tools

| File:line | Value |
|---|---|
| `OCPP/csms/__main__.py:25-26` | `127.0.0.1`, screen port `5100` |
| `OCPP/csms/server.py:206` | `0.0.0.0` (WebSocket bind) |
| `OCPP/csms/server.py:28`, `csms/state.py:45` | port `9091` |
| `OCPP/csms/server.py:71` | loopback list `127.0.0.1`, `::1`, `::ffff:127.0.0.1` |
| `OCPP/csms/web.py:16` | allowed hosts `127.0.0.1`, `localhost` |
| `OCPP/csms/tunnel.py:42-43` | `bore.pub`, `7835` |
| `OCPP/csms/tunnel.py:433` | `127.0.0.1` |
| `OCPP/csms/static/app.js:102` | `192.168.137.` (Windows hotspot range) |
| `OCPP/examples/v16/central_system.py:56-57`, `v201/central_system.py:63-64`, `v21/central_system.py:63-64` | `0.0.0.0:9000` |
| `OCPP/examples/v16/charge_point.py:29-30`, `v201/charge_point.py:35-36`, `v21/charge_point.py:36-37` | `localhost:9000` |
| `OCPP/examples/simulated_charger.py:306` | `ws://127.0.0.1:9000` (wrong port, CODE-007) |
| `OCPP/examples/demo.py:85,89` | `127.0.0.1`, random port |
| `RMS/app.py:33,35,36,396,423` | `127.0.0.1`, port `5200`, `localhost` |
| `RMS/profiles.json:3-4,12-13` | production MQTT broker host, port `8883` (excluded from the zip) |
| `RMS/profiles.json:7-9,16-18` | **absolute** `D:/Automation/Rootline/…/example_certs/…` paths |
| `RMS/templates/dashboard.html:8-9` | Google Fonts |
| `DLB/app.py:21-22,24,209,220` | `127.0.0.1`, port `5000`, `localhost` |
| `DLB/settings_manager.py:14` | `COM1` default |
| `DLB/templates/index.html:8-9`, `cards.html:8-9` | Google Fonts |
| `Serial/data/serial_settings.json:2` | `COM12` |
| `Serial/data/serial_settings.json:7` | **absolute** `D:\Automation\Rootline\Test_Automation\Serial\captures` |
| `Bluetooth/data/brownout.json:6,10` | **absolute** `D:\…` firmware paths containing a personal folder name |
| `Calibration/calibration_settings.json:4` | `COM10` |
| `Energy Meter/energy_meter_settings.json:23` | `COM12` |
| `Energy Meter/energy_meter/ui/index.html:7`, `Load_Sim/ui/index.html:7` | Google Fonts |
| `Load_Sim/load_sim_settings.json:3-5` | `ixxat`, channel `0` |
| `Load_Sim/load_sim_settings.json:37` | a specific charger's BLE MAC |
| `Load_Sim/load_sim.py:58`; `simple_discharge.py:61,66` | IXXAT channel 0 |
| `Load_Sim/load_sim.py:353`, `ble_link.py:76`, `sim_fakes.py:92` | example BLE MAC |
| every tool's `.bat`, lines 18-19 | `https://www.python.org/downloads/` (message text only) |
| `RMS/md_files/*`, `DLB/MD_Files/*` | `localhost:5000`, `0.0.0.0`, `D:\Automation\DLB` (out-of-date docs, ARCH-008) |

Test files use loopback addresses, `COM250`, `COM3`, `COM9`, `loop://` and placeholder hosts. They are listed in the review passes and are not deployment concerns.

**About the settings files:** `Package.bat` excludes the settings files that hold PC-specific values (serial, energy meter, calibration, Load_Sim, brownout, RMS profiles and config, DLB settings). It does **not** exclude `Bluetooth/data/brownout_no_ack.json`, which has the same structure as `brownout.json`.

## Recommended deployment architecture

Provider-neutral, sized to this project.

```mermaid
flowchart LR
  U["Users' browsers"] -->|HTTPS 443| RP["Reverse proxy / web server<br/>TLS, security headers,<br/>SPA fallback, /api routing"]
  RP -->|static| SPA["dist/ (built portal)"]
  RP -->|/api| API["API service (1 instance;<br/>2 behind the proxy later)"]
  API --> DB[("PostgreSQL<br/>+ nightly backup + PITR")]
  API --> IDP["Company SSO (OIDC)"]
  subgraph Bench["Each engineer's workstation (not hosted)"]
    TOOLS["Installed tool package<br/>(pinned venvs or frozen builds)"]
  end
  U -.->|"links and instructions,<br/>or a local helper"| TOOLS
  CH["Chargers"] -->|"wss + auth<br/>(only if the CSMS is redesigned, ARCH-004)"| CSMS["OCPP CSMS service<br/>(separate, optional)"]
```

1. **Portal:**
   - Build `dist/` in CI.
   - Serve it as static files behind one reverse proxy (nginx, Caddy or similar) on a single small Linux or Windows VM, or on a static host.
   - Set up the SPA fallback, caching, compression and the security headers (DEP-003, SEC-005).
2. **API:**
   - One service behind the same proxy at `/api`, so there is no CORS.
   - TypeScript/Node lets it reuse `src/types/*` and the service logic. Python matches the tools; either is fine.
   - Configuration comes from environment variables, with a committed `.env.example` and real secrets in the host's secret store.
   - Health endpoint at `/api/health`.
   - Run it as a systemd or Windows service, or one container, with restart on failure.
3. **Database:**
   - PostgreSQL, managed or on the same VM at first.
   - Migrations run once per deploy, after a backup (04).
4. **Identity:** company SSO (OIDC), with roles enforced in the API (SEC-002).
5. **Tools:**
   - Stay workstation software, shipped as a versioned, signed package built in CI.
   - Pinned dependencies (DEP-009), no secrets inside (SEC-014), user data in `%LOCALAPPDATA%` (ARCH-006).
   - The portal's Launch becomes "open locally": a documented link, or an optional local helper bound to loopback with a token (ARCH-002).
6. **OCPP CSMS:**
   - Keep it on the test LAN.
   - Only if chargers on SIM must reach it from the internet: deploy it as a separate hardened service (ARCH-004, SEC-006 to SEC-011), behind TLS (`wss://`), with charger authentication. Never use the bore.pub tunnel (SEC-009).
7. **Release and rollback:**
   - Tagged releases.
   - Keep the last N `dist/` and API builds, switching versions atomically (a symlink or a release folder).
   - Database migrations that are backward-compatible for one release, so rolling back the app doesn't need a schema rollback.

No Kubernetes, message broker or microservices are needed at this size (05).

## The owner's chosen target: Netlify, free plan, for a first trial

Added on 2026-11-25 from the owner's answers.

The notes below describe how Netlify generally works: static sites from a build, plus short-lived serverless functions. **Check the current free-plan limits and features before relying on them; they change.**

### What can and can't run there

The owner asked for "everything" online.

| Component | On Netlify? | Online at all? | What it would take |
|---|---|---|---|
| Portal user interface (`dist/`) | **Yes**: static files | yes | the build settings below |
| Shared portal data with **0 % data loss** | **Yes, but it has to be built.** Netlify Database (PostgreSQL, generally available since April 2026) has a free-plan tier with limits (Netlify billing docs: 3 databases, 5 GB each, a compute-unit cap per billing period, default sleep settings), used through Netlify Functions as the API | yes | **The portal doesn't use any database today**, so Netlify does nothing here automatically. Writing the API functions and the schema, and switching `src/services/*` from browser storage to that API, is the ARCH-001 work. Check the free tier's backup and restore terms against the 0 % loss target (not verified in this audit) |
| Sign-in for about 10 named users | not in this project | yes | An external identity provider with checks in the API (SEC-002). A Netlify site is **public to anyone with the link**. Per Netlify's current docs, a shared site password is a **Pro** feature: it isn't on the Free plan, where only "Private" project visibility is offered. An **app-level passcode** checked by the API functions works on any plan, as a trial stop-gap |
| OCPP test CSMS | **No.** Netlify Functions can't hold persistent WebSocket connections. Netlify Server (Early Access since November 2026) runs **Node.js** only, scales to zero when idle and allows one instance on the Free plan; the CSMS is Python | yes, on an always-on server (a small VM or container host, any network; the owner agreed on 2026-11-25) | ARCH-004 plus SEC-006 to SEC-011 first: `wss://`, charger authentication, operator sign-in. Never through bore.pub (SEC-009) |
| RMS Logger | **No** | only after a redesign | as built it is single-user, opens desktop file dialogs, writes to local paths, changes the Windows power plan, and needs MQTTX plus private keys on the machine (ARCH-003, SEC-014, SEC-015) |
| DLB Monitor, Serial Debug, Bluetooth ATE, Energy Meter, Calibration, Load_Sim | **No** | **No.** They talk to USB-serial, RS485, BLE and CAN hardware plugged into the PC they run on | install them on each bench PC (packaged, ARCH-003), and link to them from the portal |

### "The tools will open directly through a URL" (the owner's answer about Launch)

A page served from Netlify **cannot start programs on a user's PC**. On Netlify the Launch button will show "Portal server not reachable" (`src/services/toolsService.ts:143-145`), because the launcher is a local Vite plugin that is not part of `dist/` (ARCH-002).

What does work:
- **Tools with a local web screen** (OCPP 5100, RMS 5200, DLB 5000): a link from the portal to `http://127.0.0.1:<port>` opens the tool's screen **on that user's own PC**, if they have started it there. It is never the server's copy.
- **Desktop tools** (Bluetooth, Serial, Energy Meter, Calibration, Load_Sim) have no URL. One-click opening from a hosted page needs a small piece on each PC: the tool installer registers a custom link type, for example `rootline://open/bluetooth`. The browser then asks the user before opening the local app. The handler must accept only a fixed list of tool names, never paths or arguments, or it becomes a remote-launch hole like SEC-001.

### Netlify settings for the portal

| Setting | Value | Why |
|---|---|---|
| Build command | `npm ci && npm run build` | reproducible (DEP-004) |
| Publish directory | **`dist`**, never the repository root | publishing the root would put the whole project online, **including the RMS private keys** (SEC-014) |
| Node version | 22 (environment variable `NODE_VERSION`) | Vite 8 needs 20.19+ or 22.12+ |
| SPA fallback | a `_redirects` file containing `/* /index.html 200` (put it in `public/` so Vite copies it), or the equivalent in `netlify.toml` | deep links and refreshes (DEP-003) |
| Headers | a `_headers` file: CSP, `X-Frame-Options: DENY`, `nosniff`, `Referrer-Policy`, and `Cache-Control` (immutable `/assets/*`, `no-cache` for `/index.html`) | SEC-005, CODE-002 |
| Build-time user name | remove `__OS_USER__` from `vite.config.ts` first; otherwise the Netlify build machine's user name, or yours if you upload a local build, becomes everyone's default name | SEC-003 |
| Source | a git repository **with the keys removed first**. A public repository would publish them to everyone | SEC-014, DEP-001 |

### Owner's availability and data-loss targets

- **95 % uptime** allows about 36 hours of downtime a month. Netlify's static hosting easily meets that for the user interface. The API and database must meet it too. Free database tiers that pause when idle are usually still within 95 %.
- **0 % data loss** can't be met while data lives in browsers (04).
  - It needs a server database that confirms every write durably.
  - It needs off-site automated backups and point-in-time recovery (to undo deletes or bad imports), plus a monthly restore test (09).
  - Free database tiers often limit or leave out point-in-time recovery, so this target may need a paid tier or your own backup job.
  - "0 %" in practice means "nothing that was confirmed as saved is ever lost". Write that down as the agreed target.
