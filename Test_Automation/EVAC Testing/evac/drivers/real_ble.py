"""BLE to the charger through the PC's adapter.

Reused from the Bluetooth module (read-only): the GATT characteristic UUIDs (``ble_ate.config``),
the command registry and frame codec, and the Qt-free firmware-update session
(``ble_ate.ota.session.UpdateSession``). bleak runs in this driver's own asyncio thread.

Encodings follow the firmware team's answers (validation.md, 2026-11-30): items in
config/ble_items.json with an ``enc`` are read and written by the helpers in ``evac.ble_items``;
items without one fall back to the command sheet's data type."""
from __future__ import annotations

import asyncio
import logging
import threading
import time
from pathlib import Path
from typing import Any

from .. import ble_items, paths
from ..core.errors import InstrumentUnavailable, LinkError, MissingConfig, NotSupported, Rejected
from .base import Driver, register

log = logging.getLogger(__name__)

#: ASCII items written as 4-byte chunks 01..N (N frames); read with GET sub 00 (one long reply)
ASCII_CHUNKS = {"ascii_chunk128": 32, "ascii_chunk64": 16, "ascii_chunk32": 8}
SCALAR_ENCS = {"f32", "u32", "i32", "u32_10wh", "version", "gun_state", "cp_state", "ip4", "d6", "d7", "bl_version"}
#: RMS certificate targets for the BLE transfer (D-83): 0x41 D3 = 02 key, 03 client cert, 04 root CA.
CERT_TARGETS = {"key": 0x02, "cert": 0x03, "ca": 0x04}
DEFAULT_BLE_PASSWORD = 1234567          # 0x0012D687, the firmware default (0x32)


def _uuids() -> tuple[str, str]:
    if paths.add_sibling("bluetooth"):
        try:
            from ble_ate import config as bcfg  # type: ignore[import-not-found]
            return bcfg.SET_GATT_TX_CHAR, bcfg.SET_GATT_RX_CHAR
        except Exception:
            log.debug("Bluetooth ATE not importable: the built-in UUIDs are used", exc_info=True)  # reviewed
    return "49535343-8841-43F4-A8D4-ECBE34729BB3", "49535343-1E4D-4BD9-BA61-23C647249616"


#: actions after which the charger reboots without answering (never the factory reset value 2)
RESET_ACTIONS = ("soft_reset", "factory_reset")


def _frame(code: int, sub: int, data: bytes = bytes(4)) -> bytes:
    return bytes((0x10, 0xAC, code & 0xFF, sub & 0xFF)) + bytes(data[:4]).ljust(4, b"\0")


def _code(text: str) -> int:
    return int(str(text).split()[0], 0)


def _rejected(reply: bytes) -> bool:
    return len(reply) >= 8 and reply[4:8] == b"\xFF\xFF\xFF\xFF"


