"""Multi-frame procedures documented in the command sheet (spec Section 5), as service jobs.

The serial number / BLE name (0x4B, 0x5B), RMS URL (0xDD), FTP URLs (0xDA-0xDC) and the
authorization key (0xD6) are ASCII SETs (operations.ascii_plan); the log GETs (0x68, 0x70)
take their offset and count in the GET request. The procedures here need more than one command.
"""
from __future__ import annotations

from dataclasses import dataclass

from . import codec, operations
from .registry import Command, Registry
from .service import CommandService, Job, LogEntry, Pause, Result
from .settings import Settings

BLE_START, BLE_STOP = 0x01, 0x10     # 0x3C D4 (sheet: start 0x01, stop 0x10)
WIFI_SCAN_RUNNING, WIFI_SCAN_BUSY = 0x01, 0x02
WIFI_MAX_RESULTS = 0x0A
SSID_BYTES = 32


# ---- BLE session (0x3C) ------------------------------------------------------

def password_byte(text: str, settings: Settings) -> int:
    """D5 for 0x3C. Only "raw_d5_hex" exists: the encoding of the 7-digit password into one
    byte is not documented (open item), so the operator gives the byte itself."""
    if settings.ble_start_password_encoding != "raw_d5_hex":
        raise codec.CodecError(f"Password encoding {settings.ble_start_password_encoding!r} is not implemented.")
    digits = text.strip().removeprefix("0x").removeprefix("0X")
    if not digits:
        raise codec.CodecError("Type the D5 password byte in hex (e.g. 87).")
    try:
        value = int(digits, 16)
    except ValueError:
        raise codec.CodecError(f"{text!r} is not a hex byte.") from None
    if not 0 <= value <= 0xFF:
        raise codec.CodecError("D5 is one byte: 00 to FF.")
    return value


def session_frame(start: bool, password: int) -> bytes:
    return codec.build_frame(0x3C, 0x01, bytes((BLE_START if start else BLE_STOP, password, 0, 0)))


# ---- appointment charging (0x58 -> 0x6C -> 0x6D -> verify -> 0x6E) ---------------

def appointment_job(service: CommandService, registry: Registry, time_data: bytes, date_data: bytes,
                    charge_time_data: bytes | None) -> Job:
    steps: list[tuple[Command, bytes]] = []
    if charge_time_data is not None:
        steps.append((registry.by_id("0x58"), codec.build_frame(0x58, 0x01, charge_time_data)))
    steps += [(registry.by_id("0x6C"), codec.build_frame(0x6C, 0x01, time_data)),
              (registry.by_id("0x6D"), codec.build_frame(0x6D, 0x01, date_data))]
    for command, frame in steps:
        entry = yield from service.exchange(command, "SET", frame)
        if not entry.result.good:
            return service._outcome(entry.result, f"{command.id} SET failed: {entry.message or entry.result.value}")
    checks = []
    for cid, sent in (("0x6C", time_data), ("0x6D", date_data)):
        command = registry.by_id(cid)
        back = yield from service.exchange(command, "GET", codec.get_frame(command.code, 0x00))
        same = back.rx is not None and back.rx[4:8] == sent
        checks.append(f"{cid} {'matches' if same else 'DIFFERS'}: {back.decoded or back.result.value}")
        if not same:
            return service._outcome(Result.VERIFY_FAIL, "; ".join(checks) + ". Appointment not enabled.")
    enable = registry.by_id("0x6E")
    entry = yield from service.exchange(enable, "SET", codec.build_frame(0x6E, 0x01, bytes((0, 0, 0, 0x01))))
    if not entry.result.good:
        return service._outcome(entry.result, "; ".join(checks) + f"; 0x6E enable failed: {entry.message}")
    return service._outcome(Result.VERIFY_PASS, "; ".join(checks) + "; appointment enabled (0x6E D7 = 01).")


# ---- Wi-Fi scan and join (0xE2, then 0x63 + 0x61) ----------------------------------

@dataclass(frozen=True)
class WifiNetwork:
    index: int
    rssi: int
    security: int
    channel: int
    ssid: str
    raw: bytes


def parse_scan_record(reply: bytes) -> WifiNetwork | None:
    """A fetched result: D4 index, D5 RSSI (signed dBm), D6 security, D7 channel, then a
    32-byte NUL-padded SSID (sheet: 40-byte record). The exact offsets are not documented
    beyond that; the raw bytes are always kept."""
    if len(reply) < codec.FRAME_LEN:
        return None
    body = reply[codec.FRAME_LEN:codec.FRAME_LEN + SSID_BYTES]
    rssi = reply[5] - 256 if reply[5] > 127 else reply[5]
    return WifiNetwork(reply[4], rssi, reply[6], reply[7], codec.printable(body.split(b"\0")[0]), bytes(reply))


def wifi_scan_job(service: CommandService, registry: Registry, settings: Settings) -> Job:
    scan = registry.by_id("0xE2")
    start = yield from service.exchange(scan, "ACTION", codec.build_frame(0xE2, 0x00), long_reply=False)
    if not start.result.good or start.rx is None:
        return service._outcome(start.result, f"Scan did not start: {start.message or start.result.value}")
    state = {WIFI_SCAN_RUNNING: "running", WIFI_SCAN_BUSY: "busy (download)"}.get(start.rx[4], f"0x{start.rx[4]:02X}")
    if start.rx[4] == WIFI_SCAN_BUSY:
        return service._outcome(Result.ERROR, "The charger is busy (D4 = 0x02); try again later.")
    yield Pause(settings.wifi_scan_wait_ms / 1000)
    poll = yield from service.exchange(scan, "GET", codec.build_frame(0xE2, 0xFF), long_reply=False)
    if not poll.result.good or poll.rx is None:
        return service._outcome(poll.result, f"Poll failed: {poll.message or poll.result.value}")
    count = min(poll.rx[5], WIFI_MAX_RESULTS)
    networks: list[WifiNetwork] = []
    for n in range(1, count + 1):
        entry: LogEntry = yield from service.exchange(scan, "GET", codec.build_frame(0xE2, n), long_reply=True)
        if entry.result.good and entry.rx:
            record = parse_scan_record(entry.rx)
            if record:
                networks.append(record)
    return service._outcome(Result.OK, f"Scan {state}; poll state 0x{poll.rx[4]:02X}, {poll.rx[5]} result(s); "
                                       f"{len(networks)} fetched.", data=networks)


def wifi_join_job(service: CommandService, registry: Registry, ssid: str, password: str) -> Job:
    for cid, text in (("0x63", ssid), ("0x61", password)):
        command = registry.by_id(cid)
        plan = operations.ascii_plan(command, text)
        for frame in plan.frames:
            entry = yield from service.exchange(command, "SET", frame)
            if not entry.result.good:
                return service._outcome(entry.result, f"{cid} failed: {entry.message or entry.result.value}")
    return service._outcome(Result.OK, f"SSID {ssid!r} (0x63) and password (0x61) written.")


# ---- factory defaults (0xD7 save, 0x53 D7 = 5 restore) --------------------------------

SAVE_DEFAULTS = codec.build_frame(0xD7, 0x01)
RESTORE_DEFAULTS = codec.build_frame(0x53, 0x01, bytes((0, 0, 0, 0x05)))
