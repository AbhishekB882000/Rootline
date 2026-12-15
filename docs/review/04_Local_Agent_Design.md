# Rootline Local Agent — Design (fix for B2-004)

**Decision (project owner, 2026-12-14):** engineers must be able to launch the test tools from the **hosted** portal URL.
**Consequence:** the hosted page cannot start programs itself, and a hosted server can only start programs on the server. So every test PC runs a small **Rootline Agent** that the hosted page talks to over loopback (`127.0.0.1`).

Related findings: B2-004 (this design), A2-002 / A2-004 (auth, launch by ID), B4-003 (stop), B2-002 (timeouts, status), A4-001 (data folder picker).

## 1. Shape

```
Engineer's browser ── https://<hosted-portal> (Cloudflare Access login)
        │  fetch, CORS + Local Network Access permission
        ▼
http://127.0.0.1:47800   Rootline Agent  (Node, runs as the logged-in Windows user, no admin)
        │  launch by tool ID from tools.json; never a path from the browser
        ▼
Test_Automation\<Tool>\<Tool>.bat → Python tool (unchanged)
```

- **What it is:** the existing `server/toolLauncher.ts` logic moved into a standalone Node process: `agent/agent.mjs`, with the shared code in `agent/lib/*`. The Vite plugin imports the same lib, so local dev keeps working.
- **What it is not:** it is not a web server for the portal UI. It launches, stops and reports on tools, picks the data folder, lists recent sessions and **stores the portal's records** on this PC in `{dataRoot}\portal\db.json` (decision D3, amended in Phase 3: the hosted and the local portal on one PC then show the same records).
- **Built:** `agent/agent.mjs` and `agent/lib/*.mjs` (Node standard library only, no `node_modules`), tests in `agent/test`, `agent/README.md`.

## 2. Network and browser rules

| Rule | Value |
|---|---|
| Bind | `127.0.0.1` only. Never `0.0.0.0`, never `::`. On startup, refuse any `bind` value that isn't a loopback address. |
| Port | Default `47800`, configurable in `%APPDATA%\Rootline\agent.json`. If the port is busy, exit with "port 47800 used by <process> (pid n)". Never hop to another port, because the portal would not find it. |
| Host header | Must be `127.0.0.1:<port>` or `localhost:<port>`, else 403. This blocks DNS rebinding. |
| CORS | `Access-Control-Allow-Origin` = the request Origin **only if** it is in `allowedOrigins` (default: the hosted portal origin plus `http://localhost:5173` for dev). Never `*`. Send `Vary: Origin`. |
| Preflight | Answer `OPTIONS` with `Access-Control-Allow-Methods: GET, POST, PUT`, `Access-Control-Allow-Headers: Content-Type, X-Rootline-Token, If-Match`, `Access-Control-Expose-Headers: ETag`, `Access-Control-Allow-Private-Network: true` (the Chrome PNA preflight header), and `Access-Control-Max-Age: 600`. |
| Chrome/Edge Local Network Access | Checked in Phase 3 (Dec 2026) against Chrome's Local Network Access documentation. Chrome 142+ replaced the PNA preflight with a **permission prompt**: the first time the hosted page calls the agent, the user is asked to allow it. From Chrome 145 the permission is split, and loopback (`127.0.0.0/8`, `::1`, `localhost`) needs `loopback-network`. Permission is denied automatically on an insecure `http` top-level page (the hosted portal is `https`; the local portal is on localhost, which is the same address space as the agent, so it isn't asked). The portal should pass `targetAddressSpace: 'loopback'` in `fetch()` (Phase 4). The agent still answers the PNA preflight header for older browsers. |
| Mixed content | An `https` page calling `http://127.0.0.1` is allowed by Chrome, Edge and Firefox, because loopback counts as potentially trustworthy. Safari may block it, so document Safari as unsupported. Don't add a self-signed HTTPS certificate on loopback: it needs a trusted CA install (admin) and adds a private key to manage. |
| Timeouts | The portal uses `AbortSignal.timeout(3000)` for health and `10000` for launch and stop. |

## 3. Pairing and auth

The hosted portal is behind Cloudflare Access (B2-004 step 3), but the agent can't verify that login. So the agent trusts a **pairing token**, not the origin alone. A malicious page could get through CORS through a browser bug, or a local process could forge the Origin header.

