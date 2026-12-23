"""Tests for rootline_common (P1 Task 1.2)."""
from __future__ import annotations

import datetime as dt
import json
import os
import string
import sys
import threading

import pytest

from rootline_common import (applog, audit, config, lifecycle, naming, paths, runinfo, session, timeutil, ui,
                             version)
from rootline_common.errors import ConfigError, DataRootNotSet, DataRootUnavailable, RootlineError
from rootline_common.session import Session

IST = dt.timezone(dt.timedelta(hours=5, minutes=30))


# ------------------------------------------------------------------ errors / time / version
def test_error_text_says_what_and_fix():
    e = RootlineError("Disk gone.", "Plug it in")
    assert str(e) == "Disk gone. Plug it in"
    assert "Settings" in str(DataRootNotSet())
    u = DataRootUnavailable("E:\\x", "drive E: not available")
    assert "E:\\x" in str(u) and "drive E: not available" in str(u)


def test_now_is_aware_and_iso_has_offset():
    n = timeutil.now()
    assert n.tzinfo is not None
    t = dt.datetime(2026, 12, 14, 9, 30, 5, 123456, tzinfo=IST)
    assert timeutil.iso(t) == "2026-12-14T09:30:05.123+05:30"
    assert timeutil.utc_offset_tag(t) == "UTC+0530"
    assert timeutil.utc_offset_tag(t.astimezone(dt.timezone(dt.timedelta(hours=-4)))) == "UTC-0400"
    assert timeutil.utc_offset_tag(t.astimezone(dt.timezone.utc)) == "UTC+0000"


def test_version_reads_root_version_file():
    assert version.APP_VERSION == (paths.install_dir() / "VERSION").read_text(encoding="utf-8").strip()


# ------------------------------------------------------------------ naming
def test_stem_format_and_safety():
    t = dt.datetime(2026, 12, 13, 18, 46, 5, tzinfo=IST)
    assert naming.session_stem("BLE-ATE", "SN12345", t) == "BLE-ATE_SN12345_2026-12-13_18-46-05_UTC+0530"
    assert naming.session_stem("THERMAL", "MW100-192.168.1.100", t).startswith("THERMAL_MW100-192-168-1-100_")
    assert naming.session_stem("BLE-ATE", "E8:24:04:58:90:1F", t).split("_")[1] == "E8-24-04-58-90-1F"
    assert naming.session_stem("X", "", t).split("_")[1] == "NA"
    assert naming.session_stem("X", None, t).split("_")[1] == "NA"
    bad = 'a:b/c\\d*e?f"g<h>i|j é'
    stem = naming.session_stem("X", bad, t)
    assert not set(stem) & set(':/\\*?"<>| ')
    assert set(stem) <= set(string.ascii_letters + string.digits + "-_+")


def test_stem_sorts_chronologically():
    times = [dt.datetime(2026, m, d, h, 0, 0, tzinfo=IST) for m, d, h in [(1, 2, 3), (1, 2, 13), (1, 10, 1), (12, 1, 0)]]
    stems = [naming.session_stem("T", "D", t) for t in times]
    assert sorted(stems) == stems


def test_safe_part_limits_length():
    assert naming.safe_part("x" * 100) == "x" * 40
    assert naming.safe_part("--a--b--") == "a-b"


def test_unique_never_overwrites(tmp_path):
    p = tmp_path / "f.csv"
    assert naming.unique(p) == p
    assert naming.unique(p) == tmp_path / "f_2.csv"
    assert naming.unique(p) == tmp_path / "f_3.csv"
    d = tmp_path / "dir"
    assert naming.unique(d, directory=True) == d
    assert naming.unique(d, directory=True) == tmp_path / "dir_2"


# ------------------------------------------------------------------ config
def test_missing_config_is_not_configured(cfg_dir):
    cfg = config.load()
    assert cfg["dataRoot"] is None
    with pytest.raises(DataRootNotSet):
        paths.data_root()


def test_config_schema_matches_shared_copy():
    shared = paths.install_dir() / "shared" / "config.schema.json"
    assert json.loads(shared.read_text(encoding="utf-8")) == config.schema()


