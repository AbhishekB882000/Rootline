# 02. Code review (Phase 2)

Read-only review of the portal (`src/`, `server/`) and the eight Python tools.

**Scales used:**
- **Severity:** Critical (exploitable, or causes data loss or corruption), High (likely outage, incident or broken core feature soon after launch), Medium (degrades reliability, performance or maintainability), Low (hygiene).
- **Evidence:** Confirmed (seen in the code, path:line cited), Likely (strong signs, depends on runtime), Unverified risk.

Some code-level problems belong to another area and have their full write-up in that area's report. The ones that matter here:
- **Data and persistence (04):** DB-001 to DB-015, including silent save failures and multi-tab overwrites.
- **Security (03):** SEC-001 to SEC-025.
- **Performance (05):** PERF-001 to PERF-011.
- **Duplication (01 §13):** ARCH-007.

## Summary

| ID | Severity | Evidence | Where | Title |
|---|---|---|---|---|
| CODE-008 | High | Confirmed | Load_Sim `can_hold.py:65,82-93` | The 22 kW load switches back on by itself after CAN returns |
| CODE-001 | Medium | Confirmed | `src/app/router.tsx:22-39` | No error boundary; raw error and stack shown |
| CODE-002 | Medium | Likely | `src/app/router.tsx:8-20` | Lazy pages break for open tabs after a redeploy |
| CODE-005 | Medium | Confirmed | OCPP `csms/server.py:407-412` | Web request waits forever on the event loop |
| CODE-009 | Medium | Confirmed | Load_Sim `test_sequencer.py:166-176,214-233` | AC test never confirms set-points, ON or OFF |
| CODE-011 | Medium | Likely | Load_Sim `load_sim.py:289-321,407-430,466-528` | Run ownership checked without a lock |
| CODE-012 | Medium | Likely | Load_Sim `smr_can.py:319-331,500-518` | Bus close races the adapter reopen (handle leak) |
| CODE-013 | Medium | Confirmed | Bluetooth `ble_controller.py:498-508` | OTA reported as success without the charger's confirmation |
| CODE-016 | Medium | Confirmed | Calibration `window.py:818-850`, `engine.py:349-365` | "Restore originals" has no identity or range check |
| CODE-017 | Medium | Confirmed | Calibration `window.py:777-783` | Calibration allowed against an unverified meter map |
| CODE-018 | Medium | Confirmed | DLB `command_scheduler.py:35-41,152-163` | Periodic command interval has no minimum; NaN/Infinity accepted |
| CODE-019 | Medium | Confirmed | RMS `power.py:87-92,131-133` | Power-plan restore can lose the original settings |
| CODE-003 | Low | Confirmed | `src/services/tasksService.ts:257-268` | More than 24 h can be logged on one day |
| CODE-004 | Low | Confirmed | `src/services/tasksService.ts:247-253` | Reopen always records "from done" |
| CODE-006 | Low | Confirmed / Likely | OCPP `tracing.py`, `messages.py`, `charge_point.py`, `state.py` | Coarse handling of malformed charger input |
| CODE-007 | Low | Confirmed | OCPP `examples/simulated_charger.py:306` | Simulator defaults to the wrong port |
| CODE-010 | Low | Confirmed | Load_Sim `simple_discharge.py:29,61-91` | Unguarded hardware script ships with the tool |
| CODE-014 | Low | Confirmed | Bluetooth `config.py:94-98` | OTA resends packets by default |
| CODE-015 | Low | Confirmed | Bluetooth `main_window.py:700-724` | Closing the window aborts an update without asking |
| CODE-020 | Low | Confirmed | RMS `mqtt_session.py:420-469` | Endless MQTTX restart loop, no backoff |
| CODE-021 | Low | Confirmed / Likely | DLB `serial_manager.py:131`, `logger.py:61-68,107-124` | Background thread failures are silent |
| CODE-022 | Low | Confirmed | RMS `app.py:63-67,336-338`, `packet_decoder.py:25-43` | Request size, recursion and error-text hygiene |
| CODE-023 | Low | Confirmed | DLB `app.py:88`, `settings_manager.py:109-113` | Absolute log folder recreated on another PC |
| CODE-024 | Low | Confirmed / Likely | RMS `dialogs.py:31-58` | Tk dialogs created on worker threads |
| CODE-025 | Low | Confirmed / Likely | several | Smaller tool issues (listed below) |

## Portal

### CODE-001: No error boundary; users see the raw error and stack

