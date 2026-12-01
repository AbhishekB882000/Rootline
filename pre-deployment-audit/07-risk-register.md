# 07. Risk register (Phase 7)

Each risk names the event and points to the findings behind it. The findings themselves are described only in reports 01 to 06, 08 and 09.

**Scales:**
- **Probability and impact:** H, M, L.
- **Severity:** Critical, High, Medium, Low.
- **Priority:**
  - P0: must fix before deployment;
  - P1: needed to deploy safely;
  - P2: performance and reliability;
  - P3: maintainability.

## A. During deployment

| Risk ID | Description | Category | Prob. | Impact | Severity | Preventive action | Priority | Related finding IDs |
|---|---|---|---|---|---|---|---|---|
| R-A01 | The app is "deployed" by exposing the Vite dev or preview server, the only server in the project. That opens the launch endpoint and the project files, including the keys, to the network | Security | M | H | Critical | Serve the built `dist/` from a real web server; strip the launcher plugin from any reachable server | P0 | SEC-001, DEP-003, ARCH-002 |
| R-A02 | The project folder or zip, with private keys inside, is uploaded to a server, a repository or a colleague | Security | H | H | Critical | Revoke and rotate the keys; remove them from the tree; switch packaging to an allowlist; scan for secrets | P0 | SEC-014, SEC-023, DEP-001 |
| R-A03 | What is deployed can't be reproduced or traced (no version control, no CI, hand-run builds) | Deployment | H | H | High | Git repository, CI pipeline, tagged releases | P0 | DEP-001, DEP-002 |
| R-A04 | The build output depends on the PC that builds it: a baked-in login name, and different dependency versions from `npm install` | Build | H | M | Medium | Build only in CI with `npm ci`; remove the build-time user define | P1 | SEC-003, DEP-004 |
| R-A05 | First backend release: missing environment variables or secrets, or a broken first migration | Config / DB | M | H | High | `.env.example`, configuration checked at startup, migration dry-run on a copy, backup before migrating | P1 | ARCH-001, DB-003 |
| R-A06 | HTTPS, DNS and the reverse proxy aren't configured, or are misconfigured | Infrastructure | M | H | High | Reverse proxy with automatic TLS certificates; HSTS once stable | P0 | DEP-003, SEC-005 |
| R-A07 | Tool installs fail on users' PCs: no internet for venv rebuilds, read-only install folder, firewall prompts, a different Python | Deployment | M | M | Medium | Pinned, prebuilt tool packages; user data in `%LOCALAPPDATA%`; documented firewall rules | P2 | DEP-009, DEP-007, ARCH-006 |
| R-A08 | Netlify trial (added 2026-11-25): the publish directory is set to the repository root instead of `dist`, or the source repository is public, so the project — keys included — goes online | Security | M | H | Critical | Publish only `dist`; private repository; remove the keys before the first push; check the deployed file list | P0 | SEC-014, SEC-023, DEP-001, DEP-003 |

## B. Immediately after launch

| Risk ID | Description | Category | Prob. | Impact | Severity | Preventive action | Priority | Related finding IDs |
|---|---|---|---|---|---|---|---|---|
| R-B01 | Users find an empty, private portal; nobody sees shared issues, plans or results | Architecture | H | H | High | Backend and database before inviting users | P0 | ARCH-001 |
| R-B02 | Anyone can sign off releases, delete signed-off plans or erase data under any name | Security | H | H | High | SSO plus roles, enforced on the server | P0 | SEC-002, DB-008 |
| R-B03 | Deep links and page refreshes return 404 on the static host | Hosting | H | M | High | SPA history fallback in the web-server configuration | P0 | DEP-003 |
| R-B04 | Tabs left open during a redeploy show the raw error page and stack | Code | H | M | Medium | `vite:preloadError` reload, error boundary, `index.html` not cached | P1 | CODE-002, CODE-001 |
| R-B05 | Launch buttons fail for remote users, or start programs on the server | Architecture / Security | H | M | High | Replace Launch with links or a local helper in the hosted edition | P1 | ARCH-002, SEC-001 |
| R-B06 | Every visitor's records carry the build PC owner's name | Privacy / Data | H | M | Medium | Identity from SSO; remove the baked-in default | P1 | SEC-003 |
| R-B07 | A user imports an old or edited backup and the app no longer starts | Data | M | H | High | Schema-validated import with readable errors; a startup guard | P1 | DB-004 |
| R-B08 | CORS errors if the API is put on a different origin | Hosting | L | M | Low | Same-origin `/api` behind one proxy | P3 | DEP-003 |
| R-B09 | Fonts or assets blocked by a new CSP, or by a network that blocks Google | Hosting | L | L | Low | Self-host the fonts; test the CSP before enforcing it | P3 | SEC-005, PERF-004 |

