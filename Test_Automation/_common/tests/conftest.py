from __future__ import annotations

import pytest


@pytest.fixture()
def cfg_dir(tmp_path, monkeypatch):
    """ROOTLINE_CONFIG_DIR -> a temp folder, so tests never touch %APPDATA%\\Rootline."""
    d = tmp_path / "appdata Rootline"
    d.mkdir()
    monkeypatch.setenv("ROOTLINE_CONFIG_DIR", str(d))
    return d


@pytest.fixture()
def data_root(tmp_path, cfg_dir):
    """A configured data root whose path has a space, '&' and a non-ASCII character."""
    from rootline_common import config
    root = tmp_path / "Test Tools & Rigs" / "Données é"
    config.set_data_root(root, actor="TEST\\tester")
    return root
