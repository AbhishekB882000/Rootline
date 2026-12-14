"""'Scan' buttons on the Instruments page: what can be picked for each instrument on this PC.

Each function returns ``{"fields": {field: [{"value", "label", "set"?}]}, "message": str}``.
``set`` (optional) fills more than one field when the option is picked (BLE: address + name).
Nothing here raises: a missing driver or library gives an empty list and a message saying why.
"""
from __future__ import annotations

import asyncio
import logging
import socket
from typing import Any, Callable

from .. import paths

log = logging.getLogger(__name__)

Result = dict[str, Any]


def _com_ports() -> list[dict[str, Any]]:
    try:
        from serial.tools import list_ports
    except ImportError:
        return []
    ports = sorted(list_ports.comports(), key=lambda p: (len(p.device), p.device))
    return [{"value": p.device, "label": f"{p.device} - {p.description or 'serial port'}"} for p in ports]


def _ports_result(what: str) -> Result:
    opts = _com_ports()
    msg = "" if opts else f"No COM port found. Plug in the {what} and press Scan again."
    return {"fields": {"port": opts}, "message": msg}


def uart(_s: dict[str, Any]) -> Result:
    return _ports_result("USB-serial adapter (charger UART)")


def ev(_s: dict[str, Any]) -> Result:
    return _ports_result("USB-RS485 converter wired to the IO card (EV simulator)")


def modbus(_s: dict[str, Any]) -> Result:
    res = _ports_result("USB-RS485 converter")
    base = paths.SIBLINGS.get("energy_meter")
    maps = []
    if base is not None:
        root = base / "energy_meter" / "config" / "manufacturers"
        for p in sorted(root.glob("*/*.json")) if root.exists() else []:
            rel = f"{p.parent.name}/{p.name}"
            maps.append({"value": rel, "label": f"{p.parent.name.replace('_', ' ').title()} {p.stem}"})
    res["fields"]["map"] = maps
    return res


def ble(s: dict[str, Any]) -> Result:
    try:
        from bleak import BleakScanner
    except ImportError:
        return {"fields": {"address": []}, "message": "bleak is not installed"}
    timeout = min(float(s.get("scan_timeout_s") or 6), 15)

    async def run() -> list[Any]:
        found = await BleakScanner.discover(timeout=timeout, return_adv=True)
        return list(found.values())
    try:
        found = asyncio.run(run())
    except Exception as exc:
        return {"fields": {"address": []}, "message": f"Bluetooth scan failed: {exc}. Is Bluetooth on?"}
    rows = []
    for dev, adv in found:
        name = dev.name or adv.local_name or ""
        if not name:
            continue
        rows.append((adv.rssi if adv.rssi is not None else -999, name, dev.address))
    rows.sort(reverse=True)
    opts = [{"value": addr, "label": f"{name}  ({addr}, {rssi} dBm)", "set": {"address": addr, "name": name}}
            for rssi, name, addr in rows]
    msg = "" if opts else "No named Bluetooth device found. Power the charger and press Scan again."
    return {"fields": {"address": opts}, "message": msg}


def scope(_s: dict[str, Any]) -> Result:
    try:
        import pyvisa
    except ImportError:
        return {"fields": {"resource": []}, "message": "pyvisa is not installed"}
    import warnings
    found: list[str] = []
    note = ""
    for backend in ("", "@py"):
        try:
            rm = pyvisa.ResourceManager(backend) if backend else pyvisa.ResourceManager()
            with warnings.catch_warnings():
                warnings.simplefilter("ignore")
                found = [r for r in rm.list_resources() if not r.upper().startswith("ASRL")]
            if found:
                break
        except Exception as exc:
            note = str(exc)
    opts = [{"value": r, "label": r} for r in found]
    msg = "" if opts else ("No VISA instrument found. Connect the scope by USB or LAN (a LAN scope can be typed as "
                           "TCPIP0::<ip>::INSTR)." + (f" ({note})" if note else ""))
    return {"fields": {"resource": opts}, "message": msg}


def load(_s: dict[str, Any]) -> Result:
    try:
        import can
    except ImportError:
        return {"fields": {"channel": []}, "message": "python-can is not installed"}
    try:
        cfgs = can.detect_available_configs(interfaces=["ixxat"])
    except Exception as exc:
        cfgs = []
        log.info("ixxat detect: %s", exc)
    opts = []
    for c in cfgs:
        ch = c.get("channel", 0)
        hw = c.get("unique_hardware_id") or ""
        opts.append({"value": ch, "label": f"IXXAT channel {ch}" + (f" ({hw})" if hw else ""),
                     "set": {"interface": "ixxat", "channel": ch}})
    msg = "" if opts else "No IXXAT adapter found. Plug it in, install the IXXAT VCI driver, close Load_Sim, then Scan."
    return {"fields": {"channel": opts}, "message": msg}


def prog(s: dict[str, Any]) -> Result:
    from .real_prog import find_cli
    cli = find_cli(str(s.get("cli_path") or ""))
    opts = [{"value": cli, "label": cli}] if cli else []
    msg = "" if cli else "STM32_Programmer_CLI not found. Install STM32CubeProgrammer, or type its path."
    return {"fields": {"cli_path": opts}, "message": msg}


def csms(_s: dict[str, Any]) -> Result:
    addrs: list[str] = []
    try:
        for info in socket.getaddrinfo(socket.gethostname(), None, socket.AF_INET):
            ip = info[4][0]
            if not ip.startswith("127.") and ip not in addrs:
                addrs.append(ip)
    except OSError:
        pass  # reviewed: no local addresses from the resolver: the list stays as it is
    opts = [{"value": ip, "label": f"{ip} (this PC)"} for ip in addrs]
    msg = "" if opts else "No network address found. Connect this PC to the charger's network."
    return {"fields": {"public_host": opts}, "message": msg}


SCANNERS: dict[str, Callable[[dict[str, Any]], Result]] = {
    "uart": uart, "ev": ev, "modbus": modbus, "ble": ble, "scope": scope, "load": load, "prog": prog, "csms": csms}


def discover(name: str, settings: dict[str, Any]) -> Result:
    fn = SCANNERS.get(name)
    if fn is None:
        return {"fields": {}, "message": "nothing to scan for this instrument"}
    try:
        return fn(settings or {})
    except Exception as exc:  # never crash the page
        log.exception("discover %s", name)
        return {"fields": {}, "message": f"scan failed: {exc}"}
