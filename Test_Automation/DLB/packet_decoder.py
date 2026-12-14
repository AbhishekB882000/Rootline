"""Decode 25-byte DLB status packets. See MD_Files/PACKET_PROTOCOL.md."""
from __future__ import annotations

import re
from dataclasses import dataclass
from typing import List, Optional, Tuple

PKT_LEN = 25
HEADER = (0xAA, 0xBB, 0xCC)
PACKET_NAME = "DLB Status Packet"

GUN_STATE = {
    0: "IDLE",
    1: "CONNECTED",
    2: "WAIT_START",
    3: "STARTING",
    4: "CHARGING",
    5: "FINISHING",
    6: "ERROR",
}
WLC_MODE = {0: "PARALLEL", 1: "PRIORITY", 2: "SEQUENTIAL"}

# Docklight writes "ts [RX] - AA BB"; our own TXT log writes "ts  [RX]  AA BB  |  name  |  fields".
# ts: Docklight's "26-08-2026 12:43:26.123", or ours, ISO 8601 "2026-08-26T12:43:26.123+05:30".
_RX_LINE = re.compile(
    r"^(\d{2}-\d{2}-\d{4} \d{2}:\d{2}:\d{2}\.\d{3}|\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}\.\d{3}(?:[+-]\d{2}:\d{2}|Z)?)"
    r"\s+\[RX\]\s*-?\s*"
    r"((?:[0-9A-Fa-f]{2}\s+)*[0-9A-Fa-f]{2})\s*(?:\|.*)?$"
)


def gun_name(value: int) -> str:
    return GUN_STATE.get(value, f"UNKNOWN({value})")


def prio_name(value: int) -> str:
    return WLC_MODE.get(value, f"UNKNOWN({value})")


def checksum(data) -> int:
    return sum(data) & 0xFFFF


def decode_packet(raw: list) -> Optional[dict]:
    """Decode one frame. None if it isn't a frame; a bad checksum still decodes, with cs_ok False."""
    if len(raw) != PKT_LEN or tuple(raw[:3]) != HEADER:
        return None
    return {
        "addr": raw[3],
        "chg_pwr": raw[4],
        "active_cnt": raw[5],
        "grid_max": (raw[6] << 8) | raw[7],
        "cfg_chg": raw[8],
        "gun": raw[9],
        "actual_pwr": ((raw[10] << 8) | raw[11]) / 10,
        "pwr_off": raw[12],
        "safe_off": raw[13],
        "wlc_prio": raw[14],
        "prio_chg": raw[15],
        "comm_cnt": raw[16],
        "prev_curr": raw[17],
        "net_id": raw[18],
        "prio_active": raw[19],
        "grid_current": (raw[20] << 8) | raw[21],  # raw CT/EM reading, master only
        "solar": raw[22],
        "cs_ok": checksum(raw[:23]) == ((raw[23] << 8) | raw[24]),
    }


def _find_header(buf: list, start: int, stop: int) -> int:
    for i in range(start, min(stop, len(buf) - 2)):
        if buf[i] == HEADER[0] and buf[i + 1] == HEADER[1] and buf[i + 2] == HEADER[2]:
            return i
    return -1


def scan_buffer(buf: list) -> Tuple[List[Tuple[list, Optional[dict]]], list]:
    """Split a buffer into (bytes, packet) items in arrival order, plus the bytes to carry forward.

    packet is None for bytes that aren't part of a frame. Every byte ends up in exactly one item.
    A frame failing its checksum may have lost bytes, so the scan resumes at a header found inside
    it rather than skipping 25 bytes and losing the good frame that follows.
    """
    items: List[Tuple[list, Optional[dict]]] = []
    i = noise_from = 0
    while i <= len(buf) - PKT_LEN:
        if _find_header(buf, i, i + 1) != i:
            i += 1
            continue
        if noise_from < i:
            items.append((buf[noise_from:i], None))
        pkt = decode_packet(buf[i:i + PKT_LEN])
        end = i + PKT_LEN
        if not pkt["cs_ok"]:
            inner = _find_header(buf, i + 1, end)
            if inner != -1:
                end = inner
        items.append((buf[i:end], pkt))
        i = noise_from = end
    if noise_from < i:
        items.append((buf[noise_from:i], None))
    return items, buf[i:]


def extract_from_buffer(buf: list) -> Tuple[List[dict], list]:
    items, rest = scan_buffer(buf)
    return [pkt for _, pkt in items if pkt], rest


def parse_rx_line(line: str) -> Optional[Tuple[str, list]]:
    """One log line to (timestamp, bytes). TX lines and anything else give None."""
    match = _RX_LINE.match(line.strip())
    if not match:
        return None
    return match.group(1), [int(part, 16) for part in match.group(2).split()]


def hex_text(data) -> str:
    return " ".join(f"{b:02X}" for b in data)


def ascii_text(data) -> str:
    return "".join(chr(b) if 32 <= b < 127 else "." for b in data)


def summary_text(p: dict) -> str:
    return (
        f"addr={p['addr']}  chg={p['chg_pwr']}kW  act={p['actual_pwr']}kW  "
        f"gun={gun_name(p['gun'])}  grid_i={p['grid_current']}  "
        f"cs={'OK' if p['cs_ok'] else 'FAIL'}"
    )


@dataclass
class FeedItem:
    """Bytes consumed from the stream: a frame (packet set) or noise (packet None)."""
    raw: list
    packet: Optional[dict] = None


class PacketDecoder:
    """Stateful decoder, safe across chunk boundaries."""

    def __init__(self, loader=None):
        self._loader = loader
        self._buf: list = []

    def feed_items(self, data: bytes) -> List[FeedItem]:
        self._buf.extend(data)
        items, self._buf = scan_buffer(self._buf)
        return [FeedItem(raw, pkt) for raw, pkt in items]

    def feed(self, data: bytes) -> list:
        """Returns (decoded_dict, raw_25_bytes, packet_def_or_None) for each frame."""
        out = []
        for item in self.feed_items(data):
            if item.packet:
                packet_def = self._loader.find(item.raw) if self._loader else None
                out.append((item.packet, item.raw, packet_def))
        return out

    def flush(self) -> list:
        """Bytes still waiting for the rest of a frame, when the stream has ended."""
        rest, self._buf = self._buf, []
        return rest

    def reset(self) -> None:
        self._buf = []

    @staticmethod
    def human_readable(p: dict) -> dict:
        return {**p, "gun": gun_name(p["gun"]), "wlc_prio": prio_name(p["wlc_prio"])}
