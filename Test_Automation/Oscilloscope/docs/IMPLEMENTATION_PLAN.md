# Implementation Plan & Acceptance Tracker

Update the checkboxes as work completes. Status keys: ☐ not started · ◐ partial · ☑ done ·
🔌 done in simulation, awaiting hardware validation.

## Phases

### Phase 1: Project understanding
- ☑ Inspect the full `Test_Automation` app and fill in the findings in `CLAUDE.md` (2026-11-26)
- ☑ Identify integration points (navigation, test runner, logger, reports, config)
- ☑ Run the existing test suite and record the baseline (in the `CLAUDE.md` findings)

### Phase 2: Architecture (done 2026-11-26)
- ☑ `models/` dataclasses: instrument, settings, waveform, measurement, test_result, session. Invariants are enforced in code:
  - PASS and FAIL need a finite measured value and a waveform ID;
  - a simulated instrument can only produce SIMULATED data;
  - timestamps carry their timezone.
- ☑ `BaseOscilloscopeDriver` plus typed errors (`drivers/errors.py`: `UnsupportedFeature`, `CommunicationError`, `InstrumentTimeout`, `InstrumentBusy`, `IdentityMismatch`, …)
- ☑ `CommunicationManager` and `ConnectionManager`:
  - `CommunicationManager`: per-instrument RLock transactions, exclusive owner claim, error queue drained after a communication error.
  - `ConnectionManager`: connect → identify → capabilities, heartbeat, backoff reconnect, serial re-check, state listeners.
- ☑ Acquisition worker (`acquisition/worker.py`): bounded drop-oldest `FrameQueue`, a pause handshake for the test runner, errors reported and never swallowed.
- ☑ Storage and session schema:
  - `waveform/storage.py`: NPZ with SHA-256 and atomic write;
  - `session_logger/`: SQLite WAL with `synchronous=FULL`, a commit per write, CHECK constraints (no PASS without data), `session.lock` with recover or close-as-aborted, a read-only history reader, and summaries.
- ☑ Supporting pieces: `utils/error_handler.py`, `utils/config.py` + `config/defaults.json`, `requirements.txt`, `.gitignore`.
- **Tests:** `tests/` has 60 unittest tests on a fake driver, all passing. The existing suites still pass.

### Phase 3: Instrument integration (2026-11-26)
- ☑ Discovery (`communication/discovery.py`):
  - VISA `?*::INSTR` (USB-TMC, GPIB, VXI-11), LAN mDNS/LXI via zeroconf, serial opt-in, Pico SDK status;
  - the simulator is always listed;
  - silent devices show as UNRESPONSIVE and are never auto-connected.
  - Manual addresses are checked by `utils/validators.py`.
- ☑ VISA transport (`communication/transport.py`): one ResourceManager per process (system VISA, else pyvisa-py), IEEE 488.2 block parsing, PyVISA errors mapped to typed errors.
- ☑ Generic SCPI driver (`drivers/scpi_driver.py`): identify, ping and `*ESR?`; every other feature reports "Unsupported model: generic mode".
- ◐ Vendor adapters, from the programmer manuals, 🔌 awaiting hardware validation:
  - Keysight InfiniiVision, Rigol DS/MSO, Tektronix TBS, R&S RTB/RTM/RTA: full adapters.
  - Siglent, GW Instek, Hantek/Owon/UNI-T: recognised, identify-only (adapter pending).
  - Tektronix MSO/DPO 4/5/6: generic mode.
  - Pico: SDK availability only.
- ☑ Capability detection: assumed family features, each confirmed by a safe probe query plus an error-queue check; the reason is stored per feature.
- ☑ Simulated driver (`drivers/simulated_driver.py`):
  - CP states A–F, PWM, square, sine and DC signals;
  - an 8-bit ADC with clipping and a trigger-aligned record;
  - autoscale, instrument measurements, PNG screenshot;
  - error, unplug, no-trigger and error-queue injection.
- ☑ Driver registry (`drivers/registry.py`): adapter chosen by `*IDN?`, most specific first, generic last.
- **Tests:**
  - 114 unittest tests, all passing three runs in a row. Adapter scaling is checked against hand-computed values from synthetic transcripts.
  - Existing suites: all pass. One OCPP test (`test_a_tenth_of_an_amp_passes_the_1_6_schema`) failed once in seven full runs and passed on every repeat. That is an existing intermittent test in a folder this module doesn't touch, like the Bluetooth one noted in Phase 1.

