"""Instrument drivers. Every instrument has one interface and several implementations:
real (wrapping Rootline modules or the instrument's own API), manual (the engineer does it when
prompted) and sim (dry runs). ``DriverSet`` picks one per the profile and falls back."""
from __future__ import annotations

import importlib
import logging

log = logging.getLogger(__name__)

_MODULES = ("sim", "manual", "real_uart", "real_ble", "real_meter", "real_load", "real_scope", "real_prog", "real_net",
            "real_rms", "real_ev", "csms_driver", "boards")
_loaded = False


def load_impls() -> None:
    global _loaded
    if _loaded:
        return
    for name in _MODULES:
        try:
            importlib.import_module(f"evac.drivers.{name}")
        except Exception:                     # a broken optional driver must not stop the app
            log.exception("driver module %s failed to import", name)
    _loaded = True
