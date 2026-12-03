"""Hardware stand-ins for the self-tests and the EV Simulator dry run: a fake BEG1K075G module
on a python-can virtual bus (it confirms set commands like the real module) and a fake
charger BLE link. No hardware, no Bluetooth."""
import concurrent.futures
import struct
import threading
import time

import can
import ble_link
import smr_can as S


class FakeModule(threading.Thread):
    """Module 00 on a virtual bus. Confirms writes like the real module (echo; the 10 02
    broadcast is answered from source 3F); reads answer from the fake's state."""

    def __init__(self, channel, dc_v=300.0, confirm_current=True, dc_factor=1.0):
        super().__init__(daemon=True)
        self.bus = can.Bus(interface="virtual", channel=channel)
        self.dc_v, self.confirm_current = dc_v, confirm_current
        self.dc_factor = dc_factor          # >1: the module sinks more than it was set to
        self.on, self.mode, self.ilim, self.cut = False, 0xA0, 0, 0    # A0: the stored default
        self.writes, self.stop = [], False
        self.silent_at = None               # unplug(): CAN cable pulled, nothing in or out
        self.self_off_s = 10.0              # like the real module: OFF after this long without CAN
        self.alarm = None                   # (byte, bit) of status register 11 10, see smr_can.STATUS_BITS
        self.confirm_off = True             # False: ON / OFF commands are not answered

    def unplug(self):
        self.silent_at = time.monotonic()

    def plug(self):
        self.silent_at = None

    def run(self):
        while not self.stop:
            m = self.bus.recv(0.05)
            if self.silent_at is not None:
                if time.monotonic() - self.silent_at >= self.self_off_s:
                    self.on = False
                continue
            if m is None:
                continue
            p = S.split_id(m.arbitration_id); d = bytes(m.data); reg = (d[0], d[1])
            if p["dst"] not in (0x00, S.BROADCAST):
                continue
            if p["cmd"] == S.CMD_WRITE:
                enum = reg in ((0x11, 0x10), (0x21, 0x10), (0x11, 0x20), (0x11, 0x26))
                self.writes.append((reg, d[7] if enum else S.value_of(d)))
                if reg == (0x11, 0x10):
                    self.on = d[7] == 0xA0
                    if not self.confirm_off:
                        continue
                if reg == (0x21, 0x10): self.mode = d[7]
                if reg == (0x11, 0x02):
                    self.ilim = S.value_of(d)
                    if not self.confirm_current:
                        continue                                       # a module that never confirms
                if reg == (0x11, 0x32): self.cut = S.value_of(d)
                src = S.BROADCAST if p["dst"] == S.BROADCAST else 0x00
                # like the real module (bench, 2026-11-13): 11 02 confirmed in 10 mA steps
                # (25335 -> 25330), 10 02 one count low (25335 -> 25334)
                if reg == (0x11, 0x02):
                    d = S.make_data(reg, S.value_of(d) // 10 * 10)
                elif reg == (0x10, 0x02):
                    d = S.make_data(reg, max(0, S.value_of(d) - 1))
                self.bus.send(can.Message(arbitration_id=S.make_id(S.CMD_WRITE, S.CONTROLLER_ADDR, src),
                                          data=d, is_extended_id=True))
                continue
            sink = self.sink_a() * 1000
            vals = {(0x11, 0x01): int(self.dc_v * 1000), (0x11, 0x02): -int(sink), (0x11, 0x30): 1_000_000,
                    (0x11, 0x31): 150_000, (0x11, 0x32): 73_000, (0x11, 0x33): 22_000_000}
            if reg == (0x11, 0x10):
                out = bytearray([0x11, 0x10, 0, 0, 0, 0, 0 if self.on else 1, 0])
                if self.alarm:
                    out[self.alarm[0]] |= 1 << self.alarm[1]
                out = bytes(out)
            elif reg == (0x11, 0x11): out = bytes([0x11, 0x11, 0, 0, 0, 0, 0, 1 if self.mode == 0xA1 else 0])
            else: out = bytes(reg) + b"\0\0" + struct.pack(">i", vals.get(reg, 0))
            self.bus.send(can.Message(arbitration_id=S.make_id(S.CMD_READ, S.CONTROLLER_ADDR, 0x00),
                                      data=out, is_extended_id=True))
        self.bus.shutdown()

    def currents(self):
        return [v / 1000 for reg, v in self.writes if reg == (0x11, 0x02)]

    def sink_a(self):
        """The DC current it actually sinks (A)."""
        return min(self.ilim, 60_000) / 1000 * self.dc_factor if (self.on and self.mode == 0xA1) else 0.0


class FakeBle:
    """The charger over BLE: 32 A rated, 242.313 V R-phase (the request's example). The measured
    AC current (10AC14 / A7 / A9) is set per test; a value may be a function (read each time).
    10AC56 = phase configuration (3), 10AC67 = charger state (4 = CHARGING)."""

    def __init__(self, on_state=None):
        self.values = {"10AC86": 32.0, "10AC4F": 32.0, "10AC0A": 242.313, "10AC0B": 240.0, "10AC0C": 238.0,
                       "10AC14": 0.0, "10ACA7": 0.0, "10ACA9": 0.0, "10AC56": 3, "10AC67": 4}
        self.fail = None
        self.connected, self.address = True, "AC:D9:29:8E:5E:0B"
        self.reachable, self.connects = True, 0       # reachable = False: the charger is off
        self.requests, self.active, self.max_active = [], 0, 0
        self._lock = threading.Lock()

    def read_float(self, definition, **_kw):
        with self._lock:
            self.active += 1
            self.max_active = max(self.max_active, self.active)
        try:
            self.requests.append(definition.header)
            time.sleep(0.03)
            if not self.connected:
                raise ble_link.BleError("The charger is not connected over BLE.")
            if definition.header == self.fail:
                raise ble_link.BleError(f"No reply to {definition.header} within 1 s.")
            value = self.values[definition.header]
            return value() if callable(value) else value
        finally:
            with self._lock:
                self.active -= 1

    def read_int(self, definition, **kw):
        return int(self.read_float(definition, **kw))

    def connect(self, address):
        self.connects += 1
        self.connected = self.reachable
        future = concurrent.futures.Future()
        if self.reachable:
            future.set_result(None)
        else:
            future.set_exception(ble_link.BleError("Device not found."))
        return future

    def disconnect(self):
        self.connected = False
        future = concurrent.futures.Future()
        future.set_result(None)
        return future

    def power_cut(self):
        """The charger loses power: the link drops and it cannot be found."""
        self.reachable = self.connected = False

    def close(self):
        pass


#: the fake charger's phase voltages (R, Y, B)
PHASE_V = (242.313, 240.0, 238.0)


def charger_follows(module, ble, phases_used, power_factor=0.99, ac_factor=1.0):
    """The fake charger's measured AC current follows what the module really sinks:
    P = V_DC x I_DC, I_AC = P / (PF x sum of the phase voltages in use), on each phase in use."""
    volts = sum(PHASE_V[:phases_used])

    def amps():
        return ac_factor * module.sink_a() * module.dc_v / (volts * power_factor)
    for header in ("10AC14", "10ACA7", "10ACA9")[:phases_used]:
        ble.values[header] = amps


def wait(cond, timeout=6.0):
    end = time.monotonic() + timeout
    while time.monotonic() < end and not cond():
        time.sleep(0.05)
    return cond()
