# 03. Security audit (Phase 3)

## Scope, threat model and limits

**Today:** one engineer, one Windows PC.
- The portal runs on the Vite **dev** server on `localhost:5173`.
- The local tools listen on 127.0.0.1, except the OCPP charger port, which is on 0.0.0.0:9091.

**Target:** "many users over the internet". Two threats then dominate:
1. anyone on the internet reaching whatever is exposed;
2. users of a shared deployment acting on each other's data.

**Not possible in this audit:**
- **Git history.** The project has no `.git` and `git` is not installed, so it cannot be scanned for secrets. Treat every secret currently on disk as possibly copied wherever the folder or its zip has gone.
- **Python dependency scan:** done on 2026-11-25, after the owner approved it. The results are below and in DEP-010.
- **Running anything that starts a server.** Exposure behaviour is reasoned from code, and from Vite's own source in `node_modules` where cited.

## Summary of security findings

| ID | Severity | Evidence | Title |
|---|---|---|---|
| SEC-014 | **Critical** | Confirmed (presence); Likely (live) | Unencrypted MQTT client private keys for Prod, UAT and Dev are in the project and in every Package.bat zip |
| SEC-006 | **Critical** | Confirmed | OCPP CSMS: any client can connect as any charger; the password is ignored; sessions can be taken over |
| SEC-001 | **Critical** if exposed (Medium on localhost) | Confirmed code; exposure Likely | Unauthenticated program-launch endpoint on the dev/preview server; an exposed dev server also serves the project tree |
| SEC-002 | High | Confirmed | Portal has no authentication or authorization; identity is a typed name |
| SEC-007 | High | Confirmed code path | OCPP: one crafted MeterValues freezes the CSMS |
| SEC-008 | High | Confirmed | OCPP: unbounded response queue (memory exhaustion) |
| SEC-009 | High | Confirmed | OCPP "public address" through the bore.pub relay: plaintext, unauthenticated, reopens itself |
| SEC-010 | High (Critical once reachable) | Confirmed | Tool operator APIs (OCPP, RMS, DLB) drive real equipment with no authentication |
| SEC-003 | Medium | Confirmed | The build PC's Windows login is baked into the production bundle |
| SEC-005 | Medium | Confirmed absence | No CSP or security headers, and no hosting configuration to put them in |
| SEC-011 | Medium | Confirmed | OCPP: no connection or message rate limits, no ping timeout |
| SEC-012 | Medium | Confirmed / Likely | Secrets in clear in logs, captures, reports and exports |
| SEC-015 | Medium (High if hosted) | Confirmed | Client chooses file paths on the server (RMS, DLB) |
| SEC-016 | Medium | Confirmed code; Likely scheme behaviour | DLB passes the port string to `serial_for_url` (SSRF, file write) |
| SEC-017 | Medium | Confirmed | Werkzeug development servers as the runtime; `allow_unsafe_werkzeug=True` |
| SEC-018 | Medium | Confirmed | Vendor default BLE password hardcoded and shown in the UI |
| SEC-019 | Medium | Confirmed code; Unverified encryption | Credentials written over unpaired BLE links |
| SEC-020 | Medium | Confirmed | Firmware flashed with no image identity or compatibility check |
| SEC-025 | Medium | Confirmed | Customer and site data unencrypted in browser storage and in backup files |
| SEC-004 | Low | Confirmed | Launcher errors disclose absolute paths and folder contents |
| SEC-013 | Low | Confirmed absence; Likely attack | Local tool UIs can be framed (clickjacking) |
| SEC-021 | Low | Confirmed | pywebview pages: no CSP, remote stylesheet, powerful bridges |
| SEC-022 | Low | Confirmed | CSV exports don't neutralise spreadsheet formulas |
| SEC-023 | Low | Confirmed | Package.bat ships proprietary documents, firmware, sample logs and Test_Ref |
| SEC-024 | Low | Likely | DLB Socket.IO channel bypasses the Host check |

## Checklist results

