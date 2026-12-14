"""pytest fixtures and helpers shared by every tool's tests.

In a tool's ``tests/conftest.py``::

    from rootline_common.testing import cfg_dir, data_root  # noqa: F401  (fixtures)

``cfg_dir`` points ROOTLINE_CONFIG_DIR at a temp folder (config.json, app logs, certs), so tests
never touch %APPDATA%\\Rootline. ``data_root`` configures a data root whose path has a space, '&'
and a non-ASCII character. ``snapshot(folder)`` lists a folder's files, for "nothing was written
under the install folder" checks.
"""
from __future__ import annotations

import os
from pathlib import Path

import pytest

SKIP_DIRS = frozenset({".venv", "__pycache__", ".pytest_cache", ".git", "node_modules", ".mypy_cache"})


@pytest.fixture()
def cfg_dir(tmp_path, monkeypatch):
    d = tmp_path / "appdata Rootline"
    d.mkdir()
    monkeypatch.setenv("ROOTLINE_CONFIG_DIR", str(d))
    return d


@pytest.fixture()
def data_root(tmp_path, cfg_dir):
    from rootline_common import config
    root = tmp_path / "Test Tools & Rigs" / "Données é"
    config.set_data_root(root, actor="TEST\\tester")
    return root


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
