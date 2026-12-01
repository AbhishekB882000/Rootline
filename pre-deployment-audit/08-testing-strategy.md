# 08. Testing (Phase 8)

## Current state

### What exists

| Component | Tests | Framework |
|---|---|---|
| **Portal** (`src/`, `server/`) | **None.** No test runner in `package.json:6-13` and no test files. The only automated check is `npm run check:data` (fixture link integrity, `scripts/check-fixtures.ts`) | — |
| OCPP | 13 test modules (library, CSMS, tunnel, examples, schemas) | pytest |
| RMS | `test_app.py`, `test_automation.py`, `test_decoder.py`, `test_session.py` (with a fake MQTTX) | pytest |
| DLB | `test_decoder.py`, `test_session.py`, `test_web.py` | unittest |
| Serial | `test_decode.py`, `test_messages.py`, `test_report.py` | unittest |
| Energy Meter | `test_configs.py`, `test_protocol_and_decoder.py`, `test_register_order.py`, `test_service_simulated.py` | unittest |
| Calibration | `test_engine.py`, `test_session_and_window.py` (simulated charger and meter) | unittest |
| Bluetooth | 6 modules: registry, codec, service, All Command Test, window, no-ack session | unittest |
| Load_Sim | `load_sim_test.py` and `ev_sim_test.py`: scripts with their own `check()`, not discoverable by unittest or pytest | scripts |

### What ran in this audit, and the actual results

Allowed under ground rule 3. Every run used `-B` and `PYTHONDONTWRITEBYTECODE=1` (plus `-p no:cacheprovider` for pytest). A before/after file snapshot showed **0 files changed** in the project.

| Run | Command (from the tool folder, with its `.venv`) | Result |
|---|---|---|
| Portal lint | `npm run lint` | exit 0, no findings |
| Portal type-check | `tsc -p tsconfig.app.json` and `tsc -p tsconfig.node.json` (`--noEmit`; build info in a scratch folder) | exit 0 / exit 0 |
| Portal build | `vite build --configLoader runner --outDir <scratch>` | exit 0; warning: the exceljs chunk (929 kB, lazy) is over 500 kB |
| Portal data check | `npm run check:data` | "All fixture references resolve." |
| OCPP (unit subset) | `pytest tests/test_exceptions.py tests/test_routing.py tests/test_messages.py tests/test_schema_coverage.py tests/test_charge_point.py tests/v16 tests/v201` | **214 passed** in 1.57 s |
| Serial | `python -m unittest discover -s tests -t .` | **Ran 58 tests, OK** |
| RMS | `pytest -q tests` | **257 passed** in 16.74 s |
| DLB | `python -m unittest discover -s tests -t .` | **Ran 80 tests, OK** |
| Energy Meter | `python -m unittest discover -s tests` | **Ran 58 tests, OK** |
| Calibration | `python -m unittest discover -s tests` | **Ran 36 tests, OK** |
| Bluetooth | `unittest … -p test_no_ack_session.py` | **Ran 15 tests, OK** |
| Bluetooth | `unittest … -p "test_command_function_*.py"`, filtered to the codec, registry, service, All Command Test and the window classes Layout, Controls, RawFrame and Confirmations | **Ran 101 tests, OK** |
| Load_Sim | `python load_sim_test.py` | **ALL PASSED** (57 s) |
| Load_Sim | `python ev_sim_test.py` | **ALL PASSED** (160 s); leaves its temp folders in `%TEMP%` (CODE-025) |

### Second run, 2026-11-25, after the owner's approval

The owner approved:
- the tests that start local servers or the BLE stack;
- installing `pip-audit` and `coverage`.

**How it was run:**
- The tools were installed in a scratch environment outside the project, not into the tool venvs. Coverage was loaded with `PYTHONPATH`, and its data files were written to the scratch folder. The tools' environments are unchanged.
- Every suite ran under `coverage run`, with the same no-write flags as before.
- A before/after snapshot of `Test_Automation` (excluding `.venv`) showed **0 files changed**.
- All eight venvs are Python 3.12.10.

| Suite (full) | Result | Line coverage | Coverage scope |
|---|---|---|---|
| OCPP, including `tests/csms/test_csms.py`, `test_csms_tunnel.py` and `test_examples.py` | **380 passed** | **97 %** | `ocpp`, `csms` |
| RMS | **257 passed** | **89 %** | all modules except tests |
| DLB | **Ran 80 tests, OK** | **61 %** | all modules except tests |
| Serial | **Ran 58 tests, OK** | **43 %** | `serial_dbg` |
| Energy Meter | **Ran 58 tests, OK** | **87 %** | `energy_meter` |
| Calibration | **Ran 36 tests, OK** | **90 %** | `calibration` |
| Bluetooth, including the 2 `MainWindowButton` tests | **Ran 118 tests, OK** | **66 %** | `ble_ate` |
| Load_Sim (two scripts, first run above) | ALL PASSED | **not measurable**: the scripts end with `os._exit`, which skips coverage's save | — |
| Portal | no tests | 0 % | — |

