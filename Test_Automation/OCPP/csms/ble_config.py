"""Configure the charger over BLE: point it at this CSMS.

Reuses EVAC's BLE driver (``EVAC Testing/evac/drivers/real_ble.py``: the frame codec,
the item table ``config/ble_items.json`` and the busy-charger resend), so the two tools
write the charger the same way. Items (all verified on the bench):

- ``ocpp_server`` 0x64: ``ws://host`` or ``wss://host`` (the prefix chooses TLS)
- ``ocpp_port`` 0x5E, ``ocpp_path`` 0x60, ``ocpp_cpid`` 0x62 (the charger ID)
- ``serial_no`` 0x4B, ``ocpp_status`` 0x73 (0 off, 1 Wi-Fi, 2 SIM / Ethernet)
- ``soft_reset`` 0x3B: the charger restarts and uses the new address

The firmware stores the path but always dials ``/ocpp/<charger ID>`` (bench 2026-12-16,
firmware 35.32.9.77), so the charger ID is what names it here; the path is written as
``ocpp`` to match.

One charger at a time. Calls block (a busy charger can take tens of seconds to answer),
so the screen calls them one after another; a lock keeps two from overlapping.
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
import re
import sys
import threading
import time
from pathlib import Path

LOGGER = logging.getLogger("csms.ble")

EVAC_FOLDER = Path(__file__).resolve().parents[2] / "EVAC Testing"
SETTINGS = (
    "serial_no",
    "ocpp_cpid",
    "ocpp_server",
    "ocpp_port",
    "ocpp_path",
    "ocpp_status",
)
LABELS = {
    "serial_no": "Serial number",
    "ocpp_cpid": "Charger ID",
    "ocpp_server": "OCPP server",
    "ocpp_port": "OCPP port",
    "ocpp_path": "OCPP path (not used: the charger dials /ocpp/<charger ID>)",
    "ocpp_status": "OCPP link",
}
OCPP_LINK = {
    0: "not connected",
    1: "connected over Wi-Fi",
    2: "connected over SIM or Ethernet",
}
PATH = "ocpp"
SCAN_S = 6.0
BUSY_WAIT_S = 30.0
_HOST = re.compile(r"^[A-Za-z0-9]([A-Za-z0-9.-]{0,56}[A-Za-z0-9])?$")
_CHARGER_ID = re.compile(r"^[\x21-\x7e]{1,32}$")
_ADDRESS = re.compile(r"^([0-9A-Fa-f]{2}:){5}[0-9A-Fa-f]{2}$")


class BleError(Exception):
    """Something the screen shows as it is."""


class _Run:
    """What EVAC's driver needs from a run: no profile, the default BLE password."""

    profile: dict = {}
    cfg: dict = {}
    current = None

    class clock:  # noqa: N801 - the attribute name EVAC's driver uses
        sleep = staticmethod(time.sleep)

    def __init__(self, on_event=None):
        self._on_event = on_event

    def publish(self, channel: str, data) -> None:
        # Frames (tx / rx hex) stay out of the network log; link changes and notes go in
        if self._on_event is None or not isinstance(data, dict):
            return
        if data.get("dir") in ("link", "note"):
            level = "problem" if data.get("text") == "lost" else "info"
            self._on_event("BLE", f"Charger BLE: {data.get('text')}", level)


def evac_driver(run, settings: dict):
    """EVAC's BLE driver (the default ``driver_factory``)."""
    if not EVAC_FOLDER.is_dir():
        raise BleError(
            f"EVAC Testing is not installed next to this tool ({EVAC_FOLDER.name})"
        )
    if str(EVAC_FOLDER) not in sys.path:
        sys.path.insert(0, str(EVAC_FOLDER))
    try:
        from evac.drivers.real_ble import BleakBle
    except ImportError as error:
        raise BleError(
            f"Can't load the BLE driver from EVAC Testing: {error}"
        ) from error
    return BleakBle(run, settings)


async def _discover(timeout_s: float) -> list[dict]:
    from bleak import BleakScanner

    found = await BleakScanner.discover(timeout=timeout_s, return_adv=True)
    devices = []
    for device, advert in found.values():
        name = (device.name or advert.local_name or "").strip()
        if name:
            devices.append(
                {"address": device.address, "name": name, "rssi": advert.rssi}
            )
    return sorted(
        devices, key=lambda d: -(d["rssi"] if d["rssi"] is not None else -999)
    )


def bleak_scan(timeout_s: float) -> list[dict]:
    """Named BLE devices nearby, strongest first (the default ``scanner``)."""
    try:
        import bleak  # noqa: F401
    except ImportError as error:
        raise BleError(
            "bleak is not installed: run OCPP_CSMS.bat once to update the tool"
        ) from error
    try:
        return asyncio.run(_discover(timeout_s))
    except OSError as error:
        raise BleError(f"Bluetooth scan failed: {error}. Is Bluetooth on?") from error


def _text(value) -> str:
    return "" if value is None else str(value).strip().strip("\0")


def target(scheme: str, host: str, port, charger_id: str | None) -> dict:
    """The values to write, checked. Raises BleError with what is wrong."""
    if scheme not in ("ws", "wss"):
        raise BleError("The address must start with ws:// or wss://")
    host = _text(host)
    if not _HOST.match(host):
        raise BleError(
            f"{host!r} is not a host name or IP address the charger can store"
        )
    try:
        port = int(port)
    except (TypeError, ValueError):
        raise BleError("The port must be a number") from None
    if not 10 <= port <= 65535:
        raise BleError(
            "The port must be between 10 and 65535 (the charger turns 0-9 into 80)"
        )
    values = {"ocpp_server": f"{scheme}://{host}", "ocpp_port": port, "ocpp_path": PATH}
    charger_id = _text(charger_id)
    if charger_id:
        if not _CHARGER_ID.match(charger_id) or "/" in charger_id:
            raise BleError(
                "The charger ID must be 1-32 printable characters, without spaces or /"
            )
        values["ocpp_cpid"] = charger_id
    return values


