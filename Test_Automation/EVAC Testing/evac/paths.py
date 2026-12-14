"""Folder locations. No absolute paths in source.

Read-only inputs live in the tool's own folder (catalogue, config maps, shipped profiles, docs).
Nothing is written there [A1-001/A1-002]:

* runs: one Rootline session each, ``{dataRoot}\\EVAC\\<YYYY-MM>\\<session>\\`` (``results_root()``);
* profiles you save: ``%APPDATA%\\Rootline\\EVAC\\profiles`` (``user_profiles_dir()``);
* certificates: ``certs_dir()`` (the RMS client files and the generated test CA);
* settings and the "RMS certificates installed" record: config.json ``tools.EVAC``;
* the app log: ``%LOCALAPPDATA%\\Rootline\\Logs\\EVAC.log``.
"""
from __future__ import annotations

import sys
from pathlib import Path

from rootline_common import paths as rl_paths
from rootline_common.naming import safe_part

CODE = "EVAC"
APP_DIR = Path(__file__).resolve().parent.parent
CATALOGUE_FILE = APP_DIR / "catalogue" / "test_catalogue.yaml"
CONFIG_DIR = APP_DIR / "config"            # shipped maps, read only
PROFILES_DIR = APP_DIR / "profiles"        # shipped profiles, read only
DOCS_DIR = APP_DIR / "docs"
#: Before Rootline 2 (kept on disk, never written): runs, the cert record, RMS client certificates.
LEGACY_RESULTS_DIR = APP_DIR / "Results"
OLD_CERT_STATE = CONFIG_DIR / "rms_certs_installed.json"
TEST_CA_NAME = "EVAC-test-ca"
TEST_AUTOMATION_DIR = APP_DIR.parent

#: Sibling Rootline tools this module reuses (read-only imports).
SIBLINGS = {
    "bluetooth": TEST_AUTOMATION_DIR / "Bluetooth",
    "load_sim": TEST_AUTOMATION_DIR / "Load_Sim",
    "rms": TEST_AUTOMATION_DIR / "RMS",
    "energy_meter": TEST_AUTOMATION_DIR / "Energy Meter",
    "ev_simulator": TEST_AUTOMATION_DIR / "EV_Simulator",
}


def add_sibling(name: str) -> bool:
    """Put a sibling tool's folder on sys.path (as Calibration's paths.add_sibling_tools does).

    Returns False if the folder is missing, so the caller can fall back quietly."""
    folder = SIBLINGS.get(name)
    if folder is None or not folder.is_dir():
        return False
    text = str(folder)
    if text not in sys.path:
        sys.path.append(text)
    return True


def resolve(path: str | Path | None) -> Path | None:
    """A profile path: absolute paths are kept, relative ones are relative to APP_DIR."""
    if path in (None, ""):
        return None
    p = Path(str(path))
    return p if p.is_absolute() else APP_DIR / p


def resolve_cert(path: str | Path | None) -> Path | None:
    """A certificate path of a profile: absolute paths are kept, relative ones are relative to
    ``certs_dir()``. Their first folder is named as ``migrate_certs`` names it
    (``Prod_RMS_Certs/x.txt`` -> ``certs_dir()\\Prod-RMS-Certs\\x.txt``)."""
    if path in (None, ""):
        return None
    p = Path(str(path))
    if p.is_absolute():
        return p
    first, *rest = p.parts
    return rl_paths.certs_dir().joinpath(safe_part(first, 40), *rest)


def move_out_of_install_folder() -> None:
    """Once, at start: certificate folders in the program folder (``*_Certs``) are copied to
    ``certs_dir()`` (originals kept; the log asks the user to delete them), and
    ``config/rms_certs_installed.json`` moves into config.json ``tools.EVAC.rms_certs_installed``
    with its file paths pointing at the copies. Old runs in ``Results\\`` are left as they are."""
    from rootline_common import migrate
    remap: dict[str, str] = {}
    for folder in sorted(APP_DIR.glob("*_Certs")):
        dest = migrate.migrate_certs(CODE, folder, folder.name) if folder.is_dir() else None
        if dest is not None:
            remap[str(folder)] = str(dest)
    migrate.migrate_settings(CODE, OLD_CERT_STATE, section="rms_certs_installed", remap=remap)


def results_root() -> Path:
    """{dataRoot}\\EVAC (unchecked: Session.start checks the data root). Raises DataRootNotSet."""
    return rl_paths.data_root() / CODE


def user_profiles_dir() -> Path:
    return rl_paths.user_config_dir() / CODE / "profiles"


def test_ca_dir() -> Path:
    """The generated wss:// test CAs (TEST credentials, made by evac/ocpp/certs.py)."""
    return rl_paths.certs_dir() / TEST_CA_NAME
