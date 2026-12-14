"""CAN driver for the Infy BEG1K075G bidirectional 22 kW power module (the "SMR").

Load_Sim uses one of these, on CAN bus 1, as the load for chargers under test. In
on-grid inverter mode the module takes DC from its DC port and feeds it to the grid.

Protocol: "BEC/BEG Power Module CAN Communication Protocol V1.05" and the
"BEG1K075G How-to Guide A00" (Resources/exi_info/22_kw_load/).

  * CAN 2.0B extended frames, 125 kbit/s, always 8 data bytes.
  * 29-bit ID = error(3) | device no(4) | command(6) | destination(8) | source(8).
    device 0x0A = one module, 0x0B = a group. command 0x23 = read, 0x24 = write.
    Destination 0x3F = broadcast (no reply). The controller is 0xF0.
    So "write module 0" is 0x02A400F0, and the reply comes back as 0x02A4F000.
  * Data: bytes 0-1 = register (e.g. 11 01), bytes 4-7 = value, big-endian, in
    mV / mA / mW / m degC. Enum settings put A0/A1/A2 in byte 7.
  * The module switches itself OFF if it hears nothing for 10 s (protocol 3.1).
    The poll loop below is that keep-alive: one frame every 100 ms (the protocol
    asks for 50-200 ms). Closing the bus therefore also stops the module within
    10 s, even if the OFF frame is lost.
"""
from __future__ import annotations

import logging
import struct
import threading
import time
from collections import deque
from typing import Any, Deque, Dict, List, Optional, Tuple

import logfile
from can_health import DRIVER_ERRORS, Reconnector, SendWatch, bus_state, wire_error_summary

log = logging.getLogger(__name__)

try:
    import can
except ImportError:          # the page reports it; nothing else here needs it
    can = None

BITRATE = 125_000
CONTROLLER_ADDR = 0xF0
BROADCAST = 0x3F
DEV_SINGLE, DEV_GROUP = 0x0A, 0x0B
CMD_READ, CMD_WRITE = 0x23, 0x24
POLL_INTERVAL_S = 0.10
REPLY_STALE_S = 3.0          # no reply for this long -> the module is "not answering"
ALARM_HISTORY = 100          # alarms kept for the page
ALARM_LOOKBACK_S = 5.0       # an alarm is listed with the lowest DC V / highest DC A of this long before it

#: The module's inter-module chatter on the same bus (protocol 2.4.3 note). Ignored.
INTERNAL_ID_MASK, INTERNAL_ID = 0x1FFFFF00, 0x0757F800

ID_ERRORS = {0x00: "", 0x02: "command invalid", 0x03: "data invalid",
             0x07: "start processing (address allocation running)"}

# Working modes, register 21 10. Only MODE_INVERTER is ever sent (SMRBus.set_mode);
# the other two are here so the log can name what the module reports -- its
# stored default is rectifier, which is why load mode is always sent before ON.
MODE_RECTIFIER, MODE_INVERTER, MODE_OFFGRID = 0xA0, 0xA1, 0xA2
MODE_NAMES = {MODE_RECTIFIER: "Rectifier (AC to DC, source)",
              MODE_INVERTER: "Grid inverter (DC to AC, load)",
              MODE_OFFGRID: "Off-grid inverter"}
ON, OFF = 0xA0, 0xA1          # register 11 10