class ChargerBle:
    def __init__(self, driver_factory=evac_driver, scanner=bleak_scan, on_event=None):
        self._factory = driver_factory
        self._scanner = scanner
        self._on_event = on_event
        self._lock = threading.Lock()
        self._driver = None
        self._address: str | None = None
        self._name: str | None = None

    def _event(self, text: str, level: str = "info") -> None:
        if self._on_event is not None:
            try:
                self._on_event("BLE", text, level)
            except Exception:  # the log must never break BLE
                LOGGER.exception("Could not record a BLE event")

    @contextlib.contextmanager
    def _take(self):
        if not self._lock.acquire(blocking=False):
            raise BleError("Busy with the charger: wait for the last step to finish")
        try:
            yield
        finally:
            self._lock.release()

    def status(self) -> dict:
        driver = self._driver
        connected = bool(driver is not None and driver.connected())
        return {"connected": connected, "address": self._address, "name": self._name}

    def scan(self, timeout_s: float = SCAN_S) -> list[dict]:
        with self._take():
            self._event(f"Looking for chargers over Bluetooth ({timeout_s:g} s)")
            devices = self._scanner(timeout_s)
            self._event(f"Found {len(devices)} named Bluetooth device(s)")
            return devices

    def connect(self, address: str, name: str | None = None) -> dict:
        address = _text(address)
        if not _ADDRESS.match(address):
            raise BleError(
                "Choose a charger from the list "
                "(a Bluetooth address like AA:BB:CC:DD:EE:FF)"
            )
        with self._take():
            self._close()
            driver = self._factory(
                _Run(self._on_event),
                {
                    "address": address,
                    "busy_wait_s": BUSY_WAIT_S,
                    "reply_timeout_s": 3.0,
                },
            )
            self._event(f"Connecting to {name or address} over Bluetooth")
            try:
                driver.open()
            except (
                Exception
            ) as error:  # noqa: BLE001 - the driver's own errors, shown as they are
                self._event(
                    f"Could not connect to {name or address}: {error}", "problem"
                )
                raise BleError(f"Could not connect over Bluetooth: {error}") from error
            self._driver, self._address, self._name = driver, address, name
            self._event(f"Connected to {name or address} over Bluetooth", "ok")
            return {**self.status(), "settings": self._read_all()}

    def read(self) -> dict:
        with self._take():
            self._need()
            return {**self.status(), "settings": self._read_all()}

    def configure(self, values: dict, restart: bool = False) -> dict:
        """Write ``values`` (from ``target``), read each back, then restart if asked."""
        with self._take():
            driver = self._need()
            rows = []
            for item, wanted in values.items():
                row = {"item": item, "label": LABELS[item], "wanted": wanted}
                try:
                    driver.write(item, wanted)
                    got = driver.read(item)
                # One failed item doesn't stop the rest
                except Exception as error:  # noqa: BLE001
                    row.update(ok=False, read_back=None, error=str(error))
                else:
                    shown = _text(got)
                    row.update(read_back=shown, ok=shown == _text(wanted), error=None)
                    if not row["ok"]:
                        row["error"] = "The charger kept a different value"
                rows.append(row)
                self._event(
                    f"Set {LABELS[item]} to {wanted}: "
                    + ("done" if row["ok"] else f"failed ({row['error']})"),
                    "ok" if row["ok"] else "problem",
                )
            ok = all(row["ok"] for row in rows)
            restarted = False
            if ok and restart:
                try:
                    driver.action("soft_reset")
                    restarted = True
                    self._event(
                        "Restarting the charger so it uses the new address", "ok"
                    )
                except Exception as error:  # noqa: BLE001
                    self._event(f"Could not restart the charger: {error}", "problem")
                    return {
                        "ok": False,
                        "rows": rows,
                        "restarted": False,
                        "error": f"Written, but the restart failed: {error}",
                    }
                self._close()  # it reboots: the BLE link is gone
            return {
                "ok": ok,
                "rows": rows,
                "restarted": restarted,
                "error": (
                    None
                    if ok
                    else "Some values were not stored. Try again; if it repeats, "
                    "restart the charger"
                ),
            }

    def disconnect(self) -> None:
        with self._take():
            self._close()

    # Holding the lock

    def _need(self):
        if self._driver is None or not self._driver.connected():
            raise BleError("Not connected to a charger over Bluetooth: connect first")
        return self._driver

    def _close(self) -> None:
        driver, self._driver = self._driver, None
        if driver is not None:
            try:
                driver.close()
            except Exception:  # noqa: BLE001 - the link may be gone already
                LOGGER.debug("BLE close", exc_info=True)
            self._event("Bluetooth link to the charger closed")
        self._address = self._name = None

    def _read_all(self) -> list[dict]:
        rows = []
        for item in SETTINGS:
            row = {"item": item, "label": LABELS[item]}
            try:
                value = self._driver.read(item)
                if item == "ocpp_status":
                    value = OCPP_LINK.get(value, f"unknown ({value})")
                row.update(value=_text(value), error=None)
            except Exception as error:  # noqa: BLE001 - shown in the row
                row.update(value=None, error=str(error))
            rows.append(row)
        return rows
