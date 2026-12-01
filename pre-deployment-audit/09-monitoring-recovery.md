# 09. Monitoring and recovery (Phase 9)

## What exists today, and what is missing

| Capability | Portal | Tools | Missing |
|---|---|---|---|
| **Centralized logs** | none | Local files only, per tool. Rotating application logs: Bluetooth `logs/ble_ate.log` (2 MB × 3), Calibration `logs/calibration.log`, Serial `logs/serial_debug.log` (2 MB × 3), RMS `logs/rms_logger.log` (1 MB, WARNING and above, `RMS/app.py:403-410`), OCPP `logs/csms.log` (1 MB plus 2 backups, WARNING, `csms/__main__.py:45-54`). **No application log** in Energy Meter or DLB (MON-006, MON-005). Traffic and evidence logs have no rotation (DB-010, DB-012) | everything central |
| **Error tracking** | none: errors are shown to the user only (CODE-001) | errors go to local logs, or to the console or page | an error tracker for the SPA and the future API |
| **Server, DB, API monitoring** | there is no server, database or API | none | metrics for the future API and database |
| **Uptime checks** | none | none | an external check on `/` and `/api/health` |
| **CPU, memory, disk alerts** | n/a | none. The one exception: Load_Sim caps its logs (3 GB) and pauses below 1 GB free (`Load_Sim/logfile.py:28-33`) | host alerts; disk guards in every tool |
| **Failed-login and security events** | no logins exist (SEC-002) | no authentication; **no audit of commands** sent to chargers or the DLB bus (MON-004, MON-005); launches only on the console (MON-002) | SSO sign-in logs, API 401/403 logging, an append-only audit table |
| **Backup schedule and verification** | manual JSON export only (`UserMenu.tsx:44-53`); nothing scheduled or verified (DB-005) | none: sessions, reports and captures live only on the bench PC | automated backups plus restore tests |
| **Disaster recovery** | none: if a browser profile is lost, its data is gone | none | a runbook, off-site backups, a rebuild procedure |
| **Rollback** | none: no version control, no versioned builds (DEP-001) | none: venvs are rebuilt from PyPI with unpinned versions (DEP-009) | tagged releases, kept artifacts, backward-compatible migrations |

## Findings

### MON-001: The portal has no error reporting

- **Where:** no error boundary (`src/app/router.tsx:22-39`) and no error reporting of any kind. A search of `src/` found no `onerror`, `unhandledrejection`, `console.error` or reporting SDK.
- **Impact:** Crashes, failed saves (DB-001) and broken deployments (CODE-002) are invisible to the owner until users complain, or lose data.
- **Recommended fix:**
  - An error tracker for the SPA: Sentry, or self-hosted GlitchTip, which is Sentry-compatible. Report from the error boundary, `unhandledrejection` and save failures.
  - Upload source maps privately.
  - Tag events with the release version.
- **Severity:** Medium. **Evidence:** Confirmed.

### MON-002: Tool launches are recorded only on the dev-server console

- **Where:** `server/toolLauncher.ts:90` (`console.log`). There is also a self-attributed activity event (`src/services/toolsService.ts:148`).
- **Impact:** No reliable record of what was started, by whom, or from where. This matters for SEC-001 investigations.
- **Recommended fix:** If the local launcher is kept, log each launch (time, origin, launcher, result) to a rotating file.
- **Severity:** Low. **Evidence:** Confirmed.

### MON-003: No health checks, uptime monitoring or alerting

- **Where:** No health endpoint in the portal (there is no server). None in the OCPP, RMS or DLB tools either; RMS and DLB only probe themselves at startup (`RMS/app.py:394-397`; `DLB/app.py:201-212`). No alerting anywhere.
- **Impact:** Outages, a full disk and expired certificates are discovered by users.
- **Recommended fix:** `/api/health` (app plus database) on the backend; an external uptime check; host alerts (see below).
- **Severity:** Medium. **Evidence:** Confirmed absence.

### MON-004: The OCPP CSMS logs WARNING only and has no command audit

