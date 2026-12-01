# Pre-deployment audit: progress

Audit run on 2026-11-24, read-only, following `AUDIT_PROMPT.md`. Nothing outside `pre-deployment-audit/` was changed.

## Status: complete

| Phase | Report | Status |
|---|---|---|
| 1 Discovery | 01-project-architecture.md | done (it also holds the ARCH findings, §13) |
| 2 Code review | 02-code-review.md | done |
| 3 Security | 03-security-audit.md | done |
| 4 Database | 04-database-audit.md | done |
| 5 Performance | 05-performance-scalability.md | done |
| 6 Deployment | 06-deployment-readiness.md | done |
| 7 Risk register | 07-risk-register.md | done |
| 8 Testing | 08-testing-strategy.md | done |
| 9 Monitoring | 09-monitoring-recovery.md | done |
| 10 Summary | 10-production-readiness-summary.md | done |

**Result:** NOT READY FOR PRODUCTION, 32/100. There are 106 findings: 5 Critical, 17 High, 51 Medium, 33 Low.

**2026-11-25 follow-up**, after the owner's answers and approval:
- **Approved tests run:** all suites pass in full (OCPP 380, RMS 257, DLB 80, Serial 58, Energy Meter 58, Calibration 36, Bluetooth 118). Coverage 43–97 %; Load_Sim can't be measured.
- **`pip-audit`:** only pip 25.0.1 (all venvs) and pytest 8.4.2 (OCPP, RMS) have advisories.
- **Certificates:** the RMS client certificates are valid until 2125–2126.
- **OCPP tunnel:** it was opened at least once.
- **Tools installed in a scratch environment;** no project file changed (snapshots).
- **Reports updated:**
  - 03: Python scan, certificate dates, tunnel history;
  - 06: DEP-010, plus a new Netlify section;
  - 07: R-A08, R-C18;
  - 08: second run and coverage;
  - 10: score, owner's answers, questions still open.

## Method

- **Portal:** reviewed directly.
- **Python tools:** three read-only review subagents (OCPP; RMS, DLB and Serial; Bluetooth, Calibration, Energy Meter and Load_Sim).
- Every Critical and High claim from the subagents was re-checked in the code, and all of them held.
- **Never read:** anything outside `D:\Automation\Rootline`, logs, captures, sessions, reports, or secret values.

## Commands run

All results are in 08. File snapshots before and after showed no change to the project.

- **Portal checks:**
  - `npm run lint` passed.
  - `npm run check:data` passed.
  - Type-check passed (both configs; build info went to a scratch folder).
  - `vite build` to a scratch folder passed.
- **Dependency scans:**
  - `npm audit`: 11 moderate, 0 high, 0 critical.
  - `npm outdated`: patch and minor updates only.
- **Python suites:**
  - OCPP unit tests: 214 passed (core coverage 99–100 %).
  - Serial: 58 OK. RMS: 257 passed. DLB: 80 OK. Energy Meter: 58 OK. Calibration: 36 OK. Bluetooth: 116 OK.
  - Load_Sim: both scripts reported ALL PASSED.
- **Approved and run on 2026-11-25:** the OCPP server tests, Bluetooth `MainWindowButton`, `pip-audit` and coverage for every tool. Results are in 08 and DEP-010.

## Finding ID ledger

IDs are stable. Each finding is described once, in the report for its area.

| Prefix | IDs | Described in |
|---|---|---|
| ARCH | 001–008 | 01 §13 |
| SEC | 001–025 | 03 |
| DB | 001–016 | 04 |
| CODE | 001–025 | 02 |
| PERF | 001–011 | 05 |
| DEP | 001–011 | 06 |
| TEST | 001–004 | 08 |
| MON | 001–006 | 09 |

Risks (R-A01 … R-D10) are in 07. The action plan (#1–#34) is in 10.

## Open questions

The owner's answers (rounds 1 and 2), and the questions that are still open, are in `10-production-readiness-summary.md`.

**Round 2 (2026-11-25):**
- zips were never shared;
- the trial may run without sign-in;
- Netlify for the trial, then the company host;
- the CSMS may run on any network;
- one shared workspace.

The Netlify facts in 06 were checked against Netlify's current documentation on 2026-11-25:
- Netlify Database is generally available and has a free tier;
- a shared site password is Pro only;
- Functions don't support WebSockets;
- Netlify Server is in Early Access and runs Node.js only.

**Next step:** the proposed trial order (A1–A6, then B and C) is in 10. Nothing will be changed until the owner approves.
