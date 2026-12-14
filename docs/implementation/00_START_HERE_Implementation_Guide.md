# Rootline — Implementation Guide for the Final Deployment

This folder turns the review package into instructions that a coding agent can carry out:

| Input (already in the repo, `docs/review/`) | Purpose |
|---|---|
| `Rootline_Code_Review_Prompt.md` | The rules |
| `01_Review_Report.md` | The findings (IDs such as `B5-002`) |
| `02_Correction_Plan.md` | What to fix |
| `03_Fresh_Machine_Acceptance_Test.md` | How "done" is proven |
| `04_Local_Agent_Design.md` | How the hosted portal launches tools |

The phase files below say **how** to make each change: which files, in what order, with what checks. Each phase is one prompt for the coding agent.

---

## 1. How to run each phase

1. Copy this folder and the five review files into the repo as `docs/review/` and `docs/implementation/`, and commit them on their own.
2. Create a branch for the phase: `git switch -c fix/phase-<N>-<name>`.
3. Open a terminal in the repo root and start the coding agent (`claude`).
4. Paste this, with the phase number filled in:

   > Read `docs/implementation/00_START_HERE_Implementation_Guide.md` and `docs/implementation/<phase file>`. Also read the review files they reference. Carry out **only** that phase. Follow the Ground Rules. When finished, run every check in the phase's "Verify" section, write `docs/implementation/reports/PHASE_<N>_REPORT.md`, and stop.

5. Read the phase report. Run the phase's acceptance steps yourself. Then merge the branch to `main` through a pull request. After Phase 7, CI must be green before you merge.
6. Do not start the next phase until the current one is merged.

| # | File | Covers | Size | Depends on |
|---|---|---|---|---|
| 0 | `P0_Urgent_Secrets_and_Security_Hotfixes.md` | B5-001, B7-004, A1-001 (git part), B5-002, A2-003/B5-004, B5-005 | S–M | — |
| 1 | `P1_Shared_Foundation.md` | A1-003, B10-001, config schema, `rootline_common`, `tools.json`, launcher template, B1-001, B1-004 | L | 0 |
| 2 | `P2_Tools_Data_Root_Naming_Sessions.md` | A1-001, A1-002, A3-001…006, A4-001, A5-002 (tool side), B3-001, B3-002, B5-006, B4-001 | L | 1 |
| 3 | `P3_Rootline_Agent.md` | B2-004 step 2, A2-004, B4-003, B2-002, B2-003, A4-001 (picker), A5-001 (disk DB), A5-002 (API) | L | 1, 2 |
| 4 | `P4_Portal_Changes.md` | B2-004 steps 1 and 3 (UI side), A2-002, A5-001, A5-003, sessionHistory, B9-001, B2-001, B7-002 (UI) | L | 3 |
| 5 | `P5_Network_Security_and_Defaults.md` | B5-003/A2-001, B6-002, B6-001, A1-004 | M | 2 |
| 6 | `P6_Robustness_and_Cleanup.md` | B4-002, B3-003, B3-004, B1-002, B10-002, B10-003, B9-002, B10-004, B1-003, NITs | M | 2 |
| 7 | `P7_CI_Tests_Packaging_Release.md` | B7-001, B7-002, B7-003, B8-001, B8-002, gitleaks | M | 1–6 |
| 8 | `P8_Deploy_and_Acceptance.md` | Cloudflare build and Access, agent release, acceptance test 03, rollback | M | 7 |

Phases 5 and 6 may run in parallel with Phase 3 or 4 on separate branches, because they touch different files.

---

## 2. Ground rules for the coding agent (apply in every phase)

