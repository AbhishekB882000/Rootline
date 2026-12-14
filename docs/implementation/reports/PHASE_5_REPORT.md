# Phase 5 report

Branch: `fix/phase-5-network`, on top of Phase 4 (`1d3faff`). Nothing is pushed.

| Commit | What |
|---|---|
| `b39d8b9` | feat(common): `netsel` bind address, `secrets.json`, config check at startup [B5-003, B6-002, B6-001] |
| `dab75ba` | feat(tools): validate `config.json` right after logging starts [B6-001] |
| `b4c592c` | feat(ocpp): bench adapter bind, charger-ID allow-list, optional Basic auth [B5-003, B6-002] |
| `814fb8a` | feat(evac): mock CSMS on the bench adapter, allow-list, tunnel token [B5-003, A1-004] |
| `f8afe74` | fix(dlb): Werkzeug server accepted only on 127.0.0.1 [B6-002, B6-001] |
| `d1f2389` | test(common): every listener binds loopback or `netsel.csms_bind` [B5-003, B6-002] |
| `a9c9e1a` | feat(portal): show `config.json` problems from `/v1/health` [B6-001] |

## Findings closed

| ID | Commit(s) |
|---|---|
| B5-003 / A2-001 (CSMS on all interfaces, no charger check) | `b39d8b9`, `b4c592c`, `814fb8a`, `d1f2389` |
| B6-002 (unsafe defaults: 0.0.0.0, Werkzeug) | `b39d8b9`, `b4c592c`, `814fb8a`, `f8afe74`, `d1f2389` |
| B6-001 (config validated at startup) | `b39d8b9`, `dab75ba`, `f8afe74`, `a9c9e1a` |
| A1-004 (`cloudflared` from fixed drive paths) | `814fb8a` |

## What exists now

### 5.1 Bind address
- **`rootline_common/netsel.py`** provides:
  - `list_adapters()`, which reads Windows `GetAdaptersAddresses` through ctypes.
  - `csms_bind(net_mode, preferred_ip=)`, `bind_hosts()`, `save_network()` and `listen_line()`.
  - The default is the adapter in `config.network.csmsAdapterIp`, which must be up. If it isn't set or isn't up, a `ConfigError` names `network.csmsAdapterIp` and gives the fix "Choose the bench network adapter in the CSMS settings".
  - `net_mode="sim"` → `127.0.0.1`.
  - `allowAllInterfaces` → `0.0.0.0`, with the warning logged.
- **OCPP:**
  - It listens on the bench adapter plus `127.0.0.1`.
  - **Settings › Who can connect** has a **Bench network adapter** dropdown and an **Allow all networks** checkbox. The checkbox shows a red warning in the dialog, and a red banner while it is on.
  - A change is applied at once through `server.rebind()`.
- **EVAC:**
  - The profile default is now `"host": "adapter"`.
  - An old profile with `0.0.0.0` is read as `adapter`.
  - The mock CSMS card has the same adapter dropdown and checkbox (`/api/network`). The setting is shared with OCPP through `config.json`.
  - In Wi-Fi mode, the hotspot address is used as `preferred_ip`.
  - In a tunnel run (`net_mode=sim` with no `cfg.ocpp_public_url`), it binds `127.0.0.1`. A port forward (`cfg.ocpp_public_url`) keeps the bench adapter, because the forwarded traffic arrives there.
  - The HTTP upload and firmware server binds the same address as the WebSocket server.
- **Startup line, from both CSMS servers:** `CSMS listening on ws://<addr>:<port> (http uploads <addr>:<port>); allow-list=[<ids>]; auth=<none|basic>`.

### 5.2 Allow-list
- **OCPP:**
  - It has **Allowed charger IDs** (comma-separated) and **Accept any charger ID (lab use)**.
  - An ID not on the list gets HTTP 404 at the handshake and is logged as `refused charger id <id> from <ip>`. No session is opened.
  - An empty list refuses everyone unless Accept any is ticked. While either case is true, an amber banner shows.
