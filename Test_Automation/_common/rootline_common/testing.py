"""Test helpers shared by every tool's tests (pytest or unittest).

pytest, in a tool's ``tests/conftest.py``::

    from rootline_common.testing import cfg_dir, data_root  # noqa: F401  (fixtures)

unittest::

    with temp_rootline(Path(tmp)) as (cfg, root): ...

Both point ROOTLINE_CONFIG_DIR at a temp folder (config.json, app logs, certs), so tests never
touch %APPDATA%\\Rootline, and configure a data root whose path has a space, '&' and a non-ASCII
character. ``snapshot(folder)`` lists a folder's files, for "nothing was written under the
install folder" checks.
"""
from __future__ import annotations

import contextlib
import os
from pathlib import Path
from typing import Iterator

try:
    import pytest
except ImportError:          # unittest-only venvs
    pytest = None

SKIP_DIRS = frozenset({".venv", "__pycache__", ".pytest_cache", ".git", "node_modules", ".mypy_cache"})
CONFIG_ENV = "ROOTLINE_CONFIG_DIR"


def _make_cfg(base: Path) -> Path:
    d = base / "appdata Rootline"
    d.mkdir(parents=True, exist_ok=True)
    return d


def _set_root(base: Path) -> Path:
    from rootline_common import config
    root = base / "Test Tools & Rigs" / "Données é"
    config.set_data_root(root, actor="TEST\\tester")
    return root


@contextlib.contextmanager
def temp_rootline(base: os.PathLike[str] | str, *, with_data_root: bool = True) -> Iterator[tuple[Path, Path | None]]:
    """(config folder, data root or None) under ``base``; ROOTLINE_CONFIG_DIR restored afterwards."""
    base = Path(base)
    old = os.environ.get(CONFIG_ENV)
    cfg = _make_cfg(base)
    os.environ[CONFIG_ENV] = str(cfg)
    try:
        yield cfg, (_set_root(base) if with_data_root else None)
    finally:
        if old is None:
            os.environ.pop(CONFIG_ENV, None)
        else:
            os.environ[CONFIG_ENV] = old


if pytest is not None:
    @pytest.fixture()
    def cfg_dir(tmp_path, monkeypatch):
        d = _make_cfg(tmp_path)
        monkeypatch.setenv(CONFIG_ENV, str(d))
        return d

    @pytest.fixture()
    def data_root(tmp_path, cfg_dir):
        return _set_root(tmp_path)


def snapshot(folder: os.PathLike[str] | str) -> dict[str, tuple[int, int]]:
    """{relative path: (size, mtime_ns)} of every file under ``folder``, skipping SKIP_DIRS."""
    base = Path(folder)
    out: dict[str, tuple[int, int]] = {}
    for dirpath, dirnames, filenames in os.walk(base):
        dirnames[:] = [d for d in dirnames if d not in SKIP_DIRS]
        for name in filenames:
            p = Path(dirpath) / name
            st = p.stat()
            out[str(p.relative_to(base))] = (st.st_size, st.st_mtime_ns)
    return out


def sessions(root: os.PathLike[str] | str, tool_code: str) -> list[Path]:
    """The session folders of ``tool_code`` under the data root, oldest first."""
    base = Path(root) / tool_code
    return sorted((p for p in base.glob("*/*") if p.is_dir()), key=lambda p: p.name) if base.is_dir() else []
