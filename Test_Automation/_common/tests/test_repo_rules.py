"""Repository rules for every tool (Phase 2, section 2.3): the CI greps, as a test.

Scans ``Test_Automation/**/*.py`` except ``_common``, ``.venv``, ``OCPP/ocpp/**`` (the vendored
library).

* data or log folders under the program folder (``APP_DIR / "logs"``, ``/ "Results"``,
  ``/ "sessions"``, ``/ "reports"``, ``/ "captures"``): nowhere; a read-only legacy path ends
  in ``# legacy-read-only``;
* reading the clock (``datetime.now(``, ``time.strftime(``, ``time.localtime(``): only on lines
  ending in ``# display-only`` (stored times come from rootline_common.timeutil);
* ``except OSError: pass`` / ``except Exception: pass``: only with ``# reviewed: <reason>``;
* ``open(..., "w")`` on a session / data-root path: nowhere (``"x"`` new, ``"a"`` a file the
  session created);
* ``os.startfile``: only in ``_common/rootline_common/platform.py``.

Plus: every tool's README has a "Where are my files?" section that names the data folder.
"""
from __future__ import annotations

import re
from pathlib import Path

import pytest

TA = Path(__file__).resolve().parents[2]                 # Test_Automation
TOOLS = ("Bluetooth", "Calibration", "DLB", "EVAC Testing", "EV_Simulator", "Energy Meter", "Load_Sim", "OCPP",
         "Oscilloscope", "RMS", "Serial", "Thermal_Logger")
SKIP_PARTS = {".venv", "__pycache__", "node_modules", ".pytest_cache"}

#: A program-folder base joined with a data folder name. Session sub-folders (``session.dir /
#: "reports"``) are fine: only the bases that point at the program folder are checked.
INSTALL_BASE = r"(?:\b(?:APP_DIR|APP|HERE|ROOT|BASE_DIR|APP_ROOT|INSTALL_DIR|PROJECT_DIR|TOOL_DIR)|\.parent)"
INSTALL_DATA = re.compile(INSTALL_BASE + r"\s*/\s*[\"'](?:logs|Logs|Results|results|sessions|reports|captures)[\"']")
CLOCK = re.compile(r"(?<!\w)datetime\.now\(|(?<![\w.])time\.strftime\(|(?<![\w.])time\.localtime\(")
SILENT = re.compile(r"^[ \t]*except[ \t]+(?:OSError|Exception)[ \t]*:[ \t]*(?:#[^\n]*)?\n[ \t]*pass\b[^\n]*$"
                    r"|except[ \t]+(?:OSError|Exception)[ \t]*:[ \t]*pass\b[^\n]*$", re.M)
OPEN_W = re.compile(r"\bopen\(.*\b(?:session|sess|run_dir|session_dir|data_root|rl\.dir|folder)\b.*,\s*[\"']w[\"']")
STARTFILE = re.compile(r"\bos\.startfile\(")


def _sources() -> list[tuple[str, Path]]:
    out = []
    for p in TA.rglob("*.py"):
        rel = p.relative_to(TA).as_posix()
        parts = rel.split("/")
        if parts[0] == "_common" or SKIP_PARTS & set(parts):
            continue
        if rel.startswith("OCPP/ocpp/"):
            continue
        out.append((rel, p))
    return sorted(out)


SOURCES = _sources()


def _lines(path: Path) -> list[str]:
    return path.read_text(encoding="utf-8", errors="replace").splitlines()


def _report(found: list[str]) -> str:
    return "\n".join(found[:40]) + (f"\n... and {len(found) - 40} more" if len(found) > 40 else "")


def test_the_scan_sees_every_tool():
    seen = {rel.split("/")[0] for rel, _ in SOURCES}
    assert set(TOOLS) <= seen, f"tools not scanned: {set(TOOLS) - seen}"


def test_nothing_is_written_under_the_program_folder():
    found = [f"{rel}:{i}: {line.strip()}" for rel, p in SOURCES for i, line in enumerate(_lines(p), 1)
             if INSTALL_DATA.search(line) and not line.rstrip().endswith("# legacy-read-only")]
    assert not found, "data/log folders inside the program folder (use the data root):\n" + _report(found)


