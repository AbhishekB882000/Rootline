"""BLE link to the charger for the automatic load, reusing the Bluetooth ATE protocol code.

Reused unchanged from Test_Automation/Bluetooth/ble_ate (its Qt-free modules only; Load_Sim's
window is pywebview, the Bluetooth ATE is PySide6, and they must not share a process):
  config            GATT TX/RX characteristic UUIDs, connect timeout, RX settle time
  commands.model    CommandDefinition (frame layout), PREFIX_BYTES, FF FF FF FF error reply
  commands.parser   match_prefix / payload_of / decode_payload (reply matching and checks)
  codec             from_hex_text (replies sent as hex text), to_hex
  data/commands.json  the definitions of 10AC4F (rated current), 10AC0A/0B/0C (phase voltage)
                      and 10AC14/A7/A9 (measured phase current): type, byte order

Requests follow the Bluetooth ATE's commands/runner.py: send the 4-byte GET (e.g. 10 AC 4F 00),
collect notifications, match header + function, decode once complete. Only one request is
in flight at a time, and nothing here ever sends a SET.
"""
from __future__ import annotations

import logging
import asyncio
import dataclasses
import json
import os
import re
import struct
import sys
import threading
import time

log = logging.getLogger(__name__)

HERE = os.path.dirname(os.path.abspath(__file__))
BLE_ATE_DIR = os.environ.get("ROOTLINE_BLE_ATE_DIR") or os.path.normpath(os.path.join(HERE, "..", "Bluetooth"))
REQUEST_TIMEOUT_S = 1.0  # per GET attempt; the Bluetooth ATE uses 3 s, too long for a 500 ms cycle
REQUEST_RETRIES = 2      # a GET with no reply is sent again this many times before it fails
SCAN_TIMEOUT_S = 5.0

#: Where the load's rated current comes from (operator's choice on screen).
#: 10AC86 = the charger's DYNAMIC rated current, which falls as it heats up (operator,
#: 2026-11-14; library: "Dynamic Charging Current Setpoint (Volatile)"). Read as a big-endian
#: float in A, like 10AC4F. If a value is not plausible (1-80 A) the load stops.
RATED_COMMANDS = {
    "10AC86": "10AC86 · dynamic rated current (follows temperature)",
    "10AC4F": "10AC4F · rated current, persistent (fixed)",
}
DEFAULT_RATED = "10AC86"
RATED_CURRENT = DEFAULT_RATED
PHASE_VOLTAGES = ("10AC0A", "10AC0B", "10AC0C")  # R, Y, B (phase-to-neutral)
PHASE_CURRENTS = ("10AC14", "10ACA7", "10ACA9")  # R, Y, B measured AC current
FLOAT_COMMANDS = ("10AC4F", *PHASE_VOLTAGES, *PHASE_CURRENTS)   # must be floats in the library

# The Bluetooth folder is on sys.path only while ble_ate is imported, so none of its
# files can shadow ours.
sys.path.insert(0, BLE_ATE_DIR)
try:
    from ble_ate import config as ble_config
    from ble_ate.codec import from_hex_text, to_hex
    from ble_ate.commands.model import ERROR_REPLY, PREFIX_BYTES, CommandDefinition
    from ble_ate.commands.parser import Match, ParseError, decode_payload, match_prefix, payload_of
    IMPORT_ERROR = ""
except ImportError as error:  # BLE stays unavailable; the CAN features still work
    IMPORT_ERROR = f"Bluetooth ATE code not found in {BLE_ATE_DIR} ({error})."
finally:
    sys.path.remove(BLE_ATE_DIR)


class BleError(RuntimeError):
    """A BLE request or connection failed; the message is shown to the operator."""

    category, cause = "communication", "ble"      # for recovery.classify()


class BleNoReply(BleError):
    """No reply to a GET within the timeout (the kind of failure that is retried)."""


# Windows ERROR_SYSTEM_INTEGRITY_POLICY_VIOLATION: Smart App Control or an Application Control
# (WDAC / App Control for Business) policy refused to load a file. Seen on one laptop for bleak's
# winrt\_winrt.cp312-win_amd64.pyd, which the winrt wheels ship unsigned.
_POLICY_BLOCK = re.compile(r"Application Control policy has blocked|WinError 4551|0x800711C7", re.IGNORECASE)