## C. Normal operation

| Risk ID | Description | Category | Prob. | Impact | Severity | Preventive action | Priority | Related finding IDs |
|---|---|---|---|---|---|---|---|---|
| R-C01 | Browser storage fills up and new work silently stops being saved | Data loss | M | H | Critical | Quota error surfaced to the user, plus IndexedDB, plus server storage | P0 | DB-001, DB-007, PERF-001 |
| R-C02 | Work in one tab is overwritten by another tab | Data loss | H | H | Critical | Cross-tab coordination now; optimistic locking on the server | P0 | DB-002 |
| R-C03 | Clearing browser data, a new PC or a disk failure wipes a user's records | Data loss | M | H | High | Server database with backups; automatic local export until then | P0 | DB-005 |
| R-C04 | Someone with a copy of the project uses the production RMS client identity against the broker | Security | M | H | Critical | Revoke and rotate the certificates; store them outside the project; broker ACL review | P0 | SEC-014 |
| R-C05 | A device on the LAN, or the internet through the tunnel, impersonates a charger, takes over its session or forges evidence | Security | M | H | Critical | Charger authentication, `wss://`, no takeover; remove the bore.pub tunnel | P0 | SEC-006, SEC-009 |
| R-C06 | The OCPP CSMS freezes or runs out of memory from one message or a flood | Availability | M | H | High | Clamp the multiplier; bound the queues; rate limits; ping timeout; request timeouts | P1 | SEC-007, SEC-008, SEC-011, CODE-005 |
| R-C07 | A local process or user drives real chargers or the DLB bus through the tool APIs (firmware, factory reset) | Security | L | H | High | Keep the tools local, plus a local auth token, plus an audit log; COM-port allowlist | P1 | SEC-010, SEC-015, SEC-016 |
| R-C08 | The bench load re-energises after a CAN reconnect, or the module stays on after the AC test | Safety | L | H | High | Auto-resume off by default; confirm set-points and OFF; one lock per run | P1 | CODE-008, CODE-009, CODE-011, CODE-010 |
| R-C09 | Wrong or unconfirmed firmware recorded as flashed, a charger calibrated with another unit's gains, or calibration against an unverified meter | Correctness | M | H | High | Image identity checks; three-state OTA result; serial check before restore; record every write | P1 | SEC-020, CODE-013, CODE-016, CODE-017, DB-013, DB-014 |
| R-C10 | Logs on the bench PC fill the disk mid-test | Availability | M | M | Medium | Rotation, retention and a free-space guard, as Load_Sim already does | P2 | DB-010, DB-012, PERF-011 |
| R-C11 | Memory grows during long runs (RMS automations, Brownout, OCPP frames, Load_Sim PDFs) | Availability | M | M | Medium | Bounded buffers; streaming aggregation | P2 | PERF-005, PERF-007, PERF-009, PERF-010 |
| R-C12 | Credentials leak through logs, captures, exports or BLE sniffing | Security | M | M | Medium | Redaction at write time, restricted capture folders, no secrets in URLs, BLE encryption where possible | P2 | SEC-012, SEC-018, SEC-019, SEC-025 |
| R-C13 | The portal gets slower as data grows (whole-store saves, start-up work, fake latency) | Performance | M | M | Medium | Remove the simulated latency; index maps; per-record persistence or the API | P2 | PERF-001, PERF-002, PERF-003 |
| R-C14 | Partial writes, reused keys or settings races corrupt records | Data integrity | L | M | Medium | Transactions; persisted key sequences; one shared atomic settings writer | P2 | DB-006, DB-016, DB-015, DB-011 |
| R-C15 | A third-party outage or change: bore.pub, Google Fonts, PyPI/npm during a venv rebuild, MQTTX output format | Dependency | M | M | Medium | Drop the tunnel; self-host the fonts; offline wheelhouse; pin MQTTX or replace it with a library | P2 | SEC-009, SEC-005, DEP-009 |
| R-C16 | Certificates expire: the RMS client certificates (expiry dates not checked in this audit) and the future portal TLS certificate | Operations | M | M | Medium | Inventory the certificates with expiry alerts; automatic TLS renewal | P2 | SEC-014, DEP-003 |
| R-C17 | A traffic spike on the CSMS screen or a future API | Performance | L | M | Medium | Production servers; push updates instead of polling; load test (08) | P2 | PERF-006, SEC-017, ARCH-004 |
| R-C18 | Planned design (owner, 2026-11-25): RMS certificates and private keys are uploaded and "stored in the portal". In today's portal that means browser storage and plain-JSON backups; on a server it would be one place holding every engineer's broker credentials | Security | M | H | High | Keep private keys on each engineer's PC (Windows certificate store or a protected per-user folder), one certificate per engineer so each can be revoked separately; the portal stores only metadata (broker, fingerprint, expiry) | P1 | SEC-014, SEC-025, SEC-012 |

