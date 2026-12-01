# CLAUDE.md — Oscilloscope Module

Instructions for any AI coding agent (Claude Code or similar) working in
`Test_Automation/Oscilloscope`. Read this file first, then the docs in `docs/`.

## Mission

Build a production-ready, universal PC-based oscilloscope interface with an integrated
IEC 61851-1 Control Pilot (CP) test framework. Integrate it into the **existing** Test
Automation application under **Test Automation → Oscilloscope**. Do not build it as a
separate app.

## Read before coding

| Topic | Document |
|---|---|
| Module overview and quick start | `README.md` |
| Layered architecture, threading, data flow | `docs/ARCHITECTURE.md` |
| Driver interface, vendor adapters, capabilities | `docs/DRIVER_DEVELOPMENT.md` |
| IEC 61851-1 CP analysis and test catalogue | `docs/IEC61851_TEST_SPEC.md` |
| Measurement and PWM algorithms | `docs/MEASUREMENT_ALGORITHMS.md` |
| Session logger, storage, reports, history | `docs/SESSION_LOGGING_AND_REPORTS.md` |
| Electrical safety and error handling | `docs/SAFETY_AND_ERROR_HANDLING.md` |
| Phased plan and acceptance tracker | `docs/IMPLEMENTATION_PLAN.md` |
| Field issues | `docs/TROUBLESHOOTING.md` |

## Phase 1 is mandatory: inspect the existing application first

Before you write any module code, look through the parent `Test_Automation` project
and fill in the **Existing Application Findings** section at the bottom of this file:

- Language, framework, and UI toolkit (PyQt/PySide, Tkinter, web, other).
- Main entry point and how pages/modules are registered in navigation.
- Existing Test Automation module: test base classes, runner, result model.
- Existing logging, report generation, storage (SQLite/files/Excel), config handling.
- Existing hardware/communication helpers (PyVISA wrappers, serial, sockets).
- Dependency manager (`requirements.txt`, `pyproject.toml`, Poetry, conda).
- Code style, naming conventions, and the test framework (pytest/unittest).

**Reuse what exists.** Only add a new communication layer, test runner, logger, or report
engine when nothing suitable exists. If you do, say why in the findings section.

## Non-negotiable rules

1. Do not deliver only a frontend prototype. Every control must be wired to real logic.
2. Do not hardcode a single oscilloscope model. Everything goes through `BaseOscilloscopeDriver`.
3. Do not assume identical SCPI across vendors. Use per-vendor adapters plus capability detection.
4. Never show simulated waveforms or measurements while a physical instrument is connected.
5. Label every simulated sample, measurement, result and report as `SIMULATED`.
6. Never mark an invalid, missing or low-quality measurement as **PASS**. Use `NOT_TESTED`
   or `ERROR` instead.
7. Do not hardcode unverified IEC limits. All limits live in `iec61851/test_limits.yaml`
   (or equivalent), each with `source`, `edition`, `clause`, `verified: true|false`.
8. Never invent IEC clause numbers. When unsure, write `clause: "TBV"` (to be verified).
9. Never claim full IEC 61851-1 compliance from oscilloscope measurements alone.
10. Store raw waveform samples plus metadata. Screenshots are supplementary only.
11. Never block the UI thread. Acquisition runs in a worker thread.
12. Only one thread may talk to an instrument at a time (per-instrument lock/queue).
13. Never silently swallow an exception. Show it to the user, log it to the session, or both.
14. The module must not control EV-charging high-voltage equipment.
15. Never auto-connect to an arbitrary network device. The user selects the target.
16. Do not break existing functionality. Run the existing test suite before and after changes.

## Code standards

