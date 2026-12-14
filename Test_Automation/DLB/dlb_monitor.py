"""Standalone terminal monitor for Docklight .txt logs. Imports nothing from this project.

    python dlb_monitor.py                    parse all logs in the dashboard's Read log folder, then tail the newest
    python dlb_monitor.py path/to/file.txt   a specific file
    python dlb_monitor.py --no-live          parse only, no tail
"""
from __future__ import annotations

import argparse
import os
import re
import sys
import time
from pathlib import Path

PKT_LEN = 25
WIDTH = 66
REDRAW_SECONDS = 1.0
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
_RX_LINE = re.compile(
    r"^(\d{2}-\d{2}-\d{4} \d{2}:\d{2}:\d{2}\.\d{3}|\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}\.\d{3}(?:[+-]\d{2}:\d{2}|Z)?)"
    r"\s+\[RX\]\s*-?\s*"
    r"((?:[0-9A-Fa-f]{2}\s+)*[0-9A-Fa-f]{2})\s*(?:\|.*)?$"
)


def decode_packet(raw: list):
    if len(raw) != PKT_LEN or raw[0] != 0xAA or raw[1] != 0xBB or raw[2] != 0xCC:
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
        "cs_ok": (sum(raw[:23]) & 0xFFFF) == ((raw[23] << 8) | raw[24]),
    }


def _is_header(buf: list, i: int) -> bool:
    return buf[i] == 0xAA and buf[i + 1] == 0xBB and buf[i + 2] == 0xCC


def extract_from_buffer(buf: list):
    packets, i = [], 0
    while i <= len(buf) - PKT_LEN:
        if not _is_header(buf, i):
            i += 1
            continue
        pkt = decode_packet(buf[i:i + PKT_LEN])
        packets.append(pkt)
        end = i + PKT_LEN
        if not pkt["cs_ok"]:
            # The frame may have lost bytes: resume at a header inside it, if there is one.
            end = next((j for j in range(i + 1, i + PKT_LEN - 2) if _is_header(buf, j)), end)
        i = end
    return packets, buf[i:]


def parse_rx_line(line: str):
    match = _RX_LINE.match(line.strip())
    if not match:
        return None
    return match.group(1), [int(part, 16) for part in match.group(2).split()]


class MonitorState:
    def __init__(self):
        self.chargers = {}
        self.last_ts = {}
        self.pkt_count = {}
        self.valid_count = {}
        self.err_count = {}
        self.buffer = []
        self.first_ts = ""
        self.latest_ts = ""
        self.source = ""

    def feed_line(self, line: str) -> bool:
        parsed = parse_rx_line(line)
        if not parsed:
            return False
        ts, raw = parsed
        self.buffer.extend(raw)
        packets, self.buffer = extract_from_buffer(self.buffer)
        for pkt in packets:
            self._record(ts, pkt)
        return bool(packets)

    def _record(self, ts: str, pkt: dict) -> None:
        addr = pkt["addr"]
        self.pkt_count[addr] = self.pkt_count.get(addr, 0) + 1
        self.first_ts = self.first_ts or ts
        self.latest_ts = ts
        if pkt["cs_ok"]:
            self.valid_count[addr] = self.valid_count.get(addr, 0) + 1
            self.chargers[addr] = pkt
            self.last_ts[addr] = ts
        else:
            self.err_count[addr] = self.err_count.get(addr, 0) + 1


def _row(text: str = "") -> str:
    return "│ " + text[:WIDTH - 4].ljust(WIDTH - 4) + " │"


def _top(title: str) -> str:
    return "┌─ " + title + " " + "─" * (WIDTH - len(title) - 5) + "┐"


def _bottom() -> str:
    return "└" + "─" * (WIDTH - 2) + "┘"


def render_charger_block(state: MonitorState, addr: int) -> list:
    p = state.chargers[addr]
    gun = GUN_STATE.get(p["gun"], f"UNKNOWN({p['gun']})")
    prio = WLC_MODE.get(p["wlc_prio"], f"UNKNOWN({p['wlc_prio']})")
    return [
        _top(f"Charger {addr}"),
        _row(f"Gun: {gun:<12} WLC: {prio:<12} Network: {p['net_id']}"),
        _row(f"Power: allocated {p['chg_pwr']} kW   actual {p['actual_pwr']} kW"),
        _row(f"Grid: max {p['grid_max']} kW   master: raw current {p['grid_current']}, solar {p['solar']}"),
        _row(f"Offsets: change {p['pwr_off']} kW   safe {p['safe_off']} kW   last current {p['prev_curr']} A"),
        _row(f"Chargers: active {p['active_cnt']}   comm {p['comm_cnt']}   priority {p['prio_active']}"),
        _row(f"Flags: config changed {p['cfg_chg']}   priority changed {p['prio_chg']}"),
        _row(
            f"Packets: {state.pkt_count.get(addr, 0)}   valid {state.valid_count.get(addr, 0)}"
            f"   errors {state.err_count.get(addr, 0)}"
        ),
        _row(f"Last packet: {state.last_ts[addr]}"),
        _bottom(),
    ]