## D. Long term

| Risk ID | Description | Category | Prob. | Impact | Severity | Preventive action | Priority | Related finding IDs |
|---|---|---|---|---|---|---|---|---|
| R-D01 | Browser-only storage and in-memory tool state cap growth and sharing | Scalability | H | H | High | Backend plus database; redesign the CSMS before any shared use | P0 | ARCH-001, ARCH-004, PERF-005 |
| R-D02 | Data volume grows without limit: activity history, logs | Data | H | M | Medium | Retention policy, archiving, log rotation | P2 | DB-007, DB-010, DB-012 |
| R-D03 | Backups are missing or never tested | Recovery | H | H | High | Scheduled backups plus a monthly restore test (09) | P1 | DB-005 |
| R-D04 | A data-shape change wipes or bricks users' data | Data | M | H | High | Schema versioning and tested migrations | P1 | DB-003, DB-004 |
| R-D05 | Regressions reach users unnoticed | Quality | H | M | High | Portal tests; tool suites in CI | P1 | TEST-001, TEST-002, TEST-003, TEST-004 |
| R-D06 | Failures go unnoticed (no error tracking, health checks or audit logs) | Monitoring | H | M | High | Error tracking, uptime checks, an audit trail | P1 | MON-001, MON-003, MON-004, MON-005, MON-006, MON-002 |
| R-D07 | A bad release can't be rolled back, and a lost PC can't be rebuilt | Recovery | H | H | High | Version control, release artifacts, a restore runbook | P0 | DEP-001, DEP-002, DB-005 |
| R-D08 | Dependencies age into known vulnerabilities, or deprecated APIs block upgrades | Dependency | M | M | Medium | Scheduled updates; `pip-audit` and `npm audit` in CI; port off the websockets legacy API | P2 | DEP-005, DEP-006, DEP-008, DEP-010 |
| R-D09 | Bench tools drift between PCs and break each other | Maintainability | H | M | Medium | Shared pinned core library; per-user data folders; one packaging pipeline | P2 | DEP-009, DEP-007, ARCH-005, ARCH-006 |
| R-D10 | Duplicated code and out-of-date docs slow every fix | Maintainability | H | L | Low | A shared core library; docs updated with each change | P3 | ARCH-007, ARCH-008, DEP-011 |