def test_bad_json_and_bad_types_name_the_field(cfg_dir):
    (cfg_dir / "config.json").write_text("{nope", encoding="utf-8")
    with pytest.raises(ConfigError) as e:
        config.load()
    assert e.value.field == "(file)"
    (cfg_dir / "config.json").write_text(json.dumps({"schemaVersion": 1, "ports": {"dlb": "abc"}}), encoding="utf-8")
    with pytest.raises(ConfigError) as e:
        config.load()
    assert e.value.field == "ports.dlb"
    (cfg_dir / "config.json").write_text(json.dumps({"dataRoot": None}), encoding="utf-8")
    with pytest.raises(ConfigError) as e:
        config.load()
    assert e.value.field == "schemaVersion"


def test_unknown_keys_warn_not_fail(cfg_dir, caplog):
    (cfg_dir / "config.json").write_text(json.dumps({"schemaVersion": 1, "futureThing": 1}), encoding="utf-8")
    assert config.load()["futureThing"] == 1
    assert "futureThing" in caplog.text


def test_save_is_atomic_and_keeps_bak(cfg_dir):
    cfg = config.load()
    config.save(cfg)
    cfg["minFreeSpaceMB"] = 5
    config.save(cfg)
    assert json.loads((cfg_dir / "config.json.bak").read_text(encoding="utf-8"))["minFreeSpaceMB"] == 1024
    assert config.load()["minFreeSpaceMB"] == 5
    assert not list(cfg_dir.glob("*.tmp"))


def test_concurrent_save_and_load_never_see_a_missing_or_locked_file(cfg_dir, tmp_path):
    # The OCPP CSMS saves its settings while other threads load config.json. A load must never get
    # the defaults (config.json briefly missing) or Permission denied (Windows, file being replaced),
    # and concurrent saves must not lose each other's tool settings.
    root = tmp_path / "data"
    root.mkdir()
    cfg = config.load()
    cfg["dataRoot"] = str(root)
    config.save(cfg)
    errors: list[str] = []
    stop = threading.Event()

    def reader() -> None:
        while not stop.is_set():
            try:
                if config.load().get("dataRoot") != str(root):
                    errors.append("load saw config.json without dataRoot")
            except Exception as exc:  # noqa: BLE001 - the test collects every failure
                errors.append(f"load: {exc}")

    def writer(code: str) -> None:
        try:
            for i in range(10):
                config.save_tool_settings(code, {"n": i})
        except Exception as exc:  # noqa: BLE001
            errors.append(f"save: {exc}")

    readers = [threading.Thread(target=reader) for _ in range(4)]
    writers = [threading.Thread(target=writer, args=(c,)) for c in ("A", "B", "C")]
    for t in readers + writers:
        t.start()
    for t in writers:
        t.join()
    stop.set()
    for t in readers:
        t.join()
    assert not errors, errors[:5]
    assert {c: config.tool_settings(c) for c in "ABC"} == {c: {"n": 9} for c in "ABC"}
    assert not list(cfg_dir.glob("*.tmp"))


def test_web_port_order_cli_then_config_then_default(cfg_dir):
    """[AUDIT B2] --port, then config.json ports.<name>, then the tool's default."""
    assert config.web_port("dlb", None, 5000) == 5000                    # no config.json
    cfg = config.load()
    cfg["ports"]["dlb"] = 5050
    config.save(cfg)
    assert config.web_port("dlb", None, 5000) == 5050                    # config.json
    assert config.web_port("dlb", 5077, 5000) == 5077                    # --port wins
    assert config.web_port("rms", None, 5200) == 5200                    # not in config.json
    (cfg_dir / "config.json").write_text("{not json", encoding="utf-8")
    assert config.web_port("dlb", None, 5000) == 5000                    # unreadable: the default


def test_ports_and_tool_settings(cfg_dir):
    assert config.port("agent") == 47800
    cfg = config.load()
    cfg["ports"]["dlb"] = 5050
    config.save(cfg)
    assert config.port("dlb") == 5050
    with pytest.raises(ConfigError):
        config.port("nope")
    config.save_tool_settings("RMS", {"profiles": [{"name": "a"}]})
    s = config.tool_settings("RMS")
    s["profiles"].append("mutated")
    assert config.tool_settings("RMS") == {"profiles": [{"name": "a"}]}


# ------------------------------------------------------------------ data root
def test_set_data_root_with_spaces_amp_accent(data_root, cfg_dir):
    assert data_root.is_dir()
    assert config.load()["dataRoot"] == str(data_root)
    assert paths.ensure_data_root() == data_root
    log = (data_root / "audit.log").read_text(encoding="utf-8")
    assert '"data_root_set"' in log and "TEST\\\\tester" in log


