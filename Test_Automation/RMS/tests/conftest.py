"""Every RMS test gets its own config.json folder (ROOTLINE_CONFIG_DIR), never the
PC's real %APPDATA%\\Rootline: saved profiles and settings live in config.json now."""

import pytest

from rootline_common.testing import cfg_dir, data_root  # noqa: F401  (fixtures)


@pytest.fixture(autouse=True)
def _private_config(cfg_dir):  # noqa: F811
    return cfg_dir