def render_summary(state: MonitorState) -> list:
    total = sum(state.pkt_count.values())
    errors = sum(state.err_count.values())
    noise = sum(1 for addr in state.pkt_count if not state.valid_count.get(addr))
    return [
        _top("Summary"),
        _row(f"Source: {state.source}"),
        _row(f"Packets: {total}   checksum errors: {errors}   noise addresses: {noise}"),
        _row(f"First: {state.first_ts or '-'}"),
        _row(f"Latest: {state.latest_ts or '-'}"),
        _bottom(),
    ]


def draw_screen(state: MonitorState, clear: bool = True) -> None:
    if clear and sys.stdout.isatty():
        print("[2J[H", end="")  # ANSI clear + home (VT mode is on, see main)
    lines = []
    for addr in sorted(state.chargers):
        lines.extend(render_charger_block(state, addr))
    lines.extend(render_summary(state))
    print("\n".join(lines), flush=True)


def tail_file(path, offset: int = 0, poll: float = 0.25):
    """Yield new complete lines as they are written. Runs until interrupted."""
    while True:
        try:
            with open(path, "rb") as handle:
                if handle.seek(0, 2) < offset:
                    offset = 0
                handle.seek(offset)
                while True:
                    line = handle.readline()
                    if not line.endswith(b"\n"):
                        break
                    offset += len(line)
                    yield line.decode("utf-8", "replace")
        except OSError:
            pass  # reviewed: the watched input file was moved or locked: the next poll reads it again
        yield None  # lets the caller redraw while the file is quiet
        time.sleep(poll)


def _read_all(path: Path, state: MonitorState) -> int:
    with open(path, "rb") as handle:
        data = handle.read()
    end = data.rfind(b"\n") + 1  # a half-written last line is picked up by the tail
    for line in data[:end].decode("utf-8", "replace").splitlines():
        state.feed_line(line)
    return end


def default_folder():
    """The dashboard's Read log folder (config.json tools.DLB.watch_folder), or None."""
    try:
        from rootline_common import config
        from rootline_common.errors import ConfigError
    except ImportError:
        return None
    try:
        saved = config.tool_settings("DLB").get("watch_folder")
    except ConfigError as exc:
        print(f"Settings not read: {exc}")
        return None
    return Path(saved) if saved else None


def main(argv=None) -> int:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    if os.name == "nt":
        os.system("")  # turns on VT escape codes in a Windows 10+ console (used to clear the screen)
    parser = argparse.ArgumentParser(description="DLB intercharger log monitor")
    parser.add_argument("file", nargs="?", help="log file (default: every .txt in the Read log folder)")
    parser.add_argument("--no-live", action="store_true", help="parse only, don't tail the file")
    args = parser.parse_args(argv)

    if args.file:
        files = [Path(args.file)]
        if not files[0].is_file():
            print(f"File not found: {args.file}")
            return 1
    else:
        folder = default_folder()
        if folder is None:
            print("No log folder: give a file, or set the Read log folder in the DLB dashboard's Settings.")
            return 1
        files = sorted(folder.glob("*.txt"), key=lambda p: p.stat().st_mtime) if folder.is_dir() else []
        if not files:
            print(f"No .txt files in {folder}")
            return 1

    state = MonitorState()
    offset = 0
    for path in files:
        state.buffer = []
        state.source = path.name
        offset = _read_all(path, state)
    draw_screen(state)
    if args.no_live:
        return 0

    last_draw = time.monotonic()
    changed = False
    try:
        for line in tail_file(files[-1], offset):
            if line is not None:
                changed = state.feed_line(line) or changed
            if changed and time.monotonic() - last_draw >= REDRAW_SECONDS:
                draw_screen(state)
                last_draw = time.monotonic()
                changed = False
    except KeyboardInterrupt:
        pass
    return 0


if __name__ == "__main__":
    sys.exit(main())