def test_deleted_data_root_is_recreated_and_logged(data_root):
    import shutil
    shutil.rmtree(data_root)
    assert paths.ensure_data_root() == data_root
    assert data_root.is_dir()
    assert '"data_root_recreated"' in (data_root / "audit.log").read_text(encoding="utf-8")


def _missing_drive() -> str | None:
    for letter in "QRSTUVWXYZ":
        if not os.path.exists(f"{letter}:\\"):
            return f"{letter}:"
    return None


@pytest.mark.skipif(sys.platform != "win32", reason="drive letters are Windows-only")
def test_missing_drive_is_unavailable_and_writes_nothing(cfg_dir, tmp_path):
    drive = _missing_drive()
    if drive is None:
        pytest.skip("every drive letter Q-Z is in use")
    before = set(tmp_path.rglob("*"))
    with pytest.raises(DataRootUnavailable) as e:
        config.set_data_root(f"{drive}\\RootlineData", actor="t")
    assert f"drive {drive} not available" in str(e.value)
    assert config.load()["dataRoot"] is None
    cfg = config.load()
    cfg["dataRoot"] = f"{drive}\\RootlineData"
    config.save(cfg)
    with pytest.raises(DataRootUnavailable):
        paths.ensure_data_root()
    with pytest.raises(DataRootUnavailable):
        Session.start("TEST", "dev")
    after = {p for p in tmp_path.rglob("*") if not p.name.startswith("config.json")}
    assert after - before - {cfg_dir} <= {p for p in after if p.parent == cfg_dir}


def test_data_root_inside_install_dir_is_refused(cfg_dir):
    with pytest.raises(DataRootUnavailable) as e:
        config.set_data_root(paths.install_dir() / "data", actor="t")
    assert "program folder" in str(e.value)
    assert not (paths.install_dir() / "data").exists()


def test_relative_and_file_paths_are_refused(cfg_dir, tmp_path):
    with pytest.raises(DataRootUnavailable):
        config.set_data_root("relative\\folder", actor="t")
    f = tmp_path / "afile"
    f.write_text("x", encoding="utf-8")
    with pytest.raises(DataRootUnavailable):
        config.set_data_root(f, actor="t")


def test_not_enough_free_space(cfg_dir, tmp_path):
    with pytest.raises(DataRootUnavailable) as e:
        paths.check_data_root(tmp_path / "d", min_free_mb=10 ** 12)
    assert "MB free" in str(e.value)


@pytest.mark.skipif(sys.platform != "win32", reason="read-only folders work differently on POSIX")
def test_read_only_folder_is_unavailable(cfg_dir, tmp_path):
    import subprocess
    d = tmp_path / "ro"
    d.mkdir()
    user = os.environ.get("USERNAME")
    subprocess.run(["icacls", str(d), "/deny", f"{user}:(W,AD)"], check=True, capture_output=True)
    try:
        with pytest.raises(DataRootUnavailable) as e:
            paths.check_data_root(d)
        assert "not writable" in str(e.value)
    finally:
        subprocess.run(["icacls", str(d), "/remove:d", user], check=False, capture_output=True)


# ------------------------------------------------------------------ sessions
def test_session_start_writes_folder_json_and_index(data_root):
    s = Session.start("BLE-ATE", "SN 12:34", operator="op")
    assert s.dir.parent.parent.name == "BLE-ATE"
    assert s.dir.parent.name == f"{s.start_time:%Y-%m}"
    assert s.stem == s.dir.name and "_SN-12-34_" in s.stem and s.stem.endswith(timeutil.utc_offset_tag(s.start_time))
    doc = json.loads((s.dir / "session.json").read_text(encoding="utf-8"))
    assert doc["status"] == "running" and doc["operator"] == "op" and doc["appVersion"] == version.APP_VERSION
    for key in ("id", "tool", "device", "stem", "start", "host", "windowsUser", "pid"):
        assert key in doc
    entries = session.read_index(data_root)
    assert entries[-1]["id"] == s.id and entries[-1]["status"] == "running"
    with open(s.path(f"{s.stem}.csv"), "x", encoding="utf-8") as f:
        f.write("a\n")
    s.finish(summary={"rows": 1})
    doc = json.loads((s.dir / "session.json").read_text(encoding="utf-8"))
    assert doc["status"] == "completed" and doc["summary"] == {"rows": 1} and "end" in doc and doc["durationS"] >= 0
    assert session.read_index(data_root)[-1]["status"] == "completed"


