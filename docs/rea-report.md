# Rootline-new: project analysis report

Date: 2026-12-18 · Branch: `feat/ble-ota-mode0-mode1` · HEAD: `062ef84` · Version file: `1.0.0-rc.7`

This report maps the project, checks the build outputs against the source, traces the main flows, and lists
the problems found, most important first. Every finding names the files and lines that show it.
No project code was changed. The rebuilds used to check the build outputs were made in a temporary
folder outside the project.

**Evidence labels.** *Observed*: read in a file, or seen in command output. *Derived*: computed from
observed data (hashes, rebuilds, comparisons). *Inferred*: a conclusion drawn from the code, not seen at
runtime. No tool was run against real hardware, and no browser session was observed.

---

## 1. Summary

| # | Severity | Finding | Where |
|---|---|---|---|
| C1 | **Critical** | The charger firmware prints its **production** RMS MQTT client private key on the UART, and EVAC saves the UART log verbatim in every run | `Test_Automation/EVAC Testing/Results/…/uart.log:600-655`, `evac/core/results.py:122,172` |
| H1 | High | A plain `npm run build` makes a hosted-mode portal; `Rootline.bat` then serves it as the local portal, and records fail to load | `src/config.ts:26,37-38`, `Rootline.bat`, `server/serve.mjs:24-36` |
| H2 | High | Uncommitted EVAC and OCPP changes import `rootline_common/quick_tunnel.py`, which is **untracked**. A commit without it breaks EVAC at startup and leaves it out of the release | `evac/drivers/csms_driver.py:19-20`, `OCPP/csms/__main__.py:147` |
| H3 | High | CI is red at HEAD: `test_repo_rules.py` fails on a committed Bluetooth test | `Test_Automation/Bluetooth/tests/test_no_ack_session.py:265` |
| M1 | Medium | The OCPP CSMS public relay (bore.pub) is plain `ws://`, and the charger password is off by default | `OCPP/csms/tunnel.py:1-30`, `OCPP/csms/state.py:80` |
| M2 | Medium | Shared records: the first person to sign in becomes admin, and anyone else is a tester who can overwrite records | `worker/store.ts:201-213` |
| M3 | Medium | `dist/` and `dist-hosted/` are builds of the **uncommitted** working tree, not of a commit or release; `wrangler deploy` uploads `dist-hosted/` | Section 3 |
| M4 | Medium | About 3,700 lines of uncommitted changes, plus untracked folders with no backup (`ATE_MACHINE_LEARNING/`, `System_Master/`, `quick_tunnel.py`) | `git status` |
| L1-L9 | Low | Agent hardening, missing security headers on the local server, `workers.dev` route, docs that point at deleted files, stale docs, a stale developer zip, unused files, a small edge case in uncommitted code | Section 5 |

Test runs (all from this analysis, Section 6): portal and Worker 66/66 passed, agent 53/53 passed,
Bluetooth 189/189 passed, ATE package 137/137 passed, shared Python library 98 passed and **1 failed** (H3).

---

## 2. Project map

### 2.1 Parts and what each does