# Registers: (byte0, byte1) -> (key, label, scale divisor, unit, signed)
READS: Dict[Tuple[int, int], Tuple[str, str, float, str, bool]] = {
    (0x11, 0x01): ("dc_v", "DC voltage", 1000, "V", False),
    (0x11, 0x02): ("dc_a", "DC current", 1000, "A", True),
    (0x11, 0x03): ("ac_ab_v", "AC AB line voltage", 1000, "V", False),
    (0x11, 0x04): ("ac_bc_v", "AC BC line voltage", 1000, "V", False),
    (0x11, 0x05): ("ac_ca_v", "AC CA line voltage", 1000, "V", False),
    (0x11, 0x06): ("temp_c", "Ambient temperature", 1000, "C", True),
    (0x11, 0x07): ("port_v", "DC port voltage", 1000, "V", False),
    # Listed as "DC side current limit" in the PDF, but on the bench it read 0.902 A while
    # the module had confirmed a 10 A limit and 3.1 A flowed (2026-11-13). Meaning unclear:
    # the real limit is the one the module CONFIRMS when it is set (values["limit_set"]).
    (0x11, 0x08): ("i_limit", "Reg 11 08 (meaning unclear)", 1000, "A", False),
    (0x11, 0x09): ("cutoff_v", "Discharge cut-off voltage", 1000, "V", False),
    (0x11, 0x10): ("status", "Module status", 1, "", False),
    (0x11, 0x11): ("inv_status", "Inverter status", 1, "", False),
    (0x11, 0x20): ("group", "Group number", 1, "", False),
    (0x11, 0x22): ("dc_sw", "DC software version", 1, "", False),
    (0x11, 0x23): ("pfc_sw", "PFC software version", 1, "", False),
    (0x11, 0x30): ("max_v", "DC max voltage", 1000, "V", False),
    (0x11, 0x31): ("min_v", "DC min voltage", 1000, "V", False),
    (0x11, 0x32): ("max_a", "DC max current", 1000, "A", False),
    (0x11, 0x33): ("rated_w", "DC rated power", 1000, "W", False),
    (0x21, 0x07): ("ac_hz", "AC frequency", 1000, "Hz", False),
    (0x21, 0x08): ("ac_w", "AC active power", 1000, "W", True),
}
REG_BY_KEY = {v[0]: k for k, v in READS.items()}
#: Set commands whose reply (the value the module took) is kept in values[...].
CONFIRMED = {(0x11, 0x02): "limit_set", (0x11, 0x32): "cutoff_set", (0x11, 0x01): "vout_set"}

# Two set commands that are NOT in the BEG PDF but are in the NPI team's working
# grid-on script (R. Yadav, 2026-11-13): after load mode it sends 11 26 = A2
# ("automatic switching mode") and sets the grid-on discharge current with the
# SYSTEM register 10 02 (40 A for a 3-phase charger), not the module's 11 02.
# Both are sent here too (each can be switched off per bus); 10 02 always gets
# the same value as 11 02, so whichever one the module obeys, the sink current
# is the one asked for.
REG_SYS_CURRENT, REG_AUTO_SWITCH, AUTO_SWITCH_ON = (0x10, 0x02), (0x11, 0x26), 0xA2

WRITES: Dict[Tuple[int, int], str] = {
    (0x11, 0x01): "Set DC output voltage", (0x11, 0x02): "Set DC current limit",
    (0x11, 0x10): "Module on/off", (0x11, 0x20): "Green LED blink",
    (0x11, 0x32): "Set discharge cut-off voltage", (0x21, 0x10): "Set working mode",
    REG_SYS_CURRENT: "Set system discharge current (grid-on)",
    REG_AUTO_SWITCH: "Set automatic switching mode",
}

#: Asked every cycle (fast) vs. once per round of the slow list.
FAST_POLL = ["dc_v", "dc_a", "status", "inv_status"]
SLOW_POLL = ["port_v", "ac_w", "i_limit", "cutoff_v", "temp_c", "ac_hz",
             "ac_ab_v", "ac_bc_v", "ac_ca_v"]
#: Read once after connecting (the module's own limits and versions).
ONCE_POLL = ["max_v", "min_v", "max_a", "rated_w", "dc_sw", "pfc_sw", "group"]

