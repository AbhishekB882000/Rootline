"""The Bluetooth module's command list, reused read-only, plus the mapping from the catalogue's
logical item names (``serial_no``, ``live_current``...) to command codes.

The registry and codec come from ``Test_Automation/Bluetooth/ble_ate/command_function`` (pure
Python, no Qt). The logical map is ``config/ble_items.json``; a profile can override entries
under ``ble_items``."""
from __future__ import annotations

import logging
import math
import struct
from dataclasses import dataclass
from functools import lru_cache
from typing import Any

from . import paths
from .core.errors import MissingConfig
from .util import read_json

log = logging.getLogger(__name__)


@lru_cache(maxsize=1)
def _modules() -> tuple[Any, Any]:
    if not paths.add_sibling("bluetooth"):
        raise MissingConfig("the Bluetooth module (Test_Automation/Bluetooth) is not present")
    from ble_ate.command_function import codec, registry   # type: ignore[import-not-found]
    return registry, codec


def codec() -> Any:
    return _modules()[1]


@lru_cache(maxsize=1)
def command_registry() -> Any:
    reg_mod, _ = _modules()
    return reg_mod.load()


def available() -> bool:
    try:
        command_registry()
        return True
    except Exception as exc:     # noqa: BLE001 - any failure means "not available"
        log.warning("BLE command list unavailable: %s", exc)
        return False


def command(command_id: str) -> Any:
    """By registry id ('0x1D', '0x94 (D3 0x00)') or by code text ('0x1d', '29')."""
    reg = command_registry()
    try:
        return reg.by_id(command_id)
    except Exception:
        log.debug("not in the Bluetooth ATE registry: the caller falls back to the built-in item", exc_info=True)  # reviewed
    try:
        code = int(str(command_id), 0)
    except ValueError:
        raise MissingConfig(f"no BLE command '{command_id}' in the command list") from None
    found = reg.by_code(code)
    if found is None:
        raise MissingConfig(f"no BLE command 0x{code:02X} in the command list")
    return found


def kind(cmd: Any) -> str:
    """float | uint32 | uint16 | uint8 | ascii | bitfield | unspecified (from the registry's data type)."""
    k = codec().value_kind(cmd)
    if k == "unspecified" and cmd.set_input in ("float32", "uint32", "uint8_d7"):
        return {"float32": "float", "uint32": "uint32", "uint8_d7": "uint8"}[cmd.set_input]
    return k


def range_of(cmd: Any) -> tuple[float, float] | None:
    return codec().limits(cmd)


def get_sub(cmd: Any) -> int:
    return cmd.get_options[0].value if cmd.get_options else 0


def set_sub(cmd: Any) -> int:
    return cmd.set_options[0].value if cmd.set_options else 1


def encode(cmd: Any, value: Any) -> list[bytes]:
    """Value -> the SET frame(s), using the Bluetooth module's codec."""
    c = codec()
    k = kind(cmd)
    if k == "ascii" or cmd.set_input == "ascii_chunked":
        subs = [o.value for o in cmd.set_options] or [1]
        return c.word_frames(cmd.code, subs, c.ascii_bytes(str(value)))
    if k == "float":
        data = c.encode_float32(float(value))
    elif k == "uint8" or cmd.set_input == "uint8_d7":
        data = c.encode_uint8_d7(int(value))
    elif isinstance(value, (bytes, bytearray)):
        data = bytes(value)[:4].rjust(4, b"\0")
    else:
        data = c.encode_uint32(int(value) & 0xFFFFFFFF)
    return [c.build_frame(cmd.code, set_sub(cmd), data)]


def decode(cmd: Any, reply: bytes) -> Any:
    """A GET reply -> a Python value (float / int / str), or the raw bytes when the sheet
    doesn't define the encoding."""
    data = bytes(reply[4:8]) if len(reply) >= 8 else bytes(reply[4:]).ljust(4, b"\0")
    k = kind(cmd)
    if k == "float":
        v = struct.unpack(">f", data)[0]
        return v if math.isfinite(v) else None
    if k in ("uint32", "bitfield"):
        return int.from_bytes(data, "big")
    if k == "uint16":
        return int.from_bytes(data[2:4], "big")
    if k == "uint8":
        return data[3]
    if k == "ascii":
        return data.rstrip(b"\0").decode("ascii", "replace")
    if cmd.code in codec().VERSION_CODES:
        return ".".join(str(b) for b in data)
    if cmd.code == 0x3E:
        return int.from_bytes(data, "big") / 10.0
    return int.from_bytes(data, "big")


