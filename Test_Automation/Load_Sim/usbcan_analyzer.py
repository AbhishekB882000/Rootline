"""Driver for the cheap "USB-CAN Analyzer" stick (CH340 USB-serial chip; shows up
as a COM port). It is not slcan: it speaks its own binary framing at 2 Mbaud.
python-can has no driver for it, so this is one, as a python-can Bus -- the SMR
driver (smr_can.py) uses it exactly like an IXXAT channel.

Protocol (the vendor tool's, as documented by the open-source "canusb" project):

  Setup frame, 20 bytes, sent once on open:
      AA 55 12 <speed> <frame type> <filter x4> <mask x4> <mode> 01 00 00 00 00 <sum>
      speed       01=1M 02=800k 03=500k 04=400k 05=250k 06=200k 07=125k 08=100k
                  09=50k 0A=20k 0B=10k 0C=5k
      frame type  01 standard (11-bit), 02 extended (29-bit)
      mode        00 normal
      sum         low byte of the sum of bytes 2..18

  Data frame, both directions, variable length:
      AA <info> <id: 2 bytes LE (std) or 4 bytes LE (ext)> <data 0..8> 55
      info = 0xC0 | 0x20 if extended | 0x10 if remote | dlc

Channel: the COM port, e.g. "COM6". UNVERIFIED on the real stick; tested only on a
serial loopback (see __main__).
"""
from __future__ import annotations

import logging
import threading
import time
from collections import deque
from typing import Any, Dict, List, Optional, Tuple

import can
import serial

import logfile

log = logging.getLogger(__name__)

SERIAL_BAUD = 2_000_000
SPEEDS = {1_000_000: 0x01, 800_000: 0x02, 500_000: 0x03, 400_000: 0x04, 250_000: 0x05,
          200_000: 0x06, 125_000: 0x07, 100_000: 0x08, 50_000: 0x09, 20_000: 0x0A,
          10_000: 0x0B, 5_000: 0x0C}


def setup_frame(bitrate: int, extended: bool = True) -> bytes:
    if bitrate not in SPEEDS:
        raise ValueError(f"USB-CAN Analyzer cannot do {bitrate} bit/s")
    f = bytearray([0xAA, 0x55, 0x12, SPEEDS[bitrate], 0x02 if extended else 0x01,
                   0, 0, 0, 0, 0, 0, 0, 0, 0x00, 0x01, 0, 0, 0, 0])
    f.append(sum(f[2:19]) & 0xFF)
    return bytes(f)


def data_frame(arb_id: int, data: bytes, extended: bool = True, remote: bool = False) -> bytes:
    dlc = len(data)
    if dlc > 8:
        raise ValueError("CAN data is at most 8 bytes")
    info = 0xC0 | (0x20 if extended else 0) | (0x10 if remote else 0) | dlc
    idb = arb_id.to_bytes(4 if extended else 2, "little")
    return bytes([0xAA, info]) + idb + bytes(data) + b"\x55"


def parse(buf: bytearray) -> Tuple[Optional[can.Message], int]:
    """Take one frame off the front of `buf`. Returns (message or None, bytes used).
    Bytes used is 0 when the frame is not complete yet."""
    i = buf.find(b"\xAA")
    if i < 0:
        return None, len(buf)                 # no frame start: drop the noise
    if i > 0:
        return None, i                        # skip to the start
    if len(buf) < 2:
        return None, 0
    info = buf[1]
    if info == 0x55:                          # a setup frame echo: skip its 20 bytes
        return (None, 20) if len(buf) >= 20 else (None, 0)
    if info & 0xC0 != 0xC0:
        return None, 1                        # not a data frame: resync
    ext, rtr, dlc = bool(info & 0x20), bool(info & 0x10), info & 0x0F
    if dlc > 8:
        return None, 1
    n = 2 + (4 if ext else 2) + dlc + 1
    if len(buf) < n:
        return None, 0
    if buf[n - 1] != 0x55:
        return None, 1                        # bad end byte: resync
    idl = 4 if ext else 2
    arb = int.from_bytes(buf[2:2 + idl], "little")
    data = bytes(buf[2 + idl:2 + idl + dlc])
    msg = can.Message(arbitration_id=arb, data=data, is_extended_id=ext, is_remote_frame=rtr,
                      timestamp=time.time())
    return msg, n


