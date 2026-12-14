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
- **What it is not:** it is not a web server for the portal UI and it does not store records. It only launches, stops, reports status and picks the data folder.

## 2. Network and browser rules

| Rule | Value |
|---|---|
| Bind | `127.0.0.1` only. Never `0.0.0.0`, never `::`. On startup, refuse any `bind` value that isn't a loopback address. |
| Port | Default `47800`, configurable in `%APPDATA%\Rootline\agent.json`. If the port is busy, exit with "port 47800 used by <process> (pid n)". Never hop to another port, because the portal would not find it. |
| Host header | Must be `127.0.0.1:<port>` or `localhost:<port>`, else 403. This blocks DNS rebinding. |
| CORS | `Access-Control-Allow-Origin` = the request Origin **only if** it is in `allowedOrigins` (default: the hosted portal origin plus `http://localhost:5173` for dev). Never `*`. Send `Vary: Origin`. |
| Preflight | Answer `OPTIONS` with `Access-Control-Allow-Methods: GET, POST`, `Access-Control-Allow-Headers: Content-Type, X-Rootline-Token`, `Access-Control-Allow-Private-Network: true` (the Chrome PNA preflight header), and `Access-Control-Max-Age: 600`. |
| Chrome/Edge Local Network Access | Newer Chrome versions ask the user once to allow the site to reach devices on the local network or this PC. The hosted page should call `fetch(url, { targetAddressSpace: 'loopback' })` where supported. Verify the exact current behaviour against Chrome's Local Network Access documentation during implementation, because this area changed during 2025. |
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
| `POST /v1/tools/:id/launch` | yes | `{pid}`, or 409 `already_running`, 412 `data_root_not_set`, 404 `not_installed` |
| `POST /v1/tools/:id/stop` | yes | Graceful stop (CTRL_BREAK or the tool's `/api/shutdown`), then `taskkill /PID n /T /F` after 10 s |
| `GET /v1/data-root` / `POST /v1/data-root/pick` | yes | Opens the native folder dialog on this PC, validates the folder, saves it (A4-001), writes to the audit log |

- **Tool manifest:** `Test_Automation/tools.json` is the single source for tool IDs, launchers and folders. It replaces the free-text Launcher/Location fields in `src/data/seed.ts`. A user-added tool must be added to the agent's allow-list in `agent.json` by the PC owner. The browser can never supply a path.
- **Versioning:** the portal declares `MIN_AGENT_API = 1` and a minimum agent version. If `/v1/health` reports less, Launch is disabled with an "Update the agent" message.
- **Audit log:** `%LOCALAPPDATA%\Rootline\agent\audit.log` gets one JSON line per pair, launch, stop and data-root change: `{ts, windowsUser, origin, action, toolId, pid, result}`.

## 5. Install and run

- **Packaging:** `Rootline-Agent.zip`, built by CI. It contains a portable Node runtime (or a single-file exe built with Node SEA), `agent.mjs`, `tools.json` and `Rootline-Agent.bat`. No admin rights are needed. Unzip it under `%LOCALAPPDATA%\Rootline\agent` or next to `Test_Automation`.
- **Where the tools are:** `agent.json` has `testAutomationDir`, set on first run with a folder picker and validated (it must contain `tools.json`).
- **Autostart:** optional, off by default. When enabled it adds a shortcut in the user's Startup folder (no admin, no service).
- **Rootline.bat:** in local mode it starts the agent and then the local portal, so the same agent serves both.
- **Updates:** the agent checks `GET <hosted>/agent/latest.json` once a day and tells the user. It never updates itself silently.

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