**About the earlier coverage figure:** the OCPP unit subset showed 80 % total, because the CSMS had 0 % without its server tests. With the full suite it is 97 %.

**Lowest-covered areas** (where TEST-004 applies most):
- Serial (43 %): the Qt link and replay code;
- DLB (61 %): the PyQt GUI and terminal monitor are not used by the web app, and pull the figure down;
- Bluetooth (66 %): `ble_controller`, brownout and the commands store.

All tests now pass. No suite was left unrun.

## Findings

### TEST-001: The portal has no automated tests

- **Where:**
  - no test runner or test files (`package.json:6-13`);
  - the core business rules live in plain, easily tested service functions:
    - issue transitions (`src/services/issuesService.ts:20-28,98-110`);
    - the one-active-task rule and resume notes (`tasksService.ts:175-204`);
    - sign-off rules (`validationService.ts:590-609`);
    - Excel import diff and apply (`validationExcelService.ts:108-307`);
    - backup and import (`dataService.ts`);
    - persistence (`db.ts`).
- **Impact:** None of the data-loss and data-integrity behaviours in 04 is guarded. Any refactor or the backend migration can break the traceability chain unnoticed.
- **Recommended fix:**
  - Add Vitest, which fits Vite.
  - Write unit tests for every service rule and for `db.ts` load, persist and import.
  - Add component tests for the key dialogs (React Testing Library).
  - Run them in CI (DEP-002).
- **Severity:** High. **Evidence:** Confirmed.

### TEST-002: No end-to-end, cross-browser or storage-failure tests

- **Where:** No Playwright or Cypress setup. Nothing simulates a full storage quota (DB-001), two tabs (DB-002), a corrupt stored value (DB-003), an import of a malformed backup (DB-004), a redeploy with stale chunks (CODE-002) or a deep-link refresh on the static host (DEP-003).
- **Impact:** The highest-impact failures in this audit are exactly the ones no test exercises.
- **Recommended fix:** Playwright end-to-end tests on Chromium, Firefox and WebKit (Safari), covering the workflows below plus the storage-failure cases.
- **Severity:** Medium. **Evidence:** Confirmed.

### TEST-003: Tool test suites are not automated, and some depend on the environment

- **Where:**
  - no CI (DEP-002);
  - DLB tests depend on the working directory (`from tests.helpers`) and enumerate real COM ports or try `COM250` (review pass: `DLB/tests/test_session.py:161-164`, `test_web.py:69-70`);
  - Bluetooth `MainWindowButton` starts the real BLE stack and reads paths outside the project;
  - the OCPP server tests start local servers;
  - Load_Sim's tests are standalone scripts and leave temp folders behind (`ev_sim_test.py:24`; `ev_sim.py:594-597`).
- **Impact:** Suites that pass here may fail or have side effects on a CI runner or another engineer's PC. Nobody runs them automatically.
- **Recommended fix:**
  - Run every suite in a Windows CI job.
  - Make the hardware-touching tests opt-in (a marker or environment flag).
  - Convert the Load_Sim scripts to unittest or pytest.
  - Point all writes at temp folders, and clean them up.
- **Severity:** Medium. **Evidence:** Confirmed.

### TEST-004: Coverage gaps in the tools; coverage not measured

Missing tests, from the review passes:
- **OCPP:** abuse cases (the huge multiplier from SEC-007, response floods from SEC-008, memory and disk caps, connection floods), the `/api/public` endpoint, Host handling behind a proxy or over IPv6, and a `free_port` race in `tests/test_examples.py:18-21`.
- **RMS:** `/ws/logs` streaming, `main()` port probing.
- **DLB:** the Socket.IO origin check, `serial_for_url` URL schemes (SEC-016).
- **Serial:** `link.py`, `replay_player.py`, `settings.py`, `write_pdf`.
- **Bluetooth:** `ble_controller.py`, the brownout runner and report, the commands store, parser, runner and sheet import, firmware loading.
- **Energy Meter:** the pywebview bridge and the UI.
- **Load_Sim:** `logfile.py` and `usbcan_analyzer.py`.
- **Coverage:** now measured for every tool except Load_Sim (see the second run above). It ranges from 43 % (Serial) to 97 % (OCPP). The portal has none.

**Recommended fix:** Add the abuse and failure tests above, starting with those tied to High and Critical findings. Track coverage in CI with a floor, rather than a target, per tool. Make the Load_Sim scripts exit normally so their coverage can be measured.

**Severity:** Medium. **Evidence:** Confirmed.

## Gaps by test type

