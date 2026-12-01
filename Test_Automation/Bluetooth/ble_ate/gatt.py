"""GATT snapshot and characteristic verification (pure functions, no I/O)."""
from __future__ import annotations

from collections.abc import Iterable, Sequence

from bleak.backends.service import BleakGATTService

from .config import EXPECTED_CHARACTERISTICS
from .models import (
    CharacteristicCheck,
    CharacteristicInfo,
    ExpectedCharacteristic,
    ServiceInfo,
)


def snapshot_services(services: Iterable[BleakGATTService]) -> list[ServiceInfo]:
    """Copy Bleak's live service objects into immutable records for the UI."""
    return [
        ServiceInfo(
            uuid=service.uuid.lower(),
            description=service.description,
            handle=service.handle,
            characteristics=tuple(
                CharacteristicInfo(
                    uuid=char.uuid.lower(),
                    description=char.description,
                    handle=char.handle,
                    properties=tuple(char.properties),
                )
                for char in service.characteristics
            ),
        )
        for service in services
    ]


def verify_characteristics(
    services: Sequence[ServiceInfo],
    expected: Sequence[ExpectedCharacteristic] = EXPECTED_CHARACTERISTICS,
) -> list[CharacteristicCheck]:
    found: dict[str, tuple[ServiceInfo, CharacteristicInfo]] = {}
    for service in services:
        for char in service.characteristics:
            found.setdefault(char.uuid.lower(), (service, char))

    checks: list[CharacteristicCheck] = []
    for item in expected:
        match = found.get(item.uuid.lower())
        if match is None:
            checks.append(CharacteristicCheck(expected=item, found=False))
            continue
        service, char = match
        checks.append(
            CharacteristicCheck(
                expected=item,
                found=True,
                service_uuid=service.uuid,
                properties=char.properties,
            )
        )
    return checks
