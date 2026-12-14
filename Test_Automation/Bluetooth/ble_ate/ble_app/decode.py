"""Decoders for Engineer replies (ENGINEER_BLE_COMMANDS.md section 3). Pure functions.

A reply is ``10 AC OP SUB D4 D5 D6 D7`` (hex text replies are already turned into bytes by
the link). The md's hex-string offsets map to bytes as ``[8:16]`` = D4..D7 and
``[14:16]`` = D7. Formats follow the UART/BLE command sheet and the EVAC bench results, not
the md where they differ: floats are IEEE-754 big-endian (D4 = MSB). Every numeric value
also lists the other readings of the same 4 bytes, and the raw payload is always kept.
"""
from __future__ import annotations

import struct
from dataclasses import dataclass, field

from ..command_function.codec import ALARM_BITS, GUN_STATES

HEADER = b"\x10\xAC"


@dataclass(frozen=True)
class Decoded:
    text: str
    details: tuple[str, ...] = field(default=())
    confirmed: bool = True


def frames_of(rx: bytes) -> list[bytes]:
    """Split a reply into 10AC frames (several notifies may arrive in one read)."""
    if rx[:2] != HEADER:
        return [rx] if rx else []
    out, i = [], 0
    while i < len(rx):
        nxt = rx.find(HEADER, i + 8)
        if nxt < 0 or len(rx) - i <= 8:
            out.append(rx[i:])
            break
        out.append(rx[i:nxt])
        i = nxt
    return out


def payload(rx: bytes) -> bytes:
    return rx[4:8].ljust(4, b"\0")


def printable(data: bytes) -> str:
    """md: .replaceAll(RegExp(r'[^\\x20-\\x7E]'), '')"""
    return "".join(chr(b) for b in data if 0x20 <= b <= 0x7E)


def float_le(p: bytes) -> float:
    return struct.unpack("<f", p[:4])[0]


def float_be(p: bytes) -> float:
    return struct.unpack(">f", p[:4])[0]


def readings(p: bytes) -> str:
    """The same 4 bytes read every common way (shown under each value, for checking)."""
    return (f"other readings: uint32 {int.from_bytes(p, 'big')} · int32 {int.from_bytes(p, 'big', signed=True)} · "
            f"float BE {_num(float_be(p))} · float LE {_num(float_le(p))}")


def _num(value: float) -> str:
    if value != value or abs(value) == float("inf"):
        return str(value)
    return f"{value:.4g}" if abs(value) >= 1e-3 or value == 0 else f"{value:.3e}"


def join_ascii(rx: bytes) -> str:
    """md section 8: concatenate each reply's substring(8), keep printable characters."""
    parts = frames_of(rx)
    return printable(b"".join(f[4:] for f in parts))


def alarm_labels(sub: int, p: bytes) -> list[str]:
    word = int.from_bytes(p[:4], "big")
    base = 32 if sub == 0x10 else 0
    return [ALARM_BITS[base + b][0] for b in range(32) if word >> b & 1]