| Type | Portal | Tools | Needed |
|---|---|---|---|
| Unit | none | good in most tools | services, `db.ts`, the launcher handler |
| Integration | none | partial (Calibration window with simulated devices; RMS with fake MQTTX) | API + database once the backend exists |
| API | the launcher endpoint is untested | OCPP and RMS web APIs have client tests; DLB partly | the backend API contract; launcher allow/deny cases |
| End-to-end | none | none | Playwright workflows (below) |
| Authentication | n/a (none exists) | n/a | SSO login, expiry, logout, and reject-without-session tests on every API route |
| Authorization and IDOR | n/a | n/a | role matrix tests; tests that user A gets 403/404 on team B's records for every ID route (03 IDOR table) |
| Security | none | partial (local-only gates in RMS and DLB tests; OCPP path-traversal guard in `tests/test_messages.py:193`) | secret scanning, dependency scanning, CSP/header checks, launcher abuse, OCPP abuse |
| Database | none | none | migrations up and down, constraint tests, concurrency (optimistic locking), backup and restore drill |
| Regression | `check:data` only | the suites themselves | run every suite on every change in CI |
| Cross-browser | none | n/a | Chromium, Firefox, WebKit (Playwright) |
| Performance | none | none | large-store benchmarks (10k–50k records): save time, start-up time, dashboard render |
| Load | none | none | API load test (k6 or Locust) for the 25 / 50 / 100 user levels in 05; CSMS charger-swarm test before any shared use |
| Stress | none | none | quota exhaustion; OCPP floods and huge frames; long Brownout and Load_Sim runs |
| Failure recovery | none | partial (Calibration link drop and meter loss; Load_Sim CAN loss) | storage corruption, a failed import, a backend outage while the UI is open, a restore from backup, a crash mid-calibration |

## Critical workflows and test scenarios

**MUST** marks the workflows that must pass before production approval of the portal, or of any hosted component. "**MUST for the tool release**" marks bench-tool workflows that must pass before a new tool package is given to other engineers.

### W1. Data persistence and recovery — MUST

| Kind | Scenarios |
|---|---|
| Positive | Create, edit and link records; reload; everything is present. Export a backup, erase, import; record counts and links are identical |
| Negative | Storage quota reached: the user is warned and nothing is silently lost (DB-001). Import a non-JSON or non-Rootline file: rejected, current data untouched |
| Boundary | A store just under and just over the quota; 10k / 50k records; an empty store; an import with optional fields missing |
| Malicious or unexpected | Two tabs editing different records: no lost update (DB-002). A corrupted stored value: quarantined, recovery screen, not overwritten (DB-003). A backup with a record missing `links`, or a huge string field: rejected cleanly, app still starts (DB-004) |

### W2. Authentication and authorization (once the backend exists) — MUST

| Kind | Scenarios |
|---|---|
| Positive | SSO login; the actor on records equals the logged-in user; a lead can sign off |
| Negative | An expired session gets 401 and redirects; a viewer can't edit; an engineer can't sign off or delete a signed-off plan |
| Boundary | The token expires during a long Excel import; the user's role is removed while logged in |
| Malicious or unexpected | IDOR: user A requests, changes or deletes team B's issue, plan or execution IDs and gets 403/404 (03). The actor field in a request body is ignored. Replayed or forged tokens are rejected |

### W3. Issue lifecycle — MUST

| Kind | Scenarios |
|---|---|
| Positive | new → investigating → fix_pending → fix_available → verifying → closed. Closing prompts for a knowledge entry. Reopen works. Activity is recorded at each step |
| Negative | Every transition not in `ISSUE_TRANSITIONS` is rejected (`issuesService.ts:20-28`) |
| Boundary | Closing an issue that has no linked records; reopening a closed issue several times |
| Malicious or unexpected | Very long titles or descriptions, emoji or RTL text; Markdown with HTML or script in knowledge entries renders as text (`Markdown.tsx`) |

### W4. Validation traceability chain — MUST

| Kind | Scenarios |
|---|---|
| Positive | Failed execution → linked issue → fix version → retest pass → regression run → plan signed off → root-cause analysis saved to the knowledge base. Every link is visible from both sides |
| Negative | Signing off with fails or unrun cases and no note is rejected (`validationService.ts:594-595`). Editing anything inside a signed-off plan is rejected (`:176-178`) |
| Boundary | A plan with 0 cases; 1,000+ cases; executions on firmware "TBD" |
| Malicious or unexpected | Deleting a signed-off plan requires an elevated role and is recoverable (DB-008). Deleting the highest-numbered case and re-importing an old export doesn't overwrite the new case (DB-016) |

### W5. Excel import and export round trip — MUST

