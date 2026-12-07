"""The test values, and what the charger under test supports.

The second part is the PICS of the test plan (Appendix A): it decides which cases apply.
Most of it is read from the charger's configuration, and the rest is asked once.
"""

from __future__ import annotations

import copy
import json
import logging
import os
import threading
from pathlib import Path

LOGGER = logging.getLogger("csms")

# name: (default, lowest, highest) for a number, or (default, longest) for a text.
# The test plan (Appendix D) asks for a deviation of 4 s, 1 s for meter values, and for
# every other time to be more than the deviation + 2 s.
NUMBERS = {
    "connector_id": (1, 1, 100),
    "heartbeat": (30, 7, 3600),
    "meter_interval": (10, 7, 600),
    "clock_interval": (30, 7, 900),
    "connection_timeout": (30, 7, 600),
    "transaction_duration": (15, 7, 600),
    "deviation": (4, 0, 30),
    "meter_deviation": (1, 0, 10),
    "message_timeout": (30, 5, 300),
    "reboot_timeout": (240, 30, 1800),
    "manual_timeout": (300, 30, 3600),
    "reservation_s": (60, 10, 3600),
    "schedule_duration": (300, 60, 86400),
    "stack_level": (0, 0, 100),
    "phases": (3, 1, 3),
}
TEXTS = {
    "tag1": ("", 20),
    "tag2": ("", 20),
    "invalid_tag": ("INVALID-TAG", 20),
    "parent_tag": ("OCA-PARENT", 20),
    "upload_url": ("", 512),
    "firmware_url": ("", 512),
    "bad_firmware_url": ("", 512),
    "signing_certificate": ("", 5500),
    "signature": ("", 800),
    "bad_signature": ("", 800),
}
RATE_UNITS = ("A", "W")
DEFAULTS = {
    **{name: spec[0] for name, spec in NUMBERS.items()},
    **{name: spec[0] for name, spec in TEXTS.items()},
    "rate_unit": "A",
}


def _has(config, key) -> bool:
    return key in config


def _is_true(config, key) -> bool:
    return str((config.get(key) or {}).get("value")).strip().lower() == "true"


def _profile(name):
    def detect(config):
        item = config.get("SupportedFeatureProfiles")
        if item is None:
            return None
        return name in [p.strip() for p in str(item.get("value") or "").split(",")]

    return detect


# key: (PICS number, question, default, how to read it from the configuration or None)
FEATURES = {
    "fixed_cable": ("", "The cable is fixed to the charger", False, None),
    "local_start": ("C-07", "A card or button can start charging", True, None),
    "local_stop": ("C-08", "A card or button can stop charging", True, None),
    "reader": (
        "AQ-11",
        "Authorising doesn't need the car to be plugged in",
        True,
        None,
    ),
    "cable_lock": (
        "AQ-2",
        "The car can't be plugged in before authorising",
        False,
        None,
    ),
    "socket_lock": ("AQ-9", "The socket locks the plug automatically", False, None),
    "stops_before_power_off": (
        "AQ-7",
        "At a power cut it reports the stop before it goes down (backup power)",
        False,
        None,
    ),
    "cache": (
        "C-04",
        "Authorization cache",
        False,
        lambda c: _has(c, "AuthorizationCacheEnabled"),
    ),
    "unknown_offline": (
        "C-02",
        "Accepts unknown tags while offline",
        False,
        lambda c: _has(c, "AllowOfflineTxForUnknownId"),
    ),
    "local_list": (
        "LA-0",
        "Local authorization list",
        False,
        _profile("LocalAuthListManagement"),
    ),
    "reservation": ("R-0", "Reservations", False, _profile("Reservation")),
    "reserve_zero": (
        "R-1",
        "Reserving the whole charger",
        False,
        lambda c: _is_true(c, "ReserveConnectorZeroSupported"),
    ),
    "trigger": ("RT-0", "Remote trigger", False, _profile("RemoteTrigger")),
    "smart_charging": ("", "Smart charging", False, _profile("SmartCharging")),
    "firmware": ("", "Firmware management", False, _profile("FirmwareManagement")),
    "security": (
        "C-11",
        "Security extension (profiles, certificates, security log)",
        False,
        lambda c: _has(c, "SecurityProfile"),
    ),
}


class OcaSettings:
    def __init__(self, data_dir: Path):
        self._path = Path(data_dir) / "oca.json"
        self._lock = threading.Lock()
        self._values = dict(DEFAULTS)
        self._features: dict[str, dict[str, bool]] = {}
        # The charger's Basic auth password. Never written to disk.
        self.password = ""
        self._load()

    def _load(self) -> None:
        try:
            saved = json.loads(self._path.read_text(encoding="utf-8"))
            values, features = saved["values"], saved["features"]
        except (OSError, ValueError, KeyError, TypeError):
            return
        if isinstance(values, dict):
            for name, value in values.items():
                if name in DEFAULTS and not self._bad(name, value):
                    self._values[name] = value
        if isinstance(features, dict):
            self._features = {
                station: {k: v for k, v in chosen.items() if k in FEATURES}
                for station, chosen in features.items()
                if isinstance(chosen, dict)
                and all(isinstance(v, bool) for v in chosen.values())
            }

    def _save(self) -> None:
        data = {"values": self._values, "features": self._features}
        temporary = self._path.with_suffix(".tmp")
        try:
            self._path.parent.mkdir(parents=True, exist_ok=True)
            temporary.write_text(json.dumps(data, indent=2), encoding="utf-8")
            os.replace(temporary, self._path)
        except OSError:
            LOGGER.exception("Could not save the OCA test settings")

    @staticmethod
    def _bad(name, value) -> bool:
        if name in NUMBERS:
            _, low, high = NUMBERS[name]
            number = isinstance(value, int) and not isinstance(value, bool)
            return not (number and low <= value <= high)
        if name in TEXTS:
            return not isinstance(value, str) or len(value) > TEXTS[name][1]
        return value not in RATE_UNITS

    def values(self) -> dict:
        with self._lock:
            return dict(self._values)

    def update(self, values: dict) -> list[str]:
        """Apply the values, or apply nothing and return what was invalid."""
        values = dict(values)
        password = values.pop("password", None)
        bad = [n for n, v in values.items() if n not in DEFAULTS or self._bad(n, v)]
        if password is not None and (
            not isinstance(password, str) or len(password) > 40
        ):
            bad.append("password")
        if bad:
            return bad
        with self._lock:
            self._values.update(values)
            if password is not None:
                self.password = password
            self._save()
        return []

    def set_features(self, station_id: str, chosen: dict) -> bool:
        """None goes back to what the charger's configuration says."""
        if any(
            k not in FEATURES or not (v is None or isinstance(v, bool))
            for k, v in chosen.items()
        ):
            return False
        with self._lock:
            mine = self._features.setdefault(station_id, {})
            for key, value in chosen.items():
                if value is None:
                    mine.pop(key, None)
                else:
                    mine[key] = value
            self._save()
        return True

    def features(self, station_id: str, config: dict) -> list[dict]:
        with self._lock:
            chosen = copy.deepcopy(self._features.get(station_id, {}))
        result = []
        for key, (number, label, default, detect) in FEATURES.items():
            detected = detect(config) if detect and config else None
            value = chosen.get(key, default if detected is None else detected)
            source = "set" if key in chosen else "default"
            if key not in chosen and detected is not None:
                source = "read"
            result.append(
                {
                    "key": key,
                    "number": number,
                    "label": label,
                    "value": value,
                    "source": source,
                }
            )
        return result