def test_two_sessions_same_second_get_suffix(data_root, monkeypatch):
    fixed = dt.datetime(2026, 12, 14, 9, 30, 5, tzinfo=IST)
    monkeypatch.setattr(timeutil, "now", lambda: fixed)
    a = Session.start("EVAC", "SN1")
    b = Session.start("EVAC", "SN1")
    assert b.dir.name == a.dir.name + "_2"
    assert b.stem.endswith("_2")


def test_context_manager_exception_is_aborted(data_root):
    with pytest.raises(RuntimeError):
        with Session.start("T", "D") as s:
            raise RuntimeError("boom")
    doc = json.loads((s.dir / "session.json").read_text(encoding="utf-8"))
    assert doc["status"] == "aborted" and "boom" in doc["summary"]["reason"]


def test_mark_failed_makes_final_status_failed(data_root):
    with Session.start("T", "D") as s:
        s.mark_failed("log write error: disk full")
        s.add_note("rotatedOut", ["bus_001.log"])
    doc = json.loads((s.dir / "session.json").read_text(encoding="utf-8"))
    assert doc["status"] == "failed" and doc["failure"].startswith("log write error")
    assert doc["notes"]["rotatedOut"] == ["bus_001.log"]


def test_finish_twice_keeps_first_status(data_root):
    s = Session.start("T", "D")
    s.abort("window closed")
    s.finish()
    assert json.loads((s.dir / "session.json").read_text(encoding="utf-8"))["status"] == "aborted"


def test_session_path_cannot_escape(data_root):
    s = Session.start("T", "D")
    assert s.path("sub/x.log").parent.is_dir()
    with pytest.raises(ValueError):
        s.path("../../escape.txt")


