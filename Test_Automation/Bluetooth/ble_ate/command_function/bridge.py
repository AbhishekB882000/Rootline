"""Connects the CommandService to the app's existing BleController (Qt timers and signals).

No second BLE stack: frames go out through ``BleController.send`` and replies come from its
``rx_received`` signal, exactly like the terminal's commands. While a reboot is awaited and
the app's auto-reconnect has stopped, the bridge asks the controller to reconnect.
"""
from __future__ import annotations

import time
from collections.abc import Callable

from PySide6.QtCore import QObject, QTimer, Signal, Slot

from ..ble_controller import BleController
from ..models import ConnectionState
from .registry import Registry
from .service import CommandService, LogEntry, Outcome
from .settings import Settings


class _QtTimer:
    def __init__(self, parent: QObject, seconds: float, fn: Callable[[], None]) -> None:
        self._timer = QTimer(parent)
        self._timer.setSingleShot(True)
        self._timer.timeout.connect(fn)
        self._timer.timeout.connect(self._timer.deleteLater)
        self._timer.start(max(0, int(seconds * 1000)))

    def cancel(self) -> None:
        try:
            self._timer.stop()
            self._timer.deleteLater()
        except RuntimeError:            # already deleted after firing
            pass


class QtScheduler:
    def __init__(self, parent: QObject) -> None:
        self._parent = parent

    def call_later(self, seconds: float, fn: Callable[[], None]) -> _QtTimer:
        return _QtTimer(self._parent, seconds, fn)

    def now(self) -> float:
        return time.monotonic()


class ServiceBridge(QObject):
    logged = Signal(object)          # LogEntry
    finished = Signal(object)        # Outcome
    state_changed = Signal(str)      # idle / busy / waiting_reconnect
    link_changed = Signal(bool)

    def __init__(self, controller: BleController, registry: Registry, settings: Settings,
                 blocker: Callable[[], str], parent: QObject | None = None,
                 service_class: type[CommandService] = CommandService) -> None:
        super().__init__(parent)
        self._controller = controller
        self._address = ""
        self._link_state = ConnectionState.DISCONNECTED
        self.service = service_class(              # BLE_APP passes its own subclass
            registry, controller.send, QtScheduler(self), settings,
            on_log=self.logged.emit, on_finished=self.finished.emit, on_state=self._on_state, blocker=blocker)
        self._retry = QTimer(self)
        self._retry.setInterval(int(settings.reconnect_retry_s * 1000))
        self._retry.timeout.connect(self._retry_connect)
        controller.rx_received.connect(self._on_rx)
        controller.io_error.connect(self.service.on_send_failed)
        controller.connection_state_changed.connect(self._on_connection)

    @property
    def address(self) -> str:
        return self._address

    @Slot(object, str)
    def _on_rx(self, data: bytes, source: str) -> None:
        if source == "RX":           # the configured RX characteristic, as the terminal's commands use
            self.service.on_rx(bytes(data))

    @Slot(object, str)
    def _on_connection(self, state: ConnectionState, address: str) -> None:
        self._link_state = state
        if state is ConnectionState.CONNECTED:
            self._address = address or self._address
        connected = state is ConnectionState.CONNECTED
        if connected != self.service.connected:
            self.service.on_link(connected)
            self.link_changed.emit(connected)
        self._sync_retry()

    def _on_state(self, state: str) -> None:
        self._sync_retry()
        self.state_changed.emit(state)

    def _sync_retry(self) -> None:
        """Retry the connection only while a reboot is awaited and nothing else is reconnecting."""
        need = (self.service.waiting_for_reconnect and self._link_state is ConnectionState.DISCONNECTED
                and bool(self._address))
        if need and not self._retry.isActive():
            self._retry.start()
        elif not need:
            self._retry.stop()

    @Slot()
    def _retry_connect(self) -> None:
        if self._link_state is ConnectionState.DISCONNECTED and self._address:
            self._controller.connect_device(self._address)


__all__ = ["ServiceBridge", "LogEntry", "Outcome"]
