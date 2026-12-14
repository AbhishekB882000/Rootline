# Phase 3: Rootline Agent (the one local API)

**Findings:** B2-004 step 2, A2-004, B4-003, B2-002 (server side), B2-003, A4-001 (picker and 412), A5-001 (disk DB), A5-002 (sessions API)
**Spec:** `04_Local_Agent_Design.md`, with the amendments from decisions D1 and D3 in `00_START_HERE`.
**Goal:** a small Node process on `127.0.0.1:47800` that launches, stops and reports on tools, picks the data folder, stores portal records on disk, and serves the last sessions. The hosted portal and the local portal use it in exactly the same way.
**Branch:** `fix/phase-3-agent`

---

## 3.1 Layout

```
agent/
  agent.mjs              entry: load config, bind, route
  lib/
    config.mjs           read/validate %APPDATA%\Rootline\config.json (shared/config.schema.json) and agent.json
    http.mjs             Host check, CORS, PNA preflight, JSON body limit (1 MB; 10 MB for /v1/db), errors
    auth.mjs             pairing, tokens (SHA-256 stored), lockout
    tools.mjs            tools.json manifest, launch, status, stop
    dataRoot.mjs         get, pick (PowerShell FolderBrowserDialog), validate, recreate
    db.mjs               /v1/db disk store, ETag, atomic write, .bak rotation, daily backup
    sessions.mjs         read sessions_index.json
    audit.mjs            append JSON lines
  test/*.test.mjs        node:test
  Rootline-Agent.bat
```

Use only the Node 22 standard library (`node:http`, `node:crypto`, `node:child_process`, `node:fs/promises`) plus `ajv` for the schema. Keep the dependency count tiny, because the agent ships to every PC.
`server/toolLauncher.ts` (the Vite plugin) becomes a dev-only wrapper that starts `agent/lib` **in-process** on port 47800 during `npm run dev`, so development uses the same code.

## 3.2 Network rules (from 04 §2, now enforced in code)

- Bind `127.0.0.1` only. If `agent.json.bind` isn't a loopback address, exit with an error. If the port is busy: find the owner (`netstat -ano` + `tasklist /fi "PID eq n"`) and exit with `Port 47800 is used by <name> (pid n). Close it, or set "ports.agent" in %APPDATA%\Rootline\config.json and VITE_LOCAL_AGENT_URL in the portal.` Never hop to another port.
- The Host header must be `127.0.0.1:<port>` or `localhost:<port>`, otherwise 403.
- `allowedOrigins` (in `agent.json`) defaults to: the hosted origin (from `agent.json.hostedOrigin`, set at install), `http://localhost:5173` and `http://127.0.0.1:5173`. Echo the Origin only if it's allowed, with `Vary: Origin`. A disallowed Origin gets 403 with **no** CORS headers, and is written to the audit log as `refused_origin`.
- `OPTIONS` preflight: `Access-Control-Allow-Methods: GET, POST, PUT`, `Access-Control-Allow-Headers: Content-Type, X-Rootline-Token, If-Match`, `Access-Control-Expose-Headers: ETag`, `Access-Control-Allow-Private-Network: true`, `Access-Control-Max-Age: 600`.
- Every non-`GET` request must be `Content-Type: application/json`, otherwise 415.
- Check Chrome's current Local Network Access behaviour during implementation (04 §2 note), and record what you found in the report.

## 3.3 API v1 (04 §4 plus the D3 additions)