1. **Revamp, don't rewrite.** The tools' measurement, protocol, UI and test logic works. Change only infrastructure: paths, naming, sessions, config, security, lifecycle. If a change would alter what a tool measures or sends to a device, stop and ask in the phase report.
2. **Stay in scope.** Do only the current phase. If you find something outside it, write it in the report under "Found, not fixed".
3. **One source of truth.** Paths, config, naming, clocks and sessions come from `rootline_common` (Python) or `src/config.ts` / `agent/lib` (Node). No tool may create its own copy.
4. **No silent fallback, no silent failure.** Never write to a default folder when the configured one is unusable. Never `except: pass` or `catch {}` on a write path. Every error the user sees says what happened, why, and what to do.
5. **Windows first.** The target is Windows 10/11, a non-admin account, and paths with spaces, `&` and non-ASCII characters. Code that is Windows-only must fail with a clear message on other OSes, not with a crash.
6. **Never commit secrets** and never print them. Certificates and keys live only under `%APPDATA%\Rootline\certs\`.
7. **Tests come with the code.** Every new shared function gets a unit test in the same commit. Existing tool tests must still pass. A failing test is fixed, not skipped.
8. **Small commits** using Conventional Commit messages that end with the finding IDs, e.g. `fix(evac): sanitise CSMS upload path [B5-002]`.
9. **Don't change the review documents** except where a phase tells you to update them.
10. **Hardware isn't available to you.** Verify with simulators, dry-run modes and unit tests. Mark anything that needs real hardware as "Needs bench check" in the report.

### Phase report template (`docs/implementation/reports/PHASE_<N>_REPORT.md`)

```
# Phase <N> report
Branch / commits:
Findings closed: (ID → commit)
Findings partly done (and what is left):
Verify results: (each command → pass/fail, with output summary)
Acceptance steps from 03 run: (step → pass/fail)
Needs bench check: (what, how to test it)
Found, not fixed:
Decisions taken (with reason):
```

---

## 3. Architecture decisions (locked for this release)

The review documents disagree in a few places. These decisions settle them. The phase files follow them, and Phase 8 updates `02_Correction_Plan.md` and `04_Local_Agent_Design.md` to match.

| # | Decision | Why |
|---|---|---|
| D1 | **The Rootline Agent is the only local API, in both modes.** It runs on `127.0.0.1:47800`. Both the hosted portal and the local portal call it through `agentClient`. The `/api/*` endpoints that 02 placed in `serve.mjs` move to the agent. The Vite dev plugin becomes a thin wrapper that imports `agent/lib`, for development only. | One code path. Tools launch the same way from the hosted URL and from localhost, so there is nothing to keep in sync. |
| D2 | **The local portal is the built bundle served by `server/serve.mjs`** on `localhost:5173` with `strictPort`. It serves static files only. `Rootline.bat` starts the agent first, then `serve.mjs`. | This removes the dev server from production (B2-001) and keeps the URL users already know. |
| D3 | **Portal records live on disk on each PC**, in `<dataRoot>\portal\db.json`, read and written through the agent (`/v1/db`, with ETag and `If-Match`). This amends 04 §1, which said the agent "does not store records". | The hosted and local portals on one PC then show the **same** records (fixes the split store in B2-004 and A5-001). A shared team database (R4) is the next release and is not in scope. |
| D4 | **One config file per Windows user:** `%APPDATA%\Rootline\config.json`, with its schema in `shared/config.schema.json`. Python and Node both validate against it. The agent's pairing data goes in a separate `agent.json`. | Python tools and the agent must agree on the data root and the ports. |
| D5 | **Data root layout:** `{root}\{TOOL}\{YYYY-MM}\{TOOL}_{DEVICE}_{YYYY-MM-DD}_{HH-MM-SS}_UTC+HHMM\`, plus `{root}\sessions_index.json`, `{root}\audit.log`, `{root}\run\` and `{root}\portal\`. | This is the A3/A4 spec from the prompt. |
| D6 | **A session starts when logging or recording starts** (Start, Connect or Record), not when the app opens. Opening a tool without logging creates no session and needs no data root. Starting any session needs one. | The user's rule: "the start of logging". It also lets engineers open a tool just to look. |
| D7 | **Versions:** Python 3.12 (`py -3.12`), Node 22 LTS (≥22.12), Windows 10/11. Chrome, Edge and Firefox are supported. Safari is documented as unsupported for launching. | Pinning (B1-001), and the browser rules in 04 §2. |
| D8 | **The hosted portal is never shared without Cloudflare Access.** Until Phase 8 turns Access on, nobody outside the team gets the URL. | A2-002, B2-004 step 3. |
| D9 | **The project owner sets the RMS certificate re-issue** in motion in Phase 0. Code can't do it. | B5-001 step 4. |

### Tool codes (used in folder and file names)

| Tool folder | Code | Device part of the name |
|---|---|---|
| Bluetooth | `BLE-ATE` | Charger serial, or the MAC address with `-` separators |
| Serial | `SERIAL` | COM port, e.g. `COM7` |
| DLB | `DLB` | COM port or charger serial |
| OCPP (csms) | `OCPP` | Charge-point ID |
| RMS | `RMS` | Charger serial |
| Load_Sim | `LOAD-SIM` | Charger serial, or `NA` |
| Energy Meter | `EMETER` | Port and Modbus address, e.g. `COM5-A1` |
| Calibration | `CAL` | Charger serial |
| Oscilloscope | `SCOPE` | Instrument model and serial |
| EV_Simulator | `EVSIM` | Charger serial, or `NA` |
| EVAC Testing | `EVAC` | Charger serial |
| Thermal_Logger | `THERMAL` | `MW100-<ip with ->` |

---

## 4. Definition of done for the whole release

- Every BLOCKER and MAJOR in `01_Review_Report.md` is closed, or has a written waiver from the owner in `docs/implementation/WAIVERS.md`.
- CI is green on the release tag.
- `03_Fresh_Machine_Acceptance_Test.md` steps 1–14 pass on a clean PC, run by someone other than the author, and the signed results table is committed.
- The hosted URL is behind Cloudflare Access, and the agent release zip is published.