# Status bits (protocol 2.4.3, command 0x23 register 11 10). Byte 7 = status 0.
STATUS_BITS: Dict[Tuple[int, int], Tuple[str, str]] = {
    # (byte, bit): (label, severity)
    (7, 0): ("Power limit active", "warning"),
    (7, 1): ("Module ID repeated", "critical"),
    (7, 2): ("Load sharing alarm", "warning"),
    (7, 3): ("AC input phase lost", "critical"),
    (7, 4): ("AC input unbalanced", "warning"),
    (7, 5): ("AC input under-voltage", "critical"),
    (7, 6): ("AC input over-voltage", "critical"),
    (7, 7): ("PFC side off", "info"),
    (6, 0): ("DC side off", "info"),
    (6, 1): ("Module fault", "critical"),
    (6, 2): ("Module protection", "critical"),
    (6, 3): ("Fan fault", "critical"),
    (6, 4): ("Over-temperature", "critical"),
    (6, 5): ("DC over-voltage", "critical"),
    (6, 6): ("Walk-in enabled", "info"),
    (6, 7): ("CAN communication lost", "critical"),
    (5, 0): ("DC short circuit", "critical"),
    (5, 4): ("Module sleeping", "info"),
    (5, 5): ("Discharge abnormal", "critical"),
}
# Inverter status (register 11 11). Byte 7 = inverter status 0, byte 5 = status 2.
INV_BITS: Dict[Tuple[int, int], Tuple[str, str]] = {
    (7, 1): ("Battery under-voltage (grid inverter)", "warning"),
    (7, 4): ("AC grid fail", "critical"),
    (7, 5): ("PLL fault", "critical"),
    (7, 6): ("Islanding detected", "critical"),
    (5, 1): ("Off-grid AC overload", "critical"),
    (5, 3): ("Off-grid mode with grid present", "critical"),
    (5, 4): ("Emergency stop", "critical"),
}
SERIES_PARALLEL = {0: "", 1: "auto series/parallel", 2: "parallel (low-voltage)",
                   3: "series (high-voltage)"}


# ── frame building / parsing ────────────────────────────────────────────────
def make_id(cmd: int, dst: int, src: int = CONTROLLER_ADDR, device: int = DEV_SINGLE,
            error: int = 0) -> int:
    return ((error & 0x7) << 26) | ((device & 0xF) << 22) | ((cmd & 0x3F) << 16) \
        | ((dst & 0xFF) << 8) | (src & 0xFF)


def split_id(arb_id: int) -> Dict[str, int]:
    return {"error": (arb_id >> 26) & 0x7, "device": (arb_id >> 22) & 0xF,
            "cmd": (arb_id >> 16) & 0x3F, "dst": (arb_id >> 8) & 0xFF, "src": arb_id & 0xFF}


def make_data(reg: Tuple[int, int], value: int = 0) -> bytes:
    return bytes([reg[0], reg[1], 0, 0]) + struct.pack(">I", int(value) & 0xFFFFFFFF)


def value_of(data: bytes, signed: bool = False) -> int:
    return struct.unpack(">i" if signed else ">I", bytes(data[4:8]))[0]


def decode_status(data: bytes) -> List[Tuple[str, str]]:
    out = [lbl for (b, bit), lbl in STATUS_BITS.items() if data[b] & (1 << bit)]
    sp = SERIES_PARALLEL.get(data[4] & 0x03, "")
    if sp:
        out.append((sp.capitalize(), "info"))
    return out


def decode_inverter(data: bytes) -> Tuple[str, List[Tuple[str, str]]]:
    mode = {(0, 0): "Rectifier", (0, 1): "Grid inverter",
            (1, 1): "Off-grid inverter"}.get((data[5] & 1, data[7] & 1), "Unknown")
    return mode, [lbl for (b, bit), lbl in INV_BITS.items() if data[b] & (1 << bit)]