- **EVAC:**
  - The list starts from `cfg.dut_serial` and `cfg.ocpp_cpid`.
  - It grows during the run with the serial read in `net.identify`, the charge-point ID in `net.configure`, and the ID read back when `ble.set_ocpp_url` points the charger at the CSMS.
  - A refused handshake gets 404. It is recorded in `refused` and published on the bus, but is not counted as a connection.
  - The dry-run `SimCsms` (loopback only) does not check IDs.

### 5.3 Basic auth (OCPP security profile 1)
- `secretstore.py` writes `%APPDATA%\Rootline\secrets.json` atomically. It cuts the file's access down to the current user with `icacls /inheritance:r /grant:r`.
- OCPP has a **Require password** checkbox and a password field. The password goes only to `secrets.json`.
- A wrong or missing password, or a user that isn't the charge-point ID, gets 401.
- The EVAC mock CSMS already had profile 1/2. The EVAC simulated charge point (`sim_dryrun`) already sends `Authorization: Basic` when a password is set.

### 5.4 Tunnel (EVAC)
- **`find_cloudflared()`** looks in this order:
  1. `PATH`;
  2. `%ProgramFiles%` and `%ProgramFiles(x86)%`, read from the environment;
  3. `tools\cloudflared.exe`;
  4. `config.json` `tools.EVAC.cloudflaredPath`.
- If none is found, the error gives the download link and the config key.
- **Token path.** Each tunnel run gets `secrets.token_urlsafe(16)`. The charger is given `wss://<host>/<token>/ocpp`, and only `/<token>/…` is accepted.
- The token is kept in memory only. `session.json` gets `notes.tunnelHost` with no token.
- **Tunnel shutdown.** Tunnels are tracked in a registry. `close_all_tunnels()` runs from EVAC's `lifecycle` `on_exit` (Stop in Rootline, Ctrl+C, closing the console), on top of the existing close when the instrument closes.
- Allow-list and Basic auth apply to tunnel connections as well.

### 5.5 DLB: decision
- **I kept Werkzeug (the accepted alternative).** The dashboard depends on Socket.IO events (`packet_update`, `raw_entry`, `clear_all`, `error`), so moving to waitress would mean rewriting the UI.
- `serve_local()` refuses any bind other than `127.0.0.1`, and `rl_web.local_only` stays on.
- The README says: "Development server accepted: localhost-only, single user, guarded by local_only."

### 5.6 Config validated at startup
- Every tool entry point calls `rl_ui.check_config()` right after `applog.setup`: 12 tools, plus the DLB desktop GUI. GUI tools pass `gui=True` to get a message box.
- A `ConfigError` gives the field, the reason and the fix, then exits with code 4. There is no stack trace.
- The agent's `/v1/health` returns `configErrors[]`. The portal shows them as a red persistent banner with Retry.
- **Tests:**
  - `ports.dlb: "abc"` gives an error that names `ports.dlb`: Python in `test_netsel.py`, the agent in `config.test.mjs`.
  - `config.test.mjs` also checks that the agent's `configProblem` stays in step with `shared/config.schema.json`.

### 5.7 Bind rule
- `test_repo_rules.py` finds every listener:
  - **Python:** `app.run(`, `socketio.run(`, `websockets.serve(`, `serve(`, `*HTTPServer((`, `TCPServer((`, `.bind((` and `make_server(`;
  - **Node:** every `.listen(` in `agent/` and `server/`.
- **Pass rule.** Each listener must bind one of:
  - `127.0.0.1` or `::1`;
  - a module `HOST = "127.0.0.1"`;
  - `agentJson.bind`;
  - a line marked `reviewed-bind`.
- **Fail rule.** A literal `"0.0.0.0"`, `"::"` or `host=""` fails anywhere unless the line is marked.
- 15 listeners are checked today. The 5 marked lines are the two CSMS servers (`netsel.csms_bind`) and the two Node `listen` helpers, whose callers pass loopback only.
- The OCPP example central systems now default to `127.0.0.1`. `CSMS_HOST` still overrides it.

## Verify results