1. In the portal, the user clicks **Connect this PC**. The portal calls `POST /v1/pair/start`. This needs no token, is allowed origins only, and is rate-limited to 5 per minute.
2. The agent shows a 6-digit code in its tray or console window, valid for 2 minutes and single use.
3. The user types the code into the portal, which sends `POST /v1/pair/finish {code}`. The agent returns a 256-bit random `token` and stores only its SHA-256 in `%APPDATA%\Rootline\agent.json`, together with the origin and the time.
4. The portal keeps the token in `localStorage['rootline.agent.v1']` (try/catch) and sends it as `X-Rootline-Token` on every call.
5. Five wrong codes in a row lock pairing for 10 minutes. "Forget this browser" is available in the agent tray, and **Unpair** is available in the portal.

Missing or wrong token returns 401. An origin that isn't allowed returns 403, with no CORS headers.

## 4. API (version 1)

| Method and path | Token | Body / response |
|---|---|---|
| `GET /v1/health` | no | `{agent:"rootline", version, apiVersion:1, paired:boolean, user, host}` |
| `POST /v1/pair/start` / `POST /v1/pair/finish` | no | see §3 |
| `GET /v1/tools` | yes | Tools from `tools.json` with `{id, name, installed:boolean, running:boolean, pid?}` |
| `POST /v1/pair/forget` | yes | Removes this browser's token |
| `GET /v1/whoami` | yes | `{windowsUser, displayName, role}` (see §4a) |
| `POST /v1/tools/:id/launch` | yes | `{pid}`, or 404 `unknown_tool` / `not_installed`, 409 `already_running` with `url` (the UI offers **Open**), 501 off Windows. Launch does **not** need a data root: the tool asks for it when a session starts (D6). |
| `POST /v1/tools/:id/stop` | yes | 1) the tool's `shutdownUrl` from its run file, 2) a close request to its windows (`taskkill` without `/F`: Qt tools run their shutdown and end their session as aborted), each with up to 10 s to exit, 3) `taskkill /PID n /T /F` of the tool and its launcher console, 4) the run file is removed. Returns `{stopped, method}`. Node can't send CTRL_BREAK to another console, so step 2 replaces it. |
| `GET /v1/data-root` | yes | `{path, set, ok, reason}`, with the same checks as `rootline_common.paths.check_data_root` |
| `POST /v1/data-root/pick` | yes, admin | Opens the native folder dialog on this PC, validates the folder, saves `config.json` atomically, audits old and new (A4-001). Cancel → 204. |
| `POST /v1/data-root/recheck` | yes | Re-runs the checks and recreates a deleted data folder (audited) |
| `GET /v1/sessions?limit=2` | yes | Newest entries of `{dataRoot}\sessions_index.json`, newest first; 412 when no data root |
| `POST /v1/sessions/:id/open` | yes | Opens that session's folder in Explorer on this PC. The id must be in `sessions_index.json` and its folder inside the data root (403 `outside_data_root`, 404 `unknown_session` / `session_folder_missing`). |
| `GET /v1/db` | yes | `{dataRoot}\portal\db.json` with `ETag: "<sha256>"`; 404 `no_db`; 409 `db_corrupt` with `{backups}` (the file is not touched) |
| `PUT /v1/db` | yes | `If-Match: <ETag>`, or `*` when there is no `db.json` yet; 428 without it; 412 `db_conflict` with the current ETag. Atomic write, `db.json.bak1`–`bak3`, one `backup-YYYY-MM-DD.json` a day, 14 kept. 10 MB limit (1 MB elsewhere). |
| `POST /v1/db/restore` | yes, admin | `{from: "bak1".. "bak3" or "backup-YYYY-MM-DD"}`; a damaged `db.json` is kept as `db.json.corrupt-<time>` |

All errors: `{error, message, fix}`.

- **Tool manifest:** `Test_Automation/tools.json` is the single source for tool IDs, launchers and folders. It replaces the free-text Launcher/Location fields in `src/data/seed.ts`. A user-added tool must be added to the agent's allow-list in `agent.json` by the PC owner. The browser can never supply a path.
- **Versioning:** the portal declares `MIN_AGENT_API = 1` and a minimum agent version. If `/v1/health` reports less, Launch is disabled with an "Update the agent" message.
- **Audit log:** `{dataRoot}\audit.log` (shared with the tools), or `%LOCALAPPDATA%\Rootline\agent\audit.log` while no data root is set. One JSON line per event: `{ts, windowsUser, origin, action, toolId?, pid?, result, detail?}`. Actions: `pair`, `pair_fail`, `unpair`, `launch`, `stop`, `data_root_set`, `data_root_recreated`, `db_restore`, `refused_origin`, `role_denied`.