def describe_error(error, action="BLE"):
    """The operator message for a BLE failure; a Windows policy block gets its cause and remedy."""
    text = str(error) or type(error).__name__
    if not _POLICY_BLOCK.search(text) and getattr(error, "winerror", None) != 4551:
        return f"{action} failed: {text}"
    return (f"{action} failed: Windows blocked the Bluetooth module ({text}). This laptop runs Smart App "
            "Control or an Application Control policy, and it refused bleak's unsigned file "
            "winrt\\_winrt.cp312-win_amd64.pyd. This is not a fault in Load_Sim, and reinstalling does "
            "not help. Run ble_policy_check.bat in the Load_Sim folder and give the report to IT "
            "(README: BLE blocked by Windows). CAN and the rest of Load_Sim still work.")


_MAC = re.compile(r"(?<![0-9A-F])(?:[0-9A-F]{2}[:-]){5}[0-9A-F]{2}(?![0-9A-F])", re.IGNORECASE)


def parse_address(text):
    """The BLE address in `text`: a bare address, or a scan label like
    'INAIRLC00001_5E0B · AC:D9:29:8E:5E:0B · -61 dBm'. '' when it has none."""
    match = _MAC.search(text or "")
    return match.group(0).upper().replace("-", ":") if match else ""


def rated_choice(value):
    """The rated-current command to use for a saved or chosen value. One no longer offered
    (e.g. 10AC85, the LED debug value chosen by mistake before) falls back to the default."""
    value = str(value or "").strip().upper()
    return value if value in RATED_COMMANDS else DEFAULT_RATED


def load_definitions(path=None, rated=DEFAULT_RATED):
    """The library's float commands, plus the chosen rated-current command under the key
    "rated". A rated command the library does not list as a 4-byte float is read with
    10AC4F's format (big-endian float, A)."""
    defs = _library_floats(path)
    if rated not in RATED_COMMANDS:
        raise BleError(f"Unknown rated-current command {rated}.")
    entry = _library_entry(path, rated)
    if entry is not None and entry.data_type == "float" and entry.payload_length == 4 and entry.readable:
        defs["rated"] = entry
    else:
        defs["rated"] = dataclasses.replace(defs["10AC4F"], header=rated, name=f"Rated current ({rated})",
                                            function="get", cardinality="read_only")
    return defs


def _library_entry(path, header):
    path = path or os.path.join(BLE_ATE_DIR, "data", "commands.json")
    try:
        with open(path, encoding="utf-8") as file:
            for entry in json.load(file)["commands"]:
                definition = CommandDefinition.from_dict(entry)
                if definition.header == header:
                    return definition
    except (OSError, ValueError, KeyError, TypeError):
        return None
    return None


def _library_floats(path=None):
    """The float commands this feature uses (rated current, phase voltages, measured phase
    currents) from the Bluetooth ATE command library, checked for the format it relies on
    (Get, 4-byte float)."""
    if IMPORT_ERROR:
        raise BleError(IMPORT_ERROR)
    path = path or os.path.join(BLE_ATE_DIR, "data", "commands.json")
    try:
        with open(path, encoding="utf-8") as file:
            entries = json.load(file)["commands"]
    except (OSError, ValueError, KeyError, TypeError) as error:
        raise BleError(f"Cannot read the BLE command library {path}: {error}") from error
    found = {}
    for entry in entries:
        definition = CommandDefinition.from_dict(entry)
        if definition.header in FLOAT_COMMANDS and definition.header not in found:
            found[definition.header] = definition
    for header in FLOAT_COMMANDS:
        definition = found.get(header)
        if definition is None:
            raise BleError(f"Command {header} is missing from {path}.")
        if definition.data_type != "float" or definition.payload_length != 4 or not definition.readable:
            raise BleError(f"{definition.name} ({header}) is no longer a readable 4-byte float in {path}.")
    return found


def _could_be_reply(buffer, frame):
    """True if `buffer` is our reply or the start of it, raw (10 AC 0A 00 ...) or as hex text
    ("10AC0A00..."). Anything else is a stray reply (e.g. late, to an earlier request)."""
    if match_prefix(frame, from_hex_text(buffer)) in (Match.OK, Match.INCOMPLETE):
        return True
    if frame.startswith(buffer) or buffer.startswith(frame):
        return True
    text, expected = buffer.upper(), frame.hex().upper().encode("ascii")
    return expected.startswith(text) or text.startswith(expected)


def decode_float(definition, response):
    """Float from a matched reply, with the definition's byte order. Raises ParseError/ValueError."""
    payload = payload_of(response)
    decode_payload(definition, payload)  # same length / finiteness checks as the Bluetooth ATE
    (value,) = struct.unpack((">" if definition.byte_order == "big" else "<") + "f", payload)
    return value


