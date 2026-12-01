"""SQLite schema of one session (docs/SESSION_LOGGING_AND_REPORTS.md §2)."""
from __future__ import annotations

SCHEMA_VERSION = 1

DDL: tuple[str, ...] = (
    """CREATE TABLE IF NOT EXISTS session (
        id TEXT PRIMARY KEY,
        date TEXT NOT NULL,
        start TEXT NOT NULL,
        "end" TEXT,
        operator TEXT NOT NULL,
        app_version TEXT NOT NULL,
        module_version TEXT NOT NULL,
        status TEXT NOT NULL,
        origin TEXT NOT NULL CHECK (origin IN ('HARDWARE','SIMULATED','MIXED')),
        schema_version INTEGER NOT NULL
    )""",
    """CREATE TABLE IF NOT EXISTS instrument (
        session_id TEXT NOT NULL REFERENCES session(id),
        recorded_at TEXT NOT NULL,
        manufacturer TEXT NOT NULL, model TEXT NOT NULL, serial TEXT NOT NULL, firmware TEXT NOT NULL,
        interface TEXT NOT NULL, resource TEXT NOT NULL, simulated INTEGER NOT NULL,
        capabilities_json TEXT NOT NULL
    )""",
    """CREATE TABLE IF NOT EXISTS configuration (
        session_id TEXT NOT NULL REFERENCES session(id),
        timestamp TEXT NOT NULL,
        channel TEXT,
        v_div REAL, offset REAL, coupling TEXT, probe_atten REAL,
        t_div REAL, h_pos REAL,
        trigger_json TEXT,
        sample_rate REAL, record_length INTEGER, acq_mode TEXT
    )""",
    """CREATE TABLE IF NOT EXISTS test_result (
        session_id TEXT NOT NULL REFERENCES session(id),
        test_id TEXT NOT NULL, name TEXT NOT NULL, description TEXT NOT NULL DEFAULT '',
        clause TEXT NOT NULL,
        start TEXT NOT NULL, "end" TEXT NOT NULL,
        expected TEXT NOT NULL, measured REAL, unit TEXT NOT NULL, tolerance TEXT NOT NULL,
        status TEXT NOT NULL CHECK (status IN ('PASS','FAIL','NOT_TESTED','ERROR')),
        limit_verified INTEGER NOT NULL,
        origin TEXT NOT NULL,
        waveform_id TEXT,
        message TEXT NOT NULL,
        CHECK (status NOT IN ('PASS','FAIL') OR (measured IS NOT NULL AND waveform_id IS NOT NULL))
    )""",
    """CREATE TABLE IF NOT EXISTS measurement (
        session_id TEXT NOT NULL REFERENCES session(id),
        test_id TEXT,
        name TEXT NOT NULL, channel TEXT NOT NULL,
        value REAL, unit TEXT NOT NULL,
        source TEXT NOT NULL CHECK (source IN ('SOFTWARE','INSTRUMENT')),
        status TEXT NOT NULL CHECK (status IN ('VALID','INVALID','UNSUPPORTED','ERROR')),
        message TEXT NOT NULL
    )""",
    """CREATE TABLE IF NOT EXISTS waveform (
        waveform_id TEXT PRIMARY KEY,
        session_id TEXT NOT NULL REFERENCES session(id),
        channel TEXT NOT NULL,
        file_path TEXT NOT NULL,
        sha256 TEXT NOT NULL,
        origin TEXT NOT NULL,
        acquired_at TEXT NOT NULL
    )""",
    """CREATE TABLE IF NOT EXISTS event (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        session_id TEXT NOT NULL REFERENCES session(id),
        timestamp TEXT NOT NULL,
        level TEXT NOT NULL,
        category TEXT NOT NULL,
        message TEXT NOT NULL,
        data_json TEXT NOT NULL
    )""",
    "CREATE INDEX IF NOT EXISTS idx_result_session ON test_result(session_id, test_id)",
    "CREATE INDEX IF NOT EXISTS idx_event_session ON event(session_id, id)",
)