| Part | Path | What it is | Talks to |
|---|---|---|---|
| **Portal** (web app) | `src/` (React 19, TypeScript, Vite 8, Tailwind 4, TanStack Query) | Validation work-management UI: dashboard, tasks, issues, validation plans/cases/executions, field, production, knowledge, tools, automation, learning, settings | The agent (`src/services/agentClient.ts`) or the cloud Worker (`src/services/cloudClient.ts`) |
| **Records layer** | `src/services/db.ts`, `storeSync.ts`, `*Service.ts` | In-memory store with a write gate; saved as one JSON document with ETag/If-Match | `agentClient` (local) or `cloudClient` (hosted), chosen by `RECORDS_MODE` (`src/config.ts:37-38`) |
| **Rootline Agent** | `agent/agent.mjs`, `agent/lib/*.mjs` (Node standard library only) | The portal's only local API on `127.0.0.1:47800`: pairing, roles, launching and stopping tools, data folder, `{dataRoot}\portal\db.json`, sessions | Portal (HTTP + CORS), `Test_Automation/tools.json`, the tools' run files, Explorer, `%APPDATA%\Rootline\*.json` |
| **Cloud Worker** | `worker/index.ts`, `access.ts`, `store.ts`, `wrangler.jsonc` | Hosted portal on Cloudflare Workers: static assets plus `/api/v1` shared records in one Durable Object, behind Cloudflare Access | Cloudflare Access (JWT certs), Durable Object storage |
| **Local release server** | `server/serve.mjs` | Serves `dist/` on `localhost:5173` (static files only) | Browser |
| **Dev agent hook** | `server/toolLauncher.ts`, `vite.config.ts` | `npm run dev` starts the agent inside Vite, or reuses a running one | Agent |
| **Launchers** | `Rootline.bat`, `agent/Rootline-Agent.bat`, `test-local.cmd` (untracked), `Package.bat` | Start the agent and portal; local Worker test copy; developer zip | Node, agent, Wrangler, git |
| **Installer** | `installer/Rootline.iss`, `scripts/build_installer.py` | Inno Setup per-user installer: release files, Python 3.12 if missing, autostart, `rootline-agent://` URL handler | Agent, the hosted portal URL |
| **Release tooling** | `scripts/build_release_zip.py`, `check_release_content.py`, `release_notes.py`, `.github/workflows/release.yml` | Tag → local and hosted builds → zip (git archive + `dist/` + verified Node) → installer → Worker deploy | nodejs.org, python.org, Cloudflare |
| **CI** | `.github/workflows/ci.yml` | tsc, eslint, vitest, vite build, npm audit, agent tests, ruff, Python suites per tool | — |
| **Shared Python library** | `Test_Automation/_common/rootline_common/` | Config, paths, sessions, run files, local-only Flask guard (`web.py`), network selection (`netsel.py`), secret store, tunnel (`quick_tunnel.py`, untracked) | Every Python tool |
| **Test tools** (12, in `Test_Automation/tools.json`) | `Bluetooth`, `Serial`, `DLB`, `OCPP`, `RMS`, `Load_Sim`, `Energy Meter`, `Calibration`, `Oscilloscope`, `EV_Simulator`, `EVAC Testing`, `Thermal_Logger` | Bench tools for EV chargers: BLE OTA and commands, UART debug, dynamic load balancing, OCPP CSMS, RMS (MQTT) logger, load simulator, meter, calibration, DSO, EV simulator, end-to-end acceptance (EVAC), thermal logging | Chargers over BLE, UART, OCPP WebSocket, MQTT/TLS, CAN, Modbus, VISA; the agent through run files |
| **ATE package** (untracked) | `ATE_MACHINE_LEARNING/ate/` | Rule-based test sequencer ("brain"), links and skills, simulated devices. **No machine learning**: the README says "Layer 4 (AI) is not built", and `ate/real/` adapters were "never on hardware" | Wraps EVAC drivers (`ate/real/evac_shim.py`) |
| **Data and fixtures** | `public/data/ac-charger-workbook.json`, `AC_EV_Charger_Test_Suites_Complete.xlsx`, `scripts/generate-bundled-workbook.ts` | Bundled AC charger test library, added once after the first load | Portal |
| **Simulated firmware** | `Test_Automation/EVAC Testing/sim_assets/*.bin` (11 files) | Placeholder images for the EVAC simulator (see 3.4) | EVAC simulator |
| **Docs and papers** | `docs/`, `pre-deployment-audit/`, `AUDIT_PROMPT.md`, `Review/` (ignored copy) | Install guide, runbook, release notes, review and implementation papers | — |
| **AI tooling** | `.claude/` (68 tracked files) | Claude Code skills and agents | — |

### 2.2 How the parts connect

```
                Cloudflare Access (login)
                        │ Cf-Access-Jwt-Assertion
 Browser ── https ──► Worker (worker/index.ts) ──► Durable Object RecordsStore (shared records)
   │                    └─ static assets (dist-hosted/)
   │
   ├── http://127.0.0.1:47800 (CORS + PNA, X-Rootline-Token) ──► Rootline Agent (agent/)
   │                                                              ├─ tools.json → cmd.exe /c <launcher>.bat
   │                                                              ├─ {dataRoot}\portal\db.json (local records)
   │                                                              └─ run files {dataRoot}\run\<CODE>.json
   │
   └── http://localhost:5173 ──► serve.mjs (dist/)  or  Vite dev server (npm run dev, agent in-process)

 Tools (Python, Test_Automation/*) ──► chargers: BLE, UART, OCPP-WS (:9000/9091), MQTT-TLS (:8883), CAN, VISA
   OCPP CSMS / EVAC ──► public relay bore.pub:<port> (ws://)  or  <random>.trycloudflare.com (wss://)
```

---

## 3. Build outputs compared with the source

### 3.1 What exists

