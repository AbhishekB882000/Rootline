"""migrate (settings and certificates out of the install folder) and datafile (SessionFile)."""
from __future__ import annotations

import errno
import json

import pytest

from rootline_common import config, datafile, migrate, paths, session


@pytest.fixture()
def install(tmp_path, monkeypatch):
    d = tmp_path / "Rootline install"
    d.mkdir()
    monkeypatch.setattr(paths, "install_dir", lambda: d)
    return d


# ---------------------------------------------------------------- migrate_settings
def test_settings_moved_once_and_install_paths_dropped(cfg_dir, install, tmp_path):
    old = install / "Load_Sim" / "load_sim_settings.json"
    old.parent.mkdir()
    outside = tmp_path / "elsewhere" / "book.xlsx"
    old.write_text(json.dumps({"ble_address": "AA:BB", "log_dir": str(install / "Load_Sim" / "logs"),
                               "xlsx_path": str(outside), "nested": {"d": str(install / "x")}}), encoding="utf-8")

    s = migrate.migrate_settings("LOAD-SIM", old)

    assert s == {"ble_address": "AA:BB", "xlsx_path": str(outside), "nested": {}}
    assert config.tool_settings("LOAD-SIM") == s
    assert not old.exists() and (old.parent / "load_sim_settings.json.migrated").is_file()
    from rootline_common import audit
    assert '"settings_migrated"' in audit.audit_path().read_text(encoding="utf-8")
    # second start: nothing to migrate, same settings
    assert migrate.migrate_settings("LOAD-SIM", old) == s


def test_config_values_win_over_old_file(cfg_dir, install):
    config.save_tool_settings("SERIAL", {"baud": 9600})
    old = install / "serial_settings.json"
    old.write_text('{"baud": 115200, "port": "COM3"}', encoding="utf-8")
    assert migrate.migrate_settings("SERIAL", old) == {"baud": 9600, "port": "COM3"}


def test_keys_filter_and_section(cfg_dir, install):
    old = install / "s.json"
    old.write_text('{"ip": "10.0.0.2", "junk": 1}', encoding="utf-8")
    assert migrate.migrate_settings("THERMAL", old, keys=["ip"]) == {"ip": "10.0.0.2"}
    prof = install / "profiles.json"
    prof.write_text('[{"name": "a"}]', encoding="utf-8")
    assert migrate.migrate_settings("RMS", prof, section="profiles") == {"profiles": [{"name": "a"}]}


def test_unreadable_old_file_is_left_in_place(cfg_dir, install):
    old = install / "bad_settings.json"
    old.write_text("{not json", encoding="utf-8")
    assert migrate.migrate_settings("CAL", old) == {}
    assert old.exists()


def test_existing_migrated_name_is_not_overwritten(cfg_dir, install):
    (install / "a.json.migrated").write_text("older", encoding="utf-8")
    old = install / "a.json"
    old.write_text('{"x": 1}', encoding="utf-8")
    migrate.migrate_settings("SCOPE", old)
    assert (install / "a.json.migrated").read_text(encoding="utf-8") == "older"
    assert (install / "a.json_2.migrated").read_text(encoding="utf-8") == '{"x": 1}'
    assert not (install / "a.json").exists()


# ---------------------------------------------------------------- migrate_certs
def test_certs_copied_not_moved_and_existing_kept(cfg_dir, install):
    src = install / "RMS" / "Prod_RMS_Certs"
    (src / "sub").mkdir(parents=True)
    (src / "ca.pem").write_text("CA", encoding="utf-8")
    (src / "sub" / "client.key").write_text("K", encoding="utf-8")
    dest = paths.certs_dir() / "Prod"
    dest.mkdir(parents=True)
    (dest / "ca.pem").write_text("NEWER", encoding="utf-8")

    assert migrate.migrate_certs("RMS", src, "Prod") == dest
    assert (dest / "ca.pem").read_text(encoding="utf-8") == "NEWER"          # never overwritten
    assert (dest / "sub" / "client.key").read_text(encoding="utf-8") == "K"
    assert (src / "ca.pem").exists() and (src / "sub" / "client.key").exists()   # originals stay