| Check | Result |
|---|---|
| SQL / NoSQL injection | **Not applicable.** No database or query language anywhere (the portal uses `localStorage`; the tools use JSON and CSV files). No `eval`/`exec`, `pickle` or `yaml.load` in any tool (review passes). |
| XSS | **None found.** React escapes output; knowledge Markdown is rendered as React nodes (`src/components/ui/Markdown.tsx:3`); there is no `dangerouslySetInnerHTML` or `innerHTML` in `src/` (searched). Tool URLs must start with http/https (`src/features/tools/ToolFormDialog.tsx:38`), and React 19 also blocks `javascript:` URLs (the guard is in `node_modules/react-dom/cjs/react-dom-client.production.js`). Tool pages escape device and file strings (`textContent` in OCPP `static/app.js`; `esc()` in Energy Meter and Load_Sim `index.html`). No CSP as a second layer (SEC-005, SEC-021). |
| CSRF | **Mitigated for local use.** The launch endpoint requires a JSON content type plus an Origin=Host match (`server/toolLauncher.ts:74-75,94-104`). Vite's host check and CORS run before it (`node_modules/vite/dist/node/chunks/node.js:25055-25064`). OCPP, RMS and DLB require Host = loopback and a matching Origin. **Gap:** the DLB Socket.IO channel (SEC-024). No cookies or sessions exist, so there is nothing else to forge. |
| Authentication and sessions | **None** in the portal or any tool UI (SEC-002, SEC-010). No cookies, tokens, expiry or logout. OCPP chargers are not authenticated (SEC-006). |
| Password policy and storage | **Not applicable.** No user passwords are stored. Device credentials are a separate matter (SEC-018, SEC-019). |
| Authorization and privilege escalation | **None.** Every caller can do everything: sign off a release, delete a signed-off plan (`src/services/validationService.ts:560-587`), erase all data (`dataService.ts:41-45`), send firmware or factory-reset commands (SEC-010). |
| IDOR | See the walk-through below. There are no user or owner concepts at all, so every resource is open to every caller. |
| Exposed secrets | **Yes:** SEC-014 (production private key), SEC-018. The git history could not be checked. See the inventory below. |
| CORS and security headers | **Portal:** Vite's default CORS (localhost origins only; Likely, not exercised) and no security headers. **Tools:** no CORS (same-origin only) and no headers (SEC-005, SEC-013). |
| File upload/download, path traversal | **Portal:** imports (JSON backup, Excel) are parsed in the browser, with no server upload. The launcher contains paths correctly (`toolLauncher.ts:142-148,159-162`); escape through a junction or symlink inside the project is an Unverified risk. **Tools:** SEC-015, SEC-016, SEC-021. **Exposed dev server:** serves the project tree (SEC-001). |
| SSRF and unsafe URLs | SEC-016 (DLB). Load_Sim's CAN channel through `usbcan_analyzer.py:92-94` (SEC-021). The OCPP and RMS operator commands make chargers fetch operator-supplied URLs (firmware, diagnostics). That is by design, and so needs authentication (SEC-010). The portal fetches no user-supplied URLs. |
| Rate limiting and brute force | **None anywhere.** There is no login to brute-force; launch spam (SEC-001) and charger floods (SEC-011) are the realistic abuse. |
| Debug mode, dev tools | The portal **runs on the Vite dev server** in normal use (`Rootline.bat:34`). It includes `/__open-in-editor` (`node_modules/vite/dist/node/chunks/node.js:25072`), on-demand source transforms and raw file serving. The tools use the Werkzeug dev server (SEC-017); Flask debug is off but would follow `FLASK_DEBUG` (Likely). |
| Verbose errors | Portal: React Router's default error page shows the stack (CODE-001). Launcher: absolute paths (SEC-004). RMS and DLB return exception text (CODE-022). |
| Vulnerable dependencies | npm: 11 moderate, 0 high or critical (DEP-005). Python: not scanned (DEP-010). |

## Findings

### SEC-001: Unauthenticated program-launch endpoint, plus an exposed dev server serving the project folder

- **Where:**
  - `server/toolLauncher.ts:52-57` registers `POST /api/tools/launch` on **both** the dev server and `vite preview`;
  - `:94-96`: a request with **no Origin header passes** the same-origin check;
  - `:142-148`: absolute launcher paths are accepted;
  - `:80-85`: any `.bat`, `.cmd` or `.exe` inside the project folder, or `ROOTLINE_LAUNCH_ROOTS`, is allowed;
  - `:165-178`: spawned detached, with no rate limit.
- **Vite behaviour that matters:**
  - Vite's host check accepts any IP-address Host header (`node_modules/vite/dist/node/chunks/node.js:16941`).
  - The dev server serves any file under the project root that isn't on the deny list. The deny list is `.env*`, `*.{crt,pem,key,p12,pfx,cer,der}`, `.npmrc`, `.yarnrc.yml` and `.git` (`node.js:25174-25183`, used by `serveStaticMiddleware`, `:17946-17979`).
- **Today:** the dev server listens on localhost only (no `--host` in `Rootline.bat:34`). Other websites can't reach the endpoint, because Vite's host check and CORS run before plugins (`node.js:25055-25064`; preview `:35826-35832`). DNS rebinding is blocked by that host check. The remaining exposure is any local process or user on the PC.
- **If the server is reachable from a network** (`vite --host`, `vite preview --host`, a port forward or a tunnel — the obvious ways to "put it online"):
  - Anyone can start any launcher in the project, repeatedly. That includes `Package.bat`, `Rootline.bat`, every tool (`OCPP_CSMS.bat` opens a 0.0.0.0 charger port), `node_modules\.bin\*.cmd`, and each tool's `.venv\Scripts\*.exe`.
  - Anyone can also download **every non-denied file in the project** from the dev server. That includes the production MQTT private keys, which are saved as `.txt` (SEC-014), `profiles.json`, settings files, tool logs and serial captures.
- **Impact:** remote program execution on the host (limited to files in the allowed roots, with no arguments); denial of service by process spam; disclosure of credentials and test data.
- **Recommended fix:**
  - Never expose the Vite dev or preview server. Serve the built `dist/` from a real web server (06).
  - Remove the launcher plugin from any build or server that others can reach. If it stays for local use: bind to loopback only, require a per-session random token that the page receives at startup, reject a missing Origin, allow only the launchers of registered built-in tools (no absolute paths), and add a rate limit.
  - Move the private keys out of the project (SEC-014).
