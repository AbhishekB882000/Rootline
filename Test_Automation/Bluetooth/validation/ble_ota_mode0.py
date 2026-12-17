"""Run the BLE OTA mode 0 validation cases (4_Validation_Python_BLE_OTA_Guide.md section 7).

Against a real charger (Windows 11, bleak):

    .venv\\Scripts\\python.exe -m validation.ble_ota_mode0 --address AA:BB:CC:DD:EE:FF --file app.bin

Against the simulated charger (a dry run of the cases; no hardware, times scaled down):

    .venv\\Scripts\\python.exe -m validation.ble_ota_mode0 --simulate --scale 0.1

Options: --cases 1-23,25,27 (default: every case except 26), --install (the "completes" cases
install for real instead of using the wrong-CRC trick of guide section 6), --charging (case 26:
a charging session is running), --settle 65 (seconds after a failed or aborted case),
--report path.md. Exit code 1 when any case fails.

Keep the charger's serial log (Docklight) running: the wrong-CRC trick's pass criterion, the
calculated CRC, is printed there (guide sections 6 and 8).
"""
from __future__ import annotations

import argparse
import asyncio
import logging
import os
import sys
import time
from datetime import datetime
from pathlib import Path

if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from ble_ate import config  # noqa: E402
from ble_ate.ota import protocol_no_ack as p0  # noqa: E402
from validation.mode0_cases import CASES, NA, PASS, Ctx, Rig, run_cases  # noqa: E402

DEFAULT_CASES = [n for n in CASES if n != 26]  # 26 needs an operator-started charging session
CONNECT_ATTEMPTS = 3  # guide 9: the first connection of a run can drop after ~3 s; retry it


class BleakRig(Rig):
    """A real charger over BLE (bleak, tested by the firmware team on Windows 11)."""

    def __init__(self, address: str, log) -> None:
        super().__init__()
        self.address = address
        self.log = log
        self.client = None

    async def _open(self) -> int:
        from bleak import BleakClient

        last: Exception | None = None
        for attempt in range(1, CONNECT_ATTEMPTS + 1):
            client = BleakClient(self.address, disconnected_callback=lambda _c: self.lost(),
                                 timeout=config.CONNECT_TIMEOUT_S)
            try:
                await client.connect()
                await client.start_notify(config.SET_GATT_RX_CHAR, lambda _c, d: self.received(bytes(d)))
                await request_fast_interval(client, self.log)
                await asyncio.sleep(1.0)
                if not client.is_connected:
                    raise ConnectionError("the link dropped right after connecting")
            except Exception as exc:  # noqa: BLE001 - retried
                last = exc
                self.log(f"    connect attempt {attempt} failed: {exc}")
                try:
                    await client.disconnect()
                except Exception:  # noqa: BLE001, S110 - already down
                    pass
                continue
            self.client = client
            self.log(f"    connected to {self.address}, MTU {client.mtu_size} "
                     f"(payload {p0.payload_for_mtu(client.mtu_size)})")
            return client.mtu_size
        raise ConnectionError(f"could not connect to {self.address}: {last}")

    async def _close(self) -> None:
        client, self.client = self.client, None
        if client is not None:
            try:
                await client.disconnect()
            except Exception as exc:  # noqa: BLE001 - the link is gone either way
                self.log(f"    disconnect: {exc}")

    async def _write(self, data: bytes) -> None:
        if self.client is None:
            raise ConnectionError("not connected")
        await self.client.write_gatt_char(config.SET_GATT_TX_CHAR, data, response=True)


async def request_fast_interval(client, log) -> None:
    """Guide section 2: ask Windows for the 15 ms connection interval (throughput optimized)."""
    if sys.platform != "win32":
        return
    try:
        from winrt.windows.devices.bluetooth import BluetoothLEPreferredConnectionParameters as Pref

        dev = client._backend._requester  # WinRT BluetoothLEDevice (internal to bleak)
        before = dev.get_connection_parameters().connection_interval * 1.25
        dev.request_preferred_connection_parameters(Pref.throughput_optimized)
        await asyncio.sleep(1.0)
        after = dev.get_connection_parameters().connection_interval * 1.25
        log(f"    connection interval {before:.2f} ms -> {after:.2f} ms")
    except Exception as exc:  # noqa: BLE001 - the cases still run at the default interval
        log(f"    could not request a 15 ms connection interval: {exc}")


