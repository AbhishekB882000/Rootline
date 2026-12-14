# Phase 5: Network security and safe defaults

**Findings:** B5-003/A2-001, B6-002, B6-001 (validation at startup), A1-004
**Goal:** the two CSMS servers (OCPP tool and EVAC mock CSMS) are reachable only by the charger under test, only on the bench network, and only while a run is active. Every other server is loopback-only by default.
**Branch:** `fix/phase-5-network` (may run in parallel with Phase 3 or 4)

---

## 5.1 Bind address: secure by default (B5-003, B6-002)

New shared helper `rootline_common/netsel.py`:
- `list_adapters() -> [{name, ip, is_up}]` (use `psutil.net_if_addrs()` and `net_if_stats()`; add `psutil` to `_common` dependencies and locks).
- `csms_bind(net_mode) -> str`:
  - `net_mode == "sim"` → `127.0.0.1` (the tunnel connects locally)
  - `config.network.allowAllInterfaces == true` → `0.0.0.0`, and the startup log and UI show a red "Listening on ALL networks" warning
  - otherwise → `config.network.csmsAdapterIp`, which must be the IP of an adapter that is up. If it isn't set or isn't up, raise `ConfigError` with the fix "Choose the bench network adapter in the CSMS settings".

Apply it in:
- `Test_Automation/OCPP/csms/server.py:230` and its `websockets.serve` call (around :290)
- `Test_Automation/EVAC Testing/evac/ocpp/csms.py:55,170` (WS) and `:528` (HTTP uploads)
- `Test_Automation/EVAC Testing/evac/profile.py:31`: change the default from `"host": "0.0.0.0"` to `"host": "adapter"`; `"adapter"` means "use `csms_bind`".

UI: OCPP and EVAC settings get a **Bench network adapter** dropdown (from `list_adapters`) and an **Allow all networks** checkbox (off by default). Both are saved through `config.save_tool_settings`.

Startup log line (required by the Prevention note in B5-003):
`CSMS listening on ws://<addr>:<port> (http uploads <addr>:<port>); allow-list=[<ids>]; auth=<none|basic>`

## 5.2 Charger-ID allow-list

- Both CSMS servers read the charge-point ID from the WebSocket path (`/ocpp/<id>` or the existing pattern; keep the current URL format).
- Allow-list = the charger(s) under test: OCPP takes it from the tool's run settings (an "Allowed charger IDs" field, comma-separated); EVAC takes the profile's serial and charge-point ID.
- An ID that isn't on the list is refused **at the handshake** (HTTP 404, or close code 1008 if the library only allows it after accept). Log it as `refused charger id <id> from <ip>`. Nothing is written to the session.
- An empty allow-list in OCPP is allowed only with "Accept any charger ID (lab use)" ticked. That logs a warning, and the UI shows it in amber.

## 5.3 Optional OCPP security profile 1 (HTTP Basic)

- Settings: "Require password (OCPP security profile 1)", off by default. The password is stored in `%APPDATA%\Rootline\secrets.json` (a separate file; write it with a restrictive ACL via `icacls "<file>" /inheritance:r /grant:r "%USERNAME%:F"`). It is never in `config.json`, never logged, never in session files.
- On: check the `Authorization: Basic` header at the handshake against `<chargePointId>:<password>`; refuse with 401.
- Test against the existing simulators: the OCPP demo client and EVAC `sim_dryrun`. Update them so they send credentials when configured.

## 5.4 Tunnel (EVAC `net_mode=sim`)

`evac/drivers/csms_driver.py:30,70-84`:
- **A1-004:** find `cloudflared` via `shutil.which`, then `%ProgramFiles%` and `%ProgramFiles(x86)%` (from `os.environ`, not hard-coded drives), then `config.tools.EVAC.cloudflaredPath`. If it isn't found: an error with the download link and the config key.
- The CSMS WebSocket path for tunnel runs includes a random segment: `/<token>/ocpp/<id>`, with `token = secrets.token_urlsafe(16)` per run. Only that path is accepted. The public URL given to the charger includes it.
- Record the tunnel URL **without** the token in `session.json` (`tunnelHost`); the token stays in memory only.
- The tunnel is stopped when the run ends, fails or aborts. The current code already does this on a normal end; add it to the `lifecycle` `on_exit` hook from Phase 2 as well.
- Allow-list and Basic auth (when on) apply to tunnel connections too.

## 5.5 DLB Werkzeug server (B6-002)

`Test_Automation/DLB/app.py:237` uses `allow_unsafe_werkzeug=True`. Choose one, and record the choice in the report:
- **Preferred:** run under `waitress` with `flask-sock` or `simple-websocket` (no Werkzeug dev server). Keep the Socket.IO client protocol if the UI depends on it; if switching would mean rewriting the UI, take the second option instead.
- **Accepted alternative:** keep Werkzeug, but assert at startup that the bind is `127.0.0.1` (refuse anything else), keep `web.local_only`, and add a comment and a README line: "Development server accepted: localhost-only, single user, guarded by local_only."

## 5.6 Validate config at startup everywhere (B6-001)

- Every tool entry point calls `config.load()` right after `applog.setup`. A `ConfigError` produces a readable message (GUI dialog, web 500 page, or console text) with the field, the reason and the fix, and the tool exits with code 4. No stack trace.
- The agent validates with `ajv` against the same schema, and so does the portal through `/v1/health` (the health response gains a `configErrors[]` field so the portal can show them).
- Test: a config with `ports.dlb: "abc"` → a clear error naming `ports.dlb`.

## 5.7 Every other listener is loopback

Repo-wide check (add it to `test_repo_rules.py`): every `app.run(`, `serve(`, `websockets.serve(`, `HTTPServer((`, `socketio.run(` in Python and every `listen(` in `agent/` and `server/` binds either `127.0.0.1` or the value of `netsel.csms_bind(...)`. A literal `"0.0.0.0"` or `""` fails the test unless the line ends in `# reviewed-bind`.

---

## Verify

```bat
pytest -q Test_Automation\_common\tests Test_Automation\OCPP Test_Automation\"EVAC Testing"
```

Manual checks (from a second PC on the bench network; record them in the report):
- An unknown charger ID → refused at the handshake (03 step 12.4)
- Default settings → `netstat -ano | findstr :9000` shows the adapter IP, not `0.0.0.0`
- `net_mode=sim` → CSMS on `127.0.0.1`; a tunnel URL without the token → refused
- EVAC upload from the LAN with no token → 404 (03 step 12.1, together with Phase 0)

## Done when

- [ ] No CSMS listens on all interfaces unless the user ticks the box, and the UI shows a warning when they do
- [ ] Unknown charger IDs are refused; optional Basic auth works with the simulators
- [ ] The tunnel URL needs a random path and is closed on every kind of run end
- [ ] The DLB decision is made and implemented; all servers pass the bind rule test
- [ ] Invalid config gives a readable error in every tool and in the agent
