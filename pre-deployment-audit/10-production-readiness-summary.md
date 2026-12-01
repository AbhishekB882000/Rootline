# 10. Production readiness summary (Phase 10)

## Classification: **NOT READY FOR PRODUCTION**

**Why:**
1. **Five Critical findings are open.** On their own they cap the classification at "Ready after critical fixes".
   - SEC-014: production MQTT private keys inside the project and every zip.
   - SEC-006: anyone can impersonate a charger on the OCPP CSMS.
   - SEC-001: the dev server and launch endpoint become remote program execution and file disclosure if exposed.
   - DB-001: silent data loss when browser storage fills.
   - DB-002: tabs overwrite each other.
2. **Fixing those five still would not meet the goal.** "Available to many users over the internet" needs things that don't exist yet:
   - a shared backend and database (ARCH-001);
   - authentication and authorization (SEC-002);
   - a production hosting setup (DEP-003);
   - version control and CI (DEP-001, DEP-002);
   - backups and monitoring (DB-005, MON-001, MON-003).
   The portal was deliberately built as a Phase 1 UI foundation with browser-only storage (CLAUDE.md). Hosting it as it is would give every visitor a separate, empty, unbacked-up portal.
3. **The eight test tools are local hardware applications** (ARCH-003). They can be distributed to workstations, but not hosted. The one candidate for hosting, the OCPP CSMS, needs a redesign first (ARCH-004).

**Strengths worth keeping:**
- **Portal:** strict TypeScript; lint, type-check and build clean; a clear service layer built to be swapped for an API; consistent UI conventions. No XSS or injection paths were found.
- **Tools:** loopback binding with Host/Origin gates; no `shell=True` or unsafe deserialization. 987 tests across seven tool suites, plus Load_Sim's two test scripts, all passed in this audit. Coverage ranges from 43 % to 97 %.
- **Dependencies:** `pip-audit` found no advisories in any runtime Python library (only pip and pytest themselves).

## Findings by severity

106 findings in total. The tool slices were reviewed by three subagents, and every Critical and High claim was re-checked in the code.

| Severity | Count | IDs |
|---|---|---|
| Critical | 5 | SEC-001, SEC-006, SEC-014, DB-001, DB-002 |
| High | 17 | ARCH-001, ARCH-002, ARCH-003, ARCH-004, SEC-002, SEC-007, SEC-008, SEC-009, SEC-010, DB-003, DB-004, DB-005, DB-010, CODE-008, DEP-001, DEP-003, TEST-001 |
| Medium | 51 | ARCH-005, ARCH-006; SEC-003, 005, 011, 012, 015, 016, 017, 018, 019, 020, 025; DB-006, 007, 008, 011, 012, 013, 014; CODE-001, 002, 005, 009, 011, 012, 013, 016, 017, 018, 019; PERF-001, 002, 005, 007, 008, 009, 010; DEP-002, 004, 007, 008, 009; TEST-002, 003, 004; MON-001, 003, 004, 005, 006 |
| Low | 33 | ARCH-007, 008; SEC-004, 013, 021, 022, 023, 024; DB-009, 015, 016; CODE-003, 004, 006, 007, 010, 014, 015, 020, 021, 022, 023, 024, 025; PERF-003, 004, 006, 011; DEP-005, 006, 010, 011; MON-002 |

## Score: **32 / 100**

This was 31 on 2026-11-24. Testing went up by one point after the approved test runs and the coverage measurement on 2026-11-25.

