"""The Rootline version: the repo's root VERSION file (one source for portal, agent and tools)."""
from __future__ import annotations

import functools
import subprocess
from pathlib import Path

_ROOT = Path(__file__).resolve().parents[3]


def _read_version() -> str:
    try:
        return (_ROOT / "VERSION").read_text(encoding="utf-8").strip() or "0.0.0"
    except OSError:
        return "0.0.0"


APP_VERSION = _read_version()


@functools.lru_cache(maxsize=1)
def git_describe() -> str | None:
    """`git describe --tags --always --dirty`, or None (no git, not a clone, or too slow)."""
    try:
        out = subprocess.run(["git", "describe", "--tags", "--always", "--dirty"], cwd=_ROOT,
                             capture_output=True, text=True, timeout=3, check=False)
    except (OSError, subprocess.SubprocessError):
        return None
    return out.stdout.strip() or None if out.returncode == 0 else None