- **Severity:** Critical if the server is exposed; Medium as used today. **Evidence:** code Confirmed; exposure behaviour Likely (not run, because the rules forbid starting servers).

### SEC-002: The portal has no authentication or authorization; identity is a typed name

- **Where:**
  - `src/services/db.ts:177-191` (the user name is stored in the browser; the user menu changes it, `src/components/layout/UserMenu.tsx:77-80`);
  - it is stamped on activity (`db.ts:238`), test executions (`validationService.ts:213`) and release sign-off (`validationService.ts:596-598`);
  - destructive operations have no role checks (`validationService.ts:560-587`, `dataService.ts:41-45`).
- **Why it matters:** In a shared deployment (after ARCH-001), anyone could read, change or delete everything, and could sign off a release under someone else's name. The audit trail would not be trustworthy.
- **Impact:** Unauthorized access and changes; repudiation of sign-offs; a likely compliance problem for validation records.
- **Recommended fix:**
  - Authenticate through the company identity provider (OIDC/SAML SSO) at the backend.
  - Take the actor from the authenticated session, never from client input.
  - Add roles: viewer, engineer, lead (sign-off, delete), admin (erase, import).
  - Enforce every check on the server; scope every query by tenant or team.
- **Severity:** High (for a multi-user deployment); it blocks deployment together with ARCH-001. **Evidence:** Confirmed.

### SEC-003: The build PC's Windows login is baked into the bundle

- **Where:** `vite.config.ts:10` defines `__OS_USER__` from `USERNAME`/`USER` **at build time**; `src/services/db.ts:176-186` uses it as the default name.
- **Verified:** a production build made for this audit contains the login name as a string literal in the `PageHeader-*.js` chunk. It was found with a masked search and is not reproduced here.
- **Impact:**
  - Every visitor of a hosted build starts under that person's name, so records are misattributed until they rename themselves.
  - Personal data (a username) is published to everyone who loads the site.
- **Recommended fix:** Remove the build-time define. The name comes from the authenticated user (SEC-002). Until then, default to an empty name and ask on first use.
- **Severity:** Medium. **Evidence:** Confirmed.

### SEC-004: Launcher errors disclose paths and folder contents

- **Where:** `server/toolLauncher.ts:84` (lists the allowed root folders), `:151-157` (lists the launchers in a folder), `:173` (spawn error text).
- **Impact:** Reconnaissance of the host's folders. Today it is only reachable locally.
- **Recommended fix:** Generic messages to the client, details in a server log.
- **Severity:** Low. **Evidence:** Confirmed.

### SEC-005: No CSP or security headers, and no configuration to put them in

- **Where:**
  - There is no server or hosting configuration in the project.
  - `index.html:12-19` contains an inline script (the theme bootstrap), which a strict CSP must allow by hash.
  - `index.html:8-10` loads Google Fonts from a third party.
- **Impact:** No defence-in-depth against injection, clickjacking or MIME sniffing. User IP addresses are sent to Google on every page load, which is a privacy question in some jurisdictions.
- **Recommended fix:** At the reverse proxy:
  - `Content-Security-Policy` (`default-src 'self'`, a hash for the inline script, the font origins or self-hosted fonts);
  - `X-Frame-Options: DENY` or `frame-ancestors 'none'`;
  - `X-Content-Type-Options: nosniff`, `Referrer-Policy`, `Strict-Transport-Security`.
  - Self-host the Inter font.
- **Severity:** Medium. **Evidence:** Confirmed absence.

### SEC-006: OCPP CSMS: any client can connect as any charger

- **Where:**
  - `OCPP/csms/server.py:49-58` (`_basic_user` keeps only the user name; the password is never checked);
  - `:206` (binds 0.0.0.0);
  - `:242-254` (`ws://`, no TLS);
  - `:303-307` (the allowlist applies only to tunnelled connections, by the ID the client claims);
  - `:314-322` (a new connection with an existing ID **replaces** the live session).
- **Impact:** Anyone on the same network, or on the internet through the tunnel (SEC-009), can:
  - impersonate a charger, hijack a live session and receive operator commands (for example SetNetworkProfile, AuthorizationKey and certificate commands);
  - forge test evidence in that charger's log (`csms/state.py:309-318`).
- **Recommended fix:**
  - Verify per-charger credentials (Security Profile 1 at minimum, constant-time comparison).
  - Offer `wss://` with Security Profile 2/3.
  - Authenticate before creating state or replacing a session.
  - Make the bind address configurable, defaulting to the test network interface.
  - Apply the allowlist to every connection.
- **Severity:** Critical. **Evidence:** Confirmed.

### SEC-007: OCPP: one crafted MeterValues freezes the CSMS

- **Where:**
  - `OCPP/csms/state.py:123` computes `value *= 10 ** unit.get("multiplier", 0)`;
  - it runs inside `meter_values`, which holds the store lock (`:398-411`);
  - it is reached from 2.0.1 MeterValues and TransactionEvent;
  - the schema allows any integer (`ocpp/v201/schemas/MeterValuesRequest.json:219-222`).