- **Where:** `src/app/router.tsx:22-39`, the `createBrowserRouter` routes. No route has an `errorElement`, and there is no React error boundary anywhere in `src/` (searched).
- **Issue:** Any render error, or a failed lazy import, falls through to React Router's default error element. In production that prints the error message and the stack (`node_modules/react-router/dist/production/lib/hooks.js:624-631`).
- **Why it matters:** One bad record or one failed chunk replaces the whole app with an unstyled developer error page. Nobody is told; see MON-001.
- **Impact:** Lost work context, a confusing support burden, and minor information disclosure.
- **Recommended fix:**
  - A root `errorElement` with a friendly "Reload / Go to dashboard" screen;
  - per-module boundaries so one broken page doesn't take down the shell;
  - error reporting from the boundary (MON-001).
- **Severity:** Medium. **Evidence:** Confirmed.

### CODE-002: Lazy-loaded pages break for open tabs after a redeploy

- **Where:** `src/app/router.tsx:8-20` loads all 11 module pages with `lazy(() => import(...))`. There is no `vite:preloadError` handling anywhere (searched).
- **Issue:** Builds produce content-hashed chunk names. After a new version is deployed, a tab that is still open asks for the old chunk names, gets a 404, and the import rejects. That lands in CODE-001's error page.
- **Why it matters:** This happens to every user who has the portal open during a deployment.
- **Impact:** The "Unexpected Application Error" page right after every release.
- **Recommended fix:**
  - Handle `window.addEventListener('vite:preloadError', …)` by reloading once.
  - Keep the previous release's assets for a while.
  - Serve `index.html` with `Cache-Control: no-cache` and the hashed assets as immutable (06).
- **Severity:** Medium. **Evidence:** Likely. It depends on the hosting setup, which doesn't exist yet.

### CODE-003: More than 24 h can be logged on one day

- **Where:** `src/services/tasksService.ts:257-268`, `tasksService.logTime`.
- **Issue:** Only the single entry is checked (`0 < hours <= 24`). Hours are then **added** to today's existing entry, so 20 h + 20 h gives 40 h for one day.
- **Impact:** The planned-vs-unplanned hours on the dashboard (`weekSummary`, `:123-136`) can be inflated.
- **Recommended fix:** Validate the day's total (≤ 24 h) after adding.
- **Severity:** Low. **Evidence:** Confirmed.

### CODE-004: Reopen always records "from done"

- **Where:** `src/services/tasksService.ts:247-253`, `tasksService.reopen`.
- **Issue:** The activity event is hardcoded `from: 'done'`, and the method doesn't check that the task is done.
- **Impact:** A wrong timeline entry if the method is called on a task that isn't done. Today the UI only offers Reopen on done tasks; that was not verified for every path.
- **Recommended fix:** Reject when `status !== 'done'`, or record the real previous status.
- **Severity:** Low. **Evidence:** Confirmed.

### Front-end and back-end contract (portal)

The only server contract is `POST /api/tools/launch`. The client sends `{launcher, location}` (`src/services/toolsService.ts:138-142`), and the server reads the same fields (`server/toolLauncher.ts:124-136`). Success returns `{path, pid}` and every error returns `{error}` (`:63-68`). The client handles both, plus a non-JSON 404 when no portal server is running (`toolsService.ts:143-147`).

**No mismatch was found.** The two copies of the response type are noted under ARCH-007. Data access everywhere else is in-process (`src/services/*` over the in-memory store), so there is no network contract to drift yet. Once a backend exists (ARCH-001), shared request and response types should live in one place.

### Logic that was checked and is sound

- **Issue lifecycle:** status changes are limited to the allowed transitions (`src/services/issuesService.ts:20-28,98-110`).
- **Validation plans:** signed-off and archived plans are locked against edits (`validationService.ts:176-178`, used at `:515,523,531,541`).
- **Task rules:**
  - the "one active task" rule is enforced in the service (`tasksService.ts:175-192`);
  - pausing requires a resume note (`:195-204`);
  - blocking requires a reason (`:206-221`).
- **Excel import:** it previews first and never deletes (`validationExcelService.ts:108-170,179-307`).
- **Markdown:** knowledge Markdown is rendered as React nodes, never as HTML strings (`src/components/ui/Markdown.tsx:3`).

## OCPP test CSMS

### CODE-005: A web request can wait forever on the CSMS event loop

- **Where:** `OCPP/csms/server.py:407-412`, which calls `future.result()` with no timeout from a Flask request thread. The command first waits for `_call_lock` (`csms/stations.py:62`), then for up to `response_timeout`, which can be set as high as 600 s (`csms/state.py:96`).
- **Issue:** If the loop is stalled (see SEC-007) or busy, every request thread blocks. The Werkzeug dev server starts one thread per request, so repeated clicks pile up threads.
- **Impact:** The operator screen hangs and threads accumulate.
- **Recommended fix:**
  - Use `future.result(timeout=…)` and return a 503 or 504;
  - reject a second command to the same charger while one is in flight;
  - or move to an async web framework.