def describe(arb_id: int, data: bytes) -> str:
    """A one-line plain-English reading of a frame, for the log."""
    p = split_id(arb_id)
    if len(data) < 8:
        return "short frame"
    reg = (data[0], data[1])
    err = ID_ERRORS.get(p["error"], f"error code {p['error']}")
    to_us = p["dst"] == CONTROLLER_ADDR
    who = f"mdl {p['src']:02X}" if to_us else (
        "broadcast" if p["dst"] == BROADCAST else f"mdl {p['dst']:02X}")
    if p["device"] == DEV_GROUP:
        who = f"group {p['src' if to_us else 'dst']:02X}"
    if p["cmd"] == CMD_READ:
        r = READS.get(reg)
        name = r[1] if r else f"register {reg[0]:02X} {reg[1]:02X}"
        if not to_us:
            return f"read {name} <- {who}"
        if err:
            if p["error"] == 0x07:
                return f"{who}: starting up (address allocation, normal for ~10 s after power-on) -- {name} not available yet"
            return f"{who}: {name} REFUSED ({err})"
        if reg == (0x11, 0x10):
            flags = decode_status(data)
            return f"{who}: status " + (", ".join(f for f, _ in flags) or "normal")
        if reg == (0x11, 0x11):
            mode, flags = decode_inverter(data)
            return f"{who}: {mode}" + ("; " + ", ".join(f for f, _ in flags) if flags else "")
        if r:
            v = value_of(data, r[4]) / r[2]
            return f"{who}: {name} = {v:g} {r[3]}".rstrip()
        return f"{who}: {name} = {value_of(data)}"
    if p["cmd"] == CMD_WRITE:
        name = WRITES.get(reg, f"write {reg[0]:02X} {reg[1]:02X}")
        raw = value_of(data)
        if reg == (0x21, 0x10):
            val = MODE_NAMES.get(data[7], f"0x{data[7]:02X}")
        elif reg == (0x11, 0x10):
            val = "ON" if data[7] == ON else "OFF" if data[7] == OFF else f"0x{data[7]:02X}"
        elif reg in ((0x11, 0x01), (0x11, 0x32)):
            val = f"{raw / 1000:g} V"
        elif reg in ((0x11, 0x02), REG_SYS_CURRENT):
            val = f"{raw / 1000:g} A"
        elif reg == REG_AUTO_SWITCH:
            val = "ON (A2)" if data[7] == AUTO_SWITCH_ON else f"0x{data[7]:02X}"
        else:
            val = f"0x{raw:X}"
        if to_us:
            if p["error"] == 0x07:
                return f"{who}: starting up (address allocation, ~10 s after power-on) -- {name} not taken, send again"
            return f"{who}: {name} " + (f"REFUSED ({err})" if err else f"confirmed {val}")
        return f"{name} {val} -> {who}"
    return f"command 0x{p['cmd']:02X}"