| Method and path | Token | Behaviour |
|---|---|---|
| `GET /v1/health` | no | `{agent:"rootline", version, apiVersion:1, paired, user, host, dataRootSet, dataRootOk}` |
| `POST /v1/pair/start`, `POST /v1/pair/finish` | no | 04 §3: 6-digit code shown in the agent console, valid 2 min, single use; 5 wrong codes → 10 min lockout; rate limit 5/min |
| `POST /v1/pair/forget` | yes | Removes this token |
| `GET /v1/tools` | yes | Manifest entries plus `{installed, running, pid, url}`. `running` comes from the tracked pid **and** `{dataRoot}\run\<code>.json` / `%APPDATA%\Rootline\run\` (tools started outside the agent count too). |
| `POST /v1/tools/:id/launch` | yes | Unknown id → 404 `unknown_tool`. Launcher missing → 404 `not_installed`. Already running → 409 `already_running` with `url`, so the UI offers **Open**. Platform isn't Windows → 501. Otherwise spawn with the existing safe `.bat` spawn code (keep the CVE-2024-27980 handling): `cmd.exe /d /s /c "<launcher>"`, `cwd` = the tool folder, detached, `windowsHide:false`. Store the pid. Audit. Return `{pid}`. **Launch does not require a data root.** A tool that is opened but not logging needs none (D6); the session start inside the tool enforces it. |
| `POST /v1/tools/:id/stop` | yes | 1) If the run file has `shutdownUrl`: POST to it (2 s timeout). 2) Otherwise send CTRL_BREAK where possible. 3) Wait up to 10 s, polling. 4) `taskkill /PID <pid> /T /F`. 5) Remove the stale run file. Return `{stopped:true, method}`. Audit. |
| `GET /v1/data-root` | yes | `{path, set, ok, reason}`; `ok` comes from the same checks as `ensure_data_root` |
| `POST /v1/data-root/pick` | yes, **admin** | Runs PowerShell `System.Windows.Forms.FolderBrowserDialog` on this PC, brought to the foreground (`-STA`, owner = a TopMost form). Validates (exists or can be created, writable probe, free space, not inside the install folder), then saves `config.json` atomically. Cancel → 204. Audit `data_root_set` with the old and new paths. |
| `POST /v1/data-root/recheck` | yes | Re-runs the checks, recreating the folder if it's missing (logs `recreated`). |
| `GET /v1/sessions?limit=2` | yes | The newest entries from `{dataRoot}\sessions_index.json`, newest first. Data root not set → 412 `data_root_not_set`. |
| `GET /v1/db` | yes | Returns `{dataRoot}\portal\db.json` with `ETag: "<sha256>"`. Missing → 404 `no_db`. Parse error → 409 `db_corrupt` with `{backups:[…]}`. |
| `PUT /v1/db` | yes | Requires `If-Match` (otherwise 428). Mismatch → 412 `db_conflict` with the current ETag. Write `db.json.tmp`, `fsync`, rotate `db.json` → `db.json.bak1`…`bak3`, rename. Daily: copy to `portal\backup-YYYY-MM-DD.json` and keep 14 (A5-003). Data root not set → 412. |
| `POST /v1/db/restore` | yes, **admin** | `{from:"bak1" or "backup-YYYY-MM-DD"}`; keeps the corrupt file as `db.json.corrupt-<ts>` |
| `GET /v1/whoami` | yes | `{windowsUser, displayName, role}` (role from 3.4) |

All error bodies use this shape: `{error:"<code>", message:"<what happened>", fix:"<what to do>"}`.

## 3.4 Roles (A2-002, local part)

`%APPDATA%\Rootline\roles.json`: `{"admins":["DOMAIN\\user", …], "viewers":[…]}`. Anyone not listed is a `tester`. If the file is missing on first run, the Windows user who first pairs becomes admin (written to the file and audited).
- `viewer`: GET only.
- `tester`: launch, stop, `GET/PUT /v1/db`.
- `admin`: everything, including data-root pick and DB restore.
Return 403 `role_required` with `fix: "Ask a Rootline admin on this PC (listed in roles.json)"`.

The role belongs to the Windows account running the agent. On a PC shared under one Windows login, every user gets the same role. Write this limitation in the README (risk R3).

## 3.5 Audit log

`{dataRoot}\audit.log` when the data root is set, otherwise `%LOCALAPPDATA%\Rootline\agent\audit.log`. One JSON line per event:
`{ts, windowsUser, origin, action, toolId?, pid?, result, detail?}`.
Actions: `pair`, `pair_fail`, `unpair`, `launch`, `stop`, `data_root_set`, `data_root_recreated`, `db_restore`, `refused_origin`, `role_denied`.

## 3.6 Running it

- `agent/Rootline-Agent.bat`: `setlocal`, `cd /d "%~dp0"`, check `node -v` ≥ 22.12 (or use a bundled `node.exe` next to it if present), run `node agent.mjs`, `pause` on error.
- `Rootline.bat` (local mode): start the agent in its own window (`start "Rootline Agent" /min ...`), wait for `GET /v1/health` (up to 10 s, polling with `powershell Invoke-WebRequest`), then start the local portal (Phase 4: `node server\serve.mjs`), and open `http://localhost:5173`. If the agent is already running (health OK), reuse it.
- First run with no `agent.json`: create it with `hostedOrigin` taken from `agent/defaults.json` (committed, contains the production hosted origin), `testAutomationDir` = `..\Test_Automation` resolved (it must contain `tools.json`, otherwise ask with the folder picker), and `bind` 127.0.0.1.
- Autostart (optional, off by default): `Rootline-Agent.bat --install-autostart` puts a shortcut in `shell:startup`; `--remove-autostart` removes it.

## 3.7 Tests (`node --test agent/test`)

From 04 §7, plus:
- the `/v1/db` ETag flow: GET → PUT with the right If-Match → 200; a second PUT with the old ETag → 412; a missing If-Match → 428
- corrupt `db.json` → 409, and the file is untouched
- launching `node_modules\.bin\vite.cmd` or any id not in the manifest → 404, and nothing is spawned
- `already_running` → 409 with `url`
- stop calls `shutdownUrl` before `taskkill` (mock the spawn and HTTP)
- `/v1/sessions` returns 2 entries out of 3, newest first
- a viewer gets 403 on launch; a tester gets 403 on the data-root pick
- a non-loopback bind is refused; a busy port prints the message and exits non-zero.

---

## Verify

```bat
node --test agent/test
agent\Rootline-Agent.bat   (then, from a second console:)
curl -s http://127.0.0.1:47800/v1/health
curl -s -X POST -H "Origin: https://example.com" -H "Content-Type: application/json" http://127.0.0.1:47800/v1/tools/bluetooth/launch   → 403
curl -s -X POST -H "Origin: http://localhost:5173" -H "Content-Type: application/json" http://127.0.0.1:47800/v1/tools/bluetooth/launch → 401
```

From another PC on the LAN, `curl http://<pc>:47800/v1/health` must fail to connect.

Acceptance steps (03): 12.3, and 14.8 (agent part).

## Done when

- [ ] All agent tests pass, and the agent can't be reached from the LAN
- [ ] Launch, stop and status work for all 12 tools from `curl` with a paired token, with no `python.exe` left after a stop
- [ ] Data-root pick, recheck and `sessions?limit=2` work against the folders Phase 2 creates
- [ ] `/v1/db` passes the ETag, corruption and backup tests
- [ ] `04_Local_Agent_Design.md` is updated: §1 (stores records, D3), §4 (the new endpoints), and a roles section
