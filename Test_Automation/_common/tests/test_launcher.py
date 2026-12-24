"""launch_tool.cmd re-installs rootline_common when the editable install is missing or points at another
folder (a moved or renamed Rootline / Test_Automation folder) [AUDIT B5].

The check is the Python one-liner in the launcher's ``:check_common``; it is run here as the launcher
runs it, with the folder it must come from as its argument.
"""
from __future__ import annotations

import os
import re
import subprocess
import sys
from pathlib import Path

COMMON = Path(__file__).resolve().parents[1]
LAUNCHER = COMMON / "launch_tool.cmd"


def _launcher() -> str:
    return LAUNCHER.read_text(encoding="utf-8")


def _check_code() -> str:
    block = _launcher().split("\n:check_common", 1)[1]
    m = re.search(r'"%VPY%" -c "(.+?)" "%COMMON%"', block)
    assert m, ":check_common must run the interpreter with the _common folder as its argument"
    return m.group(1)


def _run_check(folder: str | Path, *flags: str, cwd: Path) -> int:
    return subprocess.run([sys.executable, *flags, "-c", _check_code(), str(folder)], cwd=cwd,
                          capture_output=True, timeout=60).returncode


def test_check_passes_for_this_common_folder(tmp_path):
    # The test interpreter has rootline_common installed from this checkout (CI: pip install -e).
    # The launcher passes "%~dp0.": the folder, a separator and ".". A string, as Path() would drop
    # the "."; os.sep, so that it is the same folder on Linux too.
    assert _run_check(str(COMMON) + os.sep + ".", cwd=tmp_path) == 0


def test_check_fails_when_installed_from_another_folder(tmp_path):
    moved = tmp_path / "Rootline (moved)" / "Test_Automation" / "_common"
    moved.mkdir(parents=True)
    assert _run_check(moved, cwd=tmp_path) == 1


def test_check_fails_when_rootline_common_is_missing(tmp_path):
    # -S: no site-packages, so the editable install isn't there, as in a half-built .venv.
    assert _run_check(COMMON, "-S", cwd=tmp_path) == 1


def test_launcher_reinstalls_and_checks_again_before_starting_the_tool():
    text = _launcher()
    main = text.split("\n:create_venv", 1)[0]
    check = main.index("call :check_common")
    assert check < main.index('"%VPY%" %ENTRY% %ARGS%'), "the check runs before the tool starts"
    after = main[check:main.index('"%VPY%" %ENTRY% %ARGS%')]
    assert re.search(r"if errorlevel 1 \(\s*call :install_common\s*if errorlevel 1 goto :setup_failed", after)
    assert after.count("call :check_common") == 2, "checked again after the re-install"
    assert re.search(r':install_common\s+set "STEP=install rootline_common"\s+"%VPY%" -m pip install '
                     r'--disable-pip-version-check --no-deps -e "%COMMON%"', text)