@register("ble", "rootline_bluetooth")
class BleakBle(Driver):
    def __init__(self, run: Any, settings: dict[str, Any]) -> None:
        super().__init__(run, settings)
        self.loop = asyncio.new_event_loop()
        self.thread = threading.Thread(target=self.loop.run_forever, name="ble-loop", daemon=True)
        self.thread.start()
        self.client: Any = None
        self.address = str(settings.get("address") or "")
        self.tx_uuid, self.rx_uuid = _uuids()
        self._rx: list[bytes] = []
        self._rx_event = threading.Event()
        self.last_resp_s = 0.0
        self.timeout_s = float(settings.get("reply_timeout_s") or 3.0)
        #: how long a configuration frame is resent while the charger does not answer (it stalls BLE
        #: for seconds while it reconnects OCPP / Wi-Fi after a setting changes; up to ~47 s seen)
        self.busy_wait_s = float(settings.get("busy_wait_s") or 60.0)
        #: gap before every command frame, counted from the previous send or reply (default 100 ms)
        sd = settings.get("send_delay_s")
        self.send_delay_s = 0.1 if sd is None else max(float(sd), 0.0)
        self._last_io = 0.0
        self._ota: Any = None                       # UpdateSession while a firmware update runs
        self._fota: dict[str, Any] = {"active": False, "progress": 0, "result": ""}

    def _run(self, coro: Any, timeout: float = 30.0) -> Any:
        return asyncio.run_coroutine_threadsafe(coro, self.loop).result(timeout)

    # ---- link --------------------------------------------------------------
    def open(self) -> None:
        try:
            import bleak  # noqa: F401  type: ignore[import-not-found]
        except ImportError:
            raise InstrumentUnavailable("bleak is not installed") from None
        if not self.address and not self.settings.get("name"):
            raise InstrumentUnavailable("ble: set the charger's BLE address or name in the profile")
        self.connect()

    async def _find(self, name: str, timeout_s: float) -> Any:
        from bleak import BleakScanner
        return await BleakScanner.find_device_by_filter(
            lambda d, ad: (self.address and d.address.upper() == self.address.upper())
            or (bool(name) and (d.name or ad.local_name or "").strip() == name.strip()), timeout=timeout_s)

    def scan(self, name: str, timeout_s: float) -> float | None:
        t0 = time.monotonic()
        try:
            dev = self._run(self._find(name or str(self.settings.get("name") or ""), timeout_s), timeout_s + 5)
        except Exception as exc:
            raise LinkError(f"BLE scan failed: {exc}") from None
        if dev is None:
            return None
        if not self.address:
            self.address = dev.address
        return round(time.monotonic() - t0, 3)

    def _lost(self, _client: Any) -> None:
        self.publish("ble", {"dir": "link", "text": "lost"})
        if self._ota is not None:
            self._ota.link_lost()

    async def _connect(self) -> None:
        from bleak import BleakClient
        target = self.address
        if not target:
            dev = await self._find(str(self.settings.get("name") or ""), float(self.settings.get("scan_timeout_s") or 10))
            if dev is None:
                raise LinkError("BLE: charger not found")
            target = self.address = dev.address
        client = BleakClient(target, timeout=20.0, disconnected_callback=self._lost)
        await client.connect()
        await client.start_notify(self.rx_uuid, self._on_rx)
        self.client = client

    def _on_rx(self, _sender: Any, data: bytearray) -> None:
        b = bytes(data)
        if self._ota is not None:
            self._ota.feed(b)
        self._rx.append(b)
        self._last_io = time.monotonic()
        self._rx_event.set()
        self.publish("ble", {"dir": "rx", "hex": b.hex(" ").upper()})

    def connect(self) -> None:
        try:
            self._run(self._connect(), 40)
        except Exception as exc:
            raise LinkError(f"BLE connect failed: {exc}") from None
        self.publish("ble", {"dir": "link", "text": f"connected {self.address}"})

    def disconnect(self) -> None:
        if self.client is not None:
            try:
                self._run(self.client.disconnect(), 15)
            except Exception:
                log.debug("disconnect at close: the link may already be gone", exc_info=True)  # reviewed
        self.client = None

    def close(self) -> None:
        self.disconnect()

    def reconnect(self) -> None:
        self.disconnect()
        self.connect()

    def connected(self) -> bool:
        return bool(self.client is not None and getattr(self.client, "is_connected", False))

    def link_ok(self) -> bool:
        return self.connected()

    # ---- request / reply ---------------------------------------------------------
    def _pace(self) -> None:
        """Wait until send_delay_s has passed since the last frame sent or received."""
        gap = self.send_delay_s - (time.monotonic() - self._last_io)
        if gap > 0:
            time.sleep(gap)

    def exchange(self, frame: bytes, long_reply: bool = False) -> bytes:
        """Send one frame; the reply starts with the same 4 bytes (or is a rejection)."""
        if not self.connected():
            self.connect()
        self._pace()
        self._rx.clear()
        self._rx_event.clear()
        t0 = time.monotonic()
        self.publish("ble", {"dir": "tx", "hex": frame.hex(" ").upper()})
        try:
            self._run(self.client.write_gatt_char(self.tx_uuid, frame, response=True), 10)
            self._last_io = time.monotonic()
        except Exception as exc:
            raise LinkError(f"BLE write failed: {exc}") from None
        end = t0 + self.timeout_s
        while time.monotonic() < end:
            if self._rx_event.wait(0.05):
                self._rx_event.clear()
                # indexed SETs (0xDD: 10 AC DD 01 <II> ...) share their first 4 bytes: match II too,
                # so a late echo of the previous chunk is not taken as this chunk's answer
                n = 5 if frame[2] == 0xDD and frame[3] == 0x01 else 4
                for r in list(self._rx):
                    if r[:n] == frame[:n] or (_rejected(r) and (n == 4 or r[:4] == frame[:4])):
                        if long_reply:
                            time.sleep(0.4)
                            r = b"".join(x for x in self._rx if x[:4] == frame[:4]) or r
                        self.last_resp_s = time.monotonic() - t0
                        return r
        raise LinkError(f"BLE: no reply to {frame.hex(' ').upper()} within {self.timeout_s:g} s")

    def exchange_retry(self, frame: bytes, long_reply: bool = False) -> bytes:
        """exchange(), but a frame the charger does not answer is resent (reconnecting if the link
        dropped) for up to busy_wait_s. Safe for configuration frames: each carries its own chunk
        number, so a repeat writes the same bytes. Not for start / stop."""
        end = time.monotonic() + self.busy_wait_s
        tries = 0
        while True:
            tries += 1
            try:
                reply = self.exchange(frame, long_reply=long_reply)
                if tries > 1:
                    self.publish("ble", {"dir": "note", "text": f"answered after {tries} tries"})
                return reply
            except LinkError as exc:
                if time.monotonic() >= end:
                    raise LinkError(f"{exc} (resent for {self.busy_wait_s:g} s, {tries} tries: the charger stayed busy)") from None
                self.publish("ble", {"dir": "note", "text": f"no reply, charger busy? resending ({tries})"})
                time.sleep(2.0)

    def exchange_records(self, frame: bytes, rec_len: int, count: int) -> bytes:
        """Long log replies: each record is its own notification. Collect until ``count`` records
        or 1.5 s of silence."""
        if not self.connected():
            self.connect()
        self._pace()
        self._rx.clear()
        self._rx_event.clear()
        t0 = time.monotonic()
        self.publish("ble", {"dir": "tx", "hex": frame.hex(" ").upper()})
        try:
            self._run(self.client.write_gatt_char(self.tx_uuid, frame, response=True), 10)
            self._last_io = time.monotonic()
        except Exception as exc:
            raise LinkError(f"BLE write failed: {exc}") from None
        last = time.monotonic()
        while time.monotonic() - t0 < max(self.timeout_s, 2.0 + 0.2 * count):
            if self._rx_event.wait(0.1):
                self._rx_event.clear()
                last = time.monotonic()
            data = b"".join(x for x in self._rx if not (x[:4] == frame[:4] and len(x) == 8))
            if len(data) >= rec_len * count or (self._rx and time.monotonic() - last > 1.5):
                break
        self.last_resp_s = time.monotonic() - t0
        if any(_rejected(x) for x in self._rx):
            raise Rejected(f"{frame[2]:#04x}: log request rejected")
        return b"".join(x for x in self._rx if not (x[:4] == frame[:4] and len(x) == 8))

    def _item(self, item: str) -> ble_items.Item:
        it = ble_items.item(item, self.run.profile.get("ble_items"))
        if not it.codes:
            raise MissingConfig(f"BLE item '{item}' has no command ({it.note or 'see OPEN_ITEMS'})")
        return it

    def _get_scalar(self, code: int, enc: str, sub: int = 0) -> Any:
        reply = self.exchange_retry(_frame(code, sub))
        if _rejected(reply):
            raise Rejected(f"0x{code:02X}: GET rejected (FF FF FF FF)")
        return ble_items.decode_data(enc, reply[4:8])

    def _get_word64(self, code: int) -> int:
        lo = self.exchange_retry(_frame(code, 0x00))
        hi = self.exchange_retry(_frame(code, 0x10))
        if _rejected(lo) or _rejected(hi):
            raise Rejected(f"0x{code:02X}: GET rejected")
        return int.from_bytes(hi[4:8], "big") << 32 | int.from_bytes(lo[4:8], "big")

    # ---- items -------------------------------------------------------------------
    def read(self, item: str) -> Any:
        it = self._item(item)
        enc = it.enc
        if not enc:
            return self._read_sheet(it)
        code = _code(it.codes[0])
        if enc in ("serial_mac", "client_id"):
            reply = self.exchange_retry(_frame(code, 0), long_reply=True)
            if _rejected(reply):
                raise Rejected("0xE1: GET rejected")
            serial, mac = ble_items.serial_mac(reply)
            return f"{serial}|{mac}" if enc == "client_id" else mac
        if enc == "ascii_idx3":
            reply = self.exchange_retry(_frame(code, 0), long_reply=True)
            if _rejected(reply):
                raise Rejected(f"0x{code:02X}: GET rejected")
            return ble_items.chunk_text(reply)
        if enc == "alarms64":
            return ble_items.alarm_names(self._get_word64(code))
        if enc == "mask64":
            return self._get_word64(code)
        if enc == "uid8":
            hi = self.exchange_retry(_frame(code, 0x00), long_reply=True)
            lo = self.exchange_retry(_frame(code, 0x10), long_reply=True)
            raw = (hi[4:8] + lo[4:8]).lstrip(b"\0")
            return raw.hex().upper()
        if enc in ASCII_CHUNKS:
            reply = self.exchange_retry(_frame(code, 0), long_reply=True)
            if _rejected(reply):
                raise Rejected(f"0x{code:02X}: GET rejected")
            return ble_items.chunk_text(reply)
        if enc == "session_log":
            data = self.exchange_records(_frame(code, 0x00, bytes((0, 0, 0, 1))), 26, 1)
            recs = ble_items.decode_session_records(data)
            if not recs:
                raise Rejected(f"0x68: no session record decoded from {len(data)} bytes")
            return recs[0]
        if enc == "alarm_log":
            n = it.count or 20
            data = self.exchange_records(_frame(code, 0x10, bytes((0, 1)) + n.to_bytes(2, "big")), 20, n)
            recs = ble_items.decode_alarm_records(data, 20)
            return [r["alarm"] for r in recs if r["event"] == "set" and r["alarm"]]
        if enc in SCALAR_ENCS:
            values = [self._get_scalar(_code(c), enc) for c in it.codes]
            if it.kind == "group":
                return dict(zip(it.codes, values))
            if it.kind == "per_phase":
                return values
            return values[0]
        raise NotSupported(f"BLE item '{item}': encoding '{enc}' cannot be read")

    def _read_sheet(self, it: ble_items.Item) -> Any:
        """Items without a firmware encoding: the command sheet's data type."""
        def get(cid: str) -> Any:
            cmd = ble_items.command(cid)
            c = ble_items.codec()
            subs = [o.value for o in cmd.get_options] or [0]
            if ble_items.kind(cmd) == "ascii" and len(subs) > 1:
                replies = [self.exchange_retry(c.get_frame(cmd.code, s)) for s in subs]
                if any(c.is_rejected(r) for r in replies):
                    raise Rejected(f"{cmd.id}: GET rejected")
                return c.join_ascii(replies)
            reply = self.exchange_retry(c.get_frame(cmd.code, subs[0]))
            if c.is_rejected(reply):
                raise Rejected(f"{cmd.id}: GET rejected")
            return ble_items.decode(cmd, reply)
        values = [get(c) for c in it.codes]
        if it.kind == "group":
            return dict(zip(it.codes, values))
        if it.kind == "per_phase":
            return values
        return values[0]

    def write(self, item: str, value: Any) -> Any:
        it = self._item(item)
        if it.read_only:
            raise NotSupported(f"BLE item '{item}' is read-only ({it.note})")
        enc = it.enc
        if enc == "ascii_idx3":
            for f in ble_items.indexed_frames(_code(it.codes[0]), str(value)):
                if _rejected(self.exchange_retry(f)):
                    raise Rejected(f"{item}: SET rejected at chunk {f[4]:#04x}")
            return value
        if enc in ASCII_CHUNKS:
            frames = ble_items.chunk_frames(_code(it.codes[0]), str(value), ASCII_CHUNKS[enc])
            for f in frames:
                if _rejected(self.exchange_retry(f)):
                    raise Rejected(f"{item}: SET rejected at chunk {f[3]}")
            return value
        if enc == "mask64":
            code = _code(it.codes[0])
            word = int(value)
            for sub, part in ((0x01, word & 0xFFFFFFFF), (0x11, word >> 32 & 0xFFFFFFFF)):
                if _rejected(self.exchange_retry(_frame(code, sub, part.to_bytes(4, "big")))):
                    raise Rejected(f"{item}: SET rejected")
            return value
        if enc in SCALAR_ENCS:
            pairs = list(dict(value).items()) if it.kind == "group" and isinstance(value, dict) else \
                list(zip(it.codes, value)) if it.kind == "per_phase" else [(it.codes[0], value)]
            for cid, v in pairs:
                if _rejected(self.exchange_retry(_frame(_code(str(cid)), 0x01, ble_items.encode_data(enc, v)))):
                    raise Rejected(f"{item} {cid}: SET {v!r} rejected")
            return value
        # no firmware encoding: the command sheet
        if it.kind == "group" and isinstance(value, dict):
            for code, v in value.items():
                self._set_sheet(ble_items.command(str(code)), v)
            return value
        self._set_sheet(ble_items.command(it.codes[0]), value)
        return value

    def _set_sheet(self, cmd: Any, value: Any) -> None:
        c = ble_items.codec()
        for frame in ble_items.encode(cmd, value):
            if c.is_rejected(self.exchange_retry(frame)):
                raise Rejected(f"{cmd.id}: SET {value!r} rejected")

    def action(self, item: str) -> None:
        it = self._item(item)
        code = _code(it.codes[0])
        if it.enc in ("start", "stop"):
            start = it.enc == "start"
            pw = int(self.run.cfg.get("ble_password") or DEFAULT_BLE_PASSWORD)
            frame = ble_items.start_stop_frame(start, pw)
            try:
                reply = self.exchange(frame)
            except LinkError as exc:
                # The charger was busy (it stalls BLE for seconds, bench 2026-12-10). Never resend blindly:
                # once it answers again, see whether the command took effect (PWM flag), and resend only
                # if it did not.
                self.publish("ble", {"dir": "note", "text": f"{it.enc}: no reply ({exc}); checking whether it took effect"})
                if self._session_effect(start):
                    self.publish("ble", {"dir": "note", "text": f"{it.enc}: took effect (PWM {'on' if start else 'off'})"})
                    return
                reply = self.exchange_retry(frame)
                if _rejected(reply) and self._session_effect(start, wait_s=3.0):
                    return
            if _rejected(reply):
                raise Rejected(f"BLE {it.enc} refused (wrong BLE password, or the gun is Available / Finishing / "
                               "Unavailable / Booting / Fault)")
            return
        data = it.data if it.data is not None else (bytes((0, 0, 0, int(it.data_u8))) if it.data_u8 is not None else bytes(4))
        if item in RESET_ACTIONS:
            # The charger reboots at once and usually never answers: send ONCE (a resend could reset it
            # again mid-boot) and let the caller wait for it to come back (wait_back reconnects).
            try:
                reply = self.exchange(_frame(code, 0x01, data))
            except LinkError as exc:
                self.publish("ble", {"dir": "note", "text": f"{item}: no reply ({exc}): expected, the charger is rebooting"})
                return
            if _rejected(reply):
                raise Rejected(f"{item}: action rejected")
            return
        if _rejected(self.exchange_retry(_frame(code, 0x01, data))):
            raise Rejected(f"{item}: action rejected")

    def _session_effect(self, start: bool, wait_s: float = 6.0) -> bool:
        """After an unanswered start / stop: True when the CP PWM (0x1C, D6) shows it took effect within
        wait_s. Waits (resending the GET) while the charger is still busy."""
        end = time.monotonic() + wait_s
        while True:
            reply = self.exchange_retry(_frame(0x1C, 0))
            pwm_on = len(reply) >= 8 and reply[6] != 0
            if pwm_on == start:
                return True
            if time.monotonic() >= end:
                return False
            time.sleep(0.5)

    def write_raw(self, item: str, payloads: list[bytes]) -> list[dict[str, Any]]:
        cmd = ble_items.command(item)
        c = ble_items.codec()
        out = []
        for data in payloads:
            reply = self.exchange(c.build_frame(cmd.code, ble_items.set_sub(cmd), data))
            out.append({"data": data.hex(" ").upper(), "rejected": c.is_rejected(reply), "reply": reply.hex(" ").upper()})
        return out

    # ---- firmware update (D-83) -----------------------------------------------------
    def _ota_classes(self) -> tuple[Any, Any, Any]:
        if not paths.add_sibling("bluetooth"):
            raise NotSupported("BLE FOTA needs the Bluetooth module (Test_Automation/Bluetooth)")
        from ble_ate.ota import protocol  # type: ignore[import-not-found]
        from ble_ate.ota.session import UpdateError, UpdateSession, UpdateSettings  # type: ignore[import-not-found]
        return protocol, (UpdateSession, UpdateSettings), UpdateError

    def _version(self) -> str | None:
        try:
            return str(self.read("fw_version"))
        except Exception:
            return None

    def _send_image(self, image: bytes, bad_crc: bool, drop_at: float | None) -> str:
        """One transfer. Returns 'accepted' (CRC accepted, charger rebooting), 'refused' (EE EE),
        'dropped' (link lost on purpose), 'failed' or 'no_reboot'."""
        protocol, (UpdateSession, UpdateSettings), UpdateError = self._ota_classes()
        mtu = int(getattr(self.client, "mtu_size", 0) or 0)
        if mtu and mtu - 3 < protocol.MAX_PACKET:
            raise LinkError(f"BLE MTU {mtu}: the update needs {protocol.MAX_PACKET}-byte writes (MTU >= {protocol.MAX_PACKET + 3})")

        class _Session(UpdateSession):              # type: ignore[misc, valid-type]
            @property
            def crc(self) -> int:                    # NET-06 refusal check: header CRC deliberately wrong
                good = protocol.crc32(self._image)
                return good ^ 0xFFFFFFFF if bad_crc else good

        settings = UpdateSettings(arm_timeout_s=3.0, arm_retries=3, reply_timeout_s=5.0, first_packet_timeout_s=5.0,
                                  packet_timeout_s=4.0, packet_retries=0, verify_timeout_s=15.0, retry_delay_s=2.0)
        size = len(image)
        dropped = {"done": False}

        async def write(packet: bytes) -> None:
            await self.client.write_gatt_char(self.tx_uuid, packet, response=True)

        def progress(sent: int, total: int) -> None:
            self._fota["progress"] = round(100.0 * sent / max(total, 1), 1)
            if drop_at is not None and not dropped["done"] and sent >= drop_at * size:
                dropped["done"] = True
                asyncio.run_coroutine_threadsafe(self.client.disconnect(), self.loop)

        async def run() -> bool:
            sess = _Session(image, settings, write, on_stage=lambda s: self.publish("ble", {"dir": "fota", "text": s}),
                            on_progress=progress, on_log=lambda lvl, msg: self.publish("ble", {"dir": "fota", "text": msg}))
            self._ota = sess
            try:
                return await sess.run()
            finally:
                self._ota = None

        try:
            ok = self._run(run(), 3600)
        except UpdateError as exc:
            text = str(exc)
            if dropped["done"]:
                return "dropped"
            return "refused" if "EE EE" in text or "CRC" in text else "failed"
        return "accepted" if ok else "no_reboot"

    def _wait_reboot(self, wait_s: float = 120.0) -> None:
        end = time.monotonic() + wait_s
        time.sleep(15)
        while time.monotonic() < end:
            try:
                self.connect()
                return
            except LinkError:
                time.sleep(3)

    def _fota_job(self, path: str, drop_link_at: float | None, bad_crc: bool) -> dict[str, Any]:
        protocol, _, _ = self._ota_classes()
        image = protocol.pad_image(Path(path).read_bytes(), 4)       # CRC covers the 0xFF padding (D-83)
        old = self._version()
        res: dict[str, Any] = {"old_version": old, "bad_crc": bad_crc, "drop_link_at": drop_link_at}
        self._fota.update(active=True, progress=0, result="")
        outcome = self._send_image(image, bad_crc, drop_link_at)
        res["first"] = outcome
        if outcome == "dropped":
            # The charger aborts after 10 s without data (EE AA) and a 60 s stall makes it Available
            # again; the old firmware keeps running. Then a fresh update must complete.
            res["dropped"] = True
            time.sleep(70)
            self._wait_reboot(60)
            res["version_after_drop"] = self._version()
            outcome = self._send_image(image, False, None)
            res["recovered"] = outcome == "accepted"
        if outcome == "accepted":
            self._wait_reboot()
            res["new_version"] = self._version()
            res["result"] = "installed"
        elif outcome == "refused":
            res["result"] = "refused"
            res["new_version"] = self._version()
        else:
            res["result"] = outcome
        self._fota.update(active=False, result=res["result"], progress=100 if res["result"] == "installed" else self._fota["progress"])
        return res

    def install_cert(self, which: str, path: str) -> dict[str, Any]:
        """Send one RMS certificate file over BLE (D-83): the firmware-update transfer, armed with
        10 AC 41 <target> 00 00 00 00 (02 client key, 03 client cert, 04 root CA). The key and the
        client cert answer VERIFY with 24 24 24 and wait; the root CA answers and the charger reboots,
        so send it last. Returns {'result': 'stored' | 'rebooting' | 'refused' | 'no_reply', ...}."""
        if which not in CERT_TARGETS:
            raise ValueError(f"certificate '{which}': use key, cert or ca")
        target = CERT_TARGETS[which]
        protocol, (UpdateSession, UpdateSettings), UpdateError = self._ota_classes()
        data = Path(path).read_bytes()
        image = protocol.pad_image(data, 4)                      # the CRC covers the 0xFF padding
        mtu = int(getattr(self.client, "mtu_size", 0) or 0)
        if self.client is not None and mtu and mtu - 3 < protocol.MAX_PACKET and len(image) > 4:
            raise LinkError(f"BLE MTU {mtu}: the transfer needs {protocol.MAX_PACKET}-byte writes")
        arm = bytes((0x10, 0xAC, 0x41, target, 0, 0, 0, 0))
        stored = bytes.fromhex("242424")

        class _CertSession(UpdateSession):                       # type: ignore[misc, valid-type]
            async def _arm(self) -> None:                        # the same transfer, another target
                s = self._settings
                for attempt in range(1, s.arm_retries + 1):
                    await self._write(arm)
                    if await self._expect(arm, s.arm_timeout_s):
                        return
                raise UpdateError(f"the charger did not echo the arm frame {arm.hex(' ').upper()}")

            async def _verify(self) -> bool:                     # 24 24 24 = stored (key / cert: no reboot)
                s = self._settings
                self._stream.clear()
                self.verifying = True
                try:
                    await self._write(protocol.VERIFY)
                except Exception:
                    if self._link_lost.is_set():
                        return True
                    raise
                try:
                    if await self._expect(stored, s.verify_timeout_s):
                        return True
                except UpdateError:
                    if self._link_lost.is_set():             # root CA: rebooted before or after replying
                        return True
                    raise
                return self._link_lost.is_set()

        # the charger stays busy for ~30 s after a certificate is stored (it reconnects RMS) and does not
        # echo the next arm frame until then (bench 2026-12-10): keep arming for busy_wait_s
        settings = UpdateSettings(arm_timeout_s=5.0, arm_retries=max(3, int(self.busy_wait_s // 5)), reply_timeout_s=5.0,
                                  first_packet_timeout_s=8.0,
                                  packet_timeout_s=5.0, packet_retries=1, verify_timeout_s=20.0, retry_delay_s=2.0)

        async def write(packet: bytes) -> None:
            await self.client.write_gatt_char(self.tx_uuid, packet, response=True)

        async def run() -> bool:
            sess = _CertSession(image, settings, write,
                                on_stage=lambda s: self.publish("ble", {"dir": "cert", "text": f"{which}: {s}"}),
                                on_progress=lambda sent, total: None,
                                on_log=lambda lvl, msg: self.publish("ble", {"dir": "cert", "text": f"{which}: {msg}"}))
            self._ota = sess
            try:
                return await sess.run()
            finally:
                self._ota = None

        if not self.connected():
            self.connect()
        res: dict[str, Any] = {"which": which, "target": f"0x{target:02X}", "bytes": len(data), "file": Path(path).name,
                               "crc32": f"0x{protocol.crc32(image):08X}"}
        try:
            ok = self._run(run(), 600)
        except UpdateError as exc:
            text = str(exc)
            res.update(result="refused" if "EE" in text or "CRC" in text else "failed", error=text)
            return res
        except Exception as exc:
            res.update(result="failed", error=str(exc))
            return res
        res["result"] = ("rebooting" if not self.connected() else "stored") if ok else "no_reply"
        return res

    def wait_back(self, wait_s: float = 120.0) -> bool:
        """After a reboot or a stall: True once the charger answers a GET (client ID, 0xE1) within
        wait_s. Reconnects only when the link is down: connecting again over a live link fails on
        Windows, which made this wait out its whole time (bench 2026-12-10)."""
        end = time.monotonic() + wait_s
        time.sleep(5)
        fails = 0
        while time.monotonic() < end:
            try:
                if not self.connected():
                    self.disconnect()
                    self.connect()
                    self.publish("ble", {"dir": "note", "text": "reconnected after the reboot"})
                reply = self.exchange(_frame(0xE1, 0), long_reply=True)
                if not _rejected(reply):
                    return True
            except Exception:
                fails += 1
                if fails >= 2:
                    # Windows can keep reporting the old link as connected after the charger rebooted:
                    # drop it so the next round connects afresh (bench 2026-12-11)
                    try:
                        self.disconnect()
                    except Exception:
                        log.debug("dropping a stale link: the next round connects afresh", exc_info=True)  # reviewed
                    fails = 0
            time.sleep(3)
        return False

    def fota(self, path: str, drop_link_at: float | None = None, background: bool = False,
             bad_crc: bool = False) -> dict[str, Any]:
        if background:
            threading.Thread(target=lambda: self._fota_job(path, drop_link_at, bad_crc), name="ble-fota",
                             daemon=True).start()
            return {"started": True}
        return self._fota_job(path, drop_link_at, bad_crc)

    def fota_status(self) -> dict[str, Any]:
        return dict(self._fota)

    def describe(self) -> str:
        return f"ble: {self.address or self.settings.get('name')}"