def decode(decoder: str, rx: bytes, sub: int = 0) -> Decoded:
    """``decoder`` from catalog.DECODERS, e.g. 'float:V'."""
    if not rx:
        return Decoded("no reply")
    kind, _, unit = decoder.partition(":")
    p = payload(rx)
    raw = f"payload {p.hex(' ').upper()}"
    u = f" {unit}" if unit else ""
    alt = readings(p)
    if kind in ("float", "float_be"):
        return Decoded(f"{_num(float_be(p))}{u}", (raw, "IEEE-754 float, big-endian (D4 = MSB)", alt))
    if kind == "uint32":
        return Decoded(f"{int.from_bytes(p, 'big')}{u}", (raw, "uint32, big-endian", alt))
    if kind == "int32":
        return Decoded(f"{int.from_bytes(p, 'big', signed=True)}{u}", (raw, "signed int32, big-endian", alt))
    if kind == "uint8":
        return Decoded(f"{p[3]}{u}", (raw, "D7", alt))
    if kind == "energy_10wh":
        n = int.from_bytes(p, "big")
        return Decoded(f"{n / 100:.2f} kWh", (raw, f"uint32 {n} x 10 Wh = {n * 10} Wh", alt))
    if kind == "duty":
        n = int.from_bytes(p, "big")
        return Decoded(f"{n / 10:g} %", (raw, f"uint32 {n}, 0.1 % resolution", alt))
    if kind == "log_count":
        return Decoded(f"{p[0]} log(s){' · over-count' if p[2] else ''}", (raw, "D4 count, D6 over-count flag"))
    if kind == "online":
        return Decoded({0: "Offline", 1: "Online"}.get(p[3], f"D7 = {p[3]}"), (raw,))
    if kind == "charger_state":
        v = rx[7] if len(rx) > 7 else 0
        return Decoded(f"{GUN_STATES.get(v, 'unknown')} (D7 = 0x{v:02X})", (raw, "reply[14:16] -> state enum"))
    if kind == "alarms":
        labels = alarm_labels(sub, p)
        return Decoded(", ".join(labels) if labels else "no active alarm",
                       (raw, f"bank {'2 (bits 32-63)' if sub == 0x10 else '1 (bits 0-31)'}"))
    if kind == "mask":
        labels = alarm_labels(sub, p)
        word = int.from_bytes(p, "big")
        return Decoded(f"0x{word:08X} · {len(labels)} bit(s) set", (raw, *(f"bit set: {n}" for n in labels)))
    if kind == "version":
        return Decoded(".".join(str(b) for b in p), (raw, "D4.D5.D6.D7"))
    if kind == "duration":
        s = int.from_bytes(p, "big")
        return Decoded(f"{s // 3600}:{s // 60 % 60:02d}:{s % 60:02d}  ({s} s)", (raw, "uint32 seconds", alt))
    if kind == "ocpp_status":
        v = p[3]
        names = {0: "Not connected", 1: "Connected over Wi-Fi", 2: "Connected over GSM / Ethernet"}
        return Decoded(names.get(v, "unknown") + f" (D7 = {v})", (raw,), v in names)
    if kind == "charger_mode":
        v = p[3]
        return Decoded({0: "Default", 1: "Private", 2: "Public"}.get(v, "unknown") + f" (D7 = {v})", (raw,))
    if kind == "phase_layout":
        v = p[3]
        return Decoded({0: "Single-phase", 1: "Three-phase"}.get(v, f"D7 = {v}"), (raw,))
    if kind == "on_off":
        v = p[3]
        return Decoded({0: "Off", 1: "On"}.get(v, f"D7 = {v}"), (raw,))
    if kind == "ip_mode":
        v = p[3]
        return Decoded({0: "DHCP", 1: "Static"}.get(v, f"D7 = {v}"), (raw, "reply[14:16]"))
    if kind == "ipv4":
        return Decoded(".".join(str(b) for b in p), (raw, "D4-D7 -> dotted IPv4"))
    if kind == "port":
        return Decoded(str(p[2] << 8 | p[3]), (raw, "D6 MSB, D7 LSB"))
    if kind == "time":
        return Decoded(f"{p[3]:02d}:{p[2]:02d}:{p[1]:02d}", (raw, "D7 hour, D6 minute, D5 second"), False)
    if kind == "date":
        return Decoded(f"{p[1]:02d}-{p[2] + 1:02d}-{1900 + p[3]}", (raw, "D5 day, D6 month (Jan = 0), D7 year - 1900"),
                       False)
    if kind == "bits":
        word = int.from_bytes(p, "big")
        bits = [str(b) for b in range(32) if word >> b & 1]
        return Decoded(f"0x{word:08X} · bits {', '.join(bits) or 'none'}", (raw,))
    if kind == "ascii":
        return Decoded(repr(join_ascii(rx)), (raw, f"{len(rx)} byte(s) received"))
    if kind == "basic_auth":
        text = join_ascii(rx)
        user, sep, pw = text.partition(":")
        return Decoded(f"user {user!r}, password {'*' * len(pw)}" if sep else repr(text), (raw,))
    if kind == "rfid":
        return Decoded(f"{p.hex().upper()}  ({printable(p) or '-'})", (raw,))
    if kind == "stream":
        frames = frames_of(rx)
        return Decoded(f"{len(rx)} byte(s), {len(frames)} frame(s)",
                       tuple(f"{i:3d}: {f.hex(' ').upper()}   {printable(f[4:])}" for i, f in enumerate(frames)))
    if kind == "wifi_scan":
        return Decoded(f"state {p[0]}, count {p[1]}" if sub == 0xFF else repr(ssid_of(rx)), (raw,))
    if kind == "raw":
        return Decoded(p.hex(" ").upper(), (raw,))
    # auto: the md gives no decoder; show the common readings.
    return Decoded(f"{p.hex(' ').upper()}", (alt, f"ASCII {printable(p)!r}"), False)


# ---- Wi-Fi scan (md section 9) ----------------------------------------------------

def scan_state(rx: bytes) -> tuple[int, int]:
    """Poll reply: state at [8:10] (D4), AP count at [10:12] (D5). State 2 or 3 = done."""
    p = payload(rx)
    return p[0], p[1]


def ssid_of(rx: bytes) -> str:
    """AP record: SSID UTF-8 from hex [16:80] = bytes 8..40, NUL padded."""
    data = rx[8:40].split(b"\0")[0]
    text = data.decode("utf-8", errors="replace")
    return "".join(ch for ch in text if ch.isprintable())