- **Severity:** Medium. **Evidence:** Confirmed.

### CODE-006: Coarse handling of malformed charger input

- **Where:**
  - `OCPP/csms/tracing.py:52-55` and `ocpp/messages.py:168-173` catch only `ValueError`. Deeply nested JSON raises `RecursionError`, which drops the connection as a "CSMS error" with a traceback (`csms/server.py:392-394`).
  - `ocpp/charge_point.py:204-210`: a frame that doesn't parse is logged and gets **no** CALLERROR reply.
  - `csms/state.py:326`: `frames(limit=0)` returns every frame, because `newer[-0:]` is the whole list.
  - `csms/stations.py:62-71`: a command whose connection closes waits for the full timeout.
- **Impact:**
  - Noisy disconnects.
  - Chargers may retry forever.
  - Slow operator feedback.
  - `limit=0` returns large responses.
- **Recommended fix:**
  - Catch `RecursionError` too, or limit the nesting depth;
  - send a FormatViolation CALLERROR when the message ID can be read;
  - require `limit >= 1`;
  - end waiting commands when their connection closes.
- **Severity:** Low. **Evidence:** Confirmed (the RecursionError path is Likely).

### CODE-007: The simulator points at the wrong port

- **Where:** `OCPP/examples/simulated_charger.py:306` defaults to `ws://127.0.0.1:9000`. The CSMS listens on 9091 (`csms/state.py:45`, `csms/server.py:28`), and `OCPP/README.md:83` gives the command without `--url`.
- **Impact:** The documented smoke test fails to connect.
- **Recommended fix:** Default to 9091, or put `--url` in the README.
- **Severity:** Low. **Evidence:** Confirmed.

## Load_Sim (hardware safety)

### CODE-008: The 22 kW load switches back on by itself when CAN returns

- **Where:**
  - `Load_Sim/can_hold.py:65` sets `auto_resume = True`, and `:82-93` resumes automatically once the module has answered for `STABLE_S`;
  - `CanHold` is used by the automatic load (`auto_load.py:223`) and the AC test (`test_sequencer.py:99`);
  - the resume sends "load mode, cut-off, current, then ON" (`can_hold.py:109`).
- **Issue:** After a CAN cable or adapter is reconnected mid-run, the run re-energises the load module with no operator action. The note says so, but it is the default.
- **Why it matters:** Someone re-wiring the bench during a "hold" can be exposed to an energised load.
- **Impact:** A personal-safety and equipment risk on the test bench.
- **Recommended fix:**
  - Make `auto_resume` default to `False` and require "Resume now";
  - or end the run after a hold timeout;
  - show a prominent warning while a run is on hold.
- **Severity:** High. **Evidence:** Confirmed.

### CODE-009: The AC test never confirms set-points, ON or OFF

- **Where:** `Load_Sim/test_sequencer.py:214-233` sends set-points without checking the module's confirmation. In the `finally` block (`:166-176`), OFF is queued behind pending set-points with a fixed 0.3 s sleep.
- **Compare:** the automatic load confirms each value (`auto_load.py:442-502`, `_send_current` and `_safe_off`).
- **Issue:** The test can't tell whether the module really applied a step or really switched off.
- **Impact:** The test log can record a step that never happened. The module may stay on after the test ends.
- **Recommended fix:** Reuse the AutoLoad confirmation helpers and an immediate `off_now()`.
- **Severity:** Medium (a safety-relevant correctness issue). **Evidence:** Confirmed.

### CODE-010: An unguarded hardware script ships in the tool folder

- **Where:** `Load_Sim/simple_discharge.py:29,61-91` uses broadcast CAN writes with no limits and no confirmation, and re-sends ON every 0.6 s.
- **Impact:** Anyone who runs it drives every module on the bus.
- **Recommended fix:** Move it out of the shipped folder, or add limits, unicast addressing and a confirmation.
- **Severity:** Low. **Evidence:** Confirmed.

### CODE-011: Run ownership is checked without a lock

- **Where:**
  - `Load_Sim/load_sim.py:289-321` (`test_start`), `:407-430` (`auto_start`) and `:466-528` (`ev_start`) check `_owner()` and then start;
  - the RLock is held only in `connect` (`:108,142-147`);
  - pywebview runs bridge calls concurrently.
