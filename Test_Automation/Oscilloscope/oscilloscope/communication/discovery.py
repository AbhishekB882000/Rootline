"""Finding instruments (docs/DRIVER_DEVELOPMENT.md §6).

* VISA (``?*::INSTR``): USB-TMC, GPIB and VXI-11 resources the backend lists.
* LAN mDNS/LXI (``_lxi._tcp`` / ``_vxi-11._tcp`` / ``_hislip._tcp``) via zeroconf, if installed.
* Serial ports only when the user enables it: probing unknown serial devices can have side effects.
* Pico devices: reported as unavailable with the reason (SDK missing / adapter pending), only when one is plugged in.
* Without a working VISA library, USB instruments come from the Windows driver (usbtmc_windows.py).
* USB instruments Windows sees but VISA does not (no driver) are listed as UNAVAILABLE with what to install.
* The simulator is always listed, clearly labelled.

Each candidate is asked ``*IDN?`` with a short timeout. Silent ones are listed as UNRESPONSIVE.
Nothing is ever connected automatically (CLAUDE.md rule 15).
"""
from __future__ import annotations

import logging
import socket
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field
from typing import Any, Literal

from oscilloscope.communication.transport import TransportFactory, VisaBackend, open_transport
from oscilloscope.communication.usb_presence import UsbDevice, usb_devices
from oscilloscope.communication.usbtmc_windows import list_usbtmc
from oscilloscope.drivers.errors import BackendUnavailable, CommunicationError
from oscilloscope.drivers.registry import adapter_for
from oscilloscope.drivers.scpi_driver import GenericScpiDriver, interface_of
from oscilloscope.drivers.sdk.pico import picosdk_status
from oscilloscope.drivers.simulated_driver import SIM_IDN, SIM_RESOURCE, SimulatedOscilloscopeDriver
from oscilloscope.models.instrument import parse_idn

LOGGER = logging.getLogger(__name__)

Status = Literal["OK", "UNRESPONSIVE", "UNAVAILABLE"]


@dataclass(frozen=True)
class DiscoveredInstrument:
    resource: str
    interface: str
    status: Status
    idn: str = ""
    driver_name: str = ""
    message: str = ""
    simulated: bool = False

    @property
    def manufacturer(self) -> str:
        return parse_idn(self.idn)[0]

    @property
    def model(self) -> str:
        return parse_idn(self.idn)[1]

    @property
    def serial(self) -> str:
        return parse_idn(self.idn)[2]

    @property
    def firmware(self) -> str:
        return parse_idn(self.idn)[3]

    @property
    def connectable(self) -> bool:
        return self.status == "OK"


@dataclass
class DiscoveryResult:
    instruments: list[DiscoveredInstrument] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)


def _identify(resource: str, transport_factory: TransportFactory, timeout_ms: int) -> DiscoveredInstrument:
    interface = interface_of(resource)
    try:
        transport = transport_factory(resource, timeout_ms)
    except CommunicationError as exc:
        return DiscoveredInstrument(resource, interface, "UNRESPONSIVE", message=str(exc))
    try:
        idn = transport.query("*IDN?").strip()
    except CommunicationError as exc:
        return DiscoveredInstrument(resource, interface, "UNRESPONSIVE", message=str(exc))
    finally:
        transport.close()
    if not idn:
        return DiscoveredInstrument(resource, interface, "UNRESPONSIVE", message="empty *IDN? reply")
    cls = adapter_for(idn)
    message = "Unsupported model: generic mode (identify only)" if cls is GenericScpiDriver else ""
    return DiscoveredInstrument(resource, interface, "OK", idn=idn, driver_name=cls.display_name, message=message)


def mdns_resources(timeout_s: float = 2.0, services: Iterable[str] = ("_lxi._tcp.local.", "_vxi-11._tcp.local.",
                                                                       "_hislip._tcp.local.")) -> list[str]:
    """VISA addresses of LXI/VXI-11/HiSLIP instruments announced on the local network."""
    try:
        from zeroconf import ServiceBrowser, ServiceListener, Zeroconf
    except ImportError:
        return []
    found: set[str] = set()

    class Listener(ServiceListener):
        def add_service(self, zc: Any, type_: str, name: str) -> None:
            info = zc.get_service_info(type_, name, timeout=int(timeout_s * 1000))
            if not info:
                return
            for raw in info.addresses:
                ip = socket.inet_ntoa(raw) if len(raw) == 4 else None
                if ip is None:
                    continue
                if type_.startswith("_hislip"):
                    found.add(f"TCPIP0::{ip}::hislip0::INSTR")
                else:
                    found.add(f"TCPIP0::{ip}::inst0::INSTR")

        def update_service(self, zc: Any, type_: str, name: str) -> None:
            return None

        def remove_service(self, zc: Any, type_: str, name: str) -> None:
            return None

    import time

    zc = Zeroconf()
    try:
        browsers = [ServiceBrowser(zc, s, Listener()) for s in services]
        time.sleep(timeout_s)
        for b in browsers:
            b.cancel()
    finally:
        zc.close()
    return sorted(found)