- **Impact:**
  - `multiplier: 1000000000` makes Python build a gigantic integer while holding the lock and the GIL. Every charger, the screen and the tunnel stall for a long time, and memory spikes.
  - Any multiplier above 308 raises OverflowError, so the reading is lost.
- **Recommended fix:** Clamp the multiplier (for example to -9..9), compute in floats and catch the error.
- **Severity:** High. **Evidence:** Confirmed code path; not executed.

### SEC-008: OCPP: unbounded response queue

- **Where:** `OCPP/ocpp/charge_point.py:187` (`asyncio.Queue()` with no maxsize); `:218-219` (every CALLRESULT or CALLERROR is queued, whether or not a request is waiting).
- **Impact:** One connected client streaming 1 MiB `[3,…]` frames grows memory until the process dies.
- **Recommended fix:** Queue only responses whose message ID matches a pending request; bound the queue.
- **Severity:** High. **Evidence:** Confirmed.

### SEC-009: OCPP "public address" through bore.pub

- **Where:**
  - `OCPP/csms/tunnel.py:1-21,42-48`: a third-party relay over plain TCP, with no authentication;
  - `csms/state.py:54-56`: an empty allowlist means any ID;
  - `csms/__main__.py:97-100`: it reopens automatically on the next start, and asks for the same port.
- **Impact:**
  - It exposes the charger port to the whole internet.
  - The relay operator can read or alter every frame, including Basic-auth headers. The README's statement that the relay doesn't read the bytes is not enforced by anything.
  - The address stays stable, so it can be found by scanning.
- **Has it been used?** The owner didn't know. `csms_data/settings.json` was checked on 2026-11-25; only these fields were read:
  - `public_enabled` is now **false**;
  - `public_port` is **non-zero**, so the relay assigned a public port at least once;
  - `public_ids` holds an allowlist;
  - the file was last written on 2026-11-09.

  So the public address **has been opened on this PC**. Whether real chargers connected through it would show in `logs/network <date>.log`. Those logs were not opened.
- **Recommended fix:**
  - Remove it for any production or internet use; host the CSMS behind your own `wss://` endpoint with authentication.
  - If a tunnel is still needed for SIM testing: self-hosted, TLS plus a secret, never reopened automatically, and a mandatory allowlist plus charger credentials.
- **Severity:** High. **Evidence:** Confirmed.

### SEC-010: Tool operator APIs drive real equipment with no authentication

**Where and what each API can do:**

| Tool | Gate | What any caller can do |
|---|---|---|
| OCPP | `csms/web.py:44-52` | `/api/stations/<id>/commands` (`:151-168`): UpdateFirmware, SignedUpdateFirmware, GetLog, SetNetworkProfile, InstallCertificate, Reset, Unlock, RemoteStart. The schema check can be skipped. `/api/public` opens the internet tunnel |
| RMS | `RMS/app.py:109-117` | `/api/mqtt/publish` and the automation routes (`:156-160,259-316`) send reboot, FTP firmware, factory reset and disable commands to chargers on the **production** RMS broker |
| DLB | `DLB/app.py:50-58` | `/api/commands/<id>/send` and `/start` (`:173-180`) put frames on the load-balancing bus once switched to send/receive |

- **Gates:** each tool checks only that Host is loopback and that Origin matches. That is protection against CSRF and DNS rebinding, not authentication.
- **Impact:**
  - Today: any process or user on the PC can drive chargers, and there is no audit of who did what (MON-004, MON-005).
  - Behind a reverse proxy that rewrites Host to 127.0.0.1 (a common default), or a port forward: anyone on the internet can, which would be Critical.
- **Recommended fix:**
  - Keep these tools local (ARCH-003).
  - If any must be shared: SSO at a gateway, roles for destructive commands, CSRF tokens, and an audit log. Never rely on the Host header.
- **Severity:** High (Critical once reachable). **Evidence:** Confirmed.

### SEC-011: OCPP: no rate or connection limits, no ping timeout

- **Where:**
  - `OCPP/csms/server.py:32-34`: `PING_TIMEOUT_S = None`;
  - `:242-254`: no per-IP or global limits beyond 256 stations (`csms/state.py:23`);
  - each frame is parsed twice and validated on a worker thread, and its log is written synchronously (`csms/state.py:293`).
- **Impact:** Silent connections hold their slots forever, and a flood of connections or messages degrades every charger's session.
- **Recommended fix:** Per-IP connection and message limits, a ping timeout for untrusted peers, and authentication before any allocation.
- **Severity:** Medium (High if exposed). **Evidence:** Confirmed.

### SEC-012: Secrets in clear in logs, captures, reports and exports

| Tool | Where | What |
|---|---|---|
| OCPP | `csms/state.py:309-318` | Every frame is written in full, including operator-sent credentials such as network-profile passwords and authorization keys |
| RMS | `static/js/commands.js:68`, `static/js/brownout.js:10`, `automation/runner.py:689-692,746`, `report_generator.py:421-431` | FTP `user:pass@` URLs end up in the brownout history, PDF reports and the MQTTX traffic log |
| Serial | `serial_dbg/capture.py:62-77` | `.raw` and `.log` captures keep exact bytes. Per `Serial/README.md:170-173`, the firmware prints the Wi-Fi password and the MQTT client key on the debug port. The decoder masks them on screen only (`decode/messages.py:26-27,167-171`) |
| Bluetooth | `ui/log_pane.py:72-118`, `command_function/log.py:17-37`, `command_function/ui/window.py:355-378` | TX hex is logged and exported. The configuration snapshot GETs `0x61 Wifi_Password` (`registry/ble_commands.json:3511-3539`) into plaintext JSON (Likely) |