# --------------------------------------------------------------------------- logical items

@dataclass
class Item:
    name: str
    codes: list[str]          # one per phase / part; empty = no BLE command for it
    kind: str = ""            # scalar | per_phase | group | action | ascii | log
    data_u8: int | None = None
    note: str = ""
    verified: bool = False
    enc: str = ""             # firmware encoding (overrides the command sheet), see config/ble_items.json
    data: bytes | None = None  # fixed D0..D3 for an action
    read_only: bool = False
    count: int = 0            # records to request (logs)


def _item_table(overrides: dict[str, Any] | None = None) -> dict[str, Any]:
    base = read_json(paths.CONFIG_DIR / "ble_items.json", {}) or {}
    table = dict(base.get("items", {}))
    for k, v in (overrides or {}).items():
        table[k] = v
    return table


def item(name: str, overrides: dict[str, Any] | None = None) -> Item:
    """A logical item, or a command id used directly ('0x1D')."""
    table = _item_table(overrides)
    spec = table.get(name)
    if spec is None:
        if str(name).lower().startswith("0x"):
            return Item(str(name), [str(name)], "scalar", verified=True)
        raise MissingConfig(f"BLE item '{name}' is not in config/ble_items.json")
    codes = spec.get("codes") or ([spec["code"]] if spec.get("code") else [])
    data = bytes.fromhex(str(spec["data"])) if spec.get("data") else None
    return Item(name, [str(c) for c in codes], str(spec.get("kind", "scalar")), spec.get("data_u8"),
                str(spec.get("note", "")), bool(spec.get("verified", False)), str(spec.get("enc", "")),
                data, bool(spec.get("read_only", False)), int(spec.get("count", 0) or 0))


def items_table(overrides: dict[str, Any] | None = None) -> dict[str, Any]:
    return _item_table(overrides)


# --------------------------------------------------------------------------- firmware encodings
# Pure helpers for the encodings the firmware team documented (validation.md, 2026-11-30). They
# need no command sheet, so they are unit-tested on their own.

#: BLE 0x67 D3 / UART 'Gun State -> <name>'.
GUN_STATES = {1: "AVAILABLE", 2: "GUN_CONNECTED", 3: "PREPARING", 4: "CHARGING", 5: "FAULT", 6: "FINISHING",
              7: "EVSE_SUSPENDED", 8: "EV_SUSPENDED", 9: "BOOTING", 10: "CHARGER_UNAVAILABLE", 11: "RESERVE",
              12: "RFID_REJECT"}
#: BLE 0x1C D3 (letters to confirm on a unit).
CP_STATES = {0: "A1", 1: "B1", 2: "C1", 3: "A2", 4: "B2", 5: "C2", 6: "D1", 7: "D2", 8: "F", 9: "E",
             10: "SELF_TEST", 11: "NONE"}