def decode_int(definition, response):
    """Unsigned integer from a matched 4-byte enum / integer reply. Raises ParseError/ValueError."""
    payload = payload_of(response)
    if len(payload) != 4:
        raise ValueError(f"expected 4 data bytes, got {len(payload)}")
    return int.from_bytes(payload, "big" if definition.byte_order == "big" else "little")


def load_enum(header, path=None):
    """The library's definition of a readable 4-byte enum command (e.g. 10AC56 phase
    configuration, 10AC67 IEC 61851 state). Raises BleError if it is missing or not that."""
    if IMPORT_ERROR:
        raise BleError(IMPORT_ERROR)
    entry = _library_entry(path, header)
    if entry is None:
        raise BleError(f"Command {header} is missing from the BLE command library.")
    if entry.data_type != "enum" or entry.payload_length != 4 or not entry.readable:
        raise BleError(f"{entry.name} ({header}) is not a readable 4-byte enum in the BLE command library.")
    return entry


class BleLink:
    """Owns one bleak connection on a private asyncio thread. `on_state(state, detail)` is
    called from that thread with state 'disconnected' | 'connecting' | 'connected' | 'error'."""

    def __init__(self, on_state=None):
        self._on_state = on_state or (lambda state, detail: None)
        self._loop = asyncio.new_event_loop()
        self._thread = threading.Thread(target=self._loop.run_forever, name="ble-link", daemon=True)
        self._thread.start()
        self._client = None
        self._tx = None
        self._rx = bytearray()
        self._rx_event = None
        self._lock = None
        self.address = ""
        self._call(self._init_loop_objects()).result(5)

    async def _init_loop_objects(self):
        self._rx_event = asyncio.Event()
        self._lock = asyncio.Lock()
        self._link_lock = asyncio.Lock()     # the operator and a recovering run may both connect

    @property
    def connected(self):
        client = self._client
        return client is not None and client.is_connected and self._tx is not None

    def _call(self, coroutine):
        return asyncio.run_coroutine_threadsafe(coroutine, self._loop)

    # ---- public (any thread) ---------------------------------------------------

    def scan(self, timeout_s=SCAN_TIMEOUT_S):
        """Future -> [(address, name, rssi)], strongest first."""
        return self._call(self._scan(timeout_s))

    def connect(self, address):
        return self._call(self._locked(self._connect(address)))

    def disconnect(self):
        return self._call(self._locked(self._disconnect()))

    def read_float(self, definition, timeout_s=REQUEST_TIMEOUT_S, retries=REQUEST_RETRIES, on_retry=None):
        """Blocking GET of a float command; raises BleError with the reason.

        A GET with no reply is sent again, up to `retries` more times (one request at a time:
        each attempt finishes or times out before the next starts). `on_retry(attempt, error)`
        is told about each retry. Error replies and a lost connection are not retried."""
        response = self._get(definition, timeout_s, retries, on_retry)
        try:
            return decode_float(definition, response)
        except (ParseError, ValueError, struct.error) as error:
            raise BleError(f"{definition.name}: invalid reply {to_hex(response)} ({error}).") from error

    def read_int(self, definition, timeout_s=REQUEST_TIMEOUT_S, retries=REQUEST_RETRIES, on_retry=None):
        """Blocking GET of an enum / integer command (4-byte payload, the definition's byte
        order, unsigned). Same retries as read_float."""
        response = self._get(definition, timeout_s, retries, on_retry)
        try:
            return decode_int(definition, response)
        except (ParseError, ValueError) as error:
            raise BleError(f"{definition.name}: invalid reply {to_hex(response)} ({error}).") from error

    def _get(self, definition, timeout_s, retries, on_retry):
        if not self.connected:
            raise BleError("The charger is not connected over BLE.")
        frame = definition.frame("get", bytes(ble_config.GET_DATA_PADDING))
        for attempt in range(retries + 1):
            future = self._call(self._request(frame, timeout_s))
            try:
                response = future.result(timeout_s + 2.0)
                break
            except BleNoReply as error:
                if attempt >= retries:
                    raise BleNoReply(f"{error} (after {retries} retr{'y' if retries == 1 else 'ies'})") from error
                if on_retry is not None:
                    on_retry(attempt + 1, error)
            except BleError:
                raise
            except Exception as error:  # bleak / WinRT errors, or the loop not answering
                future.cancel()
                raise BleError(f"{definition.name}: {error or type(error).__name__}") from error
        return response

    def close(self):
        if self._thread.is_alive():
            try:
                self._call(self._disconnect()).result(ble_config.DISCONNECT_TIMEOUT_S + 2 if not IMPORT_ERROR else 5)
            except Exception:
                log.debug("disconnect at close: the link may already be gone", exc_info=True)  # reviewed
            self._loop.call_soon_threadsafe(self._loop.stop)
            self._thread.join(5)
        if not self._thread.is_alive() and not self._loop.is_closed():
            self._loop.close()

    # ---- BLE thread --------------------------------------------------------------

    async def _scan(self, timeout_s):
        from bleak import BleakScanner
        found = await BleakScanner.discover(timeout=timeout_s, return_adv=True)
        devices = [(device.address.upper(), (adv.local_name or device.name or "").strip(), adv.rssi)
                   for device, adv in found.values()]
        return sorted(devices, key=lambda item: item[2], reverse=True)

    async def _locked(self, coroutine):
        try:
            async with self._link_lock:
                return await coroutine
        finally:
            coroutine.close()               # cancelled while waiting for the lock: never started

    async def _connect(self, address):
        from bleak import BleakClient
        await self._disconnect()
        self._on_state("connecting", f"Connecting to {address}…")
        client = BleakClient(address, disconnected_callback=self._on_disconnected,
                             timeout=ble_config.CONNECT_TIMEOUT_S)
        try:
            await client.connect()
            tx = client.services.get_characteristic(ble_config.SET_GATT_TX_CHAR)
            rx = client.services.get_characteristic(ble_config.SET_GATT_RX_CHAR)
            if tx is None or rx is None:
                raise BleError("The device does not expose the charger TX/RX characteristics.")
            await client.start_notify(rx, self._on_notify)
        except BaseException as error:
            try:
                await client.disconnect()
            except Exception:
                log.debug("cleanup after a failed connect: that error is raised just below", exc_info=True)  # reviewed
            self._on_state("error", f"BLE connection to {address} failed: {error or type(error).__name__}")
            raise
        self._client, self._tx, self.address = client, tx, address
        self._on_state("connected", f"Connected to {address}.")

    async def _disconnect(self):
        client, self._client, self._tx = self._client, None, None
        if client is not None:
            try:
                await asyncio.wait_for(client.disconnect(), ble_config.DISCONNECT_TIMEOUT_S)
            except Exception:
                log.debug("disconnect at close: the link may already be gone", exc_info=True)  # reviewed
            self._on_state("disconnected", "BLE disconnected.")

    def _on_disconnected(self, client):
        if client is self._client:  # not a disconnect we asked for
            self._client, self._tx = None, None
            self._rx_event.set()  # wake a waiting request
            self._on_state("disconnected", "The charger dropped the BLE connection.")

    def _on_notify(self, _sender, data):
        self._rx.extend(data)
        self._rx_event.set()

    async def _request(self, frame, timeout_s):
        async with self._lock:  # one request in flight, like the Bluetooth ATE runner
            client, tx = self._client, self._tx
            if client is None or tx is None or not client.is_connected:
                raise BleError("The charger is not connected over BLE.")
            self._rx.clear()
            self._rx_event.clear()
            await client.write_gatt_char(tx, frame, response="write" in tx.properties)
            deadline = time.monotonic() + timeout_s
            settle_s = ble_config.RX_COALESCE_MS / 1000
            issue = ""
            while True:
                response = from_hex_text(bytes(self._rx))
                if response.startswith(ERROR_REPLY):
                    raise BleError(f"{to_hex(frame)}: the charger replied FF FF FF FF (command rejected).")
                if match_prefix(frame, response) is Match.OK and len(response) >= PREFIX_BYTES + 4:
                    if payload_of(response) == ERROR_REPLY:
                        raise BleError(f"{to_hex(frame)}: the charger returned the error code FF FF FF FF.")
                    return response
                if self._client is not client:
                    raise BleError("The charger dropped the BLE connection during a request.")
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    detail = f" Last other reply: {issue}." if issue else ""
                    raise BleNoReply(f"No reply to {to_hex(frame)} within {timeout_s:g} s.{detail}")
                self._rx_event.clear()
                try:
                    await asyncio.wait_for(self._rx_event.wait(), min(remaining, settle_s))
                except asyncio.TimeoutError:
                    # Quiet. Drop the bytes only if they can't be (the start of) OUR reply: a late or
                    # split reply to this request is kept. (It used to be dropped here when it came
                    # in near the deadline -- "No reply ... Last reply: 10 AC 0A 00 43 7B 1E 77".)
                    if self._rx and not _could_be_reply(bytes(self._rx), frame):
                        issue = to_hex(from_hex_text(bytes(self._rx)))
                        self._rx.clear()
