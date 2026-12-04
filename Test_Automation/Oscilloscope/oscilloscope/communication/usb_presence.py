"""Which USB instruments are plugged in, whether or not a driver lets us talk to them.

VISA only lists instruments whose driver works. Windows itself knows about the others, so a scan can
say "your scope is there, its driver is missing" instead of "nothing found". Windows only (the
Configuration Manager API, no admin rights, nothing is opened or sent to the device); an empty list
elsewhere.
"""
from __future__ import annotations

import ctypes
import logging
import sys
from dataclasses import dataclass

LOGGER = logging.getLogger(__name__)

PICO_VID = "VID_0CE9"
USBTMC_CLASS = "USB\\CLASS_FE&SUBCLASS_03"      # USB Test & Measurement Class: what VISA talks to

_CR_SUCCESS = 0
_FILTER_ENUMERATOR_PRESENT = 0x1 | 0x100
_COMPATIBLE_IDS = 0x3                           # CM_DRP_COMPATIBLEIDS


@dataclass(frozen=True)
class UsbDevice:
    instance_id: str          # e.g. USB\VID_2A8D&PID_0386\CN64016121
    name: str                 # what the device calls itself, e.g. DSOX1204A
    usbtmc: bool
    problem: int              # Windows problem code, 0 = the driver is loaded and started (28 = no driver)

    @property
    def unreadable(self) -> bool:
        """Something is plugged in but did not even tell Windows what it is (vendor 0000)."""
        return "VID_0000" in self.instance_id.upper()

    @property
    def is_pico(self) -> bool:
        return PICO_VID in self.instance_id.upper()


class _Guid(ctypes.Structure):
    _fields_ = [("d1", ctypes.c_uint32), ("d2", ctypes.c_uint16), ("d3", ctypes.c_uint16), ("d4", ctypes.c_ubyte * 8)]


class _PropertyKey(ctypes.Structure):
    _fields_ = [("fmtid", _Guid), ("pid", ctypes.c_uint32)]


#: DEVPKEY_Device_BusReportedDeviceDesc: the name in the device's own USB descriptor
_BUS_NAME = _PropertyKey(_Guid(0x540B947E, 0x8B40, 0x45BC, (ctypes.c_ubyte * 8)(0xA8, 0xA2, 0x6A, 0x0B, 0x89, 0x4C, 0xBD, 0xA2)), 4)


def usb_devices() -> list[UsbDevice]:
    """Every USB device present now. Never raises: it only improves the scan's messages."""
    if sys.platform != "win32":
        return []
    try:
        return _windows_usb_devices()
    except (OSError, AttributeError, ValueError) as exc:
        LOGGER.warning("Could not list the USB devices: %s", exc)
        return []


def _windows_usb_devices() -> list[UsbDevice]:
    cm = ctypes.WinDLL("cfgmgr32")
    size = ctypes.c_ulong()
    if cm.CM_Get_Device_ID_List_SizeW(ctypes.byref(size), "USB", _FILTER_ENUMERATOR_PRESENT) != _CR_SUCCESS:
        return []
    buffer = ctypes.create_unicode_buffer(size.value)
    if cm.CM_Get_Device_ID_ListW("USB", buffer, size, _FILTER_ENUMERATOR_PRESENT) != _CR_SUCCESS:
        return []
    out = []
    for instance_id in filter(None, buffer[:].split("\0")):
        node = ctypes.c_ulong()
        if cm.CM_Locate_DevNodeW(ctypes.byref(node), instance_id, 0) != _CR_SUCCESS:
            continue                                    # unplugged meanwhile
        status, problem = ctypes.c_ulong(), ctypes.c_ulong()
        cm.CM_Get_DevNode_Status(ctypes.byref(status), ctypes.byref(problem), node, 0)

        ids = ctypes.create_unicode_buffer(2048)
        length = ctypes.c_ulong(ctypes.sizeof(ids))
        found = cm.CM_Get_DevNode_Registry_PropertyW(node, _COMPATIBLE_IDS, None, ids, ctypes.byref(length), 0)
        compatible = ids[:].upper() if found == _CR_SUCCESS else ""

        name = ctypes.create_unicode_buffer(512)
        kind, length = ctypes.c_ulong(), ctypes.c_ulong(ctypes.sizeof(name))
        found = cm.CM_Get_DevNode_PropertyW(node, ctypes.byref(_BUS_NAME), ctypes.byref(kind), name, ctypes.byref(length), 0)
        out.append(UsbDevice(instance_id, name.value if found == _CR_SUCCESS else "", USBTMC_CLASS in compatible, problem.value))
    return out
