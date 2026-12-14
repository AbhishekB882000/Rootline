"""Thermal Logger writes one session per run into the data root [A3-001, A1-001, B4-001]."""
from __future__ import annotations

import csv
import errno
import json

import pytest
import requests
from openpyxl import load_workbook

import thermal_logger as tl
from rootline_common import config, session as sess
from rootline_common.testing import sessions, snapshot

ARGS = ["--ip", "10.0.0.7", "--group", "1", "--interval", "0.5"]


class FakeMW100:
    """Two channels; read 2 fails; read 5 is Ctrl+C. ``hooks[n]`` runs before read n."""
    channels = ["001", "002"]
    hooks: dict = {}

    def __init__(self, ip, group):
        self.n = 0

    def header(self, ch):
        return {"001": "CH001 inlet (°C)", "002": "CH002 outlet (°C)"}[ch]

    def read(self):
        self.n += 1
        if self.n in self.hooks:
            self.hooks[self.n]()
        if self.n == 2:
            raise requests.ConnectionError("unplugged")
        if self.n >= 5:
            raise KeyboardInterrupt
        return "", {"001": (20.0 + self.n, []), "002": ("+Over", ["H1"])}


class _Broken:
    def write(self, _):
        raise OSError(errno.ENOSPC, "No space left on device")

    def flush(self):
        pass

    def close(self):
        pass


@pytest.fixture()
def run(monkeypatch, tmp_path):
    FakeMW100.hooks = {}
    # never the real install-folder file: migration renames it
    monkeypatch.setattr(tl, "OLD_SETTINGS_FILE", tmp_path / "no_old_settings.json")
    shutdown = {}
    monkeypatch.setattr(tl, "MW100", FakeMW100)
    monkeypatch.setattr(tl.time, "sleep", lambda s: None)
    monkeypatch.setattr(tl.lifecycle, "install_shutdown", lambda cb: shutdown.setdefault("cb", cb))
    logs = []
    real_init = tl.SessionLog.__init__

    def init(self, *a, **k):
        real_init(self, *a, **k)
        logs.append(self)
    monkeypatch.setattr(tl.SessionLog, "__init__", init)
    return {"shutdown": shutdown, "logs": logs}


def _rows(path):
    with open(path, encoding="utf-8", newline="") as f:
        return list(csv.reader(f))


def test_no_data_root_exits_3_before_anything(cfg_dir, run, monkeypatch, capsys):
    monkeypatch.setattr(tl, "MW100", lambda *a: pytest.fail("must not connect without a data root"))
    with pytest.raises(SystemExit) as exc:
        tl.main(ARGS)
    assert exc.value.code == 3
    assert "Set the data folder" in capsys.readouterr().err


def test_ctrl_c_gives_csv_xlsx_and_aborted_session(data_root, run):
    before = snapshot(tl.APP_DIR)
    assert tl.main(ARGS) == 0

    [d] = sessions(data_root, "THERMAL")
    assert d.name.startswith("THERMAL_MW100-10-0-0-7_") and "_UTC" in d.name
    rows = _rows(d / f"{d.name}.csv")
    assert rows[0] == ["Timestamp", "CH001 inlet (°C)", "CH002 outlet (°C)", "Alarms"]
    assert [r[1:] for r in rows[1:]] == [["21.0", "+Over", "CH002:H1"], ["23.0", "+Over", "CH002:H1"],
                                         ["24.0", "+Over", "CH002:H1"]]
    assert "T" in rows[1][0] and rows[1][0][-6] in "+-"           # ISO 8601 with offset
    assert not list(d.glob("*.tmp"))
    ws = load_workbook(d / f"{d.name}.xlsx").active
    assert ws.cell(1, 1).value.startswith("Timestamp (UTC")
    assert ws.cell(2, 2).value == 21.0 and ws.cell(2, 3).value == "+Over"
    assert ws.max_row == 4

    doc = json.loads((d / "session.json").read_text(encoding="utf-8"))
    assert doc["status"] == "aborted" and doc["summary"] == {"reason": "stopped with Ctrl+C"}
    assert doc["notes"]["rows"] == 3 and doc["meta"]["ip"] == "10.0.0.7"
    [entry] = sess.read_index(data_root)
    assert entry["stem"] == d.name and entry["status"] == "aborted"
    assert snapshot(tl.APP_DIR) == before                          # nothing written in the install folder


def test_console_close_aborts_and_leaves_a_readable_csv(data_root, run):
    FakeMW100.hooks = {4: lambda: run["shutdown"]["cb"]()}         # the X button, between samples
    assert tl.main(ARGS) == 0
    [d] = sessions(data_root, "THERMAL")
    assert len(_rows(d / f"{d.name}.csv")) == 3                    # header + 2 rows written before the close
    assert not (d / f"{d.name}.xlsx").exists()                     # no time for Excel in a 4.5 s close
    doc = json.loads((d / "session.json").read_text(encoding="utf-8"))
    assert doc["status"] == "aborted" and "console window" in doc["summary"]["reason"]


def test_write_error_is_counted_shown_and_fails_the_session(data_root, run, capsys):
    FakeMW100.hooks = {3: lambda: setattr(run["logs"][0].file, "_fh", _Broken())}
    assert tl.main(ARGS) == 0
    out = capsys.readouterr().out
    assert "LOGGING FAILED: No space left on device" in out
    [d] = sessions(data_root, "THERMAL")
    doc = json.loads((d / "session.json").read_text(encoding="utf-8"))
    assert doc["failure"] == "log write error: No space left on device"
    assert doc["notes"]["write_errors"] == 2
    assert len(_rows(d / f"{d.name}.csv")) == 2                    # header + the row before the failure


def test_old_settings_file_is_migrated(cfg_dir, tmp_path, monkeypatch):
    before = snapshot(tl.APP_DIR)
    old = tmp_path / "thermal_logger_settings.json"
    old.write_text('{"ip": "192.168.5.9", "group": 3, "interval": 2.0}', encoding="utf-8")
    monkeypatch.setattr(tl, "OLD_SETTINGS_FILE", old)
    assert tl.load_settings() == {"ip": "192.168.5.9", "group": 3, "interval": 2.0}
    assert config.tool_settings("THERMAL")["group"] == 3
    assert not old.exists() and old.with_name(old.name + ".migrated").exists()
    assert snapshot(tl.APP_DIR) == before