- **Issue:** A check-then-act race.
- **Impact:** Two runs can drive the module at once, and the overwritten run can't be stopped from the UI.
- **Recommended fix:** Hold one lock across the check and the start.
- **Severity:** Medium. **Evidence:** Likely. It needs two near-simultaneous clicks or calls.

### CODE-012: Bus close races the adapter reopen (handle leak)

- **Where:** `Load_Sim/smr_can.py:319-321`: `close()` joins the receive thread for only 2 s, then clears the bus (`:327-331`). The receive thread's `_reopen` (`:500-518`) can install a new bus afterwards.
- **Impact:**
  - A leaked CAN handle; the adapter stays busy until the process exits.
  - `connected` stays true with no keep-alive.
- **Recommended fix:** Swap the bus under a lock, and have `_reopen` exit once `_stop` is set.
- **Severity:** Medium. **Evidence:** Likely.

## Bluetooth and Calibration (writes to chargers)

### CODE-013: OTA reported as successful without the charger's confirmation

- **Where:**
  - `Bluetooth/ble_ate/ble_controller.py:498-508` emits `update_finished(True)` even when `confirmed=False`;
  - `update_dialog.py:294-301` then shows DONE;
  - the version read afterwards is only displayed (`main_window.py:364-371,435-448`);
  - a link drop after VERIFY counts as accepted (`session.py:254-279`).
- **Impact:** An engineer can record a successful update that never happened.
- **Recommended fix:**
  - Three outcomes: confirmed, unconfirmed and failed;
  - ask for the expected version and compare it after the reboot.
- **Severity:** Medium. **Evidence:** Confirmed.

### CODE-014: OTA resends packets by default, against its own documented risk

- **Where:** `Bluetooth/ble_ate/config.py:94-98` sets `OTA_PACKET_RETRIES=3`, used at `ble_controller.py:113` and `main_window.py:381`. A resend after a lost ACK stores the block twice (`session.py:198-205`, ending in EE EE).
- **Recommended fix:** Default to 0, as Brownout already does (`config.py:147`).
- **Severity:** Low. **Evidence:** Confirmed.

### CODE-015: Closing the main window aborts an update without asking

- **Where:** `Bluetooth/ble_ate/main_window.py:700-724` asks only during a brownout. Shutdown cancels the update (`ble_controller.py:649-650`).
- **Recommended fix:** Also confirm while Software Update is running.
- **Severity:** Low. **Evidence:** Confirmed.

### CODE-016: "Restore originals" has no charger-identity or range check

- **Where:**
  - `Calibration/calibration/ui/window.py:818-850` checks only that the session mode (HW or SIM) matches;
  - `engine.py:349-365` (`restore_job`) skips the gain minimum, maximum and max-from-default checks that `next_gain` applies (`engine.py:116-141`).
- **Issue:** Restoring a session recorded on charger A while connected to charger B writes A's gains to B.
- **Impact:** A silent miscalibration of another unit.
- **Recommended fix:**
  - Compare the session's charger serial with the live charger, and ask before a mismatch;
  - validate every gain before writing it.
- **Severity:** Medium. **Evidence:** Confirmed.

### CODE-017: Calibration is allowed against an unverified meter map

- **Where:**
  - `Calibration/calibration_settings.json:3,5` selects `selec/EM4M-3P-C-100A` with `allow_unverified` on;
  - that map is marked unverified (`Energy Meter/energy_meter/config/manufacturers/selec/EM4M-3P-C-100A.json:7`);
  - the start confirmation (`window.py:777-783`) doesn't mention it.
- **Impact:** Gains computed from an unconfirmed reference. The session record doesn't show it.
- **Recommended fix:** Block it, or require an explicit acknowledgement that is stored in the session and the report.
- **Severity:** Medium. **Evidence:** Confirmed.

## DLB and RMS

### CODE-018: Periodic command interval has no minimum, and NaN or Infinity is accepted