- **Impact:** Anyone who gets a log, report or capture gets the credentials.
- **Recommended fix:** Redact known secret fields at write time; give captures restricted folders, encryption and retention; never put credentials in URLs.
- **Severity:** Medium. **Evidence:** Confirmed logging; content Likely.

### SEC-013: Local tool UIs can be framed (clickjacking)

- **Where:** No `X-Frame-Options` or CSP in the OCPP (`csms/web.py`, `templates/index.html:3-9`), RMS or DLB responses.
- **Impact:** A page the engineer visits could frame `127.0.0.1:5100` and trick a click on "Open public address", "Remote start" or "Unlock". Recent Chrome local-network-access prompts may reduce this; that was not verified.
- **Recommended fix:** Send `X-Frame-Options: DENY` and `frame-ancestors 'none'`.
- **Severity:** Low. **Evidence:** Confirmed absence; attack Likely.

### SEC-014: Unencrypted MQTT client private keys, including production, are in the project and in every zip

- **Where:** `Test_Automation/RMS/example_certs/RMS_Certs/` contains five private keys whose line 1 is the unencrypted PKCS#8 header (`BEGIN PRIVATE KEY`). Only file names and first lines were inspected.

  | Environment | File | Last modified |
  |---|---|---|
  | Prod | `Prod/mqtts_client_key.txt` | 2026-09-03 |
  | UAT_1 | `UAT_1/mqtts_client_key.txt` | 2026-07-30 |
  | UAT_2 | `UAT_2/mqtts_client_key.txt` | 2026-08-17 |
  | Dev | `Dev/mqtts_client_key.txt` | 2026-10-23 |
  | Dev | `Dev/rms_client.key` | 2025-10-27 |

  Next to each key are the matching client certificates and root CAs.
- **Evidence it is in use:**
  - Six certificate and key path fields in `Test_Automation/RMS/profiles.json` point at the `Prod` set, which both saved profiles use with the production broker on port 8883.
  - `Package.bat:16-26` does not exclude `example_certs`, `*.key` or `*.txt`, and neither does `RMS/.gitignore`.
- **Impact:**
  - Everyone who has ever received a `Rootline_<date>.zip`, or a copy of the folder, holds working credentials for the production RMS broker as this client.
  - What that identity may publish or subscribe to depends on the broker's ACLs (Unverified). The tool sends reset, firmware and factory-reset commands (SEC-010).
  - Via SEC-001, an exposed dev server would also serve the `.txt` keys, because only `.key`, `.pem` and similar are denied.
- **Recommended fix (P0):**
  1. **Revoke and reissue** these client certificates with the RMS broker owner. Treat them as leaked, because zips were made for others (`README.md:29-38`).
  2. Delete `example_certs/` from the project.
  3. Keep certificates outside the project: in the Windows certificate store, a secrets vault, or a per-user folder with tight permissions.
  4. Exclude `*.key`, `*.pem`, `*.crt`, `*key*.txt` and `example_certs` in Package.bat and any future `.gitignore`.
  5. Add a secret scanner to CI (DEP-002).
- **Validity dates** (2026-11-25; dates only were read from the certificate files, not keys or subjects):

  | Certificate | Valid until |
  |---|---|
  | Prod client | **2126-08-07** |
  | UAT_1 client | 2125-10-28 |
  | UAT_2 client | 2126-07-19 |
  | Dev client (`rms_client.crt`) | 2125-10-03 |
  | Root CAs | 2038-01-15 and 2126-08-21 |

  The Dev `mqtts_client_cert.txt` could not be parsed (its first line is a separator). **None of the leaked keys will expire within any useful time, so revocation at the broker is the only way to neutralise them.**
- **Owner's answer (2026-11-25): no `Package.bat` zip was given to anyone.** If the folder has also never been copied or synced elsewhere, the keys have not left this PC. Revocation then becomes recommended rather than mandatory.
  - **Removing them from the project is still mandatory** before any git push, Netlify upload or zip (R-A08).
  - Who issued the certificates, and who can revoke them, is still unknown.
- **Owner's plan (2026-11-25):** certificates will be "stored in the portal once browsed and saved from the local directory". That needs care; see the owner-answers section in 10. Private keys should not live in the portal, in browser storage or in a free hosting account.
- **Severity:** Critical. **Evidence:** Confirmed that the keys are present and shipped; Likely that they are live (recent dates, referenced by the saved profiles, valid for about 100 years).

### SEC-015: The client chooses file paths on the server (RMS, DLB)

- **Where:**
  - `RMS/mqtt_session.py:117-119,302-303,318`: `log_file_path` may be any absolute path, including UNC; parent folders are created and MQTTX appends to it.
  - `:113-116`: a certificate-path existence check that echoes the path.
  - `DLB/settings_manager.py:60,107-117`: `log_folder` may be any path; it is created, written to and opened with `os.startfile`.