def test_certs_missing_or_empty_folder(cfg_dir, install):
    assert migrate.migrate_certs("EVAC", install / "nope", "Prod") is None
    (install / "empty").mkdir()
    assert migrate.migrate_certs("EVAC", install / "empty", "Prod") is None


# ---------------------------------------------------------------- SessionFile
class _Broken:
    def write(self, _):
        raise OSError(errno.ENOSPC, "No space left on device")

    def flush(self):
        pass

    def close(self):
        pass


def test_session_file_writes_csv_and_never_overwrites(data_root):
    s = session.Session.start("THERMAL", "MW100")
    f = datafile.SessionFile(s, f"{s.stem}.csv", header=["Timestamp", "CH001 (°C)"])
    assert f.write_row(["2026-12-14T09:30:05.123+05:30", 21.5])
    f.close()
    assert f.path.read_bytes().decode("utf-8") == "Timestamp,CH001 (°C)\r\n2026-12-14T09:30:05.123+05:30,21.5\r\n"
    with pytest.raises(FileExistsError):
        datafile.SessionFile(s, f"{s.stem}.csv")
    s.finish()


def test_write_error_counted_session_failed_and_reopened(data_root, monkeypatch):
    s = session.Session.start("LOAD-SIM", "JIG1")
    seen = []
    f = datafile.SessionFile(s, "bus_001.log", on_error=seen.append)
    assert f.write_line("a")
    f._fh = _Broken()

    assert f.write_line("b") is False
    assert f.write_errors == 1 and f.failing and f.since
    assert f.last_error == "No space left on device"
    assert seen == [f]
    assert s.failure == "log write error: No space left on device"
    # within the minute: lost and counted, no reopen
    assert f.write_line("c") is False and f.write_errors == 2
    # a minute later: reopened in append mode, writing again
    monkeypatch.setattr(datafile, "REOPEN_EVERY_S", 0.0)
    assert f.write_line("d")
    assert not f.failing and f.since is None and f.write_errors == 2
    f.close()
    assert f.path.read_bytes() == b"a\nd\n"
    s.finish("completed")
    assert s.status == "failed"
    doc = json.loads((s.dir / "session.json").read_text(encoding="utf-8"))
    assert doc["status"] == "failed" and doc["failure"].startswith("log write error")


def test_status_and_closed(data_root):
    s = session.Session.start("SERIAL", "COM3")
    with datafile.SessionFile(s, "x.log") as f:
        st = f.status()
        assert st["write_errors"] == 0 and st["failing"] is False and st["path"].endswith("x.log")
    with pytest.raises(ValueError):
        f.write("late")
    s.finish()


def test_migrate_settings_remaps_cert_paths_into_certs_dir(cfg_dir, tmp_path, monkeypatch):
    from rootline_common import config, migrate, paths
    install = tmp_path / "install"
    certs = install / "RMS" / "example_certs" / "RMS_Certs" / "UAT_1"
    certs.mkdir(parents=True)
    monkeypatch.setattr(paths, "install_dir", lambda: install)
    old = install / "RMS" / "profiles.json"
    old.write_text(json.dumps({"UAT 1": {"ca_path": str(certs / "ca.pem"), "log": str(install / "RMS" / "x.txt"),
                                         "rms_url": "uat.example"}}), encoding="utf-8")
    dest = paths.certs_dir()
    migrate.migrate_settings("RMS", old, section="profiles", remap={certs.parent: dest})
    profile = config.tool_settings("RMS")["profiles"]["UAT 1"]
    assert profile["ca_path"] == str(dest / "UAT_1" / "ca.pem")
    assert "log" not in profile                      # other install-folder paths are still dropped
    assert profile["rms_url"] == "uat.example"
