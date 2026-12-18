"""BLE controller: runs Bleak on a dedicated asyncio thread, reports to Qt via signals.

Qt owns the main thread (and initialises it as a COM STA on Windows), while
Bleak's WinRT backend wants an MTA thread with its own event loop. So every
Bleak call is marshalled onto ``_loop`` and every outcome comes back as a
queued Qt signal; the UI never blocks on radio I/O.

All attributes prefixed with ``_`` (other than ``_loop`` and ``_thread``) are
only touched from the BLE thread.
"""
from __future__ import annotations

import asyncio
import contextlib
import logging
import sys
import threading
import time
from collections.abc import Coroutine
from concurrent.futures import Future
from typing import Any

from bleak import BleakClient, BleakScanner
from bleak.backends.characteristic import BleakGATTCharacteristic
from bleak.backends.device import BLEDevice
from bleak.backends.scanner import AdvertisementData
from PySide6.QtCore import QObject, Signal

from . import config
from .errors import describe_error
from .gatt import snapshot_services, verify_characteristics
from .models import CharacteristicCheck, ConnectionState, DeviceInfo
from .ota import protocol
from .ota import trace
from .ota import no_ack
from .ota.no_ack import NoAckUpdateError, NoAckUpdateSession
from .ota.session import UpdateError, UpdateSession, UpdateSettings
from .ota.trace import PacketEvent

logger = logging.getLogger(__name__)
ota_trace = logging.getLogger("ble_ate.ota.trace")

_LOG_LEVELS = {
    "INFO": logging.INFO,
    "SUCCESS": logging.INFO,
    "WARNING": logging.WARNING,
    "ERROR": logging.ERROR,
}


