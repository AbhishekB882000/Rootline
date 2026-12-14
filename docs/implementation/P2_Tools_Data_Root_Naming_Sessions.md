# Phase 2: Every tool uses the data root, start-time naming and sessions

**Findings:** A4-001, A1-001, A1-002, A3-001, A3-002, A3-003, A3-004, A3-005, A3-006, A5-002 (tool side), B3-001, B3-002, B5-006, B4-001
**Goal:** all 12 tools write test data only to `{dataRoot}\{TOOL}\{YYYY-MM}\{stem}\`. File names carry the session **start** time and the timezone. Every run is recorded in `sessions_index.json`. Settings move out of the install folder.
**Branch:** `fix/phase-2-tools` (one commit per tool is fine and makes review easier)

---

## 2.1 The pattern every tool follows

Apply these steps to each tool. Don't change measurement or protocol logic.

1. **Paths.** Delete the tool's own `LOG_DIR`, `RESULTS_DIR`, `SESSIONS_DIR`, `CAPTURE_DIR` and `SETTINGS_FILE` constants. Use `rootline_common.paths` and `Session` instead. App-internal read-only files (icons, firmware, defaults) keep using `Path(__file__).resolve().parent`.
2. **Settings (A1-001).** Use `config.tool_settings(CODE)` and `config.save_tool_settings(CODE, d)`.
   One-time migration on first start: if the old `<tool>_settings.json` exists in the install folder, copy its values into `config.json`, rename the old file to `*.migrated`, and log it. Drop any absolute path in old settings that points inside the install folder (e.g. a log folder); the data root replaces it.
   Certificate paths (EVAC, RMS) move to `config.certs_dir()\<env>\`. If certificates are found inside the install folder, copy them there, tell the user, and **don't** delete the originals automatically. Log a warning asking the user to delete them.
3. **App log (B3-003 groundwork).** Call `log = applog.setup(CODE)` at the entry point. Leave existing `print` calls for now, except on any path you touch in this phase; Phase 6 does the rest.
4. **Shutdown (B4-001).** Call `lifecycle.install_shutdown(on_exit)` at the entry point. `on_exit` stops acquisition, flushes and closes files, and calls `session.abort("window closed")` if a session is running.
5. **Session start (D6).** At the moment logging, recording or the test starts (the Start, Connect or Record handler), not when the app opens:
   ```python
   try:
       root = ui.require_data_root(parent=self)          # GUI tools
   except DataRootNotSet:
       return  # user cancelled; show nothing else, nothing written
   except DataRootUnavailable as e:
       show_error(e)  # dialog with path, reason, Retry
       return
   self.session = Session.start(CODE, device_id, operator=os_user())
   ```
   Console tools: instead of a dialog, print the error with the fix ("Set the data folder: open the Rootline portal → Settings, or run this tool from the portal once") and `exit 3`.
   Web (Flask) tools: the start endpoint returns `412 {"error":"data_root_not_set","fix":...}`, and the tool's own web UI shows a "Choose data folder" button. That button calls a new local endpoint, `POST /api/data-root/pick`, which runs `ui.require_data_root()` on the server side (tkinter, same PC) under the existing `local_only` guard.
6. **Writing files.** Every data file goes through `session.path("<name>.<ext>")`. The **main** file for the session uses the stem: `session.path(f"{session.stem}.csv")`. Secondary files use plain names inside the session folder (`bus_001.log`, `report.html`, `uploads/…`).
   Open files with `"x"` (new) or line-buffered `"a"` on a file this session created. Never `"w"` over an existing file.
7. **Write errors (B3-001 pattern).** Catch `OSError` on every write, increment `self.write_errors`, keep `last_error`, show a red "LOGGING FAILED: <reason>" in the tool's UI, call `session.mark_failed("log write error: <reason>")` on the first one, and try to reopen once per minute. Never `pass`.
8. **Session end.** Stop or Disconnect → `session.finish("completed", summary={...})`. A device lost → `session.finish("failed", ...)`. Closed or killed → `abort`, via step 4.
9. **Exports.** An "Export" button no longer invents a timestamped name. It saves into the current or last session folder with `naming.unique()`, or opens that folder.
10. **Clocks (A3-004, A3-005).** Replace `datetime.now()`, `time.strftime(...)` and `time.localtime()` used for **stored** data with `timeutil.now()` / `timeutil.iso()`. Timestamps *inside* log lines use ISO 8601 with offset (`2026-12-14T09:30:05.123+05:30`). If a line also carries the device's own clock, label it `device_time=`.
11. **Register the run (B2-003 groundwork).** `runinfo.register(CODE, url=..., shutdown_url=...)` after start, and `unregister` on exit. Web tools add `POST /api/shutdown` (local_only) that triggers the same `on_exit` and then stops the server.
12. **Remove silent fallbacks (A1-002).** Delete every "if the folder is missing, use the install folder" branch.
13. **Tests.** Add or extend the tool's tests: a session folder is created with the right stem; `session.json` is completed on stop; no file is created under the install folder (assert a recursive listing of `install_dir()` is unchanged). Use `ROOTLINE_CONFIG_DIR` and a `tmp_path` data root.

---

## 2.2 Per-tool work list

Line numbers are from the review (commit `f797d84`) and may have shifted. Find the code by the quoted snippet.

| Tool (code) | Files | Specific changes beyond the pattern |
|---|---|---|
| **Thermal_Logger** (THERMAL) | `thermal_logger.py:31,175-247,286,341` | **A3-001.** Replace the per-day `.xlsx` with a line-buffered session CSV `{stem}.csv`, flushed every row. Build the `.xlsx` once at stop from the CSV: write `{stem}.xlsx.tmp` and `os.replace`. A channel change mid-session adds a new CSV `{stem}_part2.csv` in the same session and is recorded in `session.json`. Midnight no longer splits files. Console tool: no data root → exit 3 with the fix. Ctrl+C, window close and logoff all produce `aborted` with a readable CSV. |
| **Load_Sim** (LOAD-SIM) | `logfile.py:28,31,47-48,51-133`; `recorder.py:33,40`; `ev_sim.py:421`; `test_sequencer.py:130`; `load_sim.py:64,192-194` | **A3-002:** the per-day rolling `bus_NNN.log` files now live **inside** the session folder. **B3-002:** the 3 GB cap applies per session and only deletes this session's oldest `bus_*.log`, recording each deletion in `session.json` `rotatedOut[]`. Older sessions are never touched. **B3-001:** counted write errors (see 2.1 step 7), exposed in `status()` as `write_errors`, `last_error` and `since`, with a UI banner; the "PAUSED, low disk" notice must not use the failing write path. **A3-004:** `recorder.py` takes `session.start_time` instead of reading the clock twice. Remove `set_folder("")` fallback (`load_sim.py:192-194`) and the folder picker. The folder is the data root. |
| **OCPP CSMS** (OCPP) | `csms/__main__.py:23-25`; `csms/state.py:326-375`; `csms/web.py:52-60,314` | **A3-002:** one session per charger connection. Start = the WebSocket accept time; device = the charge-point ID. Per-message files go to `{session}\ocpp_messages.log` and `{session}\network.log` (no space in the name, which fixes the NIT). One open handle per session, line-buffered (B3-004). End on WebSocket close → `completed`, or `failed` with an abnormal close code. Switch `web.py` to `rootline_common.web.local_only`. |
| **RMS** (RMS) | `app.py:33,109-117,440`; `mqtt_session.py:117-128,318`; `power.py`; `profiles.json` | **B5-006:** remove `log_file_path` from the API and the UI. The path is `{session}\mqtt.log`, and the UI shows it read-only with an "Open folder" button. `profiles.json` moves to `config.tool_settings("RMS")["profiles"]` (migrate it). **B4-001:** before changing the power plan, write the original GUID to `{run_dir}\rms_powerplan.json`; restore it on stop or exit; on the next start, if the file exists, restore it and tell the user "Restored your Windows power plan from the last run that did not close cleanly". Certificates are read from `certs_dir()`. Switch to `web.local_only`. |
| **Energy Meter** (EMETER) | `energy_meter/paths.py:9`; `app.py:229,239` | **A3-003:** the session starts at Connect. The Modbus log streams to `{stem}.csv` as it happens. "Export log" becomes "Open session folder". The in-memory ring stays for on-screen display only. |
| **DLB Monitor** (DLB) | `dlb_monitor.py:17,174`; `logger.py:37-52,84`; `app.py:21,50-58,231,237` | **A3-004:** one clock read, shared by the header and the file name. `os.startfile` → `platform.open_folder`. Switch to `web.local_only`. Leave the `allow_unsafe_werkzeug` decision for Phase 5. |
| **EVAC Testing** (EVAC) | `evac/paths.py:11-12`; `core/results.py:33-43`; `web/app.py` | Replace `new_run_dir` with `Session.start("EVAC", serial)`, and move its collision logic into `naming.unique` (they already behave the same; keep the existing tests passing). CSMS uploads go to `{session}\uploads\`. Use `web.local_only` and `web.error_response` (this replaces the Phase 0 copies). Certificates come from `certs_dir()`; `config/rms_certs_installed.json` moves into `config.tool_settings("EVAC")`, and absolute paths in it are rewritten to point into `certs_dir()`. |
| **Bluetooth ATE** (BLE-ATE) | `ble_ate/config.py:68,150-152`; `command_function/settings.py:16`; `brownout/runner.py:115,520`; `brownout/report.py:361`; `command_function/ui/window.py:367`; `commands/store.py:104` | One session per test run (start = Start test). Reports and exports go into the session folder. **A3-006:** `naming.unique` replaces `…_empty.csv`. `firmware/` stays in the install folder (it's an input, not data). |
| **Serial Debug** (SERIAL) | `serial_dbg/config.py:8-10`; `ui/main_window.py:240-258` | **A1-002:** delete the fallback to `CAPTURE_DIR`. The session starts at "Start capture"; device = the COM port. User-typed file names become an optional *label* added to the stem (`…_UTC+0530_<label>.log`, passed through `safe_part`). |
| **Calibration** (CAL) | `calibration/paths.py:19-22`; `session.py:82-88` | The tool already has a session concept: keep its data model, and back it with `rootline_common.Session` for folder, naming and index. |
| **Oscilloscope** (SCOPE) | `oscilloscope/paths.py:21-22`; `oscilloscope_app.py:42-43` | Captures and screenshots go into a session that starts at the first capture after Connect. `atexit` → `lifecycle`. |
| **EV Simulator** (EVSIM) | `ev_simulator/paths.py:13`; `main.py` | Session = simulation run. Only the `print` calls on lines you touch become `log` (Phase 6 does the rest). |

---

## 2.3 Cross-checks after all tools are done

Add these CI greps as a test, `Test_Automation/_common/tests/test_repo_rules.py`. They scan `Test_Automation/**.py`, excluding `_common`, `.venv`, `OCPP/ocpp/**` (the vendored library) and `OCPP/Test_Ref/**`:

| Banned pattern | Allowed only in |
|---|---|
| `APP_DIR / "logs"`, `/ "Results"`, `/ "sessions"`, `/ "reports"`, `/ "captures"` | nowhere |
| `datetime.now(` / `time.strftime(` / `time.localtime(` | `_common`, plus lines ending in `# display-only` |
| `except OSError:\s*pass` and `except Exception:\s*pass` | lines ending in `# reviewed: <reason>` |
| `open\(.*["']w["']` on a path under the data root | nowhere (use `"x"` or `"a"` on a file the session created) |
| `os.startfile` | `_common/platform.py` |

Then update every tool's `README.md` "Where are my files?" section to say: *"In your Rootline data folder: `{dataRoot}\<CODE>\<YYYY-MM>\<session>\`. Set or change it in the portal under Settings."*

---

## Verify

```bat
Test_Automation\_common\.venv\Scripts\python -m pytest -q Test_Automation\_common\tests
for each tool with tests: <tool>\.venv\Scripts\python -m pytest -q
```

Manual run with simulators (record it in the report): for each tool, start a session, stop it, and check the folder, name, `session.json` and the `sessions_index.json` entry. For Thermal Logger, also close the console window mid-run and check `aborted` and a readable CSV.

Acceptance steps (03): 3.3–3.4, 5 (folder, name, `session.json` per tool), 6, 7, 8, 11.3–11.5. Steps that go through the portal wait for Phases 3 and 4.

## Done when

- [ ] No tool writes anything under its install folder (the repo-rules test and the manual listing agree)
- [ ] All 12 tools create session folders with start-time, timezone-aware stems, and update `sessions_index.json`
- [ ] Deleting the data root → recreated on the next session; an unplugged drive → hard error, nothing written elsewhere
- [ ] Settings and certificates migrated to `%APPDATA%\Rootline`, and the old files renamed `*.migrated`
- [ ] RMS power plan is restored after a kill; Load_Sim write errors are visible and fail the session
