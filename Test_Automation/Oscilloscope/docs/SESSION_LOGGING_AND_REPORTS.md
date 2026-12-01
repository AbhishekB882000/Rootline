# Session Logging, Reports & History

## 1. Session lifecycle

```
NEW → RUNNING ⇄ PAUSED → COMPLETED | STOPPED | ABORTED | RECOVERED
```

- Session ID format: `OSC-YYYYMMDD-HHMMSS-<4 hex>` (unique, sortable).
- When a session is created, `session.lock` is written to its folder. A clean close
  removes it.
- At startup, any session folder that still has `session.lock` is flagged **Incomplete**.
  The user can **Recover** it (mark it `RECOVERED`, keep all data written so far, and
  allow the report to be generated) or **Close as Aborted**.
- Events and results are committed immediately. Use SQLite in WAL mode and commit per
  event so a crash loses at most the current event.
- Historical sessions are read-only. Regenerating a report never changes stored results.

## 2. Logical schema

| Table | Key fields |
|---|---|
| `session` | id, date, start, end, operator, app_version, module_version, status, origin (HARDWARE/SIMULATED/MIXED) |
| `instrument` | session_id, manufacturer, model, serial, firmware, interface, resource, capabilities_json |
| `configuration` | session_id, timestamp, channel, v_div, offset, t_div, h_pos, trigger_json, sample_rate, record_length, acq_mode |
| `test_result` | session_id, test_id, name, description, clause, start, end, expected, measured, unit, tolerance, status, limit_verified, waveform_id, message |
| `measurement` | session_id, test_id, name, channel, value, unit, source, status |
| `waveform` | waveform_id, session_id, channel, file_path, sha256, origin, acquired_at |
| `event` | session_id, timestamp (ISO 8601, ms, with timezone), level, category, message, data_json |

Event categories: `CONNECT`, `DISCONNECT`, `CONFIG_CHANGE`, `ACQ_START`, `ACQ_STOP`,
`CAPTURE`, `TEST_START`, `TEST_END`, `TEST_FAIL`, `COMM_ERROR`, `USER_ACTION`,
`WARNING`, `ERROR`, `RECOVERY`.

If the host application already has a logger or database, log through it and keep these
fields.

## 3. Waveform storage

- HDF5 (`h5py`) recommended: datasets `samples` (float32/64), `raw` (int), attributes
  `t0, dt, channel, preamble_json, instrument_json, settings_json, origin, acquired_at`.
- NPZ + JSON sidecar as a fallback if HDF5 is not available.
- A SHA-256 of each file is stored in the database, so the report can prove that the data
  it cites has not changed.
- Export options: CSV (time, volts per channel), PNG (rendered plot), instrument screenshot,
  and the settings JSON.

## 4. Report contents (PDF + CSV)

1. Title, Session ID, date, operator, application and module version.
2. **SIMULATED** watermark on every page if any data is simulated.
3. Instrument details and capability table.
4. Test configuration (channels, scales, trigger, acquisition).
5. Executive summary: total, passed, failed, not tested, errors, overall status.
6. Results table: test ID, name, clause (TBV marks), expected, measured, tolerance,
   unit, status, limit-verified flag.
7. Measurement summary (software vs instrument).
8. Waveform image per test, with its waveform_id and file hash.
9. Warnings, communication errors, and the full event log (appendix).
10. Disclaimer: *"Oscilloscope-based CP characterisation; not a statement of full
    IEC 61851-1 compliance."*

Overall status rule: `FAIL` if any test failed. Otherwise `INCOMPLETE` if any
`NOT_TESTED` or `ERROR`. Otherwise `PASS`.

Generation runs automatically on **Complete** or **Stop**, and on demand from history.
Use the existing report engine if there is one. Otherwise use ReportLab.

CSV export: one `results.csv` plus `events.csv`, UTF-8 with header row, SI units in a
separate column.

## 5. Session history UI

Columns: Session ID, date, instrument, model, tests, passed, failed, overall status, origin.

Actions: Open session · view results · view waveforms (with overlay) · view event log ·
export PDF/CSV · **Compare two sessions** (side-by-side results with Δ, and waveform overlay).