- **Impact:** On a shared host, a caller could write to arbitrary locations or network shares and probe which files exist. Locally it only matters in combination with SEC-010.
- **Recommended fix:** Server-managed per-user folders, server-generated file names, and rejection of UNC and absolute paths from clients.
- **Severity:** Medium (High if the tools are hosted). **Evidence:** Confirmed.

### SEC-016: DLB passes the port string to `serial_for_url`

- **Where:** `DLB/serial_manager.py:65` (`serial.serial_for_url(port, …)`), fed straight from `POST /api/connect` (`DLB/app.py:71-75`).
- **Issue:** pyserial URL handlers (from memory):
  - `socket://host:port` and `rfc2217://` open outbound TCP connections (SSRF);
  - `spy://…?file=` creates or truncates a file.
- **Impact:** Today a local caller could make the tool connect anywhere or overwrite a file. If the API were exposed, a remote caller could.
- **Recommended fix:** Accept only `COM\d+`, or a name returned by `serial.tools.list_ports`, and open it with `serial.Serial`.
- **Severity:** Medium. **Evidence:** Confirmed code path; scheme behaviour Likely.

### SEC-017: Werkzeug development servers are the runtime

- **Where:**
  - `OCPP/csms/__main__.py:108`
  - `RMS/app.py:445`
  - `DLB/app.py:237` (`allow_unsafe_werkzeug=True`)
- **Impact:** Not hardened for exposure; plain HTTP/WS. Flask would turn on the debugger if `FLASK_DEBUG` were set (Likely).
- **Recommended fix:** Keep them loopback-only. If any is hosted, use a production server (gunicorn/uvicorn/hypercorn, or waitress on Windows) behind a TLS reverse proxy, and pin debug off in code.
- **Severity:** Medium. **Evidence:** Confirmed.

### SEC-018: Vendor default BLE password hardcoded and shown in the UI

- **Where:**
  - `Bluetooth/ble_ate/command_function/ui/window.py:157-158` (UI text with the default Level-1 password and its hex);
  - `ble_ate/command_function/registry/ble_commands.json:1800,1804`;
  - example credential bytes in `Bluetooth/data/commands.json:1339,1606` and `ble_ate/commands/sheet_import.py:82`.
- **Values:** [REDACTED]
- **Shipped:** yes, in every zip.
- **Impact:** Anyone with the tool learns the factory credential for chargers still on it.
- **Recommended fix:** Remove the literal values and refer to a controlled document; encourage changing defaults during commissioning.
- **Severity:** Medium. **Evidence:** Confirmed.

### SEC-019: Credentials are written over unpaired BLE links

- **Where:**
  - no pairing or bonding is requested: `Bluetooth/ble_ate/ble_controller.py:257-269`, `Load_Sim/ble_link.py:286-307`;
  - Wi-Fi SSID and password are written as frames: `ble_ate/…/sequences.py:120-128`, `operations.py:94-127`.
- **Impact:** If the charger's GATT link isn't encrypted, the frames can be sniffed over the air. This depends on charger firmware and was not verified.
- **Recommended fix:** Request encryption or pairing where the charger supports it; avoid sending secrets in the clear.
- **Severity:** Medium. **Evidence:** Confirmed code; link encryption Unverified.

### SEC-020: Firmware flashed with no image identity or compatibility check

- **Where:** `Bluetooth/ble_ate/firmware.py:44-68` checks only that the file exists, its size and that it isn't empty. `update_dialog.py:338-350` checks only the `.bin` extension. The CRC (`protocol.py:64-73`) is computed by the tool, so it protects only the transfer.
- **Impact:** A wrong-model or tampered image is flashed after one confirmation.
- **Recommended fix:** Validate the image header, model and version, and a vendor signature if the firmware provides one. Show the target version in the confirmation.
- **Severity:** Medium. **Evidence:** Confirmed.

### SEC-021: pywebview pages have no CSP, load a remote stylesheet and sit on powerful bridges

- **Where:**
  - Energy Meter and Load_Sim `ui/index.html:7` (Google Fonts);
  - Load_Sim bridge: any path (`load_sim.py:724-725,752-753`; `logfile.py:172-193`), any python-can interface or channel (`load_sim.py:134-150`; `usbcan_analyzer.py:92-94` opens `socket://` via pyserial);
  - Energy Meter bridge: rewrites a map (`energy_meter/app.py:146-181`).
- **Impact:** This becomes exploitable only if untrusted content ever reaches the page. Today both pages escape their data.
- **Recommended fix:** CSP `default-src 'self'`, bundled fonts, an allowlist of interfaces, rejection of `://` channels, and folder pickers instead of free paths.
- **Severity:** Low. **Evidence:** Confirmed.

### SEC-022: CSV exports don't neutralise spreadsheet formulas

- **Where:**
  - `Bluetooth/ble_ate/command_function/log.py:22-29`
  - `all_test.py:336-347`
  - `communication_logger.py:99-110`
  - `Calibration/calibration/session.py:128-144`
- **Impact:** Device-supplied strings beginning with `= + - @` can execute as formulas when the CSV is opened in Excel. The portal's Excel export uses ExcelJS, which writes string cells as strings.
- **Recommended fix:** Prefix risky cells with `'`.
- **Severity:** Low. **Evidence:** Confirmed.

