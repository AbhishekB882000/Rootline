"""Plain data types shared between the BLE layer and the UI.

All types are immutable so they can be handed across threads safely.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum


class ConnectionState(Enum):
    DISCONNECTED = "Disconnected"
    CONNECTING = "Connecting"
    CONNECTED = "Connected"
    DISCONNECTING = "Disconnecting"
    RECONNECTING = "Reconnecting"  # link lost; retrying until connected or stopped


@dataclass(frozen=True)
class DeviceInfo:
    address: str
    name: str = ""
    rssi: int | None = None

    @property
    def display_name(self) -> str:
        return self.name or "Unknown device"


@dataclass(frozen=True)
class CharacteristicInfo:
    uuid: str
    description: str
    handle: int
    properties: tuple[str, ...]


@dataclass(frozen=True)
class ServiceInfo:
    uuid: str
    description: str
    handle: int
    characteristics: tuple[CharacteristicInfo, ...] = field(default_factory=tuple)


@dataclass(frozen=True)
class ExpectedCharacteristic:
    role: str
    uuid: str
    purpose: str
    # The characteristic passes if it supports at least one of these.
    required_properties: tuple[str, ...]


@dataclass(frozen=True)
class CharacteristicCheck:
    expected: ExpectedCharacteristic
    found: bool
    service_uuid: str = ""
    properties: tuple[str, ...] = ()

    @property
    def capable(self) -> bool:
        return any(p in self.properties for p in self.expected.required_properties)

    @property
    def passed(self) -> bool:
        return self.found and self.capable

    @property
    def summary(self) -> str:
        if not self.found:
            return "Characteristic not found on the connected device."
        props = ", ".join(self.properties) or "none"
        if not self.capable:
            required = " or ".join(self.expected.required_properties)
            return f"Found, but missing required property ({required}). Properties: {props}."
        return f"Found in service {self.service_uuid}. Properties: {props}."