| Category | Weight | Points | Why |
|---|---|---|---|
| Security | 25 | **6** | **Against:** three Critical findings (SEC-014, SEC-006, SEC-001); no authentication or authorization anywhere (SEC-002, SEC-010); a public relay tunnel (SEC-009); denial of service of the OCPP CSMS (SEC-007, SEC-008); secrets in logs and captures (SEC-012). **For:** no XSS or injection found; React escaping; Markdown rendered as nodes; loopback binding and Host/Origin gates in every local web tool; the launcher contains paths correctly; Vite's host check blocks DNS rebinding today; no unsafe deserialization or `shell=True` |
| Data integrity and database | 15 | **3** | **Against:** browser-only storage with two Critical data-loss paths (DB-001, DB-002); silent wipe on incompatible data (DB-003); a malformed record stops the app loading (DB-004); no backups (DB-005); no transactions or migrations; unbounded logs (DB-010). **For:** business rules enforced in services (transitions, sign-off locks, one active task); Excel import previews and never deletes; atomic JSON writes in several tools |
| Code quality and correctness | 15 | **10** | **For:** strict TypeScript, clean lint and type-check, typed service layer, consistent conventions; well-structured Python with meaningful tests. **Against:** a High bench-safety issue (CODE-008); OTA and calibration correctness gaps (CODE-013, CODE-016, CODE-017); no error boundary (CODE-001); duplicated code across the tools (ARCH-007) |
| Deployment and configuration | 15 | **2** | **For:** the production build passes. **Against:** no version control (DEP-001), no CI (DEP-002), no hosting configuration (DEP-003); the dev server is the runtime; installs aren't reproducible (DEP-004, DEP-009); Windows-only tooling (DEP-007); keys inside the distributable (SEC-014) |
| Testing | 10 | **5** | **For:** every tool suite passes in full, including the server and BLE-stack tests: OCPP 380, RMS 257, DLB 80, Serial 58, Energy Meter 58, Calibration 36, Bluetooth 118, plus Load_Sim's two scripts. Measured coverage: OCPP 97 %, Calibration 90 %, RMS 89 %, Energy Meter 87 %, Bluetooth 66 %, DLB 61 %, Serial 43 %. **Against:** **zero portal tests** (TEST-001); no end-to-end, security, load or recovery tests (TEST-002); nothing runs automatically (TEST-003) |
| Performance and scalability | 10 | **5** | **For:** fine for one user; lazy-loaded modules; about 280 kB gzip on first load; static hosting would scale trivially. **Against:** there is no backend to scale; the whole store is saved on every change (PERF-001); start-up work grows faster than the data (PERF-002); all tool state is in process memory; OCPP memory and polling (PERF-005, PERF-006) |
| Monitoring and recovery | 10 | **1** | **For:** some tools have rotating application logs, and Load_Sim has a disk guard. **Against:** no error tracking, health checks, alerts, automated backups, disaster recovery or rollback (MON-001, MON-003, DB-005, DEP-001) |
| **Total** | **100** | **32** | |

## Prioritised action plan

**Priority:**
- P0: must fix before deployment;
- P1: needed to deploy safely;
- P2: performance and reliability;
- P3: maintainability.

**Effort:** S is up to 2 days, M is up to 2 weeks, L is longer. These are estimates.

