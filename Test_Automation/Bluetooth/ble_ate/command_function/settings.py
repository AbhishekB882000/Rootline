"""BLE Command Function settings: the transport details the command sheet does not define.

Kept in ``data/ble_command_function.json`` (spec 2.7 and 11; Word guide 13.1 items 1, 2, 5 and 6).
A missing or unreadable file, or a bad value, falls back to the default below and is reported;
it never stops the window from opening.
"""
from __future__ import annotations

import json
from dataclasses import dataclass, fields
from pathlib import Path
from typing import Any

from .. import config

SETTINGS_FILE = config.APP_DIR / "data" / "ble_command_function.json"

#: How the BLE_START (0x3C) password goes into D5. The sheet doesn't say how a 7-digit
#: password fits one byte (open item), so the only mode is "raw_d5_hex": the operator types
#: the D5 byte in hex and it is sent unchanged.
PASSWORD_ENCODINGS = ("raw_d5_hex",)


@dataclass(frozen=True)
class Settings:
    # GATT characteristics carrying the frames. The window uses the app's existing BLE link,
    # which is bound to ble_ate/config.py; a different value here is reported, not used.
    service_uuid: str = ""
    tx_characteristic: str = config.SET_GATT_TX_CHAR
    rx_characteristic: str = config.SET_GATT_RX_CHAR
    response_timeout_ms: int = 2000      # wait for a reply (spec 2.7 default)
    frame_gap_ms: int = 100              # minimum time from one frame to the next
    retries: int = 0                     # resends of a frame that got no reply
    rx_settle_ms: int = 60               # replies split over notifications: wait this long for the rest
    long_reply_quiet_ms: int = 300       # long replies (logs, scan records): done after this much silence
    ble_start_password_encoding: str = "raw_d5_hex"
    reboot_drop_grace_s: float = 15.0    # after a reboot command: a link still up after this = no reboot
    reconnect_retry_s: float = 5.0       # while waiting for the reconnect, retry connecting this often
    reconnect_settle_s: float = 2.0      # after the reconnect, wait this long before the next frame
    wifi_scan_wait_ms: int = 2000        # 0xE2: time between starting the scan and polling it

    def link_mismatch(self) -> str:
        """Why the configured characteristics are not the ones the link uses ('' = same)."""
        pairs = (("TX", self.tx_characteristic, config.SET_GATT_TX_CHAR),
                 ("RX", self.rx_characteristic, config.SET_GATT_RX_CHAR))
        wrong = [f"{role} {mine} (the link uses {used})" for role, mine, used in pairs if mine.lower() != used.lower()]
        if not wrong:
            return ""
        return ("The BLE Command Function config names " + "; ".join(wrong) + ". Frames still go over the app's "
                "existing link; change the characteristics in ble_ate/config.py to change the link.")


_LIMITS: dict[str, tuple[float, float]] = {
    "response_timeout_ms": (100, 60000), "frame_gap_ms": (0, 10000), "retries": (0, 10),
    "rx_settle_ms": (10, 2000), "long_reply_quiet_ms": (50, 10000), "reboot_drop_grace_s": (1, 600),
    "reconnect_retry_s": (1, 600), "reconnect_settle_s": (0, 60), "wifi_scan_wait_ms": (0, 60000),
}


def load(path: Path = SETTINGS_FILE) -> tuple[Settings, list[str]]:
    """(settings, warnings)."""
    warnings: list[str] = []
    try:
        raw: Any = json.loads(Path(path).read_text(encoding="utf-8"))
    except FileNotFoundError:
        return Settings(), [f"{path.name} not found; using the default BLE Command Function settings."]
    except (OSError, ValueError) as exc:
        return Settings(), [f"Cannot read {path.name} ({exc}); using the default settings."]
    if not isinstance(raw, dict):
        return Settings(), [f"{path.name} is not a JSON object; using the default settings."]
    defaults = Settings()
    values: dict[str, Any] = {}
    for f in fields(Settings):
        if f.name not in raw:
            continue
        value, default = raw[f.name], getattr(defaults, f.name)
        if isinstance(default, str):
            ok = isinstance(value, str)
        else:
            ok = isinstance(value, (int, float)) and not isinstance(value, bool)
            if ok and f.name in _LIMITS:
                low, high = _LIMITS[f.name]
                ok = low <= value <= high
            if ok and isinstance(default, int):
                ok = float(value).is_integer()
                value = int(value)
        if f.name == "ble_start_password_encoding" and value not in PASSWORD_ENCODINGS:
            ok = False
        if ok:
            values[f.name] = value
        else:
            warnings.append(f"{path.name}: {f.name} = {value!r} is not valid; using {default!r}.")
    settings = Settings(**values)
    if mismatch := settings.link_mismatch():
        warnings.append(mismatch)
    return settings, warnings
