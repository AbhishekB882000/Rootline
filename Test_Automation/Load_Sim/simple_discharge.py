"""Simplest possible SMR discharge (load mode) -- no app, no UI.

Turns ONE BEG1K075G on in grid-on inverter (load) mode and sinks a DC current,
using the vendor's sequence (BEG1K075G How-to Guide, 2.2) plus the two extra
commands from the NPI grid-on script (11 26 and 10 02). Prints DC V / A and AC
power once a second. Ctrl+C switches the module OFF.

    py simple_discharge.py                      # 10 A, cut-off 200 V, IXXAT channel 0
    py simple_discharge.py --amps 20 --cutoff 300
    py simple_discharge.py --channel 1

Close Load_Sim first: only one program can hold the IXXAT channel.

The cut-off MUST be BELOW the DC source voltage, or the module sinks nothing.
"""
import argparse
import time

import can

CTRL = 0xF0                      # our address
BROADCAST = 0x3F


def make_id(cmd, dst):           # error 0 | device 0x0A | cmd | dst | src
    return (0x0A << 22) | (cmd << 16) | (dst << 8) | CTRL


WRITE_ALL = make_id(0x24, BROADCAST)   # 0x02A43FF0, same as the vendor guide
READ_00 = make_id(0x23, 0x00)          # 0x02A300F0


def frame(r0, r1, value):
    return [r0, r1, 0, 0] + list(int(value).to_bytes(4, "big"))


def value(data):                 # bytes 4-7, big-endian, /1000 (signed)
    return int.from_bytes(bytes(data[4:8]), "big", signed=True) / 1000


def send(bus, arb_id, data):
    bus.send(can.Message(arbitration_id=arb_id, data=data, is_extended_id=True))
    time.sleep(0.05)


def read(bus, r0, r1, timeout=0.3):
    send(bus, READ_00, frame(r0, r1, 0))
    end = time.time() + timeout
    while time.time() < end:
        m = bus.recv(0.05)
        if m and m.arbitration_id & 0xFF == 0x00 and ((m.arbitration_id >> 8) & 0xFF) == CTRL \
                and m.data[0] == r0 and m.data[1] == r1:
            if (m.arbitration_id >> 26) & 0x7:
                return None      # error reply (e.g. still starting up)
            return value(m.data)
    return None


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--channel", type=int, default=0, help="IXXAT channel (default 0)")
    ap.add_argument("--amps", type=float, default=10.0, help="discharge (sink) current, A")
    ap.add_argument("--cutoff", type=float, default=200.0, help="discharge cut-off voltage, V")
    a = ap.parse_args()

    bus = can.Bus(interface="ixxat", channel=a.channel, bitrate=125000)
    print(f"IXXAT channel {a.channel} open at 125 kbit/s")
    try:
        v = read(bus, 0x11, 0x01, 1.0)
        if v is None:
            print("Module 00 does not answer. Check wiring / power / channel. (Wait ~10 s after power-on.)")
            return
        print(f"DC voltage now {v:.1f} V")
        if v <= a.cutoff:
            print(f"WARNING: cut-off {a.cutoff:g} V is not below the DC voltage {v:.1f} V -> it will sink 0 A.")

        mA = round(a.amps * 1000)
        send(bus, WRITE_ALL, frame(0x21, 0x10, 0xA1))                 # 1. grid-on inverter (load) mode
        send(bus, WRITE_ALL, frame(0x11, 0x26, 0xA2))                 # 2. automatic switching (NPI script)
        send(bus, WRITE_ALL, frame(0x11, 0x32, round(a.cutoff * 1000)))   # 3. discharge cut-off voltage
        send(bus, WRITE_ALL, frame(0x11, 0x02, mA))                   # 4. DC discharge current (module)
        send(bus, WRITE_ALL, frame(0x10, 0x02, mA))                   # 5. system discharge current (NPI script)
        send(bus, WRITE_ALL, frame(0x11, 0x10, 0xA0))                 # 6. power ON
        print(f"Sent: load mode, cut-off {a.cutoff:g} V, discharge {a.amps:g} A, ON. Ctrl+C to stop.\n")

        while True:                                                   # keep-alive: off after 10 s silence
            send(bus, WRITE_ALL, frame(0x11, 0x10, 0xA0))
            dv, da, acw = read(bus, 0x11, 0x01), read(bus, 0x11, 0x02), read(bus, 0x21, 0x08)
            f = lambda x, d: "  -  " if x is None else f"{x:.{d}f}"   # noqa: E731
            print(f"{time.strftime('%H:%M:%S')}  DC {f(dv, 1)} V  {f(da, 2)} A   AC {f(acw, 0)} W")  # display-only
            time.sleep(0.6)
    except KeyboardInterrupt:
        pass
    finally:
        send(bus, WRITE_ALL, frame(0x11, 0x10, 0xA1))                 # OFF
        print("\nModule OFF sent.")
        bus.shutdown()


if __name__ == "__main__":
    main()