def _without_driver(devices: list[UsbDevice], resources: list[str]) -> list[DiscoveredInstrument]:
    """USB test instruments that are plugged in but that VISA does not list."""
    if any(r.upper().startswith("USB") for r in resources):
        devices = [d for d in devices if d.problem]             # VISA works for USB: only the broken ones
    out = []
    for device in devices:
        if not device.usbtmc:
            continue
        reason = ("Windows has no driver for it" if device.problem == 28 else
                  f"its Windows driver reports problem {device.problem}" if device.problem else
                  "the installed VISA does not list it")
        out.append(DiscoveredInstrument(device.instance_id, "USB", "UNAVAILABLE", idn=f"?,{device.name or 'USB instrument'},"
                                        f"{device.instance_id.rsplit(chr(92), 1)[-1]},", message=f"plugged in, but {reason}"))
    return out


def discover(*, idn_timeout_ms: int = 500, probe_serial: bool = False, use_mdns: bool = True,
             visa_query: str = "?*::INSTR", transport_factory: TransportFactory = open_transport,
             list_resources: Callable[[str], Iterable[str]] | None = None,
             mdns: Callable[[], list[str]] | None = None,
             list_usb: Callable[[], list[UsbDevice]] = usb_devices) -> DiscoveryResult:
    """Scan for instruments. ``list_resources``, ``mdns`` and ``list_usb`` can be replaced in tests."""
    result = DiscoveryResult()
    sim = SimulatedOscilloscopeDriver
    result.instruments.append(DiscoveredInstrument(SIM_RESOURCE, "SIM", "OK", idn=SIM_IDN, driver_name=sim.display_name,
                                                   message="SIMULATED: generated data, no hardware",
                                                   simulated=True))
    resources: list[str] = []
    if list_resources is None:
        try:
            rm = VisaBackend.acquire()
        except BackendUnavailable as exc:
            result.warnings.append(str(exc))
            rm = None
        if rm is not None:
            try:
                resources = list(rm.list_resources(visa_query))
            except Exception as exc:  # noqa: BLE001 - backend-specific errors; reported to the user
                result.warnings.append(f"VISA scan failed: {exc}")
            finally:
                VisaBackend.release()
        if not VisaBackend.native():
            resources += [r for r in list_usbtmc() if r not in resources]
    else:
        resources = list(list_resources(visa_query))
    if use_mdns:
        try:
            for r in (mdns or mdns_resources)():
                if r not in resources:
                    resources.append(r)
        except Exception as exc:  # noqa: BLE001 - network discovery problems are reported, scan continues
            result.warnings.append(f"LAN (mDNS) discovery failed: {exc}")
    for resource in resources:
        if resource.upper().startswith("ASRL") and not probe_serial:
            continue
        result.instruments.append(_identify(resource, transport_factory, idn_timeout_ms))
    usb = list_usb()
    missing = _without_driver(usb, resources)
    for inst in missing:
        result.instruments.append(inst)
        advice = ("Install NI-VISA (or Keysight IO Libraries): close this window and run Install_USB_Driver.bat in the "
                  "Oscilloscope folder, then scan again." if "no driver" in inst.message else
                  "Unplug its USB cable, plug it in again and scan again; if that does not help, restart Windows.")
        result.warnings.append(f"{inst.model} is {inst.message}. {advice}")
    if any(d.is_pico for d in usb):
        available, message = picosdk_status()
        if not available:
            result.warnings.append(message)
    if not missing and not any(i.connectable and not i.simulated for i in result.instruments):
        result.warnings.append("No oscilloscopes detected. Check cable/power, or enter a VISA/IP address manually.")
        if any(d.unreadable for d in usb):
            result.warnings.append("Windows sees a USB device that does not answer (\"USB device not recognized\"). If that is the "
                                   "scope: unplug its USB cable, pull its mains plug for 30 s, start it again and plug it directly "
                                   "into the PC, with another USB cable if needed.")
    return result