| Output | Contents | Verdict |
|---|---|---|
| `dist/` (87 files) | Local portal build | Build of the **current uncommitted tree** in **hosted** mode (see H1). It was written by `npm run build` during an earlier step of this session (15:41). |
| `dist-hosted/` (87 files) | Hosted portal build, the `assets.directory` in `wrangler.jsonc:10` | Build of the **current uncommitted tree**, written at 15:56 today (most likely by `test-local.cmd`). It does not match HEAD. |
| `dist-release/Rootline_8c707c1_2026-12-14_09-08-20.zip` (1,533 entries, 73.6 MB) | `Package.bat` developer zip (`git archive` of commit `8c707c1`) | Stale (L6). No secrets in it. |
| `Test_Automation/Bluetooth_backup_before_noack_removal_20261217.zip` (198 entries) | Manual backup of the Bluetooth tool | Gitignored (`.gitignore:12`) and redundant with HEAD (L7). |
| `Test_Automation/EVAC Testing/sim_assets/*.bin` | 11 "firmware" files | Generated placeholders, match the source (3.4). |
| Installer `.exe`, release `Rootline_vX.Y.Z.zip` | — | **Not present locally.** CI builds them (`release.yml:62-75`), so they could not be checked. |
| `.exe`, `.dll`, `.hex`, `.apk`, `.elf` | — | None outside `node_modules/` and `.venv/`. No native binary needed reverse engineering, so the REA tools were not used. |

### 3.2 Method (derived)