### Phase 4: Oscilloscope functionality (2026-11-26)
- 🔌 Live acquisition (background thread): `acquisition/manager.py` + worker; the UI polls the newest frame every 50 ms.
- 🔌 Waveform viewer (`ui/window.py`): pyqtgraph; CH1–CH4 colours; V/div, offset, coupling and probe per channel; s/div and position; trigger-level and t = 0 markers; freeze; peak-preserving downsampling; a SIMULATED label on simulated frames; cleared on disconnect.
- 🔌 Run / Stop / Single / Autoscale, each gated by the capability table (the reason is shown as a tooltip).
- ☑ Measurement panel (`measurements/`):
  - 15 software measurements: Vmax, Vmin, Vpp, Vavg, Vrms, top, base, amplitude, frequency, period, duty, ±width, rise, fall;
  - shown next to the instrument's values, with Δ and agreement (a disagreement is logged as a WARNING).
- ☑ Save and load waveforms (NPZ + SHA-256), overlay compare, CSV and PNG export, instrument screenshot, save instrument settings.

### Phase 5: IEC 61851-1 (2026-11-26)
- ☑ `config/test_limits.json`, used instead of `.yaml` to match the app's JSON convention:
  - every limit has `clause`, `type` and `verified`;
  - all limits are `verified: false` and clauses are "Annex A (TBV)" or "TBV";
  - the loader rejects any limit that lacks provenance.
- ☑ CP analysis, state detection (A–F, INDETERMINATE, UNKNOWN, with a confidence) and region-based current advertisement (`iec61851/`).
- ☑ Signal quality gate: periods, clipping from raw ADC codes, noise, a bimodal histogram, jitter, sample count. A failed gate gives NOT_TESTED, or ERROR for an acquisition problem; never PASS.
- ☑ Test library CP-001 … CP-022 (`test_cases/cp_tests.py`), self-registering.
  - Tests that need extra setup (EV simulator, interruption, contactor channel) return NOT_TESTED until it is configured.

### Phase 6: Test automation (2026-11-26)
- ☑ Registered in **Test Automation → Oscilloscope**: a built-in tool card in `src/data/seed.ts` launches `Oscilloscope.bat`.
- ☑ New session; choose the instrument, channels, tests and parameters (CP channel, probe, expected state, duty setpoint, expected current, contactor channel, expected sequence, controlled interruption, recommended setup).
- ☑ Start, Stop, Pause/Resume, Run selected, Run complete sequence. Results appear live in a table.

### Phase 7: Logging and reporting (2026-11-26)
- ☑ Session manager, event logger and persistent storage (SQLite WAL, one commit per event), with recovery at start-up (Recover / Close as aborted).
- ☑ Reports and history:
  - PDF report (ReportLab): a SIMULATED watermark, capabilities, configuration, summary, results with UNVERIFIED LIMIT, measurements, per-test waveform plots with hash check, warnings, event log and disclaimer;
  - CSV export (results and events);
  - session history;
  - comparison of two sessions.

### Phase 8: Validation (2026-11-26)
- ☑ Unit tests:
  - drivers with scripted (synthetic) SCPI transcripts and a mock PyVISA;
  - measurements against independently generated vectors;
  - PWM, levels, edges, IEC regions and states;
  - logger and storage, reports.
- ☑ Integration test: the full CP-001…CP-022 sequence on the simulator produces the expected PASS/FAIL/NOT_TESTED split, plus PDF and CSV (`tests/test_sequence.py`).
- ☑ Session recovery test: a child process is killed with `os._exit` mid-session, then the session is recovered and its reports generated.
- ☑ UI test: the full offscreen flow on the simulator (`tests/test_ui.py`).
- ☑ Existing app tests still pass:
  - **Portal:** `npm run build`, `lint` and `check:data`.
  - **Python suites:** OCPP 380, RMS 257, DLB 80, Serial 58, Energy Meter 58, Calibration 36, Bluetooth 118, Load_Sim (both scripts).
  - **Oscilloscope:** 145 tests.

