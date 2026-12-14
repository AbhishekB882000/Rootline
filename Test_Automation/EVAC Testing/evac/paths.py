"""Folder locations. Everything is relative to the tool's own folder (no absolute paths in source)."""
from __future__ import annotations

import sys
from pathlib import Path

APP_DIR = Path(__file__).resolve().parent.parent
CATALOGUE_FILE = APP_DIR / "catalogue" / "test_catalogue.yaml"
CONFIG_DIR = APP_DIR / "config"
PROFILES_DIR = APP_DIR / "profiles"
RESULTS_DIR = APP_DIR / "Results"
LOG_DIR = APP_DIR / "logs"
DOCS_DIR = APP_DIR / "docs"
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