1. `git archive HEAD` of the portal sources, extracted to a temporary folder, then `vite build --mode hosted`.
2. `vite build` of the current working tree, hosted and local, into a temporary folder.
3. Compared with `dist-hosted/` and `dist/`, first byte for byte, then with the 8-character content
   hashes in file names masked out (Rolldown's hashes changed between runs although the content was the same).

### 3.3 Results (derived)

| Comparison | Files that differ (hashes masked) | Meaning |
|---|---|---|
| `dist-hosted/` vs HEAD build | 76 of 86 | `dist-hosted/` is **not** a build of any commit |
| `dist-hosted/` vs working-tree build | 1 (`PageHeader.js`) | The only difference is `VITE_DEPLOY_MODE:"hosted"`, which my rebuild added to `import.meta.env`. Otherwise **identical**. |
| `dist/` vs working-tree build | 1 (`PageHeader.js`) | Same single difference: `dist/` has **no** `VITE_DEPLOY_MODE`, so it is hosted-mode (H1) |

Nothing in the builds is missing from the source: every module comes from the working tree. What
differs from git is the **uncommitted** source (83 files changed, M3/M4), including the UI fixes made
earlier in this session.

### 3.4 Firmware images (observed + derived)

All 11 `sim_assets/*.bin` files are ASCII headers followed by padding, with entropy 0.07–0.12 (4.48 for the
30-byte `fw_short.bin`). Examples: `EVACSIM GOOD 35.39.4.13 SIMULATED image`, `EVACSIM CORRUPT image`,
`EVACSIM SHORT truncated image`. They match the generator in `Test_Automation/EVAC Testing/evac/sim/bench.py:29-52`
exactly: header + 4,096 × `0x00` (GOOD, 4,134–4,136 B), header + 4,096 × `0xFF` (CORRUPT, 4,118 B),
header only (SHORT, 30 B). **No real charger firmware is in the repository.**

### 3.5 Developer zip contents (observed)

- No keys, certificates, `.env`, `.venv`, logs, results or databases: a scan of all 1,533 entries found no
  matches. That is expected, because it is a `git archive`.
- It contains `.claude/` (76 files), `pre-deployment-audit/`, the review papers and test suites. Commit `8c707c1`
  predates the `export-ignore` rules (that commit's `.gitattributes` has 0 `export-ignore` lines). The current
  `.gitattributes:25-41` would leave these out.

---

## 4. Main flows, traced end to end

### F1. Local startup (release or developer clone)
1. `Rootline.bat`: finds Node (`runtime\node\node.exe` or PATH) and requires ≥ 22.12.
2. `:agent_up` probes `http://127.0.0.1:47800/v1/health`. If nothing answers, it starts `agent\Rootline-Agent.bat` and waits up to 10 s.
3. Agent: `agent/agent.mjs:main()` → `loadConfig` (`agent/lib/config.mjs:61`) → `loadAgentJson` (creates `%APPDATA%\Rootline\agent.json` on first run, bind `127.0.0.1`, `config.mjs:137-163`) → `listen(47800)`. A second start finds the port busy plus a running agent and exits quietly (`agent.mjs:389-395`).
4. If `dist\index.html` exists, the release path runs: `node server\serve.mjs` on 127.0.0.1 and ::1 (`serve.mjs:79-99`). Otherwise developer mode runs `npm ci` if needed, then `vite --open`, and `server/toolLauncher.ts` starts or reuses the agent.
5. Browser: `src/main.tsx:25` `await initStore()` → `storeSync.ts:340`. In agent mode it calls `agentClient.health()` (`agentClient.ts:302-325`), which returns `too_old`, `not_paired` or `connected`, then `GET /v1/db` with an ETag.
6. Pairing: `POST /v1/pair/start` prints a 6-digit code in the agent window (`auth.mjs:53-60`). `POST /v1/pair/finish` returns a 32-byte token; only its SHA-256 is stored in `agent.json` (`auth.mjs:62-91`). The token is kept in `localStorage['rootline.agent.v1']` (`src/config.ts:65`).

### F2. Hosted startup and sign-in
1. Request → Cloudflare Access → Worker. Only `/api/*` runs the Worker code (`wrangler.jsonc:14`); everything else is static assets with the CSP in `public/_headers`.
2. `worker/index.ts:signedInUser` verifies `Cf-Access-Jwt-Assertion`: RS256, `kid` from `https://<team>/cdn-cgi/access/certs`, `aud`, `iss`, `exp`, `nbf` (`worker/access.ts:51-75`; called from `worker/index.ts:75`). No login configured gives 503, a bad token gives 401.
3. Non-GET requests must have `Origin == url.origin` (`index.ts:105-107`), which blocks cross-site writes.
4. The Durable Object `RecordsStore` checks the role (`store.ts:202`): GET `/me`, GET/PUT `/db` (tester+), backups, restore and roles (admin).
5. Portal: `RECORDS_MODE='cloud'` for a production hosted build (`src/config.ts:37-38`). The agent is used for tools only once this browser has paired.

### F3. Saving a change
1. A service mutates `db` (e.g. `knowledgeService.ts:121-135`) and calls `recordActivity()` (`db.ts:310`).
2. `recordActivity` → `assertWritable()` (`db.ts:172`): if the gate blocks (read-only, NOT SAVED, conflict, viewer), the store **rolls back** to the last accepted JSON and throws `WriteBlockedError`.
3. `persist()` (`db.ts:181`) → `onBatch` (`storeSync.ts:172`) → saves 500 ms later (`SAVE_DELAY_MS`, `storeSync.ts:78`).
4. `flush()` (`storeSync.ts:181`) → `backend.putDb(text, etag)`. On the agent this is `PUT /v1/db` with `If-Match` (`agent.mjs:252-256`), then `db.put`: serialised, If-Match check, knowledge deletes only for admins, atomic write, 3 rolling `.bak` files and 14 daily backups (`agent/lib/db.mjs:94-123`). On the cloud it is the Durable Object `store.put`.
5. 412 → `resolveConflict` (merge by record). Other errors → NOT SAVED banner, kept for Retry. The uncommitted change saves when the tab is hidden and asks before leaving the page (`src/main.tsx` diff, `storeSync.ts:223-240`).
6. Scan: every mutating service function calls `recordActivity()` (the five candidates checked were false positives).

### F4. Launching and stopping a tool
1. Tools page → `toolsService.launch(id)` (`src/services/toolsService.ts:163`) → `agentClient.launch(agentId)` (`agentClient.ts:356`) → `POST /v1/tools/:id/launch` with the token.
2. Agent: route `agent.mjs:188`, token and tester role check (`agent.mjs:271-275`) → `tools.launch` (`agent/lib/tools.mjs:133`): id must match `^[a-z0-9][a-z0-9-]{0,40}$` and be listed in `Test_Automation/tools.json`; the launcher must be `.bat/.cmd/.exe` inside `Test_Automation` (`tools.mjs:80-87`).
3. Spawn: `cmd.exe /d /s /c ""<launcher>""`, detached (`tools.mjs:12-24`). The tool writes `{dataRoot}\run\<CODE>.json` (pid, url, shutdownUrl), which `status()` reads.
4. Stop: POST `shutdownUrl`, then `taskkill` (close), then `taskkill /F`, waiting up to 10 s at each step, then the run file is removed (`tools.mjs:179-200`).
5. Web tools (DLB, OCPP, RMS, EVAC) serve Flask UIs guarded by `rootline_common/web.py:local_only` (Host must be localhost, Origin must match, POST must be JSON).

### F5. Charger ↔ OCPP CSMS, including the public address
1. `OCPP/csms/__main__.py:63` `main()` → `CsmsServer` binds to the bench adapter chosen by `netsel.csms_bind()` (`server.py:400-409`), not `0.0.0.0` unless the user allows it.
2. Optional public address: `PublicTunnel` (`__main__.py:102-114`) speaks the bore protocol to `bore.pub:7835` and forwards each public connection to `127.0.0.1:<csms port>` (`tunnel.py:535-537`). The fallback is a Cloudflare quick tunnel (`wss://<random>.trycloudflare.com`, `__main__.py:146-147`, **untracked** `quick_tunnel.py`).
3. Handshake: `process_request` (`server.py:221-251`) refuses connections through a closed Cloudflare tunnel, blocked IDs, IDs not on the allow-list (`id_refusal`, `server.py:95-114`) and, when `require_password` is on, wrong Basic auth (`password_refusal`, `server.py:117-134`; the password is in `%APPDATA%\Rootline\secrets.json`, ACL limited to the user, `secretstore.py:1-5`).

### F6. EVAC run and device logs
1. EVAC writes a run folder `{dataRoot}\EVAC\<YYYY-MM>\EVAC_<serial>_<start>\` (`evac/core/results.py:3`) with `uart.log`, `ble.log`, `ocpp.jsonl`, `can.log`, `scope/` and more (`results.py:122`).
2. UART lines are written as received (`results.py:172`), with nothing filtered out. The charger prints its TLS identity during MQTT bring-up, so it ends up in the run folder (C1).

### F7. Release, install and update
1. A tag runs `release.yml`: a local build (`VITE_DEPLOY_MODE=local`, line 45) and a hosted build (`--mode hosted`, lines 51-56).
2. `build_release_zip.py`: `git archive HEAD` (tracked files only, `export-ignore` honoured) + `dist/` + `node.exe` checked against nodejs.org `SHASUMS256.txt` (`build_release_zip.py:37-55`) + a content check.
3. `build_installer.py` → Inno Setup (`installer/Rootline.iss`): per user (`PrivilegesRequired=lowest`, line 30) into `%LOCALAPPDATA%\Programs\Rootline`, silent Python 3.12 install if missing (line 72), autostart shortcut (line 73), `rootline-agent://` handler that only starts the agent and never passes the link text (lines 61-70).
4. Worker deploy via `cloudflare/wrangler-action` pinned by SHA (`release.yml:122`).
5. Update check: the portal requires `apiVersion ≥ MIN_AGENT_API` and `version ≥ MIN_AGENT_VERSION` (`agentClient.ts:324`). The download link is the installer of the portal's own version (`src/config.ts:55-60`).

### F8. Bundled workbook
`public/data/ac-charger-workbook.json` (generated by `scripts/generate-bundled-workbook.ts`) is fetched and added once after the first load (`applyBundledWorkbook()`). A marker and an activity entry stop it from coming back after a delete.

---

## 5. Problems, ranked

### C1 — Critical: production RMS client key printed by the firmware and stored by EVAC
**Observed**
- `Test_Automation/EVAC Testing/Results/SPIN_AIR_LC/UNKNOWN/20261214_130029/uart.log`
  - Line 600: `MQTT-TLS: client-identity=SD … key=1704`.
  - Line 627: `MQTT-CERT: ===== CLIENT-KEY (in use) BEGIN (1704 bytes) =====`.
  - Lines 628-655: a full `BEGIN/END PRIVATE KEY` block.
  - The charger was connecting to `charger-iot.spinrms.com:8883` (lines 592-598).
- `Test_Automation/Serial/data/sample_session.log:118-120` (tracked): the same firmware message with the key replaced by `FAKEFAKE…`. The behaviour was already known and redacted by hand in that sample.

**Derived**
- After removing timestamps, the key body in `uart.log` has SHA-256 prefix `3fa364e428942e5c`.
- That is **identical** to `Test_Automation/EVAC Testing/Prod_RMS_Certs/mqtts_client_key.txt` and
  `Test_Automation/RMS/example_certs/RMS_Certs/Prod/mqtts_client_key.txt`.
- It is not the Dev key (`bebea51757b7afe1`).

**Inferred**
- Anyone with UART access to a charger (a 3-pin header) can read the production RMS client identity.
- Every EVAC run copies it into `{dataRoot}\EVAC\…`, and the data folder may be shared.

**Checked and clean**
- The key files and `Results/` are gitignored (`.gitignore:83,84,107`).
- Neither appears in any commit: both `BEGIN PRIVATE KEY` blocks in git history are `FAKE` placeholders (`f0f3089`, `d2e1109`).
- `git archive` releases cannot include them.

**Fix**
1. Firmware: remove the `MQTT-CERT … CLIENT-KEY` dump, or limit it to debug builds.
2. EVAC: redact PEM private-key blocks before writing `uart.log` (`evac/core/results.py`).
3. Treat this production client key as exposed: rotate it, then delete the old run folders.

### H1 — High: `npm run build` produces a portal that `Rootline.bat` serves locally and that cannot load records
**Observed**
- `package.json` `"build": "tsc -b && vite build"` sets no `VITE_DEPLOY_MODE`.
- `src/config.ts:26` treats anything other than `local` as `hosted`.
- `src/config.ts:37-38`: a production hosted build uses `cloud` records.
- `dist/assets/PageHeader-*.js` contains `{…MODE:"production",PROD:!0…}` with no `VITE_DEPLOY_MODE`.
- `Rootline.bat` serves `dist\` whenever `dist\index.html` exists.
- `server/serve.mjs:resolveFile` returns `index.html` for `/api/v1/db` and `/api/v1/me` (checked: both resolve to `dist\index.html`).
- `cloudClient.ts:85` throws "came without an ETag" when that HTML reply has no ETag.
- CLAUDE.md tells developers to run `npm run build` before declaring a step done.

**Impact (inferred)**
- In a developer clone, the next `Rootline.bat` serves the wrong build.
- The local portal ignores the agent's records and shows a records error.
- **`dist/` exists on this PC right now**: it was created by an `npm run build` during an earlier step of this session.

**Fix**
- Derive the mode from `import.meta.env.MODE === 'hosted'`, or default to `local`, or put `VITE_DEPLOY_MODE=local` in the build script.
- Have `serve.mjs` answer `/api/*` with 404 JSON instead of the SPA.
- Until then, delete `dist/` on dev PCs.

### H2 — High: an untracked module is required by uncommitted EVAC and OCPP code
**Observed**
- `git status`: `?? Test_Automation/_common/rootline_common/quick_tunnel.py` and `?? …/tests/test_quick_tunnel.py`.
- At HEAD, nothing imports `quick_tunnel` (the tunnel code was inside `csms_driver.py`).
- The working tree imports it:
  - `Test_Automation/EVAC Testing/evac/drivers/csms_driver.py:19-20` (module top level).
  - `Test_Automation/OCPP/csms/__main__.py:147` and `OCPP/csms/tunnel.py:712`.

**Impact (inferred)**
- Committing the modified files without the new one makes EVAC fail at import, so the tool won't start.
- The release (`git archive HEAD`) would ship without the file.

**Fix**: commit `quick_tunnel.py` and its test together with the EVAC and OCPP changes.

### H3 — High: CI fails at HEAD
**Observed**
- `python -m pytest Test_Automation/_common/tests`: `FAILED test_repo_rules.py::test_stored_times_come_from_timeutil` on `Bluetooth/tests/test_no_ack_session.py:265` (`datetime.now()`).
- That line is in commit `062ef84`.
- CI runs this suite (`.github/workflows/ci.yml:112`).

**Fix**: use `rootline_common.timeutil` in the test, or mark the line `# display-only`.

### M1 — Medium: the OCPP public relay is plain text, and the charger password is off by default
**Observed**
- `OCPP/csms/tunnel.py:1-30`: bore.pub "passes the bytes through without reading them: the charger keeps using plain `ws://`". The address is `ws://bore.pub:<port>/<ChargePointId>`.
- `OCPP/csms/state.py:80`: `"require_password": False`.
- `server.py:95-114`: an "Accept any charger ID (lab use)" setting.
- `server.py:117-134`: Basic auth (security profile 1).

**Inferred**
- While the relay is open, anyone who finds `bore.pub:<port>` (a small, scannable port space) can connect with an allowed or guessable charger ID. With "accept any" ticked, any ID works. They can then feed the CSMS false data.
- Any Basic-auth password crosses the internet in clear text over the bore path.

**Fix**
- Require the password whenever a public address is open.
- Prefer the Cloudflare `wss://` path.
- Show a warning when "accept any ID" is combined with a public address.

### M2 — Medium: role bootstrap on shared records
**Observed**: `worker/store.ts:201-213`. With no roles stored, the first signed-in user becomes admin. Anyone not listed is a `tester`, and testers may `PUT /db` (everything except deleting knowledge entries, `index.ts:180-183`).

**Inferred**: safety depends entirely on how narrow the Cloudflare Access policy is. A broad policy (a whole domain, or one-time PIN to any email) lets the first visitor take admin, and every allowed user can overwrite records.

**Fix**
- Default unlisted users to `viewer`.
- Seed the first admin from an environment variable instead of "first visitor".

### M3 — Medium: builds come from uncommitted code, and a hand deploy would ship it
**Derived**: Section 3.3.

**Observed**
- `test-local.cmd` (untracked) runs `vite build --mode hosted --outDir dist-hosted`.
- `wrangler.jsonc:10` deploys `./dist-hosted`.

**Inferred**: a manual `npx wrangler deploy` after `test-local.cmd` would put uncommitted, untested code live. CI and Git deploys are not affected because they build from the commit.

**Fix**: have `test-local.cmd` build into another folder, or deploy only from CI.

### M4 — Medium: uncommitted and untracked work at risk
**Observed**
- `git diff --stat HEAD`: 83 files, +2,304/−3,733. This covers the OCPP tunnel and web changes, the Bluetooth no-ack removal, EVAC sync, RMS, and portal changes.
- Untracked and in no backup:
  - `ATE_MACHINE_LEARNING/` (64 files, 4,412 lines of Python, its test suite and a SQLite run database).
  - `System_Master/System Master.xlsx`.
  - `test-local.cmd`.
  - `quick_tunnel.py`.

**Fix**: commit, or at least push a work-in-progress branch.

### L1 — Low: agent hardening
All observed in `agent/`:
- **Roles are per Windows account, not per browser.** `auth.mjs:role()` reads `roles.json` for the user running the agent, so every paired browser on a PC gets the same role.
- **A token's origin is stored but never checked.** `pairFinish` stores `origin` (`auth.mjs:85`), but `verify()` ignores it (`auth.mjs:93-97`).
- **`GET /v1/health` needs no token.** It returns `DOMAIN\user` and the host name to any allowed origin (`agent.mjs:169-172`).
- **Requests without an Origin header are accepted** (`http.mjs:66`). Any local process can trigger the 10-minute pairing lockout (`auth.mjs:45-51`, `MAX_WRONG`/`LOCKOUT_MS`). That is a nuisance only.
- **`isInside()` compares resolved path strings, not real paths** (`util.mjs:114-118`). A junction inside `Test_Automation` or the data folder could point outside it. Low risk: `tools.json` and `sessions_index.json` are local files.
- **The agent token is in `localStorage`** (`src/config.ts:65`). That is safe while the CSP `script-src 'self'` holds (`public/_headers`).

### L2 — Low: the local portal server sends no CSP or frame protection
`server/serve.mjs:42` sends only `X-Content-Type-Options` and `Referrer-Policy`. The hosted build sends a full CSP and `X-Frame-Options: DENY` (`public/_headers`).

### L3 — Low: the `workers.dev` route is not turned off
`wrangler.jsonc` has no `"workers_dev": false`, so the Worker is probably also served at `rootline.<account>.workers.dev`, possibly outside Access.

The API stays protected, because the Worker checks the Access JWT `aud` itself (`access.ts:70`). The static bundle would be public. Unverified: I could not check the Cloudflare dashboard.

### L4 — Low: Bluetooth docs and code point at deleted files
**Observed**: these files are deleted in the working tree:
- `New_No_Ack/App_Team_BLE_OTA_Spec.md`
- `New_No_Ack/BLE_OTA_MODE.pdf`
- `New_No_Ack/4_Validation_Python_BLE_OTA_Guide.md`

They are still cited as the protocol source in:
- `Bluetooth/README.md:146`
- `ble_ate/config.py:88`
- `ble_ate/ota/protocol.py:20`
- `ble_ate/ota/session.py:3`

**Fix**: keep the spec files, or update the references.

### L5 — Low: tool docs out of date
- `Test_Automation/RMS/md_files/08-business-logic.md:56` and `10-code-review.md:28` describe `shell=True`, which no longer exists in the RMS code.
- `RMS/md_files/09-integrations-and-config.md:63` describes `host='0.0.0.0'`, but `RMS/app.py:563` uses `HOST`.
- `OCPP/md_files/04-pages-and-screens.md:21,94` and `09-integrations-and-config.md:25` describe `0.0.0.0:9000`, but the code binds through `netsel`.

### L6 — Low: stale developer zip
`dist-release/Rootline_8c707c1_2026-12-14_09-08-20.zip` was built from an old commit, before the export rules. It has no `dist/`, so on another PC it falls into developer mode (`npm ci`, needs internet). Delete it, or rebuild with the current `Package.bat` / `build_release_zip.py`.

### L7 — Low: unused and leftover files
- **`Test_Automation/Claude_GitHub_Repos.docx`** — a personal note ("10 GitHub Repos for Claude…"). It is tracked and not export-ignored, so it **ships in every release**. Nothing references it.
- **`exicom-logo.webp`, `spin-logo.jfif`** (repo root) — not referenced (also noted in `pre-deployment-audit/01-project-architecture.md:208`).
- **`public/exicom-logo.png`** — copied into every build, never used. Only the white logo and `spin-logo.png` are used.
- **`Review/`** (ignored) — a copy of `docs/review/` and `docs/implementation/` that differs only in line endings.
- **`Test_Automation/Bluetooth_backup_before_noack_removal_20261217.zip`** (4.1 MB, ignored) — redundant with HEAD.
- **`Test_Automation/EVAC Testing/Results/`** — leftover from the old results layout. It holds the C1 key; delete it after rotating the key.
- **`pre-deployment-audit/`, `AUDIT_PROMPT.md`** — historical papers. They are export-ignored, so this is only clutter.

### L8 — Low: edge case in uncommitted agent detection
`src/services/agentClient.ts` (diff): after any non-timeout failure, a `no-cors` probe that succeeds is reported as "agent refuses this page". A `403 bad_host` reply (sent without CORS headers, `http.mjs:58-64`), for example with a custom `VITE_LOCAL_AGENT_URL` host, would get that message although the origin is allowed.

### L9 — Low: the ATE package name and status
`ATE_MACHINE_LEARNING/README.md` ("Layer 4 (AI) is not built"; `ate/real/` "NOT RUN ON HARDWARE YET"). The folder name suggests machine learning that is not there. Its `settings/connections.json` holds no secrets (mode `sim`).

---

## 6. Tests run during this analysis

| Suite | Command | Result |
|---|---|---|
| Portal + Worker | `npx vitest run` | 11 files, 66/66 passed |
| Agent | `npm run test:agent` | 53/53 passed |
| Shared Python library | `pytest Test_Automation/_common/tests` | 98 passed, **1 failed** (H3) |
| Bluetooth | `python -m unittest discover -s tests -p "test_*.py"` (own venv, Qt offscreen) | 189/189 passed |
| ATE package | `pytest` (OCPP venv) | 137/137 passed |
| Build, lint, fixtures | `npm run build`, `npm run lint`, `npm run check:data` (earlier this session) | Passed |

---

## 7. What is done well

- **Agent.** It binds to loopback only, and `agent.json` refuses any other address (`config.mjs:117`). It checks the Host header against DNS rebinding (`http.mjs:58-64`) and has an origin allow-list. Tokens are stored as hashes and compared in constant time, pairing is rate-limited with a lockout, and only manifest IDs can be launched, from paths inside `Test_Automation`. Writes need JSON, which blocks plain HTML form posts. Request bodies have size limits.
- **Records.** Optimistic concurrency with ETag/If-Match on both backends, atomic writes, rolling and daily backups, rollback when a write is blocked, and admin-only knowledge deletion enforced on the server.
- **Cloud.** Full JWT verification (signature, `aud`, `iss`, `exp`), a same-origin check on writes, and strict API headers. The CSP on the static pages allows only the agent's loopback address.
- **Supply chain.** Node runtime and Python installer are verified by checksum. Python dependencies are installed with `--require-hashes`, and GitHub Actions are pinned by SHA. Releases come only from `git archive`, and gitleaks is configured.
- **Tools.** A shared local-only guard on every Flask app, the CSMS binds to the bench adapter by default, secrets live in a user-only `secrets.json`, and errors return incident IDs instead of tracebacks.
- **Simulation.** Simulated firmware is clearly labelled and generated by code. The ATE package defaults to `sim`.

---

## 8. Scope and limits

| Question | Status |
|---|---|
| 1. Project map | Answered (Section 2). |
| 2. Builds vs source | Answered for `dist/`, `dist-hosted/`, both zips and the firmware images. Not possible for the installer `.exe` and the release zip: they are not on this PC. |
| 3. Flows | Answered statically for F1–F8. Not observed at runtime with hardware or a live browser. |
| 4. Problems | Answered for the agent, Worker, server, portal storage, installer, release scripts, shared Python library, OCPP CSMS handshake and tunnel, EVAC logging, and repo-wide pattern scans (secrets, `eval`/`pickle`, `shell=True`, TLS off, wide binds, debug leftovers). **Partial** for the 1,141 files in `Test_Automation`: each tool's internals (Oscilloscope, DLB, Energy Meter, Calibration, Load_Sim, EV_Simulator, Thermal_Logger) were covered by the pattern scans and their CI test suites, not read line by line. |
| 5. Report | This file. |

The REA reverse-engineering tools were not needed: the repository holds complete source for every part,
and the only binaries are generated simulator placeholders and zip archives, all checked above.