def test_stored_times_come_from_timeutil():
    found = [f"{rel}:{i}: {line.strip()}" for rel, p in SOURCES for i, line in enumerate(_lines(p), 1)
             if CLOCK.search(line) and not line.rstrip().endswith("# display-only")]
    assert not found, ("the clock read outside rootline_common.timeutil (mark screen-only uses "
                       "'# display-only'):\n" + _report(found))


def test_no_silent_except_pass():
    found = []
    for rel, p in SOURCES:
        text = p.read_text(encoding="utf-8", errors="replace")
        for m in SILENT.finditer(text):
            if "# reviewed:" not in m.group(0):
                found.append(f"{rel}:{text[:m.start()].count(chr(10)) + 1}: {m.group(0).strip()!r}")
    assert not found, "except OSError/Exception: pass without '# reviewed: <reason>':\n" + _report(found)


def test_no_overwrite_of_session_files():
    found = [f"{rel}:{i}: {line.strip()}" for rel, p in SOURCES for i, line in enumerate(_lines(p), 1)
             if OPEN_W.search(line)]
    assert not found, 'open(..., "w") on a session path (use "x" or "a"):\n' + _report(found)


def test_startfile_only_in_common_platform():
    found = [f"{rel}:{i}" for rel, p in SOURCES for i, line in enumerate(_lines(p), 1) if STARTFILE.search(line)]
    assert not found, "os.startfile outside rootline_common.platform.open_folder:\n" + _report(found)


@pytest.mark.parametrize("tool", TOOLS)
def test_readme_says_where_the_files_are(tool):
    text = (TA / tool / "README.md").read_text(encoding="utf-8")
    m = re.search(r"^#+ Where are my files\?\s*$(.*?)(?=^#{1,2} |\Z)", text, re.M | re.S)
    assert m, f"{tool}/README.md has no 'Where are my files?' section"
    body = " ".join(m.group(1).split())
    assert "{dataRoot}" in body and "Set or change it in the portal under Settings" in body, \
        f"{tool}/README.md 'Where are my files?' must name {{dataRoot}} and where to set it"


def test_rules_catch_what_they_should():
    """The patterns themselves (so a typo can't silently disable a rule)."""
    assert INSTALL_DATA.search('LOG_DIR = APP_DIR / "logs"')
    assert INSTALL_DATA.search('x = Path(__file__).resolve().parent / "Results"')
    assert not INSTALL_DATA.search('return self.folder / "reports"')
    assert CLOCK.search("stamp = datetime.now()") and CLOCK.search("_dt.datetime.now().isoformat()")
    assert CLOCK.search("time.strftime('%H')") and not CLOCK.search("entry.time.strftime('%H')")
    assert SILENT.search("    except OSError:\n        pass\n")
    assert "# reviewed:" in SILENT.search("    except OSError:\n        pass  # reviewed: x\n").group(0)
    assert OPEN_W.search('with open(session.path("a.csv"), "w") as f:')
    assert STARTFILE.search("os.startfile(path)")


# ----------------------------------------------------------------------------- listeners [B5-003, B6-002]
#: A server that accepts connections. Python: Flask / Socket.IO / websockets / http.server.
PY_LISTEN = re.compile(r"\b(?:app\.run|socketio\.run|websockets\.serve|make_server)\(|(?<![\w.])serve\("
                       r"|\w*(?:HTTPServer|TCPServer)\(\(|\.bind\(\(")
NODE_LISTEN = re.compile(r"\.listen\(")
#: The bind is loopback: a literal, the agent's checked bind, or a module HOST constant (checked below).
LOOPBACK = re.compile(r"127\.0\.0\.1|'::1'|\"::1\"|\bLOCALHOST\b|agentJson\.bind")
ALL_INTERFACES = re.compile(r"[\"']0\.0\.0\.0[\"']|\bhost\s*=\s*[\"'][\"']|[\"']::[\"']")
HOST_CONST = re.compile(r"^HOST\s*=\s*[\"']127\.0\.0\.1[\"']", re.M)
MARK = "reviewed-bind"
ROOT = TA.parent