- Python 3.10+ (unless the host app dictates otherwise), full type hints, docstrings.
- Use `logging` (the app's logger if it has one). No `print` in library code.
- Use `dataclass`/pydantic models from `models/` for all cross-layer data.
- Use SI base units internally (V, s, Hz, A). Convert only for display.
- Use NumPy for signal processing. No per-sample Python loops on large records.
- Write unit tests for every measurement function, against independently computed vectors.

## Definition of done

All 21 acceptance criteria in `docs/IMPLEMENTATION_PLAN.md` are checked. The simulator
passes the full test sequence end-to-end, a PDF and CSV report are produced, and the
existing application starts and its tests still pass.

The final engineering summary must separate: **Completed**, **Partially implemented**,
**Awaiting physical hardware validation**.

---

## Existing Application Findings (fill in during Phase 1)

Phase 1 inspection: 2026-11-26. Nothing was modified except this section.

```
Language / version      : Two layers. (1) The Rootline portal (repository root): TypeScript 6 /
                          React 19 / Vite 8, running in the browser (Node 20.19+ / 22.12+).
                          (2) Test_Automation/<Tool>/: separate Python apps, each with its
                          own .venv. All eight venvs are Python 3.12.10; the .bat files
                          require Python >= 3.11. The Oscilloscope module is a Python tool
                          of type (2).

UI framework            : There is no shared Python UI shell; each tool is its own process
                          and window.
                          PySide6 6.12 (Qt Widgets): Bluetooth, Calibration, Serial.
                          pywebview (HTML in WebView2): Energy Meter, Load_Sim.
                          Flask + browser on 127.0.0.1: OCPP CSMS, RMS, DLB.
                          Shared look: Bluetooth/ble_ate/ui/theme.py (TOKENS, build_palette,
                          build_stylesheet, ui_font, mono_font) and ble_ate/ui/widgets.py
                          (Card, Banner, ToneLabel, make_button, muted_label). Calibration
                          imports both through calibration/paths.py:add_sibling_tools().

Entry point             : Portal: Rootline.bat -> Vite -> src/main.tsx.
                          Tool: <Tool>.bat (creates or repairs .venv from requirements.txt)
                          -> .venv\Scripts\python.exe <tool>_app.py -> main()
                          (logging setup, QApplication, theme, main window, showMaximized).
                          Template: Calibration/Calibration.bat + calibration_app.py.

Navigation registration : "Test Automation" is the portal page src/features/automation/
                          AutomationPage.tsx. Its tool cards come from the builtInTools list
                          in src/data/seed.ts: id, name, category 'test_automation', purpose,
                          usage, integration 'integrated', location 'Test_Automation\\<Tool>',
                          launcher '<Tool>.bat'. db.ts ensureBuiltIns() adds the entries to
                          every browser.
                          Launch -> toolsService.launch() -> POST /api/tools/launch (Vite
                          plugin server/toolLauncher.ts) -> starts the .bat. This works only
                          when the portal runs locally from Rootline.bat; a hosted portal
                          can't start local programs (see pre-deployment-audit, ARCH-002).
                          A dedicated sidebar page is also possible, as done for Energy Meter:
                          src/config/navigation.ts (ModuleId + NAV_GROUPS),
                          src/app/router.tsx (pages map), and src/features/<page>/.

Test framework (app)    : There is no shared Python test-execution framework. The closest
                          patterns:
                          - Calibration: a generator job driven by
                            ble_ate.command_function.service.CommandService (Pause/Send
                            steps, cancel/pause/resume), a Status enum, RunState, and a
                            session JSON written after every change.
                          - Bluetooth: command_function/all_test.py (Verdict enum, Options,
                            TestItem, ItemResult, Report to CSV + JSON).
                          - Load_Sim: test_sequencer.py.
                          Portal data model (browser only): TestPlan / TestSuite / TestCase /
                          TestExecution (pass | fail | blocked | not_executed) in
                          src/types/validation.ts. Results can enter the portal only through
                          its Excel import (services/testWorkbook.ts: CASE_COLUMNS, matched by
                          Case ID) or a future backend API.

Test runner / base test : None that the Oscilloscope can inherit from. Neither all_test.py
                          nor the Calibration engine is a reusable base class: both are
                          specific to BLE commands. A new test_cases/ base_test, library and
                          runner are needed. They follow the Calibration engine's
                          conventions: a worker job, explicit Status enum, one cancellable
                          run, and a session written per change.

Logging                 : stdlib logging. main() sets basicConfig(INFO) with a StreamHandler
                          plus a RotatingFileHandler at <tool>/logs/<tool>.log (2 MB x 3).
                          Pattern: calibration_app.py:16-24. Modules use
                          logging.getLogger(__name__). No print() in library code.

Storage                 : Files only, written atomically (temp file + os.replace):
                          settings JSON next to the tool; per-session JSON in sessions/
                          (Calibration session.py SessionStore); CSV logs in logs/; PDFs in
                          reports/.
                          No SQLite, HDF5, NumPy or other database anywhere in
                          Test_Automation (checked by searching the imports).
                          Portal data: browser localStorage only.

Report generation       : reportlab (PDF) and csv, in four tools: Calibration session.py
                          (export_csv, export_pdf, report_paths), Bluetooth brownout/
                          report.py, Load_Sim pdf_report.py, RMS automation/
                          report_generator.py. Each has its own helpers; there is no shared
                          report library (audit ARCH-007). The pattern to follow is
                          Calibration's: a SIMULATED marking, a CSV with a header row, and an
                          A4 PDF.

Config handling         : JSON only; no YAML anywhere.
                          - Shipped read-only maps: Calibration calibration/config/
                            charger_map.json (checked at start-up); Energy Meter config/
                            manufacturers/<vendor>/<model>.json with "verified" status
                            fields.
                          - User settings: <tool>_settings.json next to the tool, written
                            atomically. Package.bat excludes these files.
                          The Energy Meter's "verified / unverified map" plus "Allow
                          unverified" pattern matches the IEC limits rule (verified:
                          true|false).

Existing comms helpers  : No PyVISA, VISA wrapper, SCPI or LAN-instrument code exists. Available:
                          - pyserial: Energy Meter communication/transport.py
                            (available_ports, SIM port), DLB serial_manager.py, Load_Sim;
                          - QtSerialPort: Serial;
                          - bleak: Bluetooth ble_controller.py;
                          - python-can: Load_Sim smr_can.py;
                          - polling-thread + simulator pattern: Energy Meter
                            services/meter_service.py (MeterService) and
                            simulator/simulated_meter.py; Calibration simulation.py.
                          The single-request-at-a-time model (CommandService) is the
                          precedent for the per-instrument lock.

Dependency management   : One requirements.txt per tool, with ranges (for example
                          PySide6>=6.6,<7), no lock file. The tool's .bat runs pip install -r
                          requirements.txt into its own .venv on first run, or when the
                          import check fails (Calibration.bat:7,27). OCPP also has a
                          pyproject.toml (Poetry). Package.bat builds the zip and lists the
                          runtime folders and settings files to leave out.

Unit-test framework     : unittest in Bluetooth, Calibration, Energy Meter, DLB and Serial;
                          pytest in OCPP and RMS. Qt tests run with
                          QT_QPA_PLATFORM=offscreen. Simulator-based end-to-end tests exist
                          (Calibration tests/helpers.py Rig/Clock).
                          Baseline on 2026-11-26 (no-write flags; 0 project files changed):
                            Portal  : eslint, tsc (app + node) and check:data all pass
                            OCPP    : 380 passed
                            RMS     : 257 passed
                            DLB     : 80 OK
                            Serial  : 58 OK
                            Energy Meter : 58 OK
                            Calibration  : 36 OK
                            Bluetooth : 118 tests. One run of six had 1 failure; the other
                              five, including four repeats, were OK. Flaky; the failing
                              test was not caught.
                            Load_Sim : load_sim_test.py and ev_sim_test.py ALL PASSED

Reused components       : - The .bat bootstrap and main() layout (Calibration).
                          - The look: ble_ate.ui.theme and ble_ate.ui.widgets, through the
                            sibling-path import, exactly as Calibration does.
                          - logging with a rotating file in logs/.
                          - reportlab PDF and csv reports, following Calibration session.py.
                          - JSON config and settings, with atomic writes and verified flags.
                          - The SIMULATED/SIM labelling convention.
                          - unittest test style with offscreen Qt.
                          - The portal registration: one builtInTools entry in seed.ts.

New components & reason : - Instrument comms (PyVISA + pyvisa-py): no VISA/SCPI layer exists.
                          - BaseOscilloscopeDriver, SCPI driver, vendor adapters and the
                            simulated scope: nothing similar exists.
                          - Per-instrument lock and command queue: CommandService is
                            BLE-specific.
                          - Acquisition worker: Qt thread + bounded queue, following the
                            MeterService polling pattern.
                          - NumPy measurement library, the IEC 61851 CP analysis and the
                            signal-quality gate: no signal processing exists.
                          - Waveform viewer (pyqtgraph on PySide6): no plotting widget
                            exists.
                          - Test base, library and runner: none reusable (see above).
                          - Session store: SQLite in WAL mode (stdlib sqlite3, no new
                            dependency), because the spec needs per-event commit and crash
                            recovery that the JSON session files don't give.
                          - Waveform files (NPZ + JSON sidecar, with a SHA-256 in the
                            database): nothing exists. h5py is optional.
                          - IEC limits file with provenance (JSON, to match the app).
```