## 4a. Roles

`%APPDATA%\Rootline\roles.json`: `{"admins": ["DOMAIN\\user"], "viewers": []}`. Anyone not listed is a **tester**. If the file is missing, the Windows user who pairs first becomes admin (written to the file and audited). A damaged file grants only viewer.

| Role | Allowed |
|---|---|
| viewer | `GET` only |
| tester | launch, stop, `GET`/`PUT /v1/db`, data-root recheck |
| admin | everything, including the data-root pick and `/v1/db/restore` |

A refused call gets 403 `role_required` (fix: "Ask a Rootline admin on this PC (listed in roles.json)") and a `role_denied` audit line.

**Limitation (risk R3):** the role belongs to the Windows account that runs the agent. Everyone who shares one Windows login on a PC gets the same role.

## 5. Install and run

- **Packaging (as built, Phase 7):** one release zip, `Rootline_vX.Y.Z.zip`, built only by CI from a tag (`.github/workflows/release.yml`, `scripts/build_release_zip.py`). It holds the portal (`dist/`, served by `server/serve.mjs`), the agent (`agent/`), `Test_Automation/` with `tools.json`, and a portable Node runtime in `runtime\node\node.exe`, checked against nodejs.org's published SHA256 at build time. `Rootline.bat` and `agent\Rootline-Agent.bat` use that Node when it is there, otherwise Node 22.12+ from PATH. No admin rights are needed; unzip anywhere the user can write. There is no separate agent zip and no SEA executable.
- **Where the tools are:** `agent.json` has `testAutomationDir`, `..\Test_Automation` by default (`agent/defaults.json`); if `tools.json` isn't there the agent asks with a folder picker and validates the choice.
- **Autostart:** optional, off by default. When enabled it adds a shortcut in the user's Startup folder (no admin, no service).
- **Rootline.bat:** in local mode it starts the agent and then the local portal, so the same agent serves both.
- **Updates (as built):** the release publishes `<hosted>/agent/latest.json` (`{version, url, notes}`), but the agent's daily check of it is **not implemented** in 1.0.0; behind Cloudflare Access it couldn't read the file anyway. The update path is the portal: it compares `/v1/health` with `MIN_AGENT_VERSION` and shows "Update needed" with the download link. The agent never updates itself.

## 6. Portal changes

| File | Change |
|---|---|
| `src/config.ts` | `AGENT_URL = import.meta.env.VITE_LOCAL_AGENT_URL ?? 'http://127.0.0.1:47800'`, `MIN_AGENT_API`. |
| `src/services/agentClient.ts` (new) | `health()`, `pair()`, `tools()`, `launch(id)`, `stop(id)`, `pickDataRoot()`. Timeouts, token header, and typed errors: `AgentNotRunning`, `NotPaired`, `AgentTooOld`, `Forbidden`, `DataRootNotSet`. |
| `src/services/toolsService.ts:133-151` | `launch()` calls `agentClient.launch(tool.id)`; the relative `/api/tools/launch` call is removed. |
| `src/features/tools/ToolsPage.tsx` | A connection chip: Not running / Not paired / Connected to <host> / Update needed. Launch is disabled with that reason, a Running badge appears, and a Stop button. |
| `src/components/layout/UserMenu.tsx` | "This PC: Connect / Unpair". |

Every error message says what happened, why, and what to do (B9), for example: "Rootline agent not running on this PC. Start 'Rootline Agent' from the Start menu or the Rootline folder, then click Retry."

## 7. Tests

- **Agent unit tests:** Host check, origin allow-list, preflight headers, token required, pairing lockout, launch only by manifest ID, `node_modules\.bin\*.cmd` not launchable, bind refuses non-loopback, port-busy message.
- **Portal (vitest):** each `agentClient` error maps to the correct UI state.
- **Acceptance:** [03_Fresh_Machine_Acceptance_Test.md](03_Fresh_Machine_Acceptance_Test.md), step 14.

## 8. Effort

| Part | Effort |
|---|---|
| Agent core (move toolLauncher, Host/CORS/PNA, manifest, status/stop) | M |
| Pairing, tokens, audit log | M |
| Packaging (portable Node or SEA exe), first-run setup | M |
| Portal client and UI states | M |
| Overall | L, about 1–1.5 weeks for one engineer including tests |