def _listener_sources() -> list[tuple[str, Path]]:
    out = [(rel, p) for rel, p in SOURCES if "/tests/" not in f"/{rel}" and not rel.split("/")[-1].startswith("test_")]
    common = TA / "_common" / "rootline_common"
    out += [(p.relative_to(TA).as_posix(), p) for p in sorted(common.rglob("*.py"))]
    for folder in ("agent", "server"):
        for p in sorted((ROOT / folder).rglob("*")):
            parts = set(p.relative_to(ROOT).parts)
            if p.suffix in (".mjs", ".js", ".ts") and not ({"node_modules", "test"} & parts) and ".test." not in p.name:
                out.append((p.relative_to(ROOT).as_posix(), p))
    return out


def _call_text(lines: list[str], start: int, col: int) -> str:
    """The call from ``col`` on line ``start`` to its closing parenthesis (at most 12 lines)."""
    text, depth = "", 0
    for line in lines[start:start + 12]:
        chunk = line[col:] if not text else line
        for ch in chunk:
            text += ch
            depth += ch == "("
            depth -= ch == ")"
            if depth == 0 and "(" in text:
                return text
        text += "\n"
    return text


def bind_problems(rel: str, source: str) -> list[str]:
    """Every listener in ``source`` must bind loopback (or a reviewed address); 0.0.0.0 / "" fail."""
    pattern = NODE_LISTEN if rel.endswith((".mjs", ".js", ".ts")) else PY_LISTEN
    lines = source.splitlines()
    host_ok = bool(HOST_CONST.search(source))
    found = []
    for i, line in enumerate(lines):
        if line.lstrip().startswith(("#", "//", "*")):
            continue
        m = pattern.search(line)
        if not m:
            continue
        call = _call_text(lines, i, m.start())
        # the marker may sit on any line of the call: a formatter can move the comment
        marked = any(MARK in ln for ln in lines[i:i + call.count("\n") + 1])
        if ALL_INTERFACES.search(call) and not marked:
            found.append(f"{rel}:{i + 1}: listens on every network: {line.strip()}")
        elif not (LOOPBACK.search(call) or (host_ok and re.search(r"\bHOST\b", call)) or marked):
            found.append(f"{rel}:{i + 1}: bind address is not 127.0.0.1 or netsel.csms_bind: {line.strip()}")
    return found


def test_every_listener_binds_loopback_or_the_bench_adapter():
    found = [f for rel, p in _listener_sources() for f in bind_problems(rel, p.read_text(encoding="utf-8", errors="replace"))]
    assert not found, ("servers must bind 127.0.0.1, or netsel.csms_bind(...) for a CSMS (mark that line "
                       f"'{MARK}: netsel.csms_bind'):\n" + _report(found))


def test_no_literal_all_interfaces_address():
    found = [f"{rel}:{i}: {line.strip()}" for rel, p in _listener_sources() for i, line in enumerate(_lines(p), 1)
             if ALL_INTERFACES.search(line) and MARK not in line]
    assert not found, f"a literal all-networks bind address (end the line with '# {MARK}' if it is not a bind):\n" + _report(found)


def test_bind_rule_catches_what_it_should():
    assert bind_problems("a.py", 'app.run(host="0.0.0.0", port=5)\n')
    assert bind_problems("a.py", 'socketio.run(app,\n    host="",\n    port=1)\n')
    assert bind_problems("a.py", "srv = HTTPServer((addr, 80), H)\n")
    assert not bind_problems("a.py", 'app.run(host="127.0.0.1", port=5)\n')
    assert not bind_problems("a.py", 'HOST = "127.0.0.1"\nsocketio.run(app, host=HOST, port=1)\n')
    assert bind_problems("a.py", 'HOST = "0.0.0.0"\nsocketio.run(app, host=HOST, port=1)\n')
    assert not bind_problems("a.py", "await serve(h, self.bound, 9000)  # reviewed-bind: netsel.csms_bind\n")
    assert bind_problems("x.mjs", "server.listen(port, '0.0.0.0')\n")
    assert not bind_problems("x.mjs", "server.listen(0, '127.0.0.1', cb)\n")
    assert not bind_problems("a.py", "ctx.observe(x)\nself._serve()\n")