| Kind | Scenarios |
|---|---|
| Positive | Export a plan, edit in Excel, import: the preview matches the changes, nothing is deleted, the results become runs |
| Negative | A workbook with missing sheets or columns gives readable problems, and nothing is applied |
| Boundary | 300+ cases; empty rows; duplicate case IDs; dates in other formats |
| Malicious or unexpected | A zip bomb or a very large file doesn't freeze the tab indefinitely (add a size limit); formulas in cells are imported as text; a non-xlsx file renamed to .xlsx |

### W6. Task flow (the morning questions) — MUST

| Kind | Scenarios |
|---|---|
| Positive | Start → pause with a resume note → resume; block with a reason and waiting-on → unblock; the dashboard's "Resume" and "Waiting on others" lists are correct |
| Negative | Starting a second task while one is active is rejected; pausing without a note is rejected; blocking without a reason is rejected |
| Boundary | Logging 24 h, and a day's total going over 24 h (CODE-003); due "today" around midnight and across time zones |
| Malicious or unexpected | Two tabs starting different tasks (DB-002) |

### W7. Deployment smoke — MUST

| Kind | Scenarios |
|---|---|
| Positive | Open `/`, every module and a deep link such as `/issues/<id>`; refresh on a deep link works (DEP-003) |
| Negative | `POST /api/tools/launch` on the hosted site returns 404 (the launcher isn't there) (SEC-001). Dev-server paths (`/@fs/…`, `/__open-in-editor`) don't exist |
| Boundary | A redeploy while a tab is open: the next navigation reloads cleanly (CODE-002) |
| Malicious or unexpected | The security headers and CSP are present (SEC-005). Project files such as `/Test_Automation/...` and `/package.json` are not served |

### W8. Tool launch, local edition only — MUST if the local launcher is kept

| Kind | Scenarios |
|---|---|
| Positive | Launching each built-in tool from the portal starts its `.bat` |
| Negative | A request without the session token, from another origin, without an Origin header, with a non-JSON body, or for a non-registered launcher is rejected |
| Boundary | A tool folder with spaces, `&` or parentheses in its name; a missing launcher gives a generic error with no path disclosed (SEC-004) |
| Malicious or unexpected | An absolute path to `Package.bat` or `.venv\Scripts\python.exe` is rejected; 100 rapid requests are rate-limited (SEC-001) |

### W9. OCPP CSMS — MUST if the CSMS is ever exposed beyond the test LAN

| Kind | Scenarios |
|---|---|
| Positive | Boot, heartbeat, a transaction and meter values over 1.6 and 2.0.1; operator commands round-trip |
| Negative | A wrong Basic password is refused; an unknown ID is refused; a second connection with a live ID doesn't take over (SEC-006) |
| Boundary | The 256th and 257th station; a 1 MiB frame; a 5000-frame history |
| Malicious or unexpected | `multiplier` of 10⁹ or above 308 is clamped and the CSMS stays responsive (SEC-007); a CALLRESULT flood is bounded (SEC-008); deeply nested JSON gets a CALLERROR (CODE-006); silent connections time out (SEC-011) |

### W10. Calibration — MUST for the tool release

| Kind | Scenarios |
|---|---|
| Positive | A simulated three-phase and single-phase calibration reaches PASS; restore originals; factory defaults; reports written |
| Negative | The session can't be saved, so the run is aborted before any write (DB-014); a read-back mismatch aborts and is recorded (DB-013); an unverified meter map needs an explicit acknowledgement (CODE-017) |
| Boundary | Accuracy 0.2 %; the minimum reference values; the max step and max total limits |
| Malicious or unexpected | Restoring charger A's session while connected to charger B is refused or confirmed (CODE-016); Stop pressed mid-write; BLE drop mid-write |

### W11. Load_Sim safety — MUST for the tool release

| Kind | Scenarios |
|---|---|
| Positive | Automatic load follows rated current; OFF is confirmed at the end |
| Negative | CAN lost mid-run: the module goes OFF and doesn't come back on without the operator (CODE-008); the AC test confirms each step and OFF (CODE-009) |
| Boundary | The rated-current cut-off; a minimum interval; a 3 GB log cap and the 1 GB free-space guard |
| Malicious or unexpected | Two "start" calls at the same time give exactly one run (CODE-011); an adapter unplugged during close leaves no leaked handle (CODE-012) |

### W12. Firmware update over BLE — MUST for the tool release

| Kind | Scenarios |
|---|---|
| Positive | Update to a known image; the version read after reboot equals the expected version |
| Negative | An unconfirmed update is reported as "unconfirmed", not DONE (CODE-013); a wrong-model image is refused (SEC-020) |
| Boundary | A 0-byte file, a maximum-size image, a lost ACK with resends off (CODE-014) |
| Malicious or unexpected | Closing the window mid-update asks first (CODE-015); BLE drop at every protocol stage |
