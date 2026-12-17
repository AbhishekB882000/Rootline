"""A simulated charger for BLE OTA mode 0, for tests and dry runs of the validation cases.

It follows the charger's documented behaviour (New_No_Ack/BLE_OTA_MODE.pdf "What the charger does
with each packet", "The NACK", "End of the transfer", "Choosing the mode"; App_Team_BLE_OTA_Spec.md
3 and 6.7; 4_Validation_Python_BLE_OTA_Guide.md 4.2). It is a model of the documents, not of the
firmware: passing against it shows the app side follows the documents. Only a real charger
validates the firmware and the BLE link.

Every charger timer is multiplied by ``scale``, so a test can run the 10 s / 60 s rules quickly.
"""
from __future__ import annotations

import asyncio
import time
from collections.abc import Callable

from ble_ate.ota import protocol_no_ack as p0

from .mode0_cases import Rig


class SimDisconnected(ConnectionError):
    """A write while the simulated link is down."""


class Mode0ChargerSim:
    def __init__(self, *, scale: float = 1.0, write_latency_s: float = 0.036, mtu: int = 512,
                 charging: bool = False, boot_refuse_s: float = 10.0) -> None:
        self.scale = scale
        self.write_latency_s = write_latency_s  # one write with response at a 15 ms interval (App spec 2)
        self.mtu = mtu
        self.charging = charging
        self.boot_refuse_s = boot_refuse_s * scale
        # Faults on the air (BLE), set by tests: return True to lose that frame / write / notification.
        self.lose_frame: Callable[[bytes], bool] | None = None
        self.fail_write: Callable[[bytes], bool] | None = None
        self.lose_notification: Callable[[bytes], bool] | None = None
        # Where notifications and a dropped link go (the rig).
        self.notify: Callable[[bytes], None] = lambda _d: None
        self.on_disconnect: Callable[[], None] = lambda: None

        self.connected = False
        self.available_at = 0.0
        self.booted_at = -1e9
        self.mode = p0.MODE_0
        self.calculated_crc: int | None = None  # what the serial log prints at 03 25 25
        self.installed: bytes | None = None
        self.log: list[str] = []  # the "serial log"
        self._reset_update()
        self._ticker: asyncio.Task[None] | None = None

    # ---- link -------------------------------------------------------------------

    def connect(self) -> None:
        now = time.monotonic()
        if now < self.available_at:
            raise SimDisconnected("the charger is rebooting")
        if self.booted_at < self.available_at:
            self.booted_at = self.available_at  # BLE comes up as the charger boots
        self.connected = True
        if self._ticker is None or self._ticker.done():
            self._ticker = asyncio.get_running_loop().create_task(self._tick())

    def drop_link(self) -> None:
        """The link drops (out of range, or the app disconnects). The charger keeps its state."""
        if self.connected:
            self.connected = False
            self.on_disconnect()

    async def close(self) -> None:
        self.connected = False
        if self._ticker is not None:
            self._ticker.cancel()
            await asyncio.gather(self._ticker, return_exceptions=True)

    async def write(self, frame: bytes) -> None:
        if not self.connected:
            raise SimDisconnected("not connected")
        await asyncio.sleep(self.write_latency_s * self.scale)
        if not self.connected:
            raise SimDisconnected("link dropped during the write")
        if self.fail_write is not None and self.fail_write(frame):
            raise OSError("GATT write error (simulated)")
        if self.lose_frame is not None and self.lose_frame(frame):
            return
        self._receive(bytes(frame))

    # ---- charger ------------------------------------------------------------------

    def _reset_update(self) -> None:
        self.armed = False
        self.stage = "idle"          # idle | armed | init | size | ready | data
        self.size = 0
        self.crc = 0
        self.stored = bytearray()
        self.expected = 0
        self.last_store = 0.0
        self.last_nack = -1e9
        self.last_progress = 0.0
        self.frames_lost_to_queue = 0

    def _send(self, data: bytes) -> None:
        if not self.connected:
            return
        if self.lose_notification is not None and self.lose_notification(data):
            return
        asyncio.get_running_loop().call_soon(self._deliver, data)

    def _deliver(self, data: bytes) -> None:
        if self.connected:
            self.notify(data)

    def _nack(self, *, at_once: bool = False) -> None:
        now = time.monotonic()
        if not at_once and now - self.last_nack < p0.CHARGER_NACK_INTERVAL_S * self.scale:
            return  # at most one NACK per second; only the reply to 03 25 25 goes at once
        self.last_nack = now
        self.log.append(f"NACK {self.expected}")
        self._send(p0.NACK_PREFIX + bytes([self.expected & 0xFF, self.expected >> 8]))

    def _abort(self, reply: bytes | None, reason: str) -> None:
        self.log.append(f"update failed: {reason}")
        self._reset_update()
        if reply is not None:
            self._send(reply)

    def _progress(self) -> None:
        self.last_progress = time.monotonic()

    def _receive(self, f: bytes) -> None:
        if len(f) == p0.SETTINGS_FRAME_LEN and f[:2] == p0.SETTINGS_HEADER:
            self._settings(f)
        elif f == p0.INIT and self.armed:
            self.stored, self.expected, self.stage = bytearray(), 0, "init"  # starts over
            self._progress()
            self._send(p0.ACK)
        elif len(f) == 16 and f[:3] == bytes([0x0B, 0x00, p0.SIZE_CMD]) and self.stage == "init":
            self.size, self.crc = int.from_bytes(f[7:11], "big"), int.from_bytes(f[12:16], "big")
            self.stage = "size"
            self._progress()
            self._send(p0.ACK)
        elif f == p0.READY and self.stage == "size":
            self.stage = "ready"
            self._progress()
            self._send(p0.READY_OK)
        elif f == p0.BEGIN_DATA and self.stage == "ready":
            self.stage = "data"
            self.last_store = time.monotonic()  # the 10 s timer starts here
            self._progress()
            self.log.append("0xCC header matched -> frames: mode 0")
        elif f == p0.END and self.stage == "data":
            self._end()
        elif self.stage == "data":
            self._data(f)

    def _settings(self, f: bytes) -> None:
        cmd, sub, value = f[2], f[3], int.from_bytes(f[4:8], "big")
        if cmd == p0.MODE_CMD:
            if sub == p0.SUB_SET and not self.armed:  # a set while armed is ignored
                self.mode = p0.MODE_1 if value == p0.MODE_1 else p0.MODE_0
            self._send(f[:4] + bytes([0, 0, 0, self.mode]))
        elif cmd == p0.ARM_CMD and sub == p0.SUB_SET:
            booting = time.monotonic() - self.booted_at < self.boot_refuse_s
            if self.charging or booting:
                self.log.append("ARM rejected - gun busy")
                self._send(f[:4] + p0.ARM_REFUSED)
                return
            self.armed, self.stage = True, "armed"
            self._progress()
            self._send(f[:4] + bytes(4))

    def _data(self, f: bytes) -> None:
        if len(f) < 2:
            return
        length = f[0] | (f[1] << 8)
        if not p0.MIN_FRAME <= length <= p0.MAX_FRAME or len(f) != length or f[2] != p0.DATA_MARKER:
            return  # not taken as a packet, no reply; the NACK on silence asks for it
        if p0.crc16(f[:-2]) != (f[-2] | (f[-1] << 8)):
            self._nack()  # the damaged packet's own number is not trusted
            return
        n = f[3] | (f[4] << 8)
        if n < self.expected:
            return  # duplicate or late resend: dropped, no reply
        if n > self.expected:
            self._nack()
            return
        payload = f[5:-2]
        if len(self.stored) + len(payload) > self.size or len(self.stored) >= self.size:
            self._abort(p0.FAIL_ERROR, "packet past the end of the file")
            return
        self.stored += payload
        self.expected += 1
        self.last_store = time.monotonic()
        self._progress()

    def _end(self) -> None:
        if len(self.stored) < self.size:
            self._nack(at_once=True)
            return
        self.calculated_crc = p0.file_crc32(bytes(self.stored))
        self.log.append(f"03 25 25: {len(self.stored)} / {self.size} bytes, mode 0, frames lost to a full queue "
                        f"{self.frames_lost_to_queue}")
        if self.calculated_crc != self.crc:
            self.log.append(f"CRC Verification Fail - calculated {self.calculated_crc}, expected {self.crc}")
            self._abort(p0.FAIL_ERROR, "file CRC mismatch")
            return
        self.log.append(f"CRC Verification Pass - calculated {self.calculated_crc}, expected {self.crc}")
        self.installed = bytes(self.stored)
        self._reset_update()
        self._send(p0.PASS)
        asyncio.get_running_loop().call_later(p0.CHARGER_REBOOT_DELAY_S * self.scale, self._reboot)

    def _reboot(self) -> None:
        self.available_at = time.monotonic() + p0.INSTALL_TIME_S * self.scale
        self.mode = p0.MODE_0  # not saved: every boot starts in mode 0
        self.drop_link()

    async def _tick(self) -> None:
        step = p0.CHARGER_NACK_INTERVAL_S * self.scale / 20
        while True:
            await asyncio.sleep(step)
            now = time.monotonic()
            if self.stage == "data":
                silent = now - self.last_store
                if silent >= p0.CHARGER_SILENCE_ABORT_S * self.scale:
                    self._abort(p0.FAIL_TIMEOUT, "no packet stored for 10 s")
                    continue
                if silent >= p0.CHARGER_NACK_INTERVAL_S * self.scale and len(self.stored) < self.size:
                    # NACK on silence, repeated every second, while bytes are missing. Once the whole
                    # file is in there is nothing to ask for: App spec 6.5 reads a NACK >= the packet
                    # total as a wrong size, so a correct transfer never gets one.
                    self._nack()
            if self.armed and now - self.last_progress >= p0.CHARGER_WATCHDOG_S * self.scale:
                self.log.append("BLE-OTA-WATCHDOG: BLE transfer stalled")
                self._reset_update()  # back to idle, no reply


class SimRig(Rig):
    """The validation cases' link, to the simulated charger."""

    def __init__(self, sim: Mode0ChargerSim) -> None:
        super().__init__()
        self.sim = sim
        self.scale = sim.scale
        sim.notify = self.received
        sim.on_disconnect = self.lost

    async def _open(self) -> int:
        self.sim.connect()
        return self.sim.mtu

    async def _close(self) -> None:
        self.sim.drop_link()

    async def _write(self, data: bytes) -> None:
        await self.sim.write(data)

    def calculated_crc(self) -> int | None:
        return self.sim.calculated_crc
