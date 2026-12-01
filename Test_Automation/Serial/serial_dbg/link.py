"""USB serial port: discovery, connect / disconnect, receive, unplug and auto-reconnect.

Built on QtSerialPort, so data arrives on the Qt event loop (``readyRead``) without a
reader thread. The port list is polled, which catches USB-serial adapters being plugged
in or pulled out.
"""
from __future__ import annotations

import logging
from dataclasses import dataclass
from datetime import datetime
from enum import Enum

from PySide6.QtCore import QIODevice, QObject, QTimer, Signal, Slot
from PySide6.QtSerialPort import QSerialPort, QSerialPortInfo

from . import config

logger = logging.getLogger(__name__)


class LinkState(Enum):
    DISCONNECTED = "Disconnected"
    CONNECTED = "Connected"
    LOST = "Device lost"  # unplugged / failed; waiting for it to come back


@dataclass(frozen=True)
class PortInfo:
    name: str  # COM12
    description: str  # "USB Serial Device", "Silicon Labs CP210x ..."
    manufacturer: str
    serial_number: str
    vid_pid: str  # "10C4:EA60" or ""

    @property
    def label(self) -> str:
        return f"{self.name} - {self.description}" if self.description else self.name


@dataclass(frozen=True)
class PortSettings:
    port: str
    baud: int = config.DEFAULT_BAUD
    data_bits: int = config.DEFAULT_DATA_BITS
    parity: str = config.DEFAULT_PARITY
    stop_bits: str = config.DEFAULT_STOP_BITS

    @property
    def summary(self) -> str:
        """``COM12 · 115200 8N1``"""
        return f"{self.port} · {self.baud} {self.data_bits}{self.parity[0]}{self.stop_bits}"


_DATA_BITS = {5: QSerialPort.DataBits.Data5, 6: QSerialPort.DataBits.Data6,
              7: QSerialPort.DataBits.Data7, 8: QSerialPort.DataBits.Data8}
_PARITY = {"None": QSerialPort.Parity.NoParity, "Even": QSerialPort.Parity.EvenParity,
           "Odd": QSerialPort.Parity.OddParity, "Mark": QSerialPort.Parity.MarkParity,
           "Space": QSerialPort.Parity.SpaceParity}
_STOP_BITS = {"1": QSerialPort.StopBits.OneStop, "1.5": QSerialPort.StopBits.OneAndHalfStop,
              "2": QSerialPort.StopBits.TwoStop}


def available_ports() -> list[PortInfo]:
    ports = []
    for info in QSerialPortInfo.availablePorts():
        vid_pid = (f"{info.vendorIdentifier():04X}:{info.productIdentifier():04X}"
                   if info.hasVendorIdentifier() and info.hasProductIdentifier() else "")
        ports.append(PortInfo(info.portName(), info.description(), info.manufacturer(),
                              info.serialNumber(), vid_pid))
    return sorted(ports, key=lambda p: (len(p.name), p.name))


class SerialLink(QObject):
    state_changed = Signal(object, str)  # LinkState, detail
    data_received = Signal(bytes, object)  # data, datetime of arrival
    ports_changed = Signal(list)  # list[PortInfo]
    error = Signal(str)

    def __init__(self, parent: QObject | None = None) -> None:
        super().__init__(parent)
        self._port = QSerialPort(self)
        self._port.readyRead.connect(self._on_ready_read)
        self._port.errorOccurred.connect(self._on_error)
        self._state = LinkState.DISCONNECTED
        self._settings: PortSettings | None = None
        self._ports: list[PortInfo] = []
        self._poll = QTimer(self)
        self._poll.setInterval(config.PORT_POLL_MS)
        self._poll.timeout.connect(self.refresh_ports)
        self._poll.start()

    @property
    def state(self) -> LinkState:
        return self._state

    @property
    def settings(self) -> PortSettings | None:
        return self._settings

    @property
    def ports(self) -> list[PortInfo]:
        return list(self._ports)

    @Slot()
    def refresh_ports(self) -> None:
        ports = available_ports()
        if ports != self._ports:
            self._ports = ports
            self.ports_changed.emit(ports)
        # While the device is lost, try it again on every poll once its port is listed.
        if (self._state is LinkState.LOST and self._settings
                and any(p.name == self._settings.port for p in ports)):
            self._open(self._settings, reconnect=True)

    def connect_port(self, settings: PortSettings) -> bool:
        self.disconnect_port()
        return self._open(settings, reconnect=False)

    def disconnect_port(self) -> None:
        if self._port.isOpen():
            self._port.close()
        self._settings = None
        if self._state is not LinkState.DISCONNECTED:
            self._set_state(LinkState.DISCONNECTED, "Disconnected")

    def _open(self, settings: PortSettings, *, reconnect: bool) -> bool:
        port = self._port
        port.setPortName(settings.port)
        port.setBaudRate(settings.baud)
        port.setDataBits(_DATA_BITS[settings.data_bits])
        port.setParity(_PARITY[settings.parity])
        port.setStopBits(_STOP_BITS[settings.stop_bits])
        port.setFlowControl(QSerialPort.FlowControl.NoFlowControl)
        self._settings = settings
        if not port.open(QIODevice.OpenModeFlag.ReadWrite):
            message = f"Could not open {settings.port}: {port.errorString()}"
            port.clearError()
            if reconnect:  # keep waiting; the next poll tries again
                logger.debug(message)
                return False
            self._settings = None
            self.error.emit(message)
            return False
        port.clear()  # drop bytes buffered before we were listening
        self._set_state(LinkState.CONNECTED, ("Reconnected · " if reconnect else "") + settings.summary)
        return True

    @Slot()
    def _on_ready_read(self) -> None:
        data = self._port.readAll().data()
        if data:
            self.data_received.emit(bytes(data), datetime.now())

    @Slot(QSerialPort.SerialPortError)
    def _on_error(self, code: QSerialPort.SerialPortError) -> None:
        if code == QSerialPort.SerialPortError.NoError or self._state is not LinkState.CONNECTED:
            return
        message = self._port.errorString()
        self._port.clearError()
        if code in (QSerialPort.SerialPortError.ResourceError, QSerialPort.SerialPortError.PermissionError,
                    QSerialPort.SerialPortError.DeviceNotFoundError):
            # Unplugged or the driver went away: close, then wait for the port to return.
            if self._port.isOpen():
                self._port.close()
            name = self._settings.port if self._settings else "the port"
            detail = (f"{name} disappeared ({message}). Waiting for it to come back…"
                      if config.AUTO_RECONNECT else f"{name} disappeared ({message}).")
            if not config.AUTO_RECONNECT:
                self._settings = None
            self._set_state(LinkState.LOST if config.AUTO_RECONNECT else LinkState.DISCONNECTED, detail)
            self.refresh_ports()
        else:
            self.error.emit(f"Serial error: {message}")

    def _set_state(self, state: LinkState, detail: str) -> None:
        self._state = state
        logger.info("Link %s: %s", state.value, detail)
        self.state_changed.emit(state, detail)

    def shutdown(self) -> None:
        self._poll.stop()
        if self._port.isOpen():
            self._port.close()