def test_index_survives_20_threads(data_root):
    errors: list[BaseException] = []

    def go(i: int) -> None:
        try:
            Session.start("T", f"D{i}")
        except BaseException as exc:  # noqa: BLE001 - collected and asserted below
            errors.append(exc)
    threads = [threading.Thread(target=go, args=(i,)) for i in range(20)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert not errors
    entries = json.loads((data_root / session.INDEX_NAME).read_text(encoding="utf-8"))["sessions"]
    assert len(entries) == 20 and len({e["id"] for e in entries}) == 20


def test_corrupt_index_is_kept_and_restarted(data_root):
    (data_root / session.INDEX_NAME).write_text("{broken", encoding="utf-8")
    Session.start("T", "D")
    assert len(session.read_index(data_root)) == 1
    assert list(data_root.glob(f"{session.INDEX_NAME}.corrupt-*"))


def test_session_start_without_root_writes_nothing(cfg_dir, tmp_path):
    before = set(tmp_path.rglob("*"))
    with pytest.raises(DataRootNotSet):
        Session.start("T", "D")
    assert set(tmp_path.rglob("*")) == before


# ------------------------------------------------------------------ lifecycle / runinfo / applog / audit / ui
def test_shutdown_callback_runs_once():
    calls: list[int] = []
    once = lifecycle.install_shutdown(lambda: calls.append(1))
    once("test")
    once("again")
    assert calls == [1] and once.called


def test_shutdown_callback_error_is_logged_not_raised(caplog):
    once = lifecycle.install_shutdown(lambda: 1 / 0)
    once("test")
    assert "shutdown callback failed" in caplog.text


def test_runinfo_register_unregister(data_root):
    p = runinfo.register("DLB", url="http://127.0.0.1:5000/", shutdown_url="http://127.0.0.1:5000/api/shutdown")
    assert p.parent == data_root / "run"
    assert runinfo.read("DLB")["pid"] == os.getpid()
    runinfo.unregister("DLB")
    assert runinfo.read("DLB") is None


def test_runinfo_without_data_root_uses_user_config(cfg_dir):
    p = runinfo.register("DLB")
    assert p.parent == cfg_dir / "run"
    runinfo.unregister("DLB")


def test_applog_writes_iso_lines(cfg_dir):
    log = applog.setup("TESTTOOL", console=False)
    log.warning("hello é")
    for h in __import__("logging").getLogger().handlers:
        h.flush()
    text = (cfg_dir / "logs" / "TESTTOOL.log").read_text(encoding="utf-8")
    assert "hello é" in text and "WARNING" in text
    assert text[:4].isdigit() and ("+" in text[:30] or "-" in text[19:30])


def test_audit_falls_back_to_user_log_dir(cfg_dir):
    audit.append("pair", toolId="x")
    assert '"pair"' in (cfg_dir / "logs" / "audit.log").read_text(encoding="utf-8")


def test_require_data_root_asks_then_saves(cfg_dir, tmp_path):
    chosen = tmp_path / "picked é"
    root = ui.require_data_root(ask_folder=lambda parent: str(chosen), retry=lambda p, e: False)
    assert root == chosen and config.load()["dataRoot"] == str(chosen)


def test_require_data_root_cancel_raises(cfg_dir):
    with pytest.raises(DataRootNotSet):
        ui.require_data_root(ask_folder=lambda parent: "", retry=lambda p, e: False)


def test_require_data_root_unavailable_then_cancel(cfg_dir):
    asked: list[Exception] = []
    with pytest.raises(DataRootNotSet):
        ui.require_data_root(ask_folder=lambda parent: str(paths.install_dir() / "inside"),
                             retry=lambda p, e: asked.append(e) or False)
    assert asked and "program folder" in str(asked[0])


def test_console_variant_exits_3(cfg_dir, capsys):
    with pytest.raises(SystemExit) as e:
        ui.require_data_root_console()
    assert e.value.code == 3
    assert "portal" in capsys.readouterr().err


def test_close_stale_ends_a_crashed_session_once(data_root):
    from rootline_common import session
    s = session.Session.start("SCOPE", "DSOX1204G-CN123")       # the process "dies" here: never finished
    assert session.close_stale(s.dir, "aborted", "recovered after a crash") is True
    doc = json.loads((s.dir / "session.json").read_text(encoding="utf-8"))
    assert doc["status"] == "aborted" and doc["summary"] == {"reason": "recovered after a crash"} and doc["end"]
    [entry] = session.read_index(data_root)
    assert entry["status"] == "aborted" and entry["end"] == doc["end"]
    assert session.close_stale(s.dir, "failed", "again") is False
    assert session.close_stale(s.dir.parent / "nope", "aborted", "x") is False


def test_reopen_continues_the_same_session(data_root):
    s = Session.start("LOAD-SIM", "SMR00", meta={"kind": "ev"})
    s.add_note("runs", [1])
    s.abort("window closed; the run goes on next start")
    again = Session.reopen(s.dir, "run resumed after a restart")
    assert (again.id, again.stem, again.dir) == (s.id, s.stem, s.dir)
    assert timeutil.iso(again.start_time) == timeutil.iso(s.start_time) and not again.finished
    doc = json.loads((s.dir / "session.json").read_text(encoding="utf-8"))
    assert doc["status"] == "running" and "end" not in doc and doc["notes"] == {"runs": [1]}
    assert doc["reopened"][0]["was"] == "aborted" and doc["pid"] == os.getpid()
    again.finish("completed")
    doc = json.loads((s.dir / "session.json").read_text(encoding="utf-8"))
    assert doc["status"] == "completed" and doc["durationS"] >= 0
    entries = [e for e in session.read_index(data_root) if e["id"] == s.id]
    assert len(entries) == 1 and entries[0]["status"] == "completed"


def test_reopen_keeps_a_recorded_failure(data_root):
    s = Session.start("LOAD-SIM", "SMR00")
    s.mark_failed("log write error: disk full")
    s.abort("closed")
    again = Session.reopen(s.dir, "resumed")
    again.finish("completed")
    assert json.loads((s.dir / "session.json").read_text(encoding="utf-8"))["status"] == "failed"


def test_reopen_without_session_json_raises(data_root):
    with pytest.raises(OSError):
        Session.reopen(data_root / "LOAD-SIM" / "2026-01" / "nope", "x")


def test_pid_alive():
    import subprocess
    from rootline_common import platform
    assert platform.pid_alive(os.getpid())
    assert not platform.pid_alive(0) and not platform.pid_alive("x") and not platform.pid_alive(None)
    child = subprocess.Popen([sys.executable, "-c", "pass"])
    child.wait()
    assert not platform.pid_alive(child.pid)