### SEC-023: Package.bat ships material that should not travel

- **Where:** `Package.bat:16-26` doesn't exclude:
  - `Load_Sim/Doc` (a 47.7 MB vendor manual) and `Energy Meter/DS`;
  - the Bluetooth `.docx`/`.xlsx` specifications;
  - `Bluetooth/firmware/` (the default browse folder, `ble_ate/config.py:73`);
  - OCPP `Test_Ref/` (a PyQt4 GPL installer `.exe`, IDE metadata, a "Copy.py");
  - `Serial/data/sample_*.log` (contents not opened; described as boot, modem, network, OCPP and MQTT traffic);
  - Bluetooth `data/commands.backup-*.json`, `commands.broken-*.json`, `*.tmp` and `brownout_no_ack.json`, which can hold absolute paths;
  - the private keys (SEC-014).
- **Impact:** Leaks proprietary documents and possibly sensitive traffic; licence-compliance questions; bloated zips.
- **Recommended fix:** Use an allowlist-based package step (or a git-based release) instead of a growing exclusion list. Review the sample logs before sharing them.
- **Severity:** Low (apart from the keys, which are SEC-014). **Evidence:** Confirmed.

### SEC-024: The DLB Socket.IO channel bypasses the Host check

- **Where:** `DLB/app.py:50-58`: `before_request` does not run for `/socket.io`. `SocketIO(app, async_mode="threading")` is created without `cors_allowed_origins` (`:28`).
- **Impact:** Engine.IO's default same-origin rule compares Origin with Host, so a DNS-rebinding page could read live bus data.
- **Recommended fix:** Set an explicit `cors_allowed_origins` and check Host in the `connect` handler.
- **Severity:** Low. **Evidence:** Likely.

### SEC-025: Customer and site data unencrypted in browser storage and in backup files

- **Where:**
  - field cases hold `site`, `location`, `customer` and `chargerSerial` (`src/services/casesService.ts:28`, `src/types/field.ts`);
  - they are stored in `localStorage` (`src/services/db.ts:153`);
  - they are exported to plain JSON files (`src/components/layout/UserMenu.tsx:44-53`).
- **Impact:** Any person or software with access to the browser profile, or to a backup file shared by email, gets the customer list.
- **Recommended fix:** Once the backend exists, keep customer data server-side with access control. Document a data-classification and retention rule. Warn on export.
- **Severity:** Medium. **Evidence:** Confirmed.

## IDOR walk-through

The question asked was whether user A can read, change or delete user B's data. **No component has a concept of a user or an owner**, so the answer for every ID-taking endpoint is "yes, any caller can".