- **Where:** `DLB/command_scheduler.py:35-41,54,152-163` rejects only `interval < 0`. Each fire starts a new `threading.Timer`.
- **Impact:**
  - A tiny interval saturates the CPU and floods the load-balancing bus.
  - NaN or Infinity (Python's JSON parser accepts both) kills the timer thread while the command still shows as periodic.
- **Recommended fix:** Require a finite interval of at least 0.1 s, plus a maximum data length.
- **Severity:** Medium. **Evidence:** Confirmed (the NaN parsing is Likely).

### CODE-019: The power-plan restore can lose the original settings

- **Where:**
  - `RMS/power.py:87-92`: `_write_plan` ignores the `powercfg` return codes;
  - `:131-133`: `_restore_plan` deletes the state file even when the restore failed.
- **Impact:** The engineer's PC can be left never sleeping, with lid-close disabled, and the original values gone.
- **Observation:** `RMS/power_restore.json` currently holds all zeros. It was not determined whether a session is active, those are the real originals, or an earlier restore was lost.
- **Recommended fix:** Check the return codes, and delete the state file only after a successful restore.
- **Severity:** Medium. **Evidence:** Confirmed code; impact Unverified.

### CODE-020: Endless MQTTX restart loop with no backoff

- **Where:** `RMS/mqtt_session.py:420-469` restarts every 8 s with no limit.
- **Impact:** A revoked certificate (see SEC-014) means a new Node process every 8 s, forever.
- **Recommended fix:** Exponential backoff with a cap, and stop after N authentication failures.
- **Severity:** Low. **Evidence:** Confirmed.

### CODE-021: Background thread failures are silent

- **Where:**
  - `DLB/serial_manager.py:131` catches only four exception types; anything else kills the thread without an error event and leaves the port open;
  - `DLB/logger.py:61-68,107-124`: if `stop()` times out, the old writer thread can close the new log file.
- **Impact:** Capture or logging stops without anyone noticing. A test-evidence gap.
- **Recommended fix:** A top-level `except Exception` that reports through `on_error` and closes the port; one writer per file with an identity check.
- **Severity:** Low. **Evidence:** Confirmed (the logger race is Likely).

### CODE-022: Request size, recursion and error-text hygiene

- **Where:**
  - `RMS/app.py:63-67`: no `MAX_CONTENT_LENGTH`;
  - `RMS/decoder/packet_decoder.py:25-43,158-163`: an uncaught `RecursionError` on deeply nested payloads;
  - `RMS/app.py:336-338` and `DLB/app.py:121-122`: exception text returned to the client;
  - `RMS/static/js/log.js:95-96`: the blob URL is revoked straight after the click, which can cancel the download.
- **Recommended fix:** A body size limit, catching recursion errors, generic error messages, and revoking the URL after a delay.
- **Severity:** Low. **Evidence:** Confirmed.

### CODE-023: An absolute log folder is recreated on another PC

- **Where:** `DLB/app.py:88` sends the resolved absolute path, and `static/js/app.js:192-219` posts it back. `settings_manager.py:109-113` then creates that path on another PC instead of falling back.
- **Why it matters:** It breaks the project rule that nothing may depend on one PC (CLAUDE.md conventions).
- **Recommended fix:** Store the folder relative to the tool when it is inside the tool folder, and fall back when the saved path doesn't exist.
- **Severity:** Low. **Evidence:** Confirmed.

### CODE-024: Tk dialogs are created on worker threads

- **Where:** `RMS/dialogs.py:31-58`: Tk runs on a worker thread, and a timed-out dialog keeps the dialog lock and stays open on the host.
- **Impact:** The file dialogs stop working until the tool restarts.
- **Recommended fix:** Use one dedicated UI thread for dialogs, or a browser-side file picker (needed anyway once the tool isn't on the same PC).
- **Severity:** Low. **Evidence:** Confirmed code; effect Likely.

### CODE-025: Smaller tool issues

All Low.

| Tool | Location | Issue | Evidence |
|---|---|---|---|
| Bluetooth | `config.py:31-32` | The shutdown timeout (8 s) is shorter than the disconnect timeout (10 s) | Confirmed |
| Bluetooth | `main_window.py:375-389` vs `:316-323` | Software Update ignores a busy Command Function window | Confirmed |
| Energy Meter | `energy_meter/app.py:163-172`, `diagnostics/register_order.py:198-199` | "Apply" checks the new map only after writing it, and keeps a single `.bak` | Confirmed |
| Energy Meter | `services/meter_service.py:137-142,231-257` | `stop()` racing `_recover` can leave a reopened port open | Likely |
| Load_Sim | `usbcan_analyzer.py:91-109,125-149` | Serial port leaks if init fails; statistics updated from two threads without a lock | Confirmed |
| Load_Sim | `ev_sim_test.py:24`, `ev_sim.py:594-597` | Test and dry-run temp folders under `%TEMP%` are never removed | Confirmed in code (not checked on disk after this audit's run) |

## Duplication and maintainability

See **ARCH-007** (01 §13). Briefly:
- three BLE request engines, seven JSON writers and three PDF helper sets;
- duplicated local-only gates;
- eight copies of the venv bootstrapper;
- two copies of the launch response type.

On the plus side:
- The portal is consistent: one service per entity, every mutation goes through `recordActivity()`, strict TypeScript, and lint and type-check are clean.
- The tools are well structured and have meaningful tests (08).