class BleController(QObject):
    log = Signal(str, str)  # level, message
    scan_state_changed = Signal(bool)
    device_discovered = Signal(object)  # DeviceInfo
    scan_error = Signal(str)
    connection_state_changed = Signal(object, str)  # ConnectionState, address
    connection_error = Signal(str)
    gatt_discovered = Signal(object, object)  # list[ServiceInfo], list[CharacteristicCheck]
    gatt_error = Signal(str)
    link_lost = Signal(str)  # address
    reconnect_attempt = Signal(int, float)  # attempt number, delay before it (s)
    io_ready = Signal(bool, bool)  # can send (TX), receiving (RX notifications)
    # bytes travel as `object`: Signal(bytes) mangles non-ASCII payloads in PySide6.
    tx_sent = Signal(object)
    rx_received = Signal(object, str)  # bytes, source label ("RX", "TX char" or short UUID)
    io_error = Signal(str)
    # Firmware update: while it runs, RX goes only to the update and other TX is refused.
    update_started = Signal(int, int)  # image bytes, chunk size
    update_stage = Signal(str)
    update_progress = Signal(int, int)  # bytes sent, total
    update_finished = Signal(bool, str)  # success, message
    update_packet = Signal(object)  # PacketEvent: every TX / RX / retry / failure of the update

    def __init__(self, parent: QObject | None = None) -> None:
        super().__init__(parent)
        self._loop = asyncio.new_event_loop()
        self._thread = threading.Thread(target=self._run_loop, name="ble-asyncio", daemon=True)

        self._devices: dict[str, BLEDevice] = {}
        self._scan_task: asyncio.Task[Any] | None = None
        self._scan_stop: asyncio.Event | None = None
        self._connect_task: asyncio.Task[Any] | None = None
        self._reconnect_task: asyncio.Task[Any] | None = None
        # Last device connected by the user; cleared by a manual disconnect.
        self._reconnect_address: str | None = None
        self._client: BleakClient | None = None
        self._tx_char: BleakGATTCharacteristic | None = None
        self._state = ConnectionState.DISCONNECTED
        self._update_task: asyncio.Task[Any] | None = None
        self._update_session: UpdateSession | NoAckUpdateSession | None = None
        self._update_abort_reason = ""
        # Windows "throughput optimized" (15 ms) request, held for the whole connection: the
        # update speed is set by the connection interval (60 ms: ~6 KB/s, 15 ms: ~13 KB/s).
        self._link_request: Any = None

        self._thread.start()

    # ---- public API (call from the Qt thread) ---------------------------------

    def start_scan(self, timeout_s: float) -> None:
        self._submit(self._scan(timeout_s))

    def stop_scan(self) -> None:
        self._submit(self._stop_scan())

    def connect_device(self, address: str) -> None:
        self._submit(self._connect(address))

    def disconnect_device(self) -> None:
        """Disconnect, or cancel an in-flight connection attempt."""
        self._submit(self._disconnect())

    def send(self, data: bytes) -> None:
        """Write ``data`` to the TX characteristic of the connected device."""
        self._submit(self._send(data))

    def start_update(self, image: bytes, packet_retries: int = config.OTA_PACKET_RETRIES,
                     gap_s: float = 0.0) -> None:
        """Send a firmware image to the connected charger with the acked update (mode 1).

        ``packet_retries``: restarts of the whole update (from 03 20 20) after a missing data ACK;
        0 ends the update at the first one. A data packet is never resent.
        ``gap_s`` is the minimum time from one data packet to the next.
        """
        self._submit(self._run_update(image, packet_retries, gap_s))

    def start_update_no_ack(self, image: bytes, gap_s: float = 0.0) -> None:
        """Software No Ack: BLE OTA mode 0, as the reference script (ota/no_ack.py). ``image`` is the
        file as it is (not padded); ``gap_s`` is an extra wait after each data packet."""
        self._submit(self._run_update_no_ack(image, gap_s))

    def cancel_update(self) -> None:
        self._submit(self._cancel_update("Cancelled by the operator."))

    def shutdown(self, timeout_s: float = config.SHUTDOWN_TIMEOUT_S) -> None:
        """Stop scanning, drop any connection and stop the BLE thread. Idempotent."""
        if not self._thread.is_alive():
            return
        future = asyncio.run_coroutine_threadsafe(self._shutdown(), self._loop)
        try:
            future.result(timeout_s)
        except Exception as exc:  # noqa: BLE001 - best effort on exit
            logger.warning("BLE shutdown did not complete cleanly: %s", describe_error(exc))
        self._loop.call_soon_threadsafe(self._loop.stop)
        self._thread.join(timeout_s)

    # ---- loop plumbing --------------------------------------------------------

    def _run_loop(self) -> None:
        asyncio.set_event_loop(self._loop)
        try:
            self._loop.run_forever()
        finally:
            pending = asyncio.all_tasks(self._loop)
            for task in pending:
                task.cancel()
            if pending:
                self._loop.run_until_complete(asyncio.gather(*pending, return_exceptions=True))
            self._loop.close()

    def _submit(self, coro: Coroutine[Any, Any, None]) -> None:
        if self._loop.is_closed() or not self._thread.is_alive():
            coro.close()
            return
        future = asyncio.run_coroutine_threadsafe(coro, self._loop)
        future.add_done_callback(self._on_job_done)

    def _on_job_done(self, future: Future[None]) -> None:
        if future.cancelled():
            return
        exc = future.exception()
        if exc is not None:
            logger.error("Unhandled BLE error", exc_info=exc)
            self.log.emit("ERROR", f"Unexpected BLE error: {describe_error(exc)}")

    def _emit_log(self, level: str, message: str) -> None:
        logger.log(_LOG_LEVELS.get(level, logging.INFO), message)
        self.log.emit(level, message)

    def _set_state(self, state: ConnectionState, address: str = "") -> None:
        self._state = state
        self.connection_state_changed.emit(state, address)

    # ---- scanning -------------------------------------------------------------

    async def _scan(self, timeout_s: float) -> None:
        if self._scan_task is not None:
            self._emit_log("WARNING", "A scan is already in progress.")
            return
        if self._state in (ConnectionState.CONNECTING, ConnectionState.DISCONNECTING,
                           ConnectionState.RECONNECTING):
            self._emit_log("WARNING", "Cannot scan while a connection change is in progress.")
            return

        self._scan_task = asyncio.current_task()
        self._scan_stop = asyncio.Event()
        self._devices.clear()
        self.scan_state_changed.emit(True)
        self._emit_log("INFO", f"Scanning for BLE devices ({timeout_s:.0f} s)…")
        try:
            async with BleakScanner(detection_callback=self._on_advertisement):
                with contextlib.suppress(TimeoutError):
                    await asyncio.wait_for(self._scan_stop.wait(), timeout_s)
        except asyncio.CancelledError:
            self._emit_log("INFO", "Scan cancelled.")
            raise
        except Exception as exc:  # noqa: BLE001 - reported to the operator
            message = describe_error(exc)
            self._emit_log("ERROR", f"Scan failed: {message}")
            self.scan_error.emit(message)
        else:
            self._emit_log("INFO", f"Scan complete: {len(self._devices)} device(s) found.")
        finally:
            self._scan_task = None
            self._scan_stop = None
            self.scan_state_changed.emit(False)

    def _on_advertisement(self, device: BLEDevice, adv: AdvertisementData) -> None:
        self._devices[device.address] = device
        name = adv.local_name or device.name or ""
        self.device_discovered.emit(DeviceInfo(address=device.address, name=name, rssi=adv.rssi))

    async def _stop_scan(self) -> None:
        if self._scan_stop is not None:
            self._scan_stop.set()

    async def _finish_scan(self) -> None:
        """Stop an active scan and wait until the scanner has fully released the radio."""
        task = self._scan_task
        if task is None:
            return
        if self._scan_stop is not None:
            self._scan_stop.set()
        await asyncio.wait({task})

    # ---- connection -----------------------------------------------------------

    async def _connect(self, address: str) -> None:
        if self._state is not ConnectionState.DISCONNECTED:
            self._emit_log(
                "WARNING", f"Ignoring connect request: currently {self._state.value.lower()}."
            )
            return

        self._connect_task = asyncio.current_task()
        self._set_state(ConnectionState.CONNECTING, address)
        try:
            # Connecting while the scanner is running is unreliable on most stacks.
            await self._finish_scan()
            client = await self._open_client(self._devices.get(address, address), config.CONNECT_TIMEOUT_S)
        except asyncio.CancelledError:
            self._emit_log("INFO", "Connection attempt cancelled.")
            self._set_state(ConnectionState.DISCONNECTED)
            return
        except Exception as exc:  # noqa: BLE001 - reported to the operator
            message = describe_error(exc)
            self._emit_log("ERROR", f"Connection to {address} failed: {message}")
            self._set_state(ConnectionState.DISCONNECTED)
            self.connection_error.emit(message)
            return
        finally:
            self._connect_task = None
        await self._on_connected(client, address)

    async def _open_client(self, target: BLEDevice | str, timeout_s: float) -> BleakClient:
        """Connect and return the client; cleans up and re-raises on failure/cancel."""
        address = target if isinstance(target, str) else target.address
        self._emit_log("INFO", f"Connecting to {address}…")
        client = BleakClient(target, disconnected_callback=self._on_link_lost, timeout=timeout_s)
        try:
            await client.connect()
            if not client.is_connected:
                raise ConnectionError("The device did not report an active connection.")
        except BaseException:
            await asyncio.shield(self._safe_disconnect(client))
            raise
        return client

    async def _on_connected(self, client: BleakClient, address: str) -> None:
        self._client = client
        self._reconnect_address = address if config.AUTO_RECONNECT else None
        self._set_state(ConnectionState.CONNECTED, address)
        self._emit_log("SUCCESS", f"Connected to {address}.")
        if config.OTA_FAST_LINK:
            self._release_fast_link()
            self._link_request = await self._request_fast_link(client)
        checks = self._discover_gatt(client)
        if checks is not None:
            await self._prepare_io(client, checks)

    async def _reconnect(self, address: str) -> None:
        """Retry the lost device until it connects or the user stops it (Disconnect)."""
        attempt = 0
        delays = config.RECONNECT_DELAYS_S
        while True:
            delay = delays[min(attempt, len(delays) - 1)]
            attempt += 1
            self.reconnect_attempt.emit(attempt, float(delay))
            self._emit_log("INFO", f"Reconnecting to {address}: attempt {attempt} in {delay:g} s…")
            await asyncio.sleep(delay)
            try:
                # By address, not the cached BLEDevice: its handle can be stale after a drop.
                client = await self._open_client(address, config.RECONNECT_ATTEMPT_TIMEOUT_S)
            except asyncio.CancelledError:
                raise
            except Exception as exc:  # noqa: BLE001 - retried
                self._emit_log("WARNING", f"Reconnect attempt {attempt} failed: {describe_error(exc)}")
                continue
            self._reconnect_task = None
            self._emit_log("SUCCESS", f"Reconnected to {address} after {attempt} attempt(s).")
            await self._on_connected(client, address)
            return

    def _discover_gatt(self, client: BleakClient) -> list[CharacteristicCheck] | None:
        # Bleak performs service discovery as part of connect(); read the result.
        self._emit_log("INFO", "Reading discovered GATT services…")
        try:
            services = snapshot_services(client.services)
        except Exception as exc:  # noqa: BLE001 - reported to the operator
            message = describe_error(exc)
            self._emit_log("ERROR", f"GATT service discovery failed: {message}")
            self.gatt_error.emit(message)
            self.io_ready.emit(False, False)
            return None

        char_count = sum(len(s.characteristics) for s in services)
        self._emit_log(
            "INFO", f"Discovered {len(services)} service(s) and {char_count} characteristic(s)."
        )
        checks = verify_characteristics(services)
        for check in checks:
            level = "SUCCESS" if check.passed else "ERROR"
            verdict = "verified" if check.passed else "FAILED"
            self._emit_log(
                level, f"{check.expected.role} characteristic {check.expected.uuid} {verdict}: "
                f"{check.summary}"
            )
        self.gatt_discovered.emit(services, checks)
        return checks

    # ---- TX / RX --------------------------------------------------------------

    async def _prepare_io(self, client: BleakClient, checks: list[CharacteristicCheck]) -> None:
        """Bind TX for writing and subscribe to notifications.

        Besides the configured RX characteristic, every other notify/indicate
        characteristic in the same service(s) is subscribed too: some firmware
        answers on a different characteristic (e.g. notifies on the TX one).
        """
        passed = {c.expected.uuid.lower() for c in checks if c.passed}
        tx_uuid, rx_uuid = config.SET_GATT_TX_CHAR.lower(), config.SET_GATT_RX_CHAR.lower()
        self._tx_char = client.services.get_characteristic(tx_uuid) if tx_uuid in passed else None

        subscribed: list[str] = []
        for char in self._notify_candidates(client, rx_uuid if rx_uuid in passed else None):
            label = self._char_label(char.uuid)
            try:
                await client.start_notify(char, self._on_notify)
            except Exception as exc:  # noqa: BLE001 - reported to the operator
                message = describe_error(exc)
                self._emit_log("ERROR", f"Could not subscribe to {label} ({char.uuid}): {message}")
                if char.uuid.lower() == rx_uuid:
                    self.io_error.emit(f"RX notifications unavailable: {message}")
                continue
            subscribed.append(label)
            self._emit_log("SUCCESS", f"Subscribed to notifications on {label} ({char.uuid}).")
        if not subscribed:
            self._emit_log("WARNING", "No notifying characteristic subscribed; responses cannot be received.")
        if client is self._client:
            self.io_ready.emit(self._tx_char is not None, bool(subscribed))

    @staticmethod
    def _notify_candidates(client: BleakClient, rx_uuid: str | None) -> list[BleakGATTCharacteristic]:
        """Configured RX first, then other notifying characteristics in the TX/RX service(s)."""
        uuids = {config.SET_GATT_TX_CHAR.lower(), config.SET_GATT_RX_CHAR.lower()}
        services = [s for s in client.services
                    if any(c.uuid.lower() in uuids for c in s.characteristics)]
        found = [c for s in services for c in s.characteristics
                 if {"notify", "indicate"} & set(c.properties)]
        found.sort(key=lambda c: c.uuid.lower() != rx_uuid)
        if rx_uuid is None:
            found = [c for c in found if c.uuid.lower() != config.SET_GATT_RX_CHAR.lower()]
        return found

    @staticmethod
    def _char_label(uuid: str) -> str:
        """'RX' / 'TX' for the configured characteristics, otherwise the short UUID."""
        lowered = uuid.lower()
        if lowered == config.SET_GATT_RX_CHAR.lower():
            return "RX"
        if lowered == config.SET_GATT_TX_CHAR.lower():
            return "TX char"
        return lowered.split("-")[0]

    def _on_notify(self, sender: BleakGATTCharacteristic, data: bytearray) -> None:
        if self._update_session is not None:
            self._update_session.feed(bytes(data))  # traced by the session as an RX event
            return
        self.rx_received.emit(bytes(data), self._char_label(sender.uuid))

    async def _send(self, data: bytes) -> None:
        client, char = self._client, self._tx_char
        if client is None or char is None or not client.is_connected:
            self.io_error.emit("Not connected to a device with a usable TX characteristic.")
            return
        if not data:
            return
        if self._update_task is not None:
            self.io_error.emit("A firmware update is in progress; commands are paused.")
            return
        # Announce before writing: the device may notify its response before the
        # write confirmation returns, and the transcript must show TX first.
        self.tx_sent.emit(bytes(data))
        try:
            if "write" in char.properties:
                await client.write_gatt_char(char, data, response=True)
            else:
                # Write-without-response must fit in one ATT packet; split by MTU.
                size = max(20, char.max_write_without_response_size)
                for start in range(0, len(data), size):
                    await client.write_gatt_char(char, data[start:start + size], response=False)
        except Exception as exc:  # noqa: BLE001 - reported to the operator
            message = describe_error(exc)
            self._emit_log("ERROR", f"TX write failed: {message}")
            self.io_error.emit(f"Send failed: {message}")

    # ---- firmware update ------------------------------------------------------

    async def _run_update(self, image: bytes, packet_retries: int, gap_s: float) -> None:
        client, char = self._client, self._tx_char
        if self._update_task is not None:
            self._emit_log("WARNING", "A firmware update is already running.")
            return
        if client is None or char is None or not client.is_connected:
            self.update_finished.emit(False, "Not connected to a charger with a usable TX characteristic.")
            return
        # The charger does not reassemble packets split across writes: a full data
        # block (251 bytes) must fit one ATT write, i.e. MTU >= 254.
        max_write = max(20, char.max_write_without_response_size)
        if max_write < protocol.MAX_PACKET:
            self.update_finished.emit(False, (
                f"The BLE link only allows {max_write}-byte writes; the update needs "
                f"{protocol.MAX_PACKET} (MTU of at least {protocol.MAX_PACKET + 3}). Reconnect and try again."))
            return

        settings = UpdateSettings(
            arm_timeout_s=config.OTA_ARM_TIMEOUT_S,
            arm_retries=config.OTA_ARM_RETRIES,
            reply_timeout_s=config.OTA_REPLY_TIMEOUT_S,
            packet_timeout_s=config.OTA_PACKET_TIMEOUT_S,
            packet_retries=packet_retries,
            verify_timeout_s=config.OTA_VERIFY_TIMEOUT_S,
            retry_delay_s=config.RETRY_DELAY_S,
            data_gap_s=gap_s,
        )
        try:
            session = UpdateSession(
                image, settings, self._update_write,
                on_stage=self._on_update_stage,
                on_progress=self.update_progress.emit,
                on_log=self._emit_log,
                on_packet=self._on_update_packet,
            )
        except ValueError as exc:
            self.update_finished.emit(False, str(exc))
            return
        self._update_task = asyncio.current_task()
        self._update_abort_reason = ""
        self._update_session = session
        self._emit_log("INFO", f"Firmware update started: {len(image):,} bytes in "
                               f"{session.packet_count:,} packets (link write size {max_write} bytes).")
        self.update_started.emit(len(image), protocol.BLOCK_SIZE)
        started = time.monotonic()
        try:
            if config.OTA_FAST_LINK:
                await self._ensure_fast_link(client)
            started = time.monotonic()
            confirmed = await session.run()
        except asyncio.CancelledError:
            reason = self._update_abort_reason or "Cancelled."
            cause = (trace.CAUSES["LINK_LOST"] if "lost" in reason.lower() else trace.CAUSES["CANCELLED"])
            session.report_failure(f"Update stopped: {reason}", cause)
            self._emit_log("WARNING", f"Firmware update stopped: {reason}")
            self.update_finished.emit(False, f"{reason} Cause: {cause}.")
        except UpdateError as exc:
            session.report_failure(str(exc), trace.CAUSES["LINK_LOST"])  # no-op if already reported
            self._emit_log("ERROR", f"Firmware update failed: {exc}")
            self.update_finished.emit(False, str(exc))
        except Exception as exc:  # noqa: BLE001 - reported to the operator
            message = describe_error(exc)
            session.report_failure(f"Write failed: {message}", trace.CAUSES["WRITE_FAILED"])
            self._emit_log("ERROR", f"Firmware update failed: {message}")
            self.update_finished.emit(False, f"{message} Cause: {trace.CAUSES['WRITE_FAILED']}.")
        else:
            elapsed = time.monotonic() - started
            rate = len(image) / elapsed / 1024 if elapsed > 0 else 0.0
            if confirmed:
                message = (f"Firmware sent in {elapsed:.0f} s ({rate:.1f} KB/s) and the CRC was "
                           "accepted. The charger is rebooting to install it (about 20–40 s).")
            else:
                message = (f"Firmware sent in {elapsed:.0f} s ({rate:.1f} KB/s), but the charger neither "
                           "rebooted nor reported an error. Check the software version.")
            self._emit_log("SUCCESS" if confirmed else "WARNING", message)
            self.update_finished.emit(True, message)
        finally:
            self._update_session = None
            self._update_task = None

    async def _run_update_no_ack(self, image: bytes, gap_s: float) -> None:
        client, char = self._client, self._tx_char
        if self._update_task is not None:
            self._emit_log("WARNING", "A firmware update is already running.")
            return
        if client is None or char is None or not client.is_connected:
            self.update_finished.emit(False, "Not connected to a charger with a usable TX characteristic.")
            return
        mtu = client.mtu_size
        payload = no_ack.payload_for_mtu(mtu)
        # As the script: write without response only if the characteristic offers it. This charger's
        # offers write with response only (data sent without response is dropped: checked 2026-12-17).
        response = "write-without-response" not in char.properties

        async def write(frame: bytes) -> None:
            c, ch = self._client, self._tx_char
            if c is None or ch is None or not c.is_connected:
                raise ConnectionError("The connection to the charger was lost.")
            await c.write_gatt_char(ch, frame, response=response)

        try:
            session = NoAckUpdateSession(image, write, payload=payload, gap_s=gap_s,
                                         on_stage=self._on_update_stage,
                                         on_progress=self.update_progress.emit,
                                         on_log=self._emit_log, on_packet=self._on_update_packet)
        except ValueError as exc:
            self.update_finished.emit(False, str(exc))
            return
        self._update_task = asyncio.current_task()
        self._update_abort_reason = ""
        self._update_session = session
        self._emit_log("INFO", f"Firmware update (Software No Ack, mode 0) started: {len(image):,} bytes in "
                               f"{session.packet_count:,} packets of {payload} bytes (MTU {mtu}, write "
                               f"{'with' if response else 'without'} response), gap {gap_s * 1000:g} ms.")
        self.update_started.emit(len(image), payload)
        try:
            if config.OTA_FAST_LINK:
                await self._ensure_fast_link(client)
            confirmed = await session.run()
        except asyncio.CancelledError:
            reason = self._update_abort_reason or "Cancelled."
            session.report_failure(f"Update stopped: {reason}")
            self._emit_log("WARNING", f"Firmware update stopped: {reason}")
            self.update_finished.emit(False, f"{reason} The charger aborts after 10 s without data and "
                                             "keeps its firmware.")
        except NoAckUpdateError as exc:
            self._emit_log("ERROR", f"Firmware update failed: {exc}")
            self.update_finished.emit(False, str(exc))
        except Exception as exc:  # noqa: BLE001 - reported to the operator
            message = describe_error(exc)
            session.report_failure(f"Write failed: {message}")
            self._emit_log("ERROR", f"Firmware update failed: {message}")
            self.update_finished.emit(False, f"Write failed: {message}")
        else:
            st = session.stats
            sent = f"Firmware sent in {st.seconds:g} s ({st.kb_per_s:g} KB/s, {st.rewinds} resend(s))"
            if confirmed:
                message = (f"{sent}; the charger replied 24 24 24 (file CRC-32 passed) and is rebooting to "
                           f"install it (about {no_ack.INSTALL_TIME_S:g} s).")
            else:
                message = (f"{sent}; the charger disconnected right after 03 25 25 without replying. It most "
                           "likely passed and is installing: confirm the software version once it reconnects.")
            self._emit_log("SUCCESS" if confirmed else "WARNING", message)
            self.update_finished.emit(True, message)
        finally:
            self._update_session = None
            self._update_task = None

    async def _request_fast_link(self, client: BleakClient) -> Any:
        """Ask Windows for the shortest connection interval (the phone app's
        "connection priority high"). Each packet waits for a write response and an
        ACK notification, so the interval sets the transfer speed. Best effort: the
        returned request must stay open; closing it restores the default interval."""
        if sys.platform != "win32":
            return None
        device = getattr(getattr(client, "_backend", None), "_requester", None)
        if device is None:
            return None
        try:
            from winrt.windows.devices.bluetooth import (
                BluetoothLEPreferredConnectionParameters,
                BluetoothLEPreferredConnectionParametersRequestStatus,
            )

            before = device.get_connection_parameters().connection_interval * 1.25
            request = device.request_preferred_connection_parameters(
                BluetoothLEPreferredConnectionParameters.throughput_optimized)
            if request.status != BluetoothLEPreferredConnectionParametersRequestStatus.SUCCESS:
                self._emit_log("WARNING", f"Fast link not available ({request.status.name}); "
                                          f"keeping the {before:g} ms connection interval.")
                request.close()
                return None
            # Let the link renegotiate (ble_ota_tool.py waits 1 s); stop early once it has.
            after = before
            deadline = time.monotonic() + config.OTA_FAST_LINK_SETTLE_S
            while time.monotonic() < deadline:
                await asyncio.sleep(0.1)
                after = device.get_connection_parameters().connection_interval * 1.25
                if after <= config.OTA_FAST_LINK_TARGET_MS:
                    break
        except Exception as exc:  # noqa: BLE001 - the update still works at the default speed
            self._emit_log("WARNING", f"Could not request a faster link: {describe_error(exc)}")
            return None
        level = "INFO" if after <= config.OTA_FAST_LINK_TARGET_MS else "WARNING"
        self._emit_log(level, f"Connection interval {before:g} ms → {after:g} ms (throughput optimized requested).")
        return request

    async def _ensure_fast_link(self, client: BleakClient) -> None:
        """Before an update: the request made at connect should be in force. If the interval is still
        slow (request refused or dropped), ask again once."""
        interval = self._connection_interval_ms(client)
        if interval is not None and interval <= config.OTA_FAST_LINK_TARGET_MS:
            self._emit_log("INFO", f"Connection interval {interval:g} ms for the update.")
            return
        self._release_fast_link()
        self._link_request = await self._request_fast_link(client)

    @staticmethod
    def _connection_interval_ms(client: BleakClient) -> float | None:
        device = getattr(getattr(client, "_backend", None), "_requester", None)
        try:
            return device.get_connection_parameters().connection_interval * 1.25
        except Exception:  # noqa: BLE001 - not on Windows, or not readable
            return None

    def _release_fast_link(self) -> None:
        request, self._link_request = self._link_request, None
        if request is None:
            return
        with contextlib.suppress(Exception):
            request.close()

    async def _update_write(self, packet: bytes) -> None:
        client, char = self._client, self._tx_char
        if client is None or char is None or not client.is_connected:
            raise UpdateError("The connection to the charger was lost.")
        await client.write_gatt_char(char, packet, response="write" in char.properties)

    def _on_update_packet(self, event: PacketEvent) -> None:
        ota_trace.debug(trace.format_event(event, clock=False))  # full bytes, in ble_ate.log
        self.update_packet.emit(event)

    def _on_update_stage(self, stage: str) -> None:
        self._emit_log("INFO", f"Firmware update: {stage}")
        self.update_stage.emit(stage)

    async def _cancel_update(self, reason: str) -> None:
        task = self._update_task
        if task is None or task is asyncio.current_task():
            return
        self._update_abort_reason = reason
        task.cancel()
        await asyncio.wait({task})

    async def _disconnect(self) -> None:
        """Manual disconnect: also cancels a connect attempt and stops auto-reconnect."""
        await self._cancel_update("Disconnected by the operator.")
        self._reconnect_address = None
        if self._state is ConnectionState.CONNECTING and self._connect_task is not None:
            self._connect_task.cancel()
            return
        if await self._stop_reconnect():
            self._emit_log("INFO", "Reconnecting stopped.")
            self._set_state(ConnectionState.DISCONNECTED)
            return
        client = self._client
        if client is None or self._state is not ConnectionState.CONNECTED:
            return

        # Clearing _client first marks the coming disconnect callback as expected.
        self._client = None
        self._release_fast_link()
        self._tx_char = None
        self._set_state(ConnectionState.DISCONNECTING, client.address)
        self._emit_log("INFO", f"Disconnecting from {client.address}…")
        try:
            await asyncio.wait_for(client.disconnect(), config.DISCONNECT_TIMEOUT_S)
        except Exception as exc:  # noqa: BLE001 - link is dropped either way
            self._emit_log("WARNING", f"Disconnect did not complete cleanly: {describe_error(exc)}")
        self._set_state(ConnectionState.DISCONNECTED)
        self._emit_log("INFO", "Disconnected.")

    async def _safe_disconnect(self, client: BleakClient | None) -> None:
        if client is None:
            return
        with contextlib.suppress(Exception):
            await asyncio.wait_for(client.disconnect(), config.DISCONNECT_TIMEOUT_S)

    def _on_link_lost(self, client: BleakClient) -> None:
        if client is not self._client:
            return  # expected: user disconnect, or a failed/cancelled attempt
        self._client = None
        self._release_fast_link()
        self._tx_char = None
        address = client.address
        session = self._update_session
        if session is not None and session.verifying:
            # After VERIFY, the charger reboots on a CRC match: the drop means success.
            session.link_lost()
            self._emit_log("INFO", f"{address} disconnected after VERIFY: the charger is rebooting.")
        else:
            if self._update_task is not None:
                self._update_abort_reason = "The connection to the charger was lost."
                self._update_task.cancel()
            self._emit_log("WARNING", f"Connection to {address} was lost.")
        self.link_lost.emit(address)
        if self._reconnect_address == address and self._reconnect_task is None:
            self._set_state(ConnectionState.RECONNECTING, address)
            self._reconnect_task = self._loop.create_task(self._reconnect(address))
            self._reconnect_task.add_done_callback(self._on_reconnect_done)
        else:
            self._set_state(ConnectionState.DISCONNECTED)

    def _on_reconnect_done(self, task: asyncio.Task[Any]) -> None:
        if self._reconnect_task is task:
            self._reconnect_task = None
        if not task.cancelled() and task.exception() is not None:
            exc = task.exception()
            logger.error("Reconnect loop failed", exc_info=exc)
            self._emit_log("ERROR", f"Reconnecting stopped: {describe_error(exc)}")
            self._set_state(ConnectionState.DISCONNECTED)

    async def _stop_reconnect(self) -> bool:
        task = self._reconnect_task
        if task is None:
            return False
        self._reconnect_task = None
        task.cancel()
        await asyncio.wait({task})
        return True

    async def _shutdown(self) -> None:
        await self._cancel_update("The application is closing.")
        self._reconnect_address = None
        await self._stop_reconnect()
        task = self._connect_task
        if task is not None:
            task.cancel()
            await asyncio.wait({task})
        await self._finish_scan()
        await self._disconnect()