#: Alarm bit -> the name printed after 'Alarm SET Name :  ' (bit 5 is spelt EARTH_LEAKGE on the UART).
ALARM_NAMES: dict[int, str] = {
    0: "MAINS_FAIL", 1: "MAINS_LOW", 2: "MAINS_HIGH", 3: "OUTPUT_CURRENT_HIGH", 4: "EARTH_DETECT", 5: "EARTH_LEAKGE",
    6: "PWM_FAULT", 7: "EM_COMM_FAULT", 8: "RFID_COMM_FAULT", 9: "WIFI_BLE_COMM_FAULT", 10: "LCD_BOARD_COMM_FAULT",
    11: "LED_BOARD_COMM_FAULT", 12: "NE_VOLT_HIGH", 13: "OUTPUT_CURRENT_VERY_HIGH", 14: "EMERGENCY_DETECT",
    15: "SPD_FAIL", 16: "MAINS_VERY_HIGH", 17: "TEMPERATURE_HIGH",
    25: "SYSTEM_PART_SERIAL_NUMBER_CHANGE", 26: "WIFI_SERVER_IP_ADDR_CHANGE", 27: "WIFI_SSID_CHANGE",
    28: "WIFI_CHARGER_ID_CHANGE", 29: "WIFI_PASSWORD_CHANGE", 30: "WIFI_HANDSHAKE_PATH_CHANGE",
    31: "WIFI_PORT_PARAM_CHANGE", 32: "MAINS_RPH_FAIL", 33: "MAINS_RPH_LOW", 34: "MAINS_RPH_HIGH",
    35: "MAINS_YPH_FAIL", 36: "MAINS_YPH_LOW", 37: "MAINS_YPH_HIGH", 38: "MAINS_BPH_FAIL", 39: "MAINS_BPH_LOW",
    40: "MAINS_BPH_HIGH", 41: "OP_CURRENT_R_HIGH", 42: "OP_CURRENT_Y_HIGH", 43: "OP_CURRENT_B_HIGH",
    44: "EM_IC_1_COMM_FAULT", 45: "EM_IC_2_COMM_FAULT", 46: "LORA_COMM_FAULT", 47: "PWM_GUN_2", 48: "SD_CARD_FAULT",
    49: "ENCRYPTION_IC_FAULT", 50: "EXT_EEP_COMM_FAULT", 51: "EXT_RS485_COMM_FAULT", 52: "WELD_DETECTION_FAULT",
    53: "SERVO_LOCK_FAIL", 54: "GRID_MAX_CURRENT_REACHED", 55: "CHARGER_MIN_CURRENT_REACHED", 56: "GSM_COMM_FAULT",
    57: "CHARGER_ZERO_CURRENT",
}
STATUS_BITS = {18: "TRACK_TEMP_DERATE", 19: "TRACK_TEMP_RECOVERY"}     # status only, never alarms
ALARM_BIT = {name: bit for bit, name in ALARM_NAMES.items()}
ALARM_BIT["EARTH_LEAKAGE"] = 5                                         # the BLE sheet's spelling


def canonical_alarm(name: str) -> str:
    """One spelling per alarm (the UART one), so UART, BLE and logs compare equal."""
    n = str(name).strip().upper()
    return ALARM_NAMES.get(ALARM_BIT.get(n, -1), n)


def alarm_names(word: int) -> list[str]:
    """64-bit alarm word -> the active alarm names (status bits 18/19 left out)."""
    return [ALARM_NAMES[b] for b in sorted(ALARM_NAMES) if word >> b & 1]


def decode_data(enc: str, data: bytes) -> Any:
    """D0..D3 -> a value for the scalar encodings."""
    d = bytes(data[:4]).ljust(4, b"\0")
    if enc == "f32":
        v = struct.unpack(">f", d)[0]
        return round(v, 6) if math.isfinite(v) else None
    if enc == "u32":
        return int.from_bytes(d, "big")
    if enc == "i32":
        return int.from_bytes(d, "big", signed=True)
    if enc == "u32_10wh":
        return round(int.from_bytes(d, "big") / 100.0, 2)          # kWh
    if enc == "version":
        return ".".join(str(b) for b in d)
    if enc == "bl_version":
        # 0x8A bootloader: D5.D6.D4.D7 (10 AC 8A 00 00 23 19 0E = 35.25.0.14, as RMS 53.1.6 '35.25.00.14')
        return f"{d[1]}.{d[2]}.{d[0]}.{d[3]}"
    if enc == "gun_state":
        return GUN_STATES.get(d[3], f"UNKNOWN_{d[3]}")
    if enc == "cp_state":
        return CP_STATES.get(d[3], f"UNKNOWN_{d[3]}")
    if enc == "ip4":
        return ".".join(str(b) for b in d)
    if enc == "d6":
        return d[2]
    if enc == "d7":
        return d[3]
    raise ValueError(f"no scalar decoder for '{enc}'")


def encode_data(enc: str, value: Any) -> bytes:
    if enc == "f32":
        return struct.pack(">f", float(value))
    if enc == "u32":
        return int(value).to_bytes(4, "big")
    if enc == "i32":
        return int(value).to_bytes(4, "big", signed=True)
    if enc == "u32_10wh":
        return int(round(float(value) * 100)).to_bytes(4, "big")
    if enc == "ip4":
        parts = [int(x) for x in str(value).split(".")]
        if len(parts) != 4 or any(not 0 <= p <= 255 for p in parts):
            raise ValueError(f"not an IPv4 address: {value!r}")
        return bytes(parts)
    raise ValueError(f"no scalar encoder for '{enc}'")