| Component | Endpoint (ID taken) | Read | Change | Delete | Note |
|---|---|---|---|---|---|
| Portal | client routes `/<module>/:id` (`src/app/router.tsx:31-34`) | n/a | n/a | n/a | Data is per browser, so other users' data isn't reachable today. **After ARCH-001 every API must check ownership or team.** |
| Launcher | `POST /api/tools/launch` (a path, not an ID) | — | — | — | Any caller launches any allowed file (SEC-001) |
| OCPP | `GET /api/stations/<id>`, `/frames` | yes | — | — | any caller, any charger |
| OCPP | `POST /api/stations/<id>/commands` | — | yes (commands the real charger) | — | SEC-010 |
| OCPP | `POST /api/stations/<id>/frames/clear`, `/forget` | — | yes | yes | |
| OCPP | WebSocket `/<ChargePointId>` | yes (receives that charger's commands) | yes (forges its data) | — | any client can claim any ID (SEC-006) |
| RMS | `DELETE /api/profiles/<name>`; `GET /api/automation/report/<index>` | yes | yes | yes | |
| DLB | `PUT/DELETE /api/commands/<id>`, `/send`, `/start`, `/stop` | yes | yes | yes | |

## Secrets inventory

Names and locations only; every value is [REDACTED].

| Secret | Location | Kind | In Package.bat zip? |
|---|---|---|---|
| RMS MQTT client private keys: Prod, UAT_1, UAT_2, Dev (×2) | `Test_Automation/RMS/example_certs/RMS_Certs/*/mqtts_client_key.txt`, `Dev/rms_client.key` | unencrypted PKCS#8 private keys | **yes** |
| RMS client certificates and root CAs | same folders | certificates (identity / low sensitivity) | yes |
| RMS saved profiles | `Test_Automation/RMS/profiles.json` (`rms_url`, `rms_port`, `mac_address`, `serial_number`, `ca_path`, `cert_path`, `key_path`) | production host, device identifiers, absolute key paths. The review pass found that the profile names appear to include a person's and a site's name (not checked again here; not reproduced) | no (excluded, `Package.bat:25`) |
| BLE default Level-1 password | `Bluetooth/ble_ate/command_function/ui/window.py:157-158`, `registry/ble_commands.json:1800,1804` | vendor default device credential | yes |
| Example credential bytes | `Bluetooth/data/commands.json:1339,1606`, `ble_ate/commands/sheet_import.py:82` | example credential | yes |
| OCPP id tags | `Test_Automation/OCPP/csms_data/settings.json` (`id_tags`, `default_id_tag`, `public_ids`), not opened | authorization tokens for test charging | no (excluded) |
| OCPP test dummies | `OCPP/tests/csms/test_csms.py:272`, `tests/test_csms_tunnel.py:317` | dummy Basic-auth strings | yes (harmless) |
| Firmware-printed Wi-Fi password and MQTT key | Serial captures, not opened | as printed by the firmware | `captures/` excluded; captures saved elsewhere would ship |
| `.env` files | none in the project | — | — |
| Git history | **not checkable** (no repository) | — | — |

## Known-vulnerable dependencies

- **npm** (`npm audit`, run in this audit): 11 moderate, 0 high, 0 critical.
  - Runtime: `exceljs` → `uuid` <11.1.1 (GHSA-w5hq-g745-h8pq: missing buffer bounds check when a buffer is passed to v3/v5/v6). The only fix npm offers is a downgrade to exceljs 3.4.0, which is semver-major. ExcelJS is loaded only when an Excel file is imported or exported.
  - Development only: `minimatch` 7.0.0–11.0.0 (GHSA-g3hv-75wg-m249, DoS through glob-pattern amplification), through eslint and typescript-eslint.
  - See DEP-005.
- **Python:** scanned on 2026-11-25 with the owner's approval. `pip-audit` 2.10.1 ran from a scratch environment against each venv's exact `pip freeze` list. See DEP-010.
  - **No advisories in any runtime library** of any tool. That includes Flask, Werkzeug, Jinja2, flask-sock, Flask-SocketIO, python-socketio, websockets, jsonschema, PySide6, bleak, winrt, pyserial, python-can, pywebview, bottle, pythonnet, reportlab, openpyxl and Pillow.
  - **pip 25.0.1 in all eight venvs** has six advisories, all fixed by pip 26.2:
    - PYSEC-2026-1795 / CVE-2025-8869
    - PYSEC-2026-1796 / CVE-2026-1703
    - PYSEC-2026-2875 / CVE-2026-3219
    - PYSEC-2026-2876 / CVE-2026-6357
    - PYSEC-2026-196 / CVE-2026-8643
    - PYSEC-2026-3721 / CVE-2026-13346

    pip runs automatically whenever a `.bat` rebuilds a venv from PyPI, so this matters.
  - **pytest 8.4.2** in the OCPP and RMS venvs: PYSEC-2026-1845 / CVE-2025-71176, fixed in 9.0.3. A development tool, installed into the runtime venvs (DEP-009).
  - **Not covered by the scan:**
    - the Qt 5.15.2 libraries bundled inside `PyQt5_Qt5` (DLB). Qt's own CVEs are not filed against the PyPI package, and the DLB web app doesn't use PyQt5;
    - openpyxl parses workbooks without `defusedxml` (a hardening point, not an advisory).

## Endpoints that need fixes before any exposure

| Endpoint | Component | Authentication | Authorization | Validation | Rate limiting |
|---|---|---|---|---|---|
| `POST /api/tools/launch` | portal (Vite plugin) | **add** (session token), or remove from hosted builds | **add** (built-in tools only) | **tighten**: no absolute paths; reject a missing Origin | **add** |
| All Vite dev-server routes (`/*`, `/@fs/*`, `/__open-in-editor`) | portal | — | — | — | **Never expose. Serve `dist/` from a real web server.** |
| *(future)* every portal data API | backend (ARCH-001) | **add** (SSO) | **add** (roles, team scoping, IDOR checks) | **add** (server-side schemas) | **add** |
| `ws://…:9091/<ChargePointId>` | OCPP | **add** (Security Profile 1–3) | **add** (identity must match credentials; no takeover) | **tighten** (clamp `multiplier`, cap nesting, bound queues) | **add** |
| `POST /api/stations/<id>/commands` | OCPP | **add** | **add** (operator role) | **tighten** (no `validate:false` for non-admins) | **add** |
| `POST /api/public`, `/api/public/test` | OCPP | **add** | **add** (admin) | — | **add** (or remove the feature) |
| `GET/POST /api/settings`, `POST /api/stations/<id>/forget`, `/frames/clear`, `/api/network/clear` | OCPP | **add** | **add** | ok / partial | **add** |
| `POST /api/mqtt/publish`, `/api/automation/*`, `/api/firmware-brownout/*` | RMS | **add** | **add** (roles for reset, firmware, factory reset) | **tighten** (payload schema, cycle limits) | **add** |
| `POST /api/start` | RMS | **add** | **add** | **tighten** (server-chosen log path; no UNC) | **add** |
| `POST /api/decode`, `/api/profiles` | RMS | **add** | **add** | **add** (body size limit) | **add** |
| `POST /api/connect` | DLB | **add** | **add** | **tighten** (COM port allowlist) | **add** |
| `POST /api/settings` (`log_folder`) | DLB | **add** | **add** | **tighten** | **add** |
| `POST/PUT /api/commands…`, `/send`, `/start` | DLB | **add** | **add** | **tighten** (minimum interval, finite numbers) | **add** |
| Socket.IO `/socket.io` | DLB | **add** | **add** | **add** (Host check, `cors_allowed_origins`) | **add** |
