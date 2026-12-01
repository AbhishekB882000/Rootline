"""A simulated Modbus RTU energy meter (SIMULATED: no hardware is involved).

It answers FC 03 / 04 requests with real RTU frames (CRC included), holding the registers a
meter of the selected model would hold for the given engineering values (encoded with the
same config the reader uses). It plugs in where the serial transport does, so the whole
engine runs unchanged. Faults can be injected to test error handling:

  silent        no answer (meter off, wrong baud rate)            -> timeout
  crc           a corrupted CRC                                    -> CRC error
  short         half a response                                    -> incomplete response
  wrong_slave   the answer comes from another slave ID             -> invalid response
  exception:N   Modbus exception N                                 -> exception
  unplug        the port vanishes (write/read raise OSError)       -> port lost, recovery
"""
from __future__ import annotations

import math
import threading
import time

from ..communication import modbus_rtu as rtu
from ..config.loader import MeterConfig
from ..decoders.register_decoder import encode

DEFAULT_VALUES = {
    "voltage_r": 230.1, "voltage_y": 229.6, "voltage_b": 231.2, "voltage_ry": 398.9, "voltage_yb": 399.5,
    "voltage_br": 400.4, "voltage_ln_avg": 230.3, "voltage_ll_avg": 399.6,
    "current_r": 15.123, "current_y": 14.987, "current_b": 15.402, "current_n": 0.214, "current_avg": 15.171,
    "active_power_r": 3.412, "active_power_y": 3.371, "active_power_b": 3.488,
    "reactive_power_r": 0.512, "reactive_power_y": 0.498, "reactive_power_b": 0.531,
    "apparent_power_r": 3.479, "apparent_power_y": 3.441, "apparent_power_b": 3.561,
    "active_power": 10.271, "reactive_power": 1.541, "apparent_power": 10.481,
    "power_factor_r": 0.981, "power_factor_y": 0.98, "power_factor_b": 0.979, "power_factor": 0.98,
    "frequency": 50.0, "energy_active_import": 1234.5, "energy_active_export": 12.3,
    "energy_reactive_import": 345.6, "energy_reactive_export": 4.5, "max_demand_active": 11.2,
    "max_active_power": 11.2,
}


class SimulatedMeter:
    """Implements the Transport interface (write / read / reset_input / close)."""

    def __init__(self, config: MeterConfig, slave_id: int | None = None, values: dict[str, float] | None = None,
                 live: bool = False, response_delay: float = 0.0) -> None:
        self.config = config
        self.slave_id = slave_id if slave_id is not None else config.communication.slave_id
        self.values = dict(DEFAULT_VALUES, **(values or {}))
        self.live = live                       # vary the values a little over time (the window's SIM port)
        self.response_delay = response_delay
        self.fault: str | None = None
        self.requests: list[bytes] = []
        self._out = bytearray()
        self._lock = threading.Lock()
        self._t0 = time.monotonic()
        self.closed = False

    # -- the registers a real meter of this model would hold -----------------------
    def registers(self) -> dict[tuple[int, int], int]:
        words: dict[tuple[int, int], int] = {}
        drift = math.sin((time.monotonic() - self._t0) / 3.0) if self.live else 0.0
        for reg in self.config.registers:
            if not reg.available or reg.parameter not in self.values:
                continue
            value = self.values[reg.parameter]
            if self.live and not reg.parameter.startswith("energy") and reg.parameter != "frequency":
                value *= 1 + 0.004 * drift
            for i, w in enumerate(encode(value, reg.layout, reg.scaling_factor, reg.unit_factor)):
                words[(reg.function_code, reg.address + i)] = w
        return words

    def _readable(self, fc: int, address: int, count: int) -> bool:
        """Inside the documented register range (unlisted words in it read 0, like Gavazzi's
        'n.a.' rows); outside it the meter answers 'illegal data address'."""
        regs = [r for r in self.config.registers if r.available]
        if not regs:
            return False
        return min(r.address for r in regs) <= address and address + count <= max(r.end for r in regs)

    def reopen(self) -> "SimulatedMeter":
        """What opening the port again does: fails while 'unplugged'."""
        if self.fault == "unplug":
            raise OSError("The simulated port is unplugged.")
        self.closed = False
        return self

    # -- Transport ------------------------------------------------------------------
    def write(self, data: bytes) -> None:
        if self.fault == "unplug" or self.closed:
            raise OSError("The simulated port was unplugged.")
        self.requests.append(bytes(data))
        with self._lock:
            self._out.clear()
            if not rtu.crc_ok(data) or len(data) != 8:
                return                                     # a real slave ignores a corrupted request
            slave, fc = data[0], data[1]
            if slave != self.slave_id or self.fault == "silent":
                return
            address, count = data[2] << 8 | data[3], data[4] << 8 | data[5]
            answer_slave = slave + 1 if self.fault == "wrong_slave" else slave
            if self.fault and self.fault.startswith("exception:"):
                frame = rtu.with_crc(bytes((answer_slave, fc | 0x80, int(self.fault.split(":")[1]))))
            elif fc not in self.config.raw.get("limits", {}).get("supported_function_codes", [3, 4]):
                frame = rtu.with_crc(bytes((answer_slave, fc | 0x80, 1)))
            elif not self._readable(fc, address, count):
                frame = rtu.with_crc(bytes((answer_slave, fc | 0x80, 2)))
            else:
                regs = self.registers()
                body = bytearray((answer_slave, fc, 2 * count))
                for a in range(address, address + count):
                    w = regs.get((fc, a), regs.get((3 if fc == 4 else 4, a), 0))   # FC 03 / 04 read the same values
                    body += bytes((w >> 8, w & 0xFF))
                frame = rtu.with_crc(bytes(body))
            if self.fault == "crc":
                frame = frame[:-1] + bytes((frame[-1] ^ 0xFF,))
            if self.fault == "short":
                frame = frame[:len(frame) // 2]
            self._out += frame

    def read(self, size: int, deadline: float) -> bytes:
        if self.fault == "unplug" or self.closed:
            raise OSError("The simulated port was unplugged.")
        if self.response_delay:
            time.sleep(min(self.response_delay, max(0.0, deadline - time.monotonic())))
        with self._lock:
            chunk = bytes(self._out[:size])
            del self._out[:size]
        if len(chunk) < size:                              # nothing more will come: wait out the timeout
            time.sleep(max(0.0, deadline - time.monotonic()))
        return chunk

    def reset_input(self) -> None:
        if self.fault == "unplug" or self.closed:
            raise OSError("The simulated port was unplugged.")
        with self._lock:
            self._out.clear()

    def close(self) -> None:
        self.closed = True