| Command | Result |
|---|---|
| `_common`: `pytest -q tests` | pass: 94 passed (includes 3 new bind-rule tests) |
| OCPP: `pytest -q tests` | pass: 507 passed (4 new in `TestWhoCanConnect`) |
| EVAC: `unittest discover` | pass: 225 (17 new in `test_csms_network.py`) |
| DLB: `unittest discover` | pass: 91 |
| RMS: `pytest -q tests` | pass: 264 |
| `npm run build` | pass (the existing chunk-size warning only) |
| `npm run lint` | pass |
| `npm run check:data` | pass |
| `npx vitest run` | pass: 27 |
| `npm run test:agent` | pass: 49 (5 new in `config.test.mjs`) |

EVAC tests use `unittest`, as in Phase 2, because pytest isn't installed in that `.venv`. So the Verify line's single `pytest` command was split per tool.

## Acceptance steps from 03

None were run. They need a second PC on the bench network (see below).

## Needs bench check

From a second PC on the bench network:
1. **Unknown charger ID → refused at the handshake (03 step 12.4).**
   - OCPP: set Allowed charger IDs to `CP001`, then connect as `CP999`. Expect 404, `refused charger id CP999 from <ip>` in the network log, and no session folder.
   - EVAC: run with `cfg.dut_serial` set, then connect with another ID.
2. **Default settings.** `netstat -ano | findstr :9000` shows the adapter IP (and `127.0.0.1`), not `0.0.0.0`.
   - Then tick Allow all networks: it shows `0.0.0.0` and the red banner.
3. **`net_mode=sim`.** The CSMS listens on `127.0.0.1` only.
   - A connection to the tunnel URL without the token is refused (404).
   - The charger connects with the token URL.
   - `session.json` has `tunnelHost` with no token.
   - Closing EVAC from Rootline ends `cloudflared.exe` (check in Task Manager).
4. **EVAC upload from the LAN with no token → 404 (03 step 12.1, with Phase 0).**
5. **Real charger with Require password on.** It connects with the right AuthorizationKey and is refused (401) with a wrong one.

## Found, not fixed

- `tests/test_rootline_session.py::CsmsUploadsNeedARun` is flaky on Windows (1 run in about 6). The server answers 503 before it reads the body, so the client sometimes gets `WinError 10053`. It fails the same way on the code before this phase, and passes when re-run. The fix is to drain the body before `send_error` (Phase 6, robustness).
- `OCPP/examples/demo.py` runs its own CSMS in-process. It never connects to the CSMS tool, so there was nothing to change for Basic auth. Basic auth is tested against the real server in `TestWhoCanConnect`.
- **Not in the bind rule:** OCPP `tunnel.py` (outbound relay client) and `rootline_common.netsel` (no listener). Both are outbound only or have no listener, so neither needs the rule.

## Decisions taken

| Decision | Reason |
|---|---|
| DLB keeps Werkzeug, guarded to 127.0.0.1 | The UI depends on Socket.IO; waitress would mean rewriting it (5.5 accepted alternative). |
| The agent keeps the hand-written `configProblem` instead of `ajv`, with a schema-parity test | Phase 3 kept the agent dependency-free so it runs from the zip with only `node.exe`. The test closes the drift risk that Phase 3 left for later. |
| The network choice is one shared `config.json` `network` block, not per-tool settings | Both CSMS tools run on the same bench PC and must agree on the adapter. The schema already had the block. |
| EVAC with `cfg.ocpp_public_url` binds the adapter, not 127.0.0.1 | A port forward reaches the bench adapter. Only the Cloudflare tunnel connects locally. |
| EVAC refuses with 404 when no charger ID is known yet (empty list) | Spec 5.2 says nothing is written for a refused charger. The message names `cfg.dut_serial` / `cfg.ocpp_cpid` and `net.identify`. |
| OCPP test rigs tick "Accept any charger ID" | They exercise OCPP behaviour, not the allow-list. `TestWhoCanConnect` covers the refusal. |
| Commits use the branch's existing author (`Abhishek1 <abhishek1@exicom.in>`) through `git -c` | No git identity is configured on this PC. Git config was not changed. |
