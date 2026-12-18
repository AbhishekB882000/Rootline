"""What each link's device must offer. The simulated devices (ate.sim) implement
these, and a real adapter wrapping an existing script must implement the same.

Every device also has open(), close() and ping() (connection layer).
The script each real adapter wraps is named in settings/connections.json ("wraps").
"""

from __future__ import annotations

from typing import Any, Protocol


class BleDevice(Protocol):
    def exchange(self, frame_hex: str) -> str: ...  # raw frame -> raw reply (hex)
    def read_item(self, item: str) -> Any: ...  # EVAC ble_items.json name -> value
    def action(self, item: str) -> None: ...  # EVAC ble_items.json action name


class CmsDevice(Protocol):
    def send(self, action: str, payload: dict[str, Any]) -> dict[str, Any]: ...
    def active_transaction(self) -> int | None: ...


class RmsDevice(Protocol):
    def control(self, ctrl_type: int) -> dict[str, Any]: ...  # ctrl.req -> ctrl.conf


class IoCardDevice(Protocol):
    def set_cp(self, level: str) -> None: ...
    def read_cp(self) -> str: ...
    def set_supply(self, on: bool) -> None: ...
    def read_supply(self) -> bool: ...


class MeterDevice(Protocol):
    def read(self) -> dict[str, Any]: ...  # voltage_v / current_a: one value per phase


class LoadDevice(Protocol):
    def set_current(self, amps: float) -> None: ...
    def off(self) -> None: ...
    def read_set_current(self) -> float: ...
    def read_current(self) -> float: ...


class DsoDevice(Protocol):
    def read_duty(self) -> float | None: ...  # CP PWM duty in %, None = no PWM


class UartDevice(Protocol):
    def read_lines(self) -> list[str]: ...  # new log lines since the last call
