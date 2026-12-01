"""Turn Bleak / OS exceptions into messages an operator can act on."""
from __future__ import annotations

from bleak.exc import BleakDeviceNotFoundError, BleakError

_ADAPTER_HINTS = (
    "no bluetooth adapter",
    "bluetooth adapter",
    "device is not ready",
    "radio is off",
    "adapter not",
    "bluetooth is turned off",
    "bluetooth device is turned off",
)


def describe_error(exc: BaseException) -> str:
    if isinstance(exc, BleakDeviceNotFoundError):
        return (
            "Device not found. Make sure it is powered on, advertising and in range, "
            "then scan again."
        )
    if isinstance(exc, TimeoutError):
        return "Timed out waiting for the device to respond. Move closer to the device and retry."

    text = str(exc).strip() or type(exc).__name__
    if any(hint in text.lower() for hint in _ADAPTER_HINTS):
        return (
            "Bluetooth adapter unavailable. Check that Bluetooth is turned on and the "
            f"adapter is not in use by another application. ({text})"
        )
    if isinstance(exc, BleakError):
        return text
    return f"{type(exc).__name__}: {text}"
