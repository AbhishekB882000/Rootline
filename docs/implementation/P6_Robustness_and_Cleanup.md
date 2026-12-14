# Phase 6: Robustness and cleanup

**Findings:** B4-002, B3-003, B3-004 (if not done in Phase 2), B1-002, B1-003, B10-002, B10-003, B9-002, B10-004, NITs
**Goal:** remove crash loops, console-only diagnostics, dead code and hand-maintained text that will go stale.
**Branch:** `fix/phase-6-robustness` (may run in parallel with Phase 3 or 4)

---

## 6.1 Load_Sim restart cap (B4-002)

`Test_Automation/Load_Sim/Load_Sim.bat` (the loop around the `launch_tool.cmd` call from Phase 1):

```bat
set /a TRIES=0
:run
set "T0=%time%"
call "%~dp0..\_common\launch_tool.cmd" "Load_Sim" "load_sim"
if "%errorlevel%"=="0" exit /b 0
rem a run that lasted more than 10 minutes resets the counter (compute with powershell, or have load_sim write run\LOAD-SIM.json "started")
...
set /a TRIES+=1
if %TRIES% GEQ 5 (echo Load_Sim stopped after 5 restarts in a row. See %LOCALAPPDATA%\Rootline\logs\LOAD-SIM.log & pause & exit /b 1)
timeout /t 10 /nobreak >nul
goto :run
```

The NIT is fixed too: `ping -n 11` → `timeout /t 10 /nobreak`. Measure the run duration reliably: let `load_sim` write its start time in the run file, and have the `.bat` read the elapsed seconds with one PowerShell line. Avoid parsing `%time%` arithmetic in batch.

## 6.2 `print` → logging (B3-003)

- Turn on Ruff rule `T20` for all tool packages, with `per-file-ignores` for real CLI table output (e.g. the `dlb_monitor.py` console view, the Thermal Logger live table). Every ignored file gets a one-line reason in `ruff.toml`.
- Replace the remaining `print` calls (about 141; most are in `EV_Simulator/main.py`, `Thermal_Logger`, `OCPP/csms/__main__.py`) with `log.info`, `log.warning` or `log.error` at the right level.
- Errors that the user must see stay in the UI. Logging is in addition to that, not instead of it.

## 6.3 Remaining `except …: pass` sites (B3-001 follow-up)

Turn on Ruff rules `S110` (try-except-pass) and `BLE001` (blind except). For each of the ~45 remaining sites:
- on a data write path → fix it with the B3-001 pattern (Phase 2.1 step 7)
- harmless (for example, closing an already-closed handle) → keep it, adding `log.debug("…", exc_info=True)` and `# reviewed: <reason>`
List every site and its decision in the report.

## 6.4 Cross-platform helpers (B1-002, B1-003)

- Every `os.startfile` → `rootline_common.platform.open_folder` (Phase 2 did those it touched; finish the rest).
- The README per tool states "Windows 10/11 only". Tools must fail with a clear message on other OSes: `platform.require_windows("Bluetooth ATE")` at the entry point.
- `Rootline.bat`, the README and `.nvmrc` all say Node ≥ 22.12.

## 6.5 Remove legacy code (B10-002)

- Move `Test_Automation/OCPP/Test_Ref/` out of the product. Default: delete it from `main` in its own commit (`chore: remove legacy OCPP Test_Ref [B10-002]`); git history keeps it. If the owner wants to keep it visible, move it to `archive/OCPP_Test_Ref/` at the repo root instead, excluded from the release (Phase 7 packaging), from lint and from the repo-rules tests.
- Delete `* - Copy.py` files anywhere in the repo. `git ls-files "*Copy*"` must print nothing.

## 6.6 Workbook data out of the bundle (B10-003)

- Convert `src/data/acChargerWorkbook.ts` to `public/data/ac-charger-workbook.json` (a script in `scripts/`, run once; commit both the script and the output).
- Load it lazily the first time a test plan from it is opened (`fetch('/data/ac-charger-workbook.json')`), and cache it in memory.
- Seeding no longer copies the workbook into the records DB. Records reference workbook items by ID.
- Check: the main JS chunk size from `vite build` goes down. Put the before and after numbers in the report.

## 6.7 Generate text from the manifest (B9-002, B10-004)

- The tool descriptions in `src/data/seed.ts` stop hard-coding ports and log folders. Ports come from the agent's `tools()` response (which reads `config.json`); log locations say "In your Rootline data folder → <CODE>".
- `scripts/gen-readme-tools.mjs` regenerates the tool table in the root `README.md` between `<!-- tools:start -->` and `<!-- tools:end -->` from `tools.json` (name, kind, requirements, README link). CI (Phase 7) fails if the generated table differs from the committed one.
- Fix the README intro ("five test tools" → the count from the manifest).

## 6.8 Small items

- One root `ruff.toml` replaces the two `.flake8` files (OCPP, RMS), keeping their intent: line length, excludes for vendored `ocpp/**`.
- `DLB/dlb_monitor.py:174` `os.system("cls")` → `print("\033[2J\033[H", end="")`. Windows 10+ consoles support it; call `os.system("")` once at startup to enable VT mode.

---

## Verify

```bat
ruff check Test_Automation
pytest -q (all tools)
npx vite build   (record the chunk sizes)
node scripts\gen-readme-tools.mjs --check
git ls-files "*Copy*"   → nothing
```

## Done when

- [ ] Ruff is clean with `T20`, `S110` and `BLE001` on; every exception to them has a written reason
- [ ] Load_Sim stops after 5 fast restarts with a clear message
- [ ] `Test_Ref` and the copy files are gone from the release
- [ ] The workbook is lazy-loaded and the main chunk is smaller
- [ ] The README tool table and the portal tool text come from `tools.json` and config