# ── one bus, one module ─────────────────────────────────────────────────────
class SMRBus:
    """One CAN channel with one BEG module on it.

    Thread model: a receive thread decodes replies into `values`; a poll thread
    sends one read every POLL_INTERVAL_S (the keep-alive) and drains queued
    commands first, so a command is never more than 100 ms behind. Every frame
    in either direction goes into `log` with a sequence number the page reads
    incrementally."""

    def __init__(self, name: str, log_size: int = 1500) -> None:
        self.name = name
        self.bus = None
        self.interface = ""
        self.channel: Any = ""
        self.addr = 0x00
        self._lock = threading.RLock()
        # capped: it only grows when the bus is dead, and then old commands are stale anyway
        self._txq: Deque[Tuple[int, bytes]] = deque(maxlen=256)
        self._stop = threading.Event()
        self._threads: List[threading.Thread] = []
        self.log: Deque[Dict[str, Any]] = deque(maxlen=log_size)
        self._seq = 0
        self.values: Dict[str, Any] = {}
        self.values_at: Dict[str, float] = {}
        #: how many confirmations of each kind ("limit_set", "onoff_set", ...) have arrived. Waiting
        #: for this to go up is how a caller knows a reply is NEW: the module answers in 1-2 ms,
        #: inside one tick of Windows' ~15.6 ms time.monotonic(), so timestamps can't tell.
        self.replies: Dict[str, int] = {}
        self.flags: List[Tuple[str, str]] = []
        #: warning / critical flags the module reported since the app started, oldest first. Kept
        #: across a reconnect; "cleared" is "" while the module still reports the alarm.
        self.alarms: Deque[Dict[str, Any]] = deque(maxlen=ALARM_HISTORY)
        self._recent_dc: Deque[Tuple[float, str, float]] = deque(maxlen=200)   # (time, "dc_v" / "dc_a", value)
        self.mode_reported = ""
        self.last_rx = 0.0
        self.last_error = ""
        self.rx_count = self.tx_count = 0
        self.seen_addrs: set = set()
        self._watch = SendWatch()
        self.overruns = self.wire_errors = 0
        self._reconn = Reconnector()
        self._want_reopen = threading.Event()
        self._io = threading.Lock()          # the adapter is never sent to while it is being reopened
        self.commanded_on = False
        self.commanded_mode: Optional[int] = None
        self.setpoints: Dict[str, float] = {}
        #: send 10 02 (system discharge current) with every 11 02, and 11 26 = A2
        #: (automatic switching) after load mode -- see REG_SYS_CURRENT above.
        self.sys_current = True
        self.auto_switch = True

    # -- lifecycle ----------------------------------------------------------
    @property
    def connected(self) -> bool:
        return self.bus is not None

    def open(self, interface: str, channel: Any, addr: int) -> None:
        if can is None:
            raise RuntimeError("python-can is not installed (pip install python-can)")
        self.close()
        from usbcan_analyzer import open_bus     # ixxat/pcan/... or the USB-CAN Analyzer
        self.bus = open_bus(interface, channel, BITRATE)
        self.interface, self.channel, self.addr = interface, channel, int(addr) & 0x3F
        self.values.clear(); self.values_at.clear(); self.flags = []
        self.mode_reported, self.last_error, self.last_rx = "", "", 0.0
        self.rx_count = self.tx_count = 0
        self.seen_addrs = set()
        self.commanded_on, self.commanded_mode, self.setpoints = False, None, {}
        self._watch = SendWatch()
        self.overruns = self.wire_errors = 0
        self._reconn = Reconnector()
        self._txq.clear()
        self._want_reopen.clear()
        self._stop.clear()
        self._note(f"Opened {interface} channel {channel} at {BITRATE // 1000} kbit/s, "
                   f"module address {self.addr:02X}", "SYS")
        self._threads = [threading.Thread(target=self._guard, args=(self._rx_loop,), name=f"{self.name}-rx", daemon=True),
                         threading.Thread(target=self._guard, args=(self._poll_loop,), name=f"{self.name}-poll", daemon=True)]
        for t in self._threads:
            t.start()

    def close(self) -> None:
        """Module OFF first, then let go of the adapter."""
        bus = self.bus
        if bus is None:
            return
        self._stop.set()
        for t in self._threads:
            t.join(timeout=2)
        self._threads = []
        try:     # after the poll thread is gone, so two threads never send at once
            self._send_now(make_id(CMD_WRITE, self.addr), make_data((0x11, 0x10), OFF))
        except Exception:
            log.debug("module OFF at close: the module also switches itself off after 10 s without frames", exc_info=True)  # reviewed
        try:
            bus.shutdown()
        except Exception:
            log.debug("closing is best effort: the device or handle may already be gone", exc_info=True)  # reviewed
        self.bus = None
        self.commanded_on = False
        self._end_alarms("disconnected")
        self._recent_dc.clear()
        self._note("Module OFF sent, CAN channel closed", "SYS")

    # -- commands -----------------------------------------------------------
    def write(self, reg: Tuple[int, int], value: int) -> None:
        if self.bus is None:
            raise RuntimeError("bus is not open")
        self._txq.append((make_id(CMD_WRITE, self.addr), make_data(reg, value)))

    def set_mode(self, mode: int) -> None:
        """Only grid-inverter (load) mode is ever commanded -- manual control, the AC
        charger test and the automatic (BLE) load all use the module as a load (operator,
        2026-11-13). Rectifier and off-grid are refused."""
        if mode != MODE_INVERTER:
            raise ValueError("only load (grid-inverter) mode may be commanded")
        self.write((0x21, 0x10), mode)
        if self.auto_switch:                 # NPI script order: mode, then 11 26
            self.write(REG_AUTO_SWITCH, AUTO_SWITCH_ON)
        self.commanded_mode = mode

    def set_current(self, amps: float) -> None:
        self.write((0x11, 0x02), round(amps * 1000))
        if self.sys_current:                 # same value, so either register gives `amps`
            # BROADCAST, as the NPI script does (02 A4 3F F0): sent to module 00 it was
            # never answered on the bench (2026-11-13). Sent as broadcast the module
            # DOES answer, from source 3F (02 A4 F0 3F ...): that reply is the confirmation.
            # Each SMR has its own CAN bus, so the broadcast reaches only that module.
            if self.bus is None:
                raise RuntimeError("bus is not open")
            self._txq.append((make_id(CMD_WRITE, BROADCAST), make_data(REG_SYS_CURRENT, round(amps * 1000))))
        self.setpoints["current"] = amps

    def set_cutoff(self, volts: float) -> None:
        self.write((0x11, 0x32), round(volts * 1000))
        self.setpoints["cutoff"] = volts

    def power(self, on: bool) -> None:
        self.write((0x11, 0x10), ON if on else OFF)
        self.commanded_on = bool(on)

    def off_now(self) -> None:
        """Safety stop: drop any queued set-points and send OFF next (on the next 100 ms slot),
        so OFF never waits behind them and no stale current follows it."""
        if self.bus is None:
            raise RuntimeError("bus is not open")
        self._txq.clear()
        self.power(False)

    def blink(self, on: bool) -> None:
        self.write((0x11, 0x20), 0xA1 if on else 0xA0)

    def request_reopen(self) -> None:
        """Close and reopen the adapter (on the receive thread): for a module that stays silent
        although the adapter reports no error."""
        self._want_reopen.set()

    # -- threads ------------------------------------------------------------
    def _guard(self, loop: Any) -> None:
        """Keep `loop` alive: an unexpected exception is logged and the loop starts again. (It
        used to end the thread, and with it the keep-alive or all reception, for good.)"""
        while not self._stop.is_set():
            try:
                loop()
                return
            except Exception as exc:
                self.last_error = f"{loop.__name__}: {type(exc).__name__}: {exc}"
                try:
                    self._note(f"Unexpected error in {loop.__name__} (it goes on): {type(exc).__name__}: {exc}", "ERR")
                except Exception:
                    log.debug("the error is already in last_error: the note is for the screen only", exc_info=True)  # reviewed
                self._stop.wait(0.5)

    def _send_now(self, arb_id: int, data: bytes, poll: bool = False) -> None:
        msg = can.Message(arbitration_id=arb_id, data=data, is_extended_id=True)
        try:
            with self._io:
                self.bus.send(msg, timeout=0.2)
        except Exception as exc:
            report = self._watch.failed(exc, self.bus, BITRATE)
            self.last_error = "no acknowledge on the bus (see log)"
            if report:
                self._note(report, "ERR")
            return
        # NB on an IXXAT a successful send means "queued", not "delivered".
        back = self._watch.ok()
        if back:
            self._note(back, "SYS")
            self.last_error = ""
        self.tx_count += 1
        self._log("TX", arb_id, data, poll)

    def _poll_loop(self) -> None:
        once = list(ONCE_POLL)
        slow_i = 0
        cycle = 0
        while not self._stop.is_set():
            t0 = time.monotonic()
            if self._txq:
                arb_id, data = self._txq.popleft()
                self._send_now(arb_id, data)
            else:
                if once and cycle % 5 == 4:
                    key = once.pop(0)
                elif cycle % 2:
                    key = SLOW_POLL[slow_i % len(SLOW_POLL)]
                    slow_i += 1
                else:
                    key = FAST_POLL[(cycle // 2) % len(FAST_POLL)]
                self._send_now(make_id(CMD_READ, self.addr), make_data(REG_BY_KEY[key]), poll=True)
                cycle += 1
            self._stop.wait(max(0.0, POLL_INTERVAL_S - (time.monotonic() - t0)))

    def _rx_loop(self) -> None:
        next_summary = time.monotonic() + 10.0
        while not self._stop.is_set():
            now = time.monotonic()
            if now >= next_summary:                 # IXXAT bus errors, once per 10 s
                next_summary = now + 10.0
                counts = DRIVER_ERRORS.take()
                self.wire_errors = sum(counts.values())
                if counts and self.interface == "ixxat":
                    self._note(wire_error_summary(counts, 10.0), "ERR")
            if self._want_reopen.is_set():
                self._want_reopen.clear()
                self._reopen(RuntimeError("the module is silent"))
            try:
                msg = self.bus.recv(timeout=0.2)
            except Exception as exc:
                if "overrun" in str(exc).lower():   # frames were lost: keep reading, no pause
                    self.overruns += 1
                    continue
                self.last_error = f"receive failed: {exc}"
                if self._reconn.failed():
                    self._reopen(exc)
                else:
                    self._stop.wait(0.5)
                continue
            self._reconn.ok()
            if msg is None or not msg.is_extended_id or len(msg.data) < 8:
                continue
            arb_id, data = msg.arbitration_id, bytes(msg.data)
            if (arb_id & INTERNAL_ID_MASK) == INTERNAL_ID:
                continue
            p = split_id(arb_id)
            if p["dst"] != CONTROLLER_ADDR:
                continue
            self.rx_count += 1
            self.seen_addrs.add(p["src"])
            if p["src"] == self.addr:
                self.last_rx = time.monotonic()
            reg = (data[0], data[1])
            is_poll = p["cmd"] == CMD_READ and reg in READS and p["error"] == 0
            self._log("RX", arb_id, data, is_poll)
            if p["error"]:
                self.last_error = describe(arb_id, data)
                continue
            if p["cmd"] == CMD_WRITE and p["src"] == self.addr and reg in CONFIRMED:
                # the module's own answer to a set command = what it actually took
                self.values[CONFIRMED[reg]] = value_of(data) / 1000
                self.values_at[CONFIRMED[reg]] = time.monotonic()
                self.replies[CONFIRMED[reg]] = self.replies.get(CONFIRMED[reg], 0) + 1
                continue
            if p["cmd"] == CMD_WRITE and p["src"] == BROADCAST and reg == REG_SYS_CURRENT:
                self.values["sys_limit_sent"] = value_of(data) / 1000   # broadcast reply, src 3F
                self.values_at["sys_limit_sent"] = time.monotonic()
                continue
            if p["cmd"] == CMD_WRITE and p["src"] == self.addr and reg == REG_AUTO_SWITCH:
                self.values["auto_switch_set"] = f"{data[7]:02X}"
                self.values_at["auto_switch_set"] = time.monotonic()
                continue
            if p["cmd"] == CMD_WRITE and p["src"] == self.addr and reg == (0x11, 0x10):
                # the module's answer to ON/OFF: what it took (safety stops wait for this)
                self.values["onoff_set"] = "ON" if data[7] == ON else "OFF" if data[7] == OFF else f"{data[7]:02X}"
                self.values_at["onoff_set"] = time.monotonic()
                self.replies["onoff_set"] = self.replies.get("onoff_set", 0) + 1
                continue
            if p["cmd"] != CMD_READ or p["src"] != self.addr or reg not in READS:
                continue
            key, _lbl, scale, _u, signed = READS[reg]
            now = time.monotonic()
            if key == "status":
                self.flags = decode_status(data) + [f for f in self.flags if f[0] in _INV_LABELS]
                self._track_alarms(now)
            elif key == "inv_status":
                mode, inv = decode_inverter(data)
                self.mode_reported = mode
                self.flags = [f for f in self.flags if f[0] not in _INV_LABELS] + inv
                self._track_alarms(now)
            elif key in ("dc_sw", "pfc_sw"):
                self.values[key] = f"{value_of(data):X}"
            else:
                self.values[key] = value_of(data, signed) / scale
                if key in ("dc_v", "dc_a"):
                    self._recent_dc.append((now, key, abs(self.values[key])))
            self.values_at[key] = now

    # -- alarm history (display only: the runs act on `flags`) ---------------
    def _track_alarms(self, now: float) -> None:
        """Note the alarms that appeared in, or went from, `flags`."""
        active = {label: sev for label, sev in self.flags if sev != "info"}
        with self._lock:
            listed = set()
            for row in self.alarms:
                if not row["cleared"]:
                    if row["label"] in active:
                        listed.add(row["label"])
                    else:
                        row["cleared"] = time.strftime("%H:%M:%S")  # display-only
            new = [label for label in active if label not in listed]
            if not new:
                return
            recent = [(k, v) for t, k, v in self._recent_dc if now - t <= ALARM_LOOKBACK_S]
            for label in new:
                self.alarms.append({"t": time.strftime("%d %b %H:%M:%S"), "label": label, "sev": active[label],  # display-only
                                    "min_dc_v": min((v for k, v in recent if k == "dc_v"), default=None),
                                    "max_dc_a": max((v for k, v in recent if k == "dc_a"), default=None),
                                    "cleared": ""})

    def _end_alarms(self, why: str) -> None:
        with self._lock:
            for row in self.alarms:
                row["cleared"] = row["cleared"] or why

    def readings(self) -> List[Dict[str, Any]]:
        """Every value the module reports, with its age (None = not read yet)."""
        now, out = time.monotonic(), []
        for key, label, _scale, unit, _signed in READS.values():
            if key in ("status", "inv_status"):           # shown as flags / mode
                continue
            at = self.values_at.get(key)
            out.append({"key": key, "label": label, "unit": unit, "value": self.values.get(key),
                        "age_s": None if at is None else round(now - at, 1), "once": key in ONCE_POLL})
        return out

    def _reopen(self, why: Exception) -> None:
        """The adapter went away (e.g. dropped off USB): close and open the same channel."""
        n = self._reconn.attempts
        self._note(f"Adapter lost ({why}); reopening {self.interface} channel {self.channel} (try {n})", "ERR")
        with self._io:
            try:
                self.bus.shutdown()
            except Exception:
                log.debug("closing a failed bus: it is reopened next", exc_info=True)  # reviewed
            try:
                from usbcan_analyzer import open_bus
                self.bus = open_bus(self.interface, self.channel, BITRATE)
            except Exception as exc:
                self._note(f"Reopen failed: {exc}. Trying again in {Reconnector.RETRY_S:g} s", "ERR")
                return
        self._reconn.reconnects += 1
        self._reconn.ok()
        self.last_error = ""
        self._note(f"Adapter back: {self.interface} channel {self.channel} reopened "
                   f"(reconnect #{self._reconn.reconnects})", "SYS")

    # -- log ----------------------------------------------------------------
    def _log(self, kind: str, arb_id: int, data: bytes, poll: bool) -> None:
        row = {"t": time.strftime("%H:%M:%S") + f".{int(time.time() * 1000) % 1000:03d}", "dir": kind,  # display-only
               "id": f"{arb_id:08X}", "data": " ".join(f"{b:02X}" for b in data),
               "text": describe(arb_id, data), "poll": poll}
        logfile.line(self.name, row)         # the file gets every frame, polls included
        with self._lock:
            self._seq += 1
            self.log.append({"seq": self._seq, **row})

    def _note(self, text: str, kind: str = "SYS") -> None:
        row = {"t": time.strftime("%H:%M:%S"), "dir": kind, "id": "", "data": "", "text": text, "poll": False}  # display-only
        logfile.line(self.name, row)
        with self._lock:
            self._seq += 1
            self.log.append({"seq": self._seq, **row})

    def log_since(self, seq: int, include_polls: bool, limit: int = 300) -> List[Dict[str, Any]]:
        with self._lock:
            rows = [r for r in self.log if r["seq"] > seq and (include_polls or not r["poll"])]
        return rows[-limit:]

    def clear_log(self) -> None:
        with self._lock:
            self.log.clear()

    # -- state --------------------------------------------------------------
    def snapshot(self) -> Dict[str, Any]:
        now = time.monotonic()
        answering = self.connected and self.last_rx and now - self.last_rx < REPLY_STALE_S
        v = dict(self.values)
        if isinstance(v.get("dc_v"), float) and isinstance(v.get("dc_a"), float):
            v["dc_w"] = v["dc_v"] * v["dc_a"]
        with self._lock:
            alarms = [dict(row) for row in self.alarms]
        return {"alarms": alarms, "readings": self.readings(), "connected": self.connected, "answering": bool(answering),
                "interface": self.interface, "channel": str(self.channel),
                "addr": f"{self.addr:02X}",
                "seen_addrs": sorted(f"{a:02X}" for a in self.seen_addrs),
                "values": v, "flags": [{"label": l, "sev": s} for l, s in self.flags],
                "mode_reported": self.mode_reported,
                "commanded_mode": MODE_NAMES.get(self.commanded_mode, "") if self.commanded_mode else "",
                "commanded_on": self.commanded_on, "setpoints": dict(self.setpoints),
                "sys_current": self.sys_current, "auto_switch": self.auto_switch,
                "no_ack": self._watch.failing, "bus_state": bus_state(self.bus) if self.bus else "",
                "overruns": self.overruns, "wire_errors": self.wire_errors,
                "reconnects": self._reconn.reconnects,
                "rx": self.rx_count, "tx": self.tx_count, "error": self.last_error,
                "last_seq": self._seq}


_INV_LABELS = {lbl for lbl, _ in INV_BITS.values()}