def chunk_frames(code: int, text: str, chunks: int) -> list[bytes]:
    """0x64 / 0x60 (32 chunks) and 0xD6 (16 chunks): '10 AC <code> <chunk 1..n> c1 c2 c3 c4', NUL padded.
    Every chunk is sent so a shorter value clears the old tail."""
    raw = str(text).encode("ascii")
    if len(raw) > 4 * chunks:
        raise ValueError(f"too long: {len(raw)} characters, at most {4 * chunks}")
    raw = raw.ljust(4 * chunks, b"\0")
    return [bytes((0x10, 0xAC, code, i + 1)) + raw[4 * i:4 * i + 4] for i in range(chunks)]


def indexed_frames(code: int, text: str, max_len: int = 128) -> list[bytes]:
    """0xDD RMS URL: '10 AC DD 01 <II> c1 c2 c3', II from 1 at offset (II-1)*3, then II = FF commits.
    The Bluetooth module's codec builds the frames (one implementation of the protocol)."""
    c = codec()
    return list(c.indexed_frames(code, 0x01, str(text).encode("ascii"), max_len))


def chunk_text(reply: bytes) -> str:
    body = bytes(reply[4:])
    return body.split(b"\0")[0].decode("ascii", "replace")


def start_stop_frame(start: bool, password: int) -> bytes:
    """0x3C: start '10 AC 3C 01 01 <pw 3 bytes>', stop '10 AC 3C 01 10 <pw 3 bytes>'."""
    return bytes((0x10, 0xAC, 0x3C, 0x01, 0x01 if start else 0x10)) + (int(password) & 0xFFFFFF).to_bytes(3, "big")


def serial_mac(reply: bytes) -> tuple[str, str]:
    """0xE1 reply '<system serial>|<MAC>' -> (serial, MAC)."""
    text = bytes(reply[4:]).split(b"\0")[0].decode("ascii", "replace").strip()
    serial, _, mac = text.partition("|")
    return serial.strip(), mac.strip().upper()


def _stamp(h: int, m: int, s: int, year: int, month0: int, day: int) -> str:
    y = year + 2000 if year < 100 else year + 1900          # raw RTC byte: 2-digit or since 1900 (Bench)
    return f"{y:04d}-{month0 + 1:02d}-{day:02d} {h:02d}:{m:02d}:{s:02d}"


def decode_session_records(data: bytes) -> list[dict[str, Any]]:
    """0x68 replies: 26-byte records '7C hh mm ss 00 23 YY MM DD 00 23 hh mm ss 00 23 YY MM DD 00 23 E E E E 25'.
    Newest first. Energy u32 big-endian in 10 Wh. No stop reason (that is only in OCPP)."""
    out = []
    i = 0
    while i + 26 <= len(data):
        r = data[i:i + 26]
        if r[0] != 0x7C or r[25] != 0x25:
            i += 1                                           # resync on a stray byte
            continue
        start = _stamp(r[1], r[2], r[3], r[6], r[7], r[8])
        stop = _stamp(r[11], r[12], r[13], r[16], r[17], r[18])
        stopped = any(r[11:14]) or any(r[16:19])
        out.append({"start": start, "stop": stop if stopped else None, "closed": bool(stopped),
                    "energy_kwh": round(int.from_bytes(r[21:25], "big") / 100.0, 2)})
        i += 26
    return out


def decode_alarm_records(data: bytes, size: int = 20) -> list[dict[str, Any]]:
    """0x70 replies: 16-byte (sub 00) or 20-byte (sub 10) records; one alarm bit per record.
    Event: 1 = set, 0 = clear, 0x2B = charger reset."""
    out = []
    i = 0
    while i + size <= len(data):
        r = data[i:i + size]
        if r[0] != 0x7C or r[size - 1] != 0x25:
            i += 1
            continue
        mask = int.from_bytes(r[11:size - 1], "big")
        bit = mask.bit_length() - 1 if mask else None
        event = {1: "set", 0: "clear", 0x2B: "reset"}.get(r[4], f"0x{r[4]:02X}")
        out.append({"time": _stamp(r[1], r[2], r[3], r[6], r[7], r[8]), "event": event, "bit": bit,
                    "alarm": ALARM_NAMES.get(bit, f"BIT_{bit}") if bit is not None else None})
        i += size
    return out