def parse_cases(text: str) -> list[int]:
    out: list[int] = []
    for part in text.split(","):
        part = part.strip()
        if not part:
            continue
        lo, _, hi = part.partition("-")
        out.extend(range(int(lo), int(hi or lo) + 1))
    unknown = [n for n in out if n not in CASES]
    if unknown:
        raise argparse.ArgumentTypeError(f"no such case: {unknown}")
    return out


def write_report(path: Path, results, header: list[str]) -> None:
    lines = ["# BLE OTA mode 0 validation", "", *header, "",
             "| # | Case | Result | Time (s) | Details |", "|---|---|---|---|---|"]
    lines += [f"| {r.number} | {r.name} | {r.status} | {r.seconds:g} | {r.detail.replace('|', '/')} |"
              for r in results]
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")


async def main_async(args: argparse.Namespace) -> int:
    log_lines: list[str] = []

    def log(text: str) -> None:
        line = f"{datetime.now():%H:%M:%S.%f}"[:-3] + "  " + text
        log_lines.append(line)
        print(line, flush=True)  # noqa: T201 - a console tool

    if args.simulate:
        from validation.mode0_sim import Mode0ChargerSim, SimRig

        sim = Mode0ChargerSim(scale=args.scale, charging=args.charging)
        rig: Rig = SimRig(sim)
        target = f"simulated charger (times x{args.scale:g})"
    else:
        rig = BleakRig(args.address, log)
        target = f"charger {args.address}"
    data = Path(args.file).read_bytes() if args.file else os.urandom(args.size)
    name = Path(args.file).name if args.file else f"{args.size}-byte random image"
    ctx = Ctx(data=data, log=log, install=args.install, charging=args.charging, settle_s=args.settle)
    header = [f"- Target: {target}", f"- Image: {name}, {len(data):,} bytes, CRC-32 0x{ctx.crc:08X} (padded to 4)",
              f"- Started: {datetime.now():%Y-%m-%d %H:%M:%S}",
              f"- 'Completes' means: {'installed (24 24 24)' if args.install else 'wrong-CRC trick, EE EE at 03 25 25 (guide 6)'}"]
    for line in header:
        log(line)
    try:
        await rig.connect()
        results = await run_cases(rig, ctx, args.cases)
    finally:
        if rig.connected:
            await rig.disconnect()
        if args.simulate:
            await sim.close()
    failed = [r for r in results if r.status not in (PASS, NA)]
    log(f"{sum(r.status == PASS for r in results)} passed, {len(failed)} not passed "
        f"({', '.join(f'{r.number} {r.status}' for r in failed) or 'none'}).")
    report = Path(args.report) if args.report else (
        config.APP_DIR / "logs" / f"ble_ota_mode0_{datetime.now():%Y%m%d_%H%M%S}.md")
    write_report(report, results, header)
    report.with_suffix(".log").write_text("\n".join(log_lines) + "\n", encoding="utf-8")
    log(f"Report: {report}")
    return 1 if any(r.status == "FAIL" for r in results) else 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    target = parser.add_mutually_exclusive_group(required=True)
    target.add_argument("--address", help="the charger's BLE address")
    target.add_argument("--simulate", action="store_true", help="run against the simulated charger")
    parser.add_argument("--file", help="firmware image (.bin); with --simulate a random image is used if omitted")
    parser.add_argument("--size", type=int, default=40_000, help="random image size for --simulate")
    parser.add_argument("--cases", type=parse_cases, default=DEFAULT_CASES, help="e.g. 1-23,25,27")
    parser.add_argument("--install", action="store_true", help="'completes' cases install for real")
    parser.add_argument("--charging", action="store_true", help="case 26: a charging session is running")
    parser.add_argument("--settle", type=float, default=p0.TEST_SETTLE_S,
                        help="seconds after a failed or aborted case (guide 6: 65)")
    parser.add_argument("--scale", type=float, default=0.1, help="--simulate: time scale of the charger")
    parser.add_argument("--report", help="report path (.md); a .log is written next to it")
    args = parser.parse_args(argv)
    if not args.simulate and not args.file:
        parser.error("--file is required with --address")
    logging.basicConfig(level=logging.WARNING)
    started = time.monotonic()
    code = asyncio.run(main_async(args))
    print(f"Finished in {time.monotonic() - started:.0f} s.")  # noqa: T201
    return code


if __name__ == "__main__":
    sys.exit(main())