- **Where:** `Test_Automation/OCPP/csms/__main__.py:45-54` (WARNING level; werkzeug set to ERROR). There is no record of which operator sent which command to which charger. The frame logs show the frames, but not who sent them.
- **Impact:** Firmware or reset commands can't be attributed, and connection storms or refusals are visible only on screen.
- **Recommended fix:** INFO-level structured logs, an audit line per operator command (user, charger, action, result), and counters for connections, refusals and frames per second.
- **Severity:** Medium. **Evidence:** Confirmed.

### MON-005: RMS and DLB have no command audit, and errors are swallowed

- **Where:**
  - RMS: the publish route logs nothing (`RMS/app.py:156-160`); the file log is WARNING (`:410`).
  - DLB: no `logging` in any module; file-reader errors are swallowed (`DLB/file_reader.py:99-100`); logger errors only increment a counter (`DLB/logger.py:117-119`).
- **Impact:** A reboot, firmware update or factory reset sent to a **production** charger through RMS leaves no audit record. DLB capture gaps go unnoticed.
- **Recommended fix:** An audit record for every command (time, user, topic or port, payload hash), plus a rotating error log.
- **Severity:** Medium. **Evidence:** Confirmed.

### MON-006: Energy Meter and Load_Sim have no persistent error log

- **Where:**
  - Energy Meter has no logging setup; errors go back to the page only (`energy_meter/app.py:258-264`).
  - Load_Sim keeps only its bus logs; thread errors go to run messages or the console (`Load_Sim.bat:7`). That console is lost when the portal launches the tool detached (`server/toolLauncher.ts:165-171`).
- **Impact:** Post-mortems after a failed load run or a meter dropout are impossible.
- **Recommended fix:** A rotating file handler plus `sys.excepthook` and `threading.excepthook`, in both tools.
- **Severity:** Medium. **Evidence:** Confirmed.

## Recommended set-up for the target deployment

Sized for one small VM, one API, one PostgreSQL and tens of users.

| Need | Recommendation | Alert when |
|---|---|---|
| Error tracking (SPA + API) | Sentry SaaS, or self-hosted GlitchTip; release-tagged | a new error type; error rate > 1 % of requests for 5 min |
| Uptime | external HTTP checks every 1–5 min on `/` and `/api/health` (Uptime Kuma self-hosted, or any hosted checker) | 2 consecutive failures |
| Logs | structured JSON from the API to journald or the Windows Event Log, shipped to one place (Grafana Loki, or the host's log service); 30–90 day retention | 5xx spikes; repeated 401/403 from one user or IP |
| Host metrics | the provider's metrics, or Netdata or node_exporter | CPU > 80 % for 10 min; memory > 85 %; disk > 80 %; any filesystem read-only |
| Database | built-in metrics (connections, slow queries); `pg_stat_statements` | connections > 80 % of max; replication or backup lag |
| TLS | automatic renewal (ACME) at the reverse proxy | certificate expires in < 14 days |
| Security events | SSO sign-in and failure logs from the identity provider; an API audit table (append-only) for sign-off, delete, import, erase and role changes | a burst of failed sign-ins; any erase or bulk delete |
| Backups | nightly PostgreSQL dump plus WAL archiving for point-in-time recovery, stored **off the host**; 30-day retention; encrypted | the backup job fails or is older than 26 h |
| Backup verification | an automated monthly restore into a scratch database, plus row-count checks | the restore test fails |
| Disaster recovery | a written runbook: rebuild the VM from scripts, restore the database, deploy the last tag. Targets to agree with the owner: RPO ≤ 24 h (≤ 15 min with WAL), RTO ≤ 4 h | — |
| Rollback | keep the last 5 `dist/` and API builds; switch atomically; migrations backward-compatible for one release | — |

**Bench PCs (tools):**
- Rotate every evidence log and add a free-space guard (DB-010, DB-012), copying Load_Sim's pattern.
- Add error logs to Energy Meter and Load_Sim (MON-006).
- Add a command audit to OCPP, RMS and DLB (MON-004, MON-005).
- Copy sessions, reports and captures to a backed-up share. Keep captures private, because they can hold credentials (SEC-012).
- Inventory certificate expiry dates (the RMS client certificates' dates were not checked) and add reminders.