### Phase 9: Final integration (2026-11-26)
- ☑ Navigation: the tool card appears under Test Automation, with the same `.bat` / `.venv` / logging pattern as Calibration and the shared Bluetooth theme (falls back to the default Qt look if that folder is missing).
- ◐ Start-up with and without VISA:
  - checked **with pyvisa-py only** (no NI-VISA on this PC): the backend loads and the resource list is empty;
  - "no VISA at all" is covered by unit tests (BackendUnavailable → a warning in the scan; the simulator still listed);
  - not run on a PC with NI-VISA installed.
- ☑ Dependencies in `Test_Automation/Oscilloscope/requirements.txt`; `Package.bat` leaves out the Oscilloscope logs, sessions and settings.
- ☑ Docs updated: capability matrix, this tracker, README.

## Acceptance criteria

| # | Criterion | Status | Evidence |
|---|---|---|---|
| 1 | Oscilloscope available under Test Automation | ☑ | `src/data/seed.ts` card `tool-oscilloscope` → `Oscilloscope.bat`; portal build, lint and check:data pass |
| 2 | Discovers supported oscilloscopes | 🔌 | `communication/discovery.py`; `tests/test_discovery.py`. No physical scope on this PC, so the resource list was empty |
| 3 | Multiple manufacturer adapters coexist | ☑ | `drivers/registry.py`, priority order; `test_scpi_drivers.Selection` |
| 4 | Connects to supported instruments | 🔌 | simulator ✔; the SCPI adapters are tested only against synthetic transcripts |
| 5 | Live waveform acquisition works | 🔌 | worker and manager; `test_acquisition`, `test_ui` (simulator) |
| 6 | Channel configuration works | 🔌 | adapter command tests; UI Apply channels |
| 7 | Trigger configuration works where supported | 🔌 | adapter command tests; simulator trigger alignment test |
| 8 | Electrical measurements work | ☑ (software) / 🔌 (instrument values) | `test_measurements` against independent vectors |
| 9 | PWM analysis uses actual acquired samples | ☑ | `measurements/core.py` on `Waveform.samples`; verdicts use software values only |
| 10 | CP voltage/state analysis within documented limits | ☑ (simulated) | `test_iec.States`. The limits themselves are UNVERIFIED (TBV) |
| 11 | IEC 61851-1 test cases execute | ☑ (simulated) | `test_sequence.test_full_sequence_on_the_simulator` (22 tests) |
| 12 | Results include traceable measured values | ☑ | measured value, waveform_id and SHA-256 per verdict; a DB CHECK refuses PASS/FAIL without them |
| 13 | Pass/Fail uses verified acceptance criteria | ◐ | the mechanism is in place (`limit_verified`, UNVERIFIED LIMIT in reports), but **no limit is verified yet**: that needs a licensed copy of IEC 61851-1 |
| 14 | Every session automatically logged | ☑ | `session_logger/`; every action and result is an event |
| 15 | Waveforms stored with session metadata | ☑ | NPZ with samples, raw codes, preamble, instrument and settings; hash in the DB |
| 16 | Reports generated automatically | ☑ | `SessionManager.finish` → PDF and CSV; test_sequence, test_ui |
| 17 | Historical sessions can be opened | ☑ | Sessions tab: open, export, compare; `test_storage`, `test_sequence` |
| 18 | Simulator works without hardware | ☑ | `drivers/simulated_driver.py`; all end-to-end tests |
| 19 | Communication failures handled correctly | ☑ (simulated) | reconnect/backoff/serial check; runner ERROR propagation; unplug injection tests |
| 20 | Existing Test Automation still operational | ☑ | all existing suites pass (see Phase 8) |
| 21 | Automated tests pass | ☑ | 145 Oscilloscope tests OK |

## Final engineering summary template

1. Existing architecture inspected
2. Module architecture
3. Files created
4. Existing files modified
5. Test Automation integration details
6. Supported manufacturers and interfaces
7. Instrument models tested on physical hardware
8. Oscilloscope features
9. IEC 61851-1 test cases
10. Measurement algorithms
11. Session logger
12. Report generation
13. Dependencies added
14. Unit/integration test results
15. Known limitations
16. Connecting a physical DSO
17. Running an IEC 61851-1 CP PWM test

Split into: **Completed** · **Partially implemented** · **Awaiting hardware validation**.