| # | Priority | Finding IDs | Issue | Required action | Expected outcome | Effort | Status |
|---|---|---|---|---|---|---|---|
| 1 | P0 | SEC-014, SEC-023 | Production and UAT keys inside the project and the zip | Revoke and reissue the RMS client certificates with the broker owner; delete `example_certs/`; store certificates outside the project; switch packaging to an allowlist | Leaked keys become useless; packages are clean | S (plus coordination) | Pending |
| 2 | P0 | DEP-001 | No version control | Private git repository created **after** the keys are removed; `.gitignore` for data, logs and keys; protected main branch; release tags | Traceable, reversible releases | S | Pending |
| 3 | P0 | ARCH-001, DB-001, DB-002, DB-003, DB-004, DB-005 | No shared, durable data store | API service plus PostgreSQL behind the existing service layer; versioned migrations; validated import of users' JSON exports; scheduled backups | One shared, durable record for all users | L | Pending |
| 4 | P0 | SEC-002, SEC-003 | No authentication or authorization; self-asserted identity | Company SSO (OIDC); roles enforced in the API; actor taken from the session; remove the build-time user name | Accountable sign-offs; no cross-team access | M | Pending |
| 5 | P0 | SEC-001, ARCH-002, DEP-003 | The dev server and launcher would be the runtime; no hosting setup | Serve `dist/` through a reverse proxy with TLS, SPA fallback and caching; no launcher in the hosted build; replace Launch with links or a local helper | Safe hosting; deep links work | M | Pending |
| 6 | P0 | SEC-006, SEC-009, ARCH-004 | OCPP charger impersonation; public tunnel | Turn the bore.pub tunnel off; keep the CSMS on the test LAN; redesign before any internet exposure | No charger hijack from outside the lab | S (to contain) / L (to host) | Pending |
| 7 | P1 | TEST-001, TEST-002, DEP-002 | No portal tests and no CI | Vitest for the services and `db.ts`; Playwright for workflows W1–W7; CI running every suite plus `npm audit`, `pip-audit` and a secret scan | Regressions caught before release | M | Pending |
| 8 | P1 | CODE-001, CODE-002 | Raw error page; stale chunks after a deploy | Error boundary; `vite:preloadError` reload; `index.html` not cached | Clean recovery after a deploy | S | Pending |
| 9 | P1 | SEC-005 | No CSP or security headers | Configure at the proxy; self-host the fonts | Defence in depth | S | Pending |
| 10 | P1 | MON-001, MON-003 | No error tracking, health checks or alerts | Error tracker; `/api/health`; uptime checks; host alerts (09) | Problems seen before users report them | S | Pending |
| 11 | P1 | DEP-004 | Builds aren't reproducible | `npm ci`, `engines`, builds only in CI | Identical builds | S | Pending |
| 12 | P1 | SEC-007, SEC-008, SEC-011, CODE-005, DB-010 | OCPP robustness, even on the LAN | Clamp the multiplier; bound the queue; ping timeout; rate limits; request timeouts; log rotation | The CSMS survives bad input and long tests | M | Pending |
| 13 | P1 | SEC-010, SEC-015, SEC-016, SEC-017, MON-004, MON-005 | Local operator APIs drive equipment without authentication or audit | Local auth token; COM-port allowlist; server-chosen paths; keep loopback and dev servers local-only; command audit log | Only the engineer drives equipment, and every action is traceable | M | Pending |
| 14 | P1 | CODE-008, CODE-009, CODE-011 | Load_Sim bench safety | Auto-resume off by default; confirm steps and OFF; one lock per run | No unexpected energising of the load | S | Pending |
| 15 | P1 | DB-007, DB-008 | Erasable audit; hard delete of signed-off plans | Append-only audit table; soft delete; role for deleting a signed-off plan; retention policy | Validation evidence preserved | M (with #3) | Pending |
| 16 | P1 | ARCH-003, ARCH-006, DEP-009 | How the tools reach users | Versioned, pinned tool package built in CI; no secrets; user data in `%LOCALAPPDATA%` | Same, working tools on every bench | M | Pending |
| 17 | P2 | PERF-001, PERF-002, PERF-003, PERF-004 | Portal slows as data grows | Remove the fake latency; build index maps; lazy-load the workbook (largely solved by #3) | Fast UI at scale | S | Pending |
| 18 | P2 | DB-012, PERF-011, MON-006 | Tool logs fill the disk; missing error logs | Rotation and free-space guards in every tool; error logs in Energy Meter and Load_Sim | No disk-full mid-test; post-mortems possible | S | Pending |
| 19 | P2 | PERF-005, PERF-007, PERF-009, PERF-010 | Memory growth in long tool runs | Bounded buffers; streaming aggregation | Stable multi-day runs | M | Pending |
| 20 | P2 | SEC-020, CODE-013, CODE-014, CODE-015 | OTA correctness | Image identity check; three-state result with a version check; resends off; confirm on close | Truthful firmware records | M | Pending |
| 21 | P2 | CODE-016, CODE-017, DB-013, DB-014 | Calibration integrity | Serial check before restore; gain validation; acknowledge an unverified map; record every write; abort when the session can't be saved | Correct, auditable calibration | M | Pending |
| 22 | P2 | SEC-012, SEC-018, SEC-019, SEC-025 | Sensitive data in logs, UI, BLE and backups | Redaction; remove the default password from the UI; BLE encryption where supported; data classification | Smaller blast radius when files leak | M | Pending |
| 23 | P2 | DB-006, DB-011, DB-015, DB-016 | Partial writes, durability, races, key reuse | Transactions; `fsync`; one shared settings writer; persisted key sequences | No partial or reused records | M | Pending |
| 24 | P2 | DEP-005, DEP-006, DEP-008, DEP-010 | Dependency hygiene | Scheduled updates; `pip-audit` per venv; port off the websockets legacy API; uuid override | Fewer known vulnerabilities | M | Pending |
| 25 | P2 | CODE-012, CODE-018, CODE-019, CODE-021 | Silent tool failures | CAN close lock; minimum DLB interval; checked power-plan restore; thread error reporting | Fewer silent failures | S | Pending |
| 26 | P2 | TEST-003, TEST-004 | Tool tests not automated; gaps | Windows CI job; opt-in hardware tests; abuse and failure tests | Tool regressions caught | M | Pending |
| 27 | P2 | DEP-007 | Windows-only tooling | Cross-platform portal build in CI; Windows job for the tools | CI works on standard runners | S | Pending |
| 28 | P3 | ARCH-005, ARCH-007 | Coupling and duplication | A shared, pinned core library (BLE, serial, settings, PDF, logging) | Fixes apply everywhere at once | L | Pending |
| 29 | P3 | ARCH-008 | Out-of-date docs | Correct the RMS, DLB and OCPP docs | Accurate operation | S | Pending |
| 30 | P3 | CODE-003, CODE-004, CODE-006, CODE-007, CODE-010, CODE-020, CODE-022, CODE-023, CODE-024, CODE-025 | Small correctness and hygiene items | Fix as listed in 02 | Cleaner behaviour | M | Pending |
| 31 | P3 | SEC-004, SEC-013, SEC-021, SEC-022, SEC-024 | Low-severity security hygiene | Generic errors; frame headers; CSP for pywebview; CSV escaping; Socket.IO origin check | Defence in depth | S | Pending |
| 32 | P3 | DB-009 | Integrity only in app code | A "check my data" action until database foreign keys exist | Dangling links visible | S | Pending |
| 33 | P3 | DEP-011, MON-002 | Unused dependencies and files; launch logging | Slim the dependencies; log launches to a file | Smaller installs; traceable launches | S | Pending |
| 34 | P3 | PERF-006, PERF-008 | CSMS and RMS screen efficiency | Push updates; async server and an MQTT library (only if shared) | Lower CPU per viewer | M | Pending |

## Phased remediation plan

### Phase 0: now, whatever the hosting decision (mandatory)

1. Revoke and reissue the RMS client certificates. Remove `example_certs/` and the key material from packaging (#1).
2. Turn off the OCPP public tunnel, and keep the CSMS on the lab network (#6, containment).
3. Never start the portal with `--host` or `vite preview --host`, and never port-forward 5173 (#5).
4. Put the project under version control once the keys are gone (#2).
5. Set Load_Sim auto-resume off by default (#14). This is a small, safety-relevant change.

### Phase 1: mandatory before the multi-user launch

The backend and database (#3), SSO and roles (#4), hosting with TLS, headers and SPA fallback (#5, #9), redeploy safety (#8), tests and CI (#7, #11), and monitoring with backups (#10, plus 09).

The audit-trail and retention items (#15) come with the backend. The owner confirmed that nobody has Rootline data yet, so no browser-data migration is needed.

### Phase 2: in parallel; mandatory before distributing a new tool package, or exposing any tool

OCPP robustness (#12; mandatory before any CSMS exposure, together with ARCH-004), local API protections (#13), tool packaging (#16), OTA and calibration correctness (#20, #21), logs and memory (#18, #19), sensitive data (#22), integrity (#23), dependency hygiene (#24), tool reliability (#25), tool tests in CI (#26), and cross-platform CI (#27).

### Phase 3: can wait until after launch

Shared core library (#28), docs (#29), small fixes (#30, #31, #32), dependency and file cleanup (#33), and screen efficiency (#34).

## Owner's answers (2026-11-25) and what they change

| Question | Answer | What it means |
|---|---|---|
| What goes online? | "Everything" | Only the **portal** can go online as built. On Netlify that is the static user interface; shared data needs an external database. The **OCPP CSMS** can't run on Netlify; it needs an always-on server, and only after ARCH-004 and SEC-006 to SEC-011. The **bench tools** (DLB, Serial, Bluetooth, Energy Meter, Calibration, Load_Sim) need hardware on the PC they run on, so they can't be hosted. **RMS** would need a redesign. See the feasibility table in 06 |
| Users | About 10 people at first, via a shared link | One small API plus a managed database is plenty (05, 5–25 users). A shared link alone isn't access control: a Netlify site is public to anyone with the link, so sign-in (SEC-002) is still a P0 |
| Hosting and sign-in | Netlify free plan first; no sign-in provider named | Netlify settings are in 06. Sign-in is still open (see below) |
| RMS certificates | "Will be stored in the portal once browsed and saved from the local directory" | The keys already in the project are **valid until 2125–2126**, so they must be **revoked**; moving them doesn't help (SEC-014). Storing private keys in the portal is a new risk (R-C18). Recommendation: keep each engineer's key on their own PC; the portal stores only metadata |
| bore.pub used? | Not known | **Yes, at least once on this PC.** The relay assigned a port, it is saved in `csms_data/settings.json`, and an allowlist is set; it is off now (SEC-009). Whether chargers connected is in the OCPP network logs, which were not opened |
| Data loss and uptime | 0 % loss, 95 % uptime | 95 % is easy for the hosted interface. 0 % loss **rules out browser storage**: it needs a server database with durable writes, off-site backups and point-in-time recovery. Free database tiers may not include that (06) |
| Local Launch button | "It will directly open through a URL" | A hosted page can't start programs on a user's PC. Web-screen tools can be linked at `http://127.0.0.1:<port>`, which opens the user's own running copy. Desktop tools need a registered `rootline://` link type, installed by the tool package, with a fixed allowlist (06) |
| Existing data | No one has data | No migration step is needed (Phase 1 updated) |
| Remaining checks | Approved | Done. All suites pass (08); `pip-audit` finds advisories only in pip and pytest (DEP-010). Installed in a scratch environment, so the tool venvs are unchanged |

**Classification unchanged: NOT READY FOR PRODUCTION.** The answers confirm that the P0 items are needed for the planned trial:
- removing and revoking the keys before anything is pushed to a repository or Netlify (#1, #2; risk R-A08);
- a backend and database for 0 % loss (#3);
- sign-in, because the link is public (#4);
- a correct Netlify configuration (#5).

## Owner's answers, round 2 (2026-11-25)

| Question | Answer | What it means |
|---|---|---|
| Were zips given to anyone? | **No** | The keys haven't left this PC, provided the folder was never copied or synced. **Revocation becomes recommended, not mandatory.** Removing them from the project is still P0 before any git push or Netlify upload (#1, R-A08) |
| Sign-in | "Can we make this open for now?" | Possible for the trial, with conditions (below). A Netlify site is public to anyone with the link, and a shared site password needs Netlify Pro. Once a shared database exists, an open site lets **anyone with the link read, change or delete every record**. **Not acceptable for the OCPP CSMS**, which controls real chargers |
| Database | "Netlify will do the work; once confirmed we'll deploy on the company host" | Netlify does have a database (Netlify Database, PostgreSQL, with a free tier), but **the portal doesn't use any database today**. The API and schema have to be written first (ARCH-001). PostgreSQL also moves cleanly to a company host later, so it is the right choice for both stages |
| OCPP CSMS | "Yes, any network" | It needs an always-on host **outside Netlify** (06), and only after ARCH-004 and SEC-006 to SEC-011 |
| Workspaces | **One shared workspace** | Simplest model: one dataset, no team separation needed. Each person still needs a recognisable name on records |

### Conditions for an "open" trial (no sign-in)

1. Use only **test data**: no real customer names or sites in field cases (SEC-025), and no certificates or keys in the portal (R-C18).
2. Add an **app-level shared passcode**, checked by the API functions. It is a few lines, works on the Free plan, and stops casual visitors and search engines. Share it only with the ~10 people.
3. Turn off **"Erase all data"** and bulk import on the hosted trial, and have the database's backup or export run daily.
4. Users type their names, as today. That's acceptable for a trial, but **sign-offs recorded during the trial are not trustworthy evidence** (SEC-002).
5. Real sign-in (SEC-002, #4) is **mandatory before the company-host launch**.

### Proposed order for the Netlify trial

| Step | What | Findings | Needs approval |
|---|---|---|---|
| A1 | Move the RMS keys out of the project; key exclusions in Package.bat and `.gitignore` | SEC-014, SEC-023 | **yes**: it changes project files |
| A2 | Version control (a private repository) | DEP-001 | yes |
| A3 | Netlify readiness in the portal: `_redirects`, `_headers`, remove `__OS_USER__`, error boundary, stale-chunk reload, the 80 ms fake latency off, a visible warning when saving fails | DEP-003, SEC-005, SEC-003, CODE-001, CODE-002, PERF-003, DB-001 | yes |
| A4 | Shared workspace: Netlify Functions API plus Netlify Database (PostgreSQL), schema and migrations, `src/services/*` switched to the API, passcode, daily backup | ARCH-001, DB-001 to DB-008 | yes; the largest step |
| A5 | Portal tests (services and API) and a CI check before each deploy | TEST-001, DEP-002 | yes |
| A6 | First deploy to Netlify | — | **separate deployment approval** |
| B | OCPP CSMS hardening, then its own always-on host | ARCH-004, SEC-006 to SEC-011 | yes |
| C | Company-host move: real sign-in, the same PostgreSQL schema, monitoring | SEC-002, MON-001, MON-003 | yes |

## Still open

1. **RMS certificates:** zips were not shared (answered). Still unknown: who issued them, for later rotation to one certificate per engineer, and whether the project folder is synced to a cloud drive (OneDrive or similar). If it is, the keys have left the PC.
2. **Sign-in for the company host:** which accounts do the users share? (Open trial accepted for now, with the conditions above.)
3. **Netlify plan:** Free or Pro? Pro adds a shared site password. Check what backup and restore the Netlify Database free tier gives against the 0 % loss target.
4. **The OCPP CSMS host:** which always-on server or provider (outside Netlify)? Any network is acceptable (answered).
5. **Teams:** one shared workspace (answered).
6. **Retention:** how long must validation sign-offs and field-case customer data be kept?
7. **Distribution rights** for the vendor manuals, the Bluetooth specifications, `Serial/data/sample_*.log` and OCPP `Test_Ref` (SEC-023).

## Original open questions (2026-11-24)

These have been answered above, and are kept for the record.

1. **Scope:** what exactly should be online for "many users"? Only the portal? The OCPP CSMS too (for example for chargers on SIM)? The bench tools need local hardware and can't be hosted (ARCH-003).
2. **Users:** who are they (internal team, several teams, external partners)? How many now and in 12 months, and what peak concurrency?
3. **Data model:** one shared workspace, separate teams (tenants), or per-user private data?
4. **Hosting target:** company cloud, on-premises server or a hosted platform? Windows or Linux? Any mandated provider or network zone (intranet only, or public internet)?
5. **Identity:** which SSO or identity provider exists (for example Entra ID, Google Workspace, Okta)? Which roles are needed (viewer, engineer, lead for sign-off, admin)?
6. **Compliance and retention:** do validation sign-offs and customer site data have retention, audit or data-residency requirements?
7. **RMS certificates (SEC-014):**
   - Were zips made with `Package.bat` shared, and with whom?
   - Who owns the RMS broker and can revoke and reissue certificates?
   - Are the certificates shared or per engineer, and what may this client identity publish (broker ACLs)?
   - When do they expire? (Not read in this audit.)
8. **OCPP tunnel (SEC-009):** has the bore.pub public address been used with real chargers? Is internet reachability for SIM chargers a hard requirement?
9. **Recovery targets:** how much data loss (RPO) and downtime (RTO) are acceptable?
10. **Launcher:** should a "workstation edition" with the local launcher remain, or should Launch become links and instructions only?
11. **Existing data:** how many people already hold Rootline data in their browsers that must be migrated?
12. **Tooling:** is a company git platform and CI available (GitHub, GitLab, Azure DevOps), including Windows runners for the tool tests?
13. **Approvals for the remaining checks:**
    - run the OCPP server tests and the Bluetooth `MainWindowButton` tests (they start local servers and the BLE stack);
    - install `pip-audit` and a coverage package in the tool venvs, to scan the Python dependencies and measure coverage.
14. **Distribution rights:** may the vendor manuals (`Load_Sim/Doc`, `Energy Meter/DS`), the Bluetooth specifications, `Serial/data/sample_*.log` and the OCPP `Test_Ref` folder be given to other people (SEC-023)?
15. **Budget and timeline:** these decide managed services versus self-hosting.