class USBCANAnalyzerBus(can.BusABC):
    def __init__(self, channel, bitrate: int = 500_000, extended: bool = True, **kwargs):
        self._ser = (serial.serial_for_url(channel, baudrate=SERIAL_BAUD, timeout=0)
                     if "://" in str(channel) else
                     serial.Serial(str(channel), baudrate=SERIAL_BAUD, timeout=0))
        self._buf = bytearray()
        self.port = str(channel)
        self.channel_info = f"USB-CAN Analyzer {channel} @ {bitrate}"
        # raw serial view: the last chunks both ways, for the screen; every chunk
        # also goes to logs/raw_<port>_<date>.log
        self.raw: deque = deque(maxlen=600)
        self._raw_seq = 0
        self._raw_lock = threading.Lock()
        self.stats = {"tx_bytes": 0, "rx_bytes": 0, "tx_frames": 0, "rx_frames": 0, "dropped_bytes": 0}
        self._raw("--", f"opened at {SERIAL_BAUD} baud; CAN {bitrate} bit/s".encode())
        setup = setup_frame(bitrate, extended)
        self._ser.write(setup)
        self._ser.flush()
        self._raw("TX", setup, note="setup frame")
        super().__init__(channel=channel, **kwargs)

    def _raw(self, direction: str, data: bytes, note: str = "") -> None:
        if direction != "--":
            logfile.raw(self.port, direction, data)
        with self._raw_lock:
            self._raw_seq += 1
            self.raw.append({"seq": self._raw_seq, "t": time.strftime("%H:%M:%S") +  # display-only
                             f".{int(time.time() * 1000) % 1000:03d}", "dir": direction,
                             "hex": data.hex(" ") if direction != "--" else data.decode(), "note": note})

    def raw_since(self, seq: int, limit: int = 300) -> Dict[str, Any]:
        with self._raw_lock:
            rows: List[Dict[str, Any]] = [r for r in self.raw if r["seq"] > seq][-limit:]
        return {"rows": rows, "stats": dict(self.stats), "port": self.port}

    def send(self, msg: can.Message, timeout: Optional[float] = None) -> None:
        out = data_frame(msg.arbitration_id, bytes(msg.data), msg.is_extended_id, msg.is_remote_frame)
        self._ser.write(out)
        self.stats["tx_bytes"] += len(out)
        self.stats["tx_frames"] += 1
        self._raw("TX", out)

    def _recv_internal(self, timeout: Optional[float]):
        end = None if timeout is None else time.monotonic() + timeout
        while True:
            while self._buf:
                msg, used = parse(self._buf)
                if used == 0:
                    break
                if msg is None and not (self._buf[:2] == bytes([0xAA, 0x55]) and used == 20):
                    self.stats["dropped_bytes"] += used       # noise / resync
                del self._buf[:used]
                if msg is not None:
                    self.stats["rx_frames"] += 1
                    return msg, False
            chunk = self._ser.read(self._ser.in_waiting or 1)
            if chunk:
                self.stats["rx_bytes"] += len(chunk)
                self._raw("RX", bytes(chunk))
                self._buf += chunk
                continue
            if end is not None and time.monotonic() >= end:
                return None, False
            time.sleep(0.001)

    def shutdown(self) -> None:
        super().shutdown()
        try:
            self._ser.close()
        except Exception:
            log.debug("closing is best effort: the device or handle may already be gone", exc_info=True)  # reviewed


def open_bus(interface: str, channel, bitrate: int) -> can.BusABC:
    """What the SMR driver calls instead of can.interface.Bus, so the
    analyzer ("usbcan") sits in the same interface list as ixxat / pcan / ..."""
    if interface == "usbcan":
        return USBCANAnalyzerBus(channel, bitrate=bitrate)
    if interface == "ixxat":
        # python-can's default IXXAT receive FIFO is 16 frames: a short burst overruns
        # it ("data overrun") and replies are lost (bench, 2026-11-13).
        return can.interface.Bus(channel=channel, interface=interface, bitrate=bitrate,
                                 rx_fifo_size=1024, tx_fifo_size=128)
    return can.interface.Bus(channel=channel, interface=interface, bitrate=bitrate)


if __name__ == "__main__":
    # No Rootline session here: logfile writes nothing (the raw bytes are printed below).
    # Loopback self-test: what we write comes straight back as if the stick received it.
    bus = USBCANAnalyzerBus("loop://", bitrate=125_000)
    bus._buf.clear()
    bus._ser.reset_input_buffer()
    for m in (can.Message(arbitration_id=0x02A400F0, data=bytes.fromhex("1110000000 0000A0".replace(" ", ""))),
              can.Message(arbitration_id=0x123, data=b"\x01\x02", is_extended_id=False)):
        bus.send(m)
        r = bus.recv(0.5)
        assert r and r.arbitration_id == m.arbitration_id and r.data == m.data \
            and r.is_extended_id == m.is_extended_id, r
        print("ok", hex(r.arbitration_id), r.data.hex(" "))
    assert setup_frame(125_000)[:5] == bytes([0xAA, 0x55, 0x12, 0x07, 0x02])
    bus.shutdown()
    print("loopback OK")
