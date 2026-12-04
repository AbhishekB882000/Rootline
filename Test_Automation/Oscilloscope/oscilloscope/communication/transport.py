"""The byte link to an instrument.

:class:`Transport` is what SCPI drivers talk to. :class:`VisaTransport` implements it with PyVISA,
so USB-TMC, VXI-11, HiSLIP, raw sockets, serial and GPIB all look the same to the drivers. Tests use
a scripted transport instead (``tests/helpers.py``), so driver logic is tested without hardware.

PyVISA errors are translated into the module's typed errors here and nowhere else.

:func:`open_transport` is what the tool uses: VISA, or for a USB scope on a PC without a working VISA
library the Windows driver directly (:mod:`~oscilloscope.communication.usbtmc_windows`).
"""
from __future__ import annotations

import logging
import threading
from collections.abc import Callable
from typing import Any, Protocol

from oscilloscope.communication.ieee488 import parse_block
from oscilloscope.drivers.errors import BackendUnavailable, CommunicationError, InstrumentTimeout

LOGGER = logging.getLogger(__name__)

VI_ERROR_TMO = -1073807339


class Transport(Protocol):
    """Minimal SCPI link. Not thread-safe; the CommunicationManager serialises access."""

    resource: str
    timeout_ms: int

    def write(self, command: str) -> None: ...

    def query(self, command: str) -> str: ...

    def query_block(self, command: str) -> bytes: ...

    def close(self) -> None: ...


TransportFactory = Callable[[str, int], Transport]


# ---- backend ---------------------------------------------------------------------------

class VisaBackend:
    """One PyVISA ResourceManager per process: the installed VISA (NI-VISA / Keysight IO) if there is
    one, otherwise pyvisa-py. Closed when the last user releases it (and at exit)."""

    _lock = threading.Lock()
    _rm: Any = None
    _users = 0
    description = ""
    problem = ""             # why the installed VISA is not used although there is one

    @classmethod
    def acquire(cls) -> Any:
        with cls._lock:
            if cls._rm is None:
                cls._rm, cls.description = cls._open()
            cls._users += 1
            return cls._rm

    @classmethod
    def release(cls) -> None:
        with cls._lock:
            cls._users = max(0, cls._users - 1)
            if cls._users == 0 and cls._rm is not None:
                try:
                    cls._rm.close()
                except Exception:  # noqa: BLE001 - closing the backend at shutdown; logged
                    LOGGER.exception("Closing the VISA resource manager failed")
                cls._rm = None

    @classmethod
    def native(cls) -> bool:
        """True when an installed VISA (NI, Keysight) works; False with pyvisa-py or none."""
        try:
            cls.acquire()
        except BackendUnavailable:
            return False
        try:
            return not cls.problem and not cls.description.rstrip().endswith(" py")
        finally:
            cls.release()

    @staticmethod
    def _open() -> tuple[Any, str]:
        try:
            import pyvisa
        except ImportError as exc:
            raise BackendUnavailable("PyVISA is not installed in this tool's environment") from exc
        VisaBackend.problem = ""
        problems = []
        for backend in ("", "@py"):
            try:
                rm = pyvisa.ResourceManager(backend)
                if problems:
                    VisaBackend.problem = problems[0]
                    LOGGER.info("The installed VISA library does not start (%s). USB scopes are used through the Windows driver, "
                                "LAN scopes through pyvisa-py.", problems[0])
                return rm, str(rm.visalib)      # PyVISA picks pyvisa-py itself when no IVI VISA is installed
            except (ValueError, OSError, pyvisa.errors.VisaIOError) as exc:    # VisaIOError: installed, but broken
                problems.append(f"{backend or 'system VISA'}: {exc}")
        raise BackendUnavailable("No VISA backend. Install NI-VISA or Keysight IO Libraries, or pyvisa-py. "
                                 + " | ".join(problems))


def open_transport(resource: str, timeout_ms: int) -> Transport:
    """The link to ``resource``; see the module docstring."""
    from oscilloscope.communication import usbtmc_windows

    if (resource.strip().upper().startswith("USB") and not VisaBackend.native()
            and resource.strip().upper() in (r.upper() for r in usbtmc_windows.list_usbtmc())):
        return usbtmc_windows.UsbtmcTransport(resource, timeout_ms)
    return VisaTransport(resource, timeout_ms)


# ---- VISA transport --------------------------------------------------------------------

def _translate(exc: Exception, what: str) -> CommunicationError:
    code = getattr(exc, "error_code", None)
    if code == VI_ERROR_TMO:
        return InstrumentTimeout(f"Instrument did not respond to '{what}' in time")
    return CommunicationError(f"'{what}' failed: {exc}")


class VisaTransport:
    """PyVISA message-based resource."""

    def __init__(self, resource: str, timeout_ms: int, *, chunk_size: int = 1 << 20) -> None:
        self.resource = resource
        self._rm = VisaBackend.acquire()
        try:
            self._inst = self._rm.open_resource(resource)
        except Exception as exc:
            VisaBackend.release()
            raise _translate(exc, f"open {resource}") from exc
        self._inst.chunk_size = chunk_size
        if resource.upper().endswith("::SOCKET") or resource.upper().startswith("ASRL"):
            self._inst.read_termination = "\n"
            self._inst.write_termination = "\n"
        self.timeout_ms = timeout_ms

    @property
    def timeout_ms(self) -> int:
        return int(self._inst.timeout)

    @timeout_ms.setter
    def timeout_ms(self, value: int) -> None:
        self._inst.timeout = int(value)

    def write(self, command: str) -> None:
        try:
            self._inst.write(command)
        except Exception as exc:
            raise _translate(exc, command) from exc

    def query(self, command: str) -> str:
        try:
            return str(self._inst.query(command)).strip()
        except Exception as exc:
            raise _translate(exc, command) from exc

    def query_block(self, command: str) -> bytes:
        try:
            self._inst.write(command)
            raw = self._inst.read_raw()
        except Exception as exc:
            raise _translate(exc, command) from exc
        return parse_block(bytes(raw))

    def close(self) -> None:
        try:
            self._inst.close()
        except Exception:  # noqa: BLE001 - the link is already broken; logged
            LOGGER.exception("Closing %s failed", self.resource)
        finally:
            VisaBackend.release()
