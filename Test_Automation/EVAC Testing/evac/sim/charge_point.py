"""Simulated OCPP 1.6J charge point (the SimCharger's OCPP stack). SIMULATED.

It connects to the URL the tests write over BLE, with Basic auth (profile 1/2) and the CA the
tests install (profile 2), and implements what the OCPP tests exercise: boot with Pending /
Rejected retry, heartbeat, status notifications, transactions, meter values, offline queueing,
reconnect backoff, remote start/stop, reset, availability, configuration with persistence,
unlock, trigger, data transfer, local list, reservations, smart charging, firmware update,
diagnostics upload, and CallError replies to malformed frames."""
from __future__ import annotations

import asyncio
import base64
import collections
import datetime as dt
import json
import logging
import ssl
import threading
import urllib.request
import uuid
from typing import Any

log = logging.getLogger(__name__)

CALL, CALLRESULT, CALLERROR = 2, 3, 4

DEFAULT_CONFIG: dict[str, dict[str, Any]] = {
    "HeartbeatInterval": {"value": "30", "readonly": False},
    "MeterValueSampleInterval": {"value": "60", "readonly": False},
    "MeterValuesSampledData": {"value": "Energy.Active.Import.Register", "readonly": False},
    "MeterValuesAlignedData": {"value": "Energy.Active.Import.Register", "readonly": False},
    "ClockAlignedDataInterval": {"value": "0", "readonly": False},
    "StopTxnSampledData": {"value": "Energy.Active.Import.Register", "readonly": False},
    "StopTxnAlignedData": {"value": "", "readonly": False},
    "ConnectionTimeOut": {"value": "60", "readonly": False},
    "ResetRetries": {"value": "3", "readonly": False},
    "TransactionMessageAttempts": {"value": "3", "readonly": False},
    "TransactionMessageRetryInterval": {"value": "60", "readonly": False},
    "LocalAuthorizeOffline": {"value": "true", "readonly": False},
    "LocalPreAuthorize": {"value": "false", "readonly": False},
    "AuthorizeRemoteTxRequests": {"value": "false", "readonly": False},
    "AllowOfflineTxForUnknownId": {"value": "false", "readonly": False},
    "StopTransactionOnInvalidId": {"value": "true", "readonly": False},
    "StopTransactionOnEVSideDisconnect": {"value": "true", "readonly": False},
    "UnlockConnectorOnEVSideDisconnect": {"value": "true", "readonly": False},
    "WebSocketPingInterval": {"value": "60", "readonly": False},
    "LocalAuthListEnabled": {"value": "true", "readonly": False},
    "MinimumStatusDuration": {"value": "0", "readonly": False},
    "NumberOfConnectors": {"value": "1", "readonly": True},
    "SupportedFeatureProfiles": {"value": "Core,FirmwareManagement,LocalAuthListManagement,Reservation,SmartCharging,RemoteTrigger", "readonly": True},
    "GetConfigurationMaxKeys": {"value": "50", "readonly": True},
    "LocalAuthListMaxLength": {"value": "100", "readonly": True},
    "SendLocalListMaxLength": {"value": "100", "readonly": True},
    "ChargeProfileMaxStackLevel": {"value": "8", "readonly": True},
    "ChargingScheduleAllowedChargingRateUnit": {"value": "Current", "readonly": True},
    "ChargingScheduleMaxPeriods": {"value": "24", "readonly": True},
    "MaxChargingProfilesInstalled": {"value": "8", "readonly": True},
}


def iso(ts: float) -> str:
    return dt.datetime.fromtimestamp(ts, dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


class SimChargePoint:
    def __init__(self, world: Any) -> None:
        self.w = world
        self.clock = world.clock
        self.cp_id = str(getattr(world, "charger_id", None) or world.cfg.get("charger_id") or world.serial_no)
        self.config = {k: dict(v) for k, v in DEFAULT_CONFIG.items()}
        self.loop = asyncio.new_event_loop()
        self.thread = threading.Thread(target=self._run, name="sim-cp", daemon=True)
        self.ws: Any = None
        self.connected = False
        self.accepted = False
        self.pending: dict[str, asyncio.Future[Any]] = {}
        self.queue: collections.deque[tuple[str, dict[str, Any]]] = collections.deque()
        self.last_status: str | None = None
        self.tx_id: int | None = None
        self.tx_meter_start = 0
        self.local_list: dict[str, str] = {}
        self.local_list_version = 0
        self.reservation: dict[str, Any] | None = None
        self.profiles: dict[int, dict[str, Any]] = {}
        self.unavailable_pending = False
        self.failures = 0
        self.stopping = False
        self._wake = None
        self.last_tls_error = ""
        self.connect_attempts = 0
        self.diag_uploads = 0

    # ------------------------------------------------------------------ thread / loop
    def start(self) -> None:
        self.thread.start()

    def _run(self) -> None:
        asyncio.set_event_loop(self.loop)
        self._wake = asyncio.Event()
        try:
            self.loop.run_until_complete(self._main())
        except Exception:
            if not self.stopping:
                log.exception("sim charge point stopped")

    def shutdown(self) -> None:
        self.stopping = True

        def cancel_all() -> None:
            for task in asyncio.all_tasks(self.loop):
                task.cancel()
        try:
            self.loop.call_soon_threadsafe(cancel_all)
        except RuntimeError:
            pass
        self.thread.join(timeout=3)

    def _poke(self) -> None:
        try:
            self.loop.call_soon_threadsafe(lambda: self._wake.set() if self._wake else None)
        except RuntimeError:
            pass

    async def vsleep(self, seconds: float) -> None:
        end = self.clock.now() + max(0.0, seconds)
        while not self.stopping:
            left = end - self.clock.now()
            if left <= 0:
                return
            await asyncio.sleep(min(max(self.clock.real(left), 0.0005), 0.05))

    # world hooks (called from other threads, must not block)
    def on_status(self) -> None:
        self._poke()

    def on_network(self) -> None:
        self._poke()

    def on_config(self) -> None:
        if self.ws is not None:
            self.loop.call_soon_threadsafe(self._abort)
        self._poke()

    def on_power(self, on: bool) -> None:
        if not on and self.ws is not None:
            self.loop.call_soon_threadsafe(self._abort)

    def _abort(self) -> None:
        try:
            if self.ws is not None:
                self.ws.transport.abort()
        except Exception:
            log.debug("closing is best effort: the device or handle may already be gone", exc_info=True)  # reviewed

    def on_session_start(self, s: Any) -> None:
        meter = int(round(self.w.energy_dut_kwh * 1000))
        payload = {"connectorId": 1, "idTag": s.id_tag or self.w.cfg.get("id_tag") or "SIMTAG",
                   "meterStart": meter, "timestamp": iso(self.clock.wall())}
        if self.reservation:
            payload["reservationId"] = self.reservation["reservationId"]
            self.reservation = None
        self.tx_meter_start = meter
        self._enqueue("StartTransaction", payload)

    def on_session_end(self, s: Any) -> None:
        meter = int(round(self.w.energy_dut_kwh * 1000))
        payload = {"transactionId": self.tx_id if self.tx_id is not None else -1, "meterStop": meter,
                   "timestamp": iso(self.clock.wall()), "reason": s.reason or "Local",
                   "idTag": s.id_tag or self.w.cfg.get("id_tag") or "SIMTAG"}
        self._enqueue("StopTransaction", payload)
        if self.unavailable_pending:
            self.unavailable_pending = False
            self.w.available = False

    def _enqueue(self, action: str, payload: dict[str, Any]) -> None:
        def add() -> None:
            self.queue.append((action, payload))
            if self._wake:
                self._wake.set()
        try:
            self.loop.call_soon_threadsafe(add)
        except RuntimeError:
            pass

    # ------------------------------------------------------------------ main loop
    async def _offline_sampler(self) -> None:
        """While offline during a transaction, queue MeterValues (sent in order on reconnect)."""
        while not self.stopping:
            await self.vsleep(self._int("MeterValueSampleInterval", 60))
            if not self.connected and self.w.session is not None:
                self.queue.append(("MeterValues", self._meter_values()))

    async def _main(self) -> None:
        asyncio.ensure_future(self._offline_sampler())
        while not self.stopping:
            w = self.w
            if not (w.mains and w.booted and w.network_up() and w.ocpp_url):
                self._wake.clear()
                try:
                    await asyncio.wait_for(self._wake.wait(), timeout=max(self.clock.real(1.0), 0.005))
                except asyncio.TimeoutError:
                    pass
                continue
            try:
                ok = await self._connect_once()
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                log.debug("sim CP session ended: %s", exc)
                ok = True
            if ok:
                self.failures = 0
            else:
                self.failures += 1
            delay = min(5.0 * (2 ** min(self.failures, 4)), 60.0) if self.failures else 5.0
            await self.vsleep(delay)

    def _ssl(self) -> ssl.SSLContext | None:
        if not self.w.ocpp_url.startswith("wss://"):
            return None
        ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
        ctx.check_hostname = True
        ctx.verify_mode = ssl.CERT_REQUIRED
        if self.w.ca_pem:
            ctx.load_verify_locations(cadata=self.w.ca_pem.decode("ascii", "replace"))
        return ctx

    async def _connect_once(self) -> bool:
        from websockets.asyncio.client import connect
        url = self.w.ocpp_url.rstrip("/") + "/" + self.cp_id
        headers = {}
        if self.w.ocpp_password:
            token = base64.b64encode(f"{self.cp_id}:{self.w.ocpp_password}".encode()).decode()
            headers["Authorization"] = f"Basic {token}"
        self.connect_attempts += 1
        try:
            ctx = self._ssl()
            ws = await connect(url, subprotocols=["ocpp1.6"], additional_headers=headers, ssl=ctx,
                               open_timeout=10, ping_interval=None, max_size=2 ** 22)
        except ssl.SSLError as exc:
            self.last_tls_error = str(exc)
            self.w._note(self.clock.now(), "ocpp_tls_fail", str(exc))
            return False
        except Exception as exc:
            text = str(exc)
            if "CERTIFICATE" in text.upper() or "SSL" in text.upper():
                self.last_tls_error = text
                self.w._note(self.clock.now(), "ocpp_tls_fail", text)
            else:
                self.w._note(self.clock.now(), "ocpp_connect_fail", text)
            return False
        self.ws = ws
        self.connected = True
        self.accepted = False
        self.w._note(self.clock.now(), "ocpp_connected")
        reader = asyncio.ensure_future(self._reader(ws))
        worker = asyncio.ensure_future(self._session(ws))
        try:
            done, pending = await asyncio.wait({reader, worker}, return_when=asyncio.FIRST_COMPLETED)
            for t in pending:
                t.cancel()
        finally:
            self.connected = False
            self.ws = None
            self.accepted = False
            for fut in self.pending.values():
                if not fut.done():
                    fut.set_exception(ConnectionError("closed"))
            self.pending.clear()
            self.w._note(self.clock.now(), "ocpp_disconnected")
        return True

    async def call(self, action: str, payload: dict[str, Any], timeout_s: float = 30.0) -> dict[str, Any]:
        ws = self.ws
        if ws is None:
            raise ConnectionError("not connected")
        uid = str(uuid.uuid4())
        fut = self.loop.create_future()
        self.pending[uid] = fut
        await ws.send(json.dumps([CALL, uid, action, payload]))
        try:
            return await asyncio.wait_for(fut, timeout=max(self.clock.real(timeout_s), 1.0))
        finally:
            self.pending.pop(uid, None)

    async def _reader(self, ws: Any) -> None:
        try:
            await self._read_loop(ws)
        except Exception as exc:            # ConnectionClosed: the session ends, the main loop reconnects
            log.debug("sim CP reader ended: %s", exc)

    async def _read_loop(self, ws: Any) -> None:
        async for raw in ws:
            text = raw if isinstance(raw, str) else raw.decode("utf-8", "replace")
            try:
                frame = json.loads(text)
            except ValueError:
                await ws.send(json.dumps([CALLERROR, "-1", "FormationViolation", "not JSON", {}]))
                continue
            if not isinstance(frame, list) or len(frame) < 3:
                uid = frame[1] if isinstance(frame, list) and len(frame) > 1 else "-1"
                await ws.send(json.dumps([CALLERROR, str(uid), "FormationViolation", "bad frame", {}]))
                continue
            kind, uid = frame[0], str(frame[1])
            if kind in (CALLRESULT, CALLERROR):
                fut = self.pending.get(uid)
                if fut is not None and not fut.done():
                    fut.set_result(frame[2] if kind == CALLRESULT else {"_callerror": frame[2]})
                continue
            if kind != CALL or len(frame) < 4 or not isinstance(frame[2], str):
                await ws.send(json.dumps([CALLERROR, uid, "FormationViolation", "bad call", {}]))
                continue
            if not isinstance(frame[3], dict):
                await ws.send(json.dumps([CALLERROR, uid, "TypeConstraintViolation", "payload must be an object", {}]))
                continue
            try:
                result, after = self._handle(frame[2], frame[3])
            except _CallError as exc:
                await ws.send(json.dumps([CALLERROR, uid, exc.code, exc.text, {}]))
                continue
            except Exception as exc:          # a handler bug must still answer
                log.exception("sim CP handler")
                await ws.send(json.dumps([CALLERROR, uid, "InternalError", str(exc), {}]))
                continue
            await ws.send(json.dumps([CALLRESULT, uid, result]))
            if after is not None:
                asyncio.ensure_future(after())

    # ------------------------------------------------------------------ the CP's own messages
    async def _session(self, ws: Any) -> None:
        boot = {"chargePointVendor": str(self.w.cfg.get("vendor_id") or self.w.fw.get("vendor_id") or "Exicom"),
                "chargePointModel": str(self.w.flags.get("name", "SPIN_AIR")),
                "chargePointSerialNumber": self.w.serial_no, "firmwareVersion": self.fw_string()}
        while True:
            res = await self.call("BootNotification", boot)
            status = res.get("status")
            interval = int(res.get("interval") or 30)
            if status == "Accepted":
                self.accepted = True
                self.config["HeartbeatInterval"]["value"] = str(interval or 30)
                break
            await self.vsleep(max(interval, 1))
        self.last_status = None
        await self._status(0)
        await self._status(1, force=True)
        next_hb = self.clock.now() + self._int("HeartbeatInterval", 30)
        next_mv = self.clock.now() + self._int("MeterValueSampleInterval", 60)
        while True:
            while self.queue:
                action, payload = self.queue[0]
                if action == "StopTransaction" and payload.get("transactionId", -1) == -1 and self.tx_id is not None:
                    payload["transactionId"] = self.tx_id
                if action == "MeterValues" and payload.get("transactionId") is None:
                    payload["transactionId"] = self.tx_id
                res = await self.call(action, payload)
                self.queue.popleft()
                if action == "StartTransaction":
                    self.tx_id = res.get("transactionId")
                    if (res.get("idTagInfo") or {}).get("status", "Accepted") != "Accepted" \
                            and self._bool("StopTransactionOnInvalidId"):
                        self.w.stop_session("DeAuthorized")
                elif action == "StopTransaction":
                    self.tx_id = None
            await self._status(1)
            now = self.clock.now()
            if now >= next_hb:
                await self.call("Heartbeat", {})
                next_hb = now + self._int("HeartbeatInterval", 30)
            if self.w.session is not None and self.tx_id is not None and now >= next_mv:
                await self.call("MeterValues", self._meter_values())
                next_mv = now + self._int("MeterValueSampleInterval", 60)
            elif self.w.session is None:
                next_mv = now + self._int("MeterValueSampleInterval", 60)
            self._wake.clear()
            wait_s = max(0.02, min(next_hb, next_mv) - self.clock.now())
            try:
                await asyncio.wait_for(self._wake.wait(), timeout=max(self.clock.real(min(wait_s, 2.0)), 0.002))
            except asyncio.TimeoutError:
                pass

    def _int(self, key: str, default: int) -> int:
        try:
            return max(1, int(float(self.config[key]["value"])))
        except (KeyError, ValueError):
            return default

    def _bool(self, key: str) -> bool:
        return str(self.config.get(key, {}).get("value", "false")).lower() == "true"

    def status_now(self) -> str:
        w = self.w
        if not w.available:
            return "Unavailable"
        if w.blocking_alarm():
            return "Faulted"
        if self.reservation and w.ev == "A":
            return "Reserved"
        if w.relay:
            return "Charging"
        if w.session is not None and w.ev in ("B", "C"):
            return "SuspendedEV" if w.ev == "B" else "SuspendedEVSE"
        if w.ev in ("B", "C", "D"):
            return "Preparing"
        return "Available"

    async def _status(self, connector: int, force: bool = False) -> None:
        if connector == 0:
            await self.call("StatusNotification", {"connectorId": 0, "errorCode": "NoError", "status": "Available",
                                                   "timestamp": iso(self.clock.wall())})
            return
        status = self.status_now()
        if status == self.last_status and not force:
            return
        if self.last_status in ("Charging", "SuspendedEV", "SuspendedEVSE") and status == "Available":
            await self.call("StatusNotification", {"connectorId": 1, "errorCode": "NoError", "status": "Finishing",
                                                   "timestamp": iso(self.clock.wall())})
        self.last_status = status
        err = "OtherError" if status == "Faulted" else "NoError"
        await self.call("StatusNotification", {"connectorId": 1, "errorCode": err, "status": status,
                                               "timestamp": iso(self.clock.wall())})

    def _meter_values(self) -> dict[str, Any]:
        wanted = [m.strip() for m in self.config["MeterValuesSampledData"]["value"].split(",") if m.strip()]
        sampled = []
        for m in wanted:
            if m == "Energy.Active.Import.Register":
                sampled.append({"measurand": m, "unit": "Wh", "value": f"{self.w.energy_dut_kwh * 1000:.0f}"})
            elif m == "Current.Import":
                for n, i in enumerate(self.w.dut("current")):
                    sampled.append({"measurand": m, "unit": "A", "phase": f"L{n + 1}", "value": f"{i:.2f}"})
            elif m == "Voltage":
                for n, v in enumerate(self.w.dut("voltage")):
                    sampled.append({"measurand": m, "unit": "V", "phase": f"L{n + 1}-N", "value": f"{v:.1f}"})
            elif m == "Power.Active.Import":
                sampled.append({"measurand": m, "unit": "W", "value": f"{self.w.dut('power'):.0f}"})
            elif m == "Current.Offered":
                sampled.append({"measurand": m, "unit": "A", "value": f"{self.w.offered:.1f}"})
            elif m == "Temperature":
                sampled.append({"measurand": m, "unit": "Celsius", "value": f"{self.w.ntc_reading():.1f}"})
        return {"connectorId": 1, "transactionId": self.tx_id,
                "meterValue": [{"timestamp": iso(self.clock.wall()), "sampledValue": sampled}]}

    def allow_start(self, id_tag: str, method: str) -> bool:
        """Reservation / local list checks the world asks before a start."""
        if self.reservation and method != "remote":
            tag = self.reservation.get("idTag")
            if tag and id_tag != tag:
                return False
        if not self.connected and method in ("rfid", "rfid_listed"):
            if self._bool("LocalAuthorizeOffline"):
                return id_tag in self.local_list and self.local_list[id_tag] == "Accepted"
        return True

    # ------------------------------------------------------------------ CSMS -> CP calls
    def _handle(self, action: str, p: dict[str, Any]) -> tuple[dict[str, Any], Any]:
        w = self.w
        if action == "RemoteStartTransaction":
            if not w.available or w.session is not None:
                return {"status": "Rejected"}, None
            if self.reservation and str(p.get("idTag", "")) != str(self.reservation.get("idTag")):
                return {"status": "Rejected"}, None
            if self.reservation:
                self.reservation = None
            prof = p.get("chargingProfile")
            if prof:
                self._install_profile(prof, tx=True)
            tag = str(p.get("idTag", ""))

            async def go() -> None:
                if self._bool("AuthorizeRemoteTxRequests"):
                    res = await self.call("Authorize", {"idTag": tag})
                    if (res.get("idTagInfo") or {}).get("status") != "Accepted":
                        return
                w.authorize("remote", tag)
            return {"status": "Accepted"}, go
        if action == "RemoteStopTransaction":
            if self.tx_id is None or p.get("transactionId") not in (self.tx_id, None):
                return {"status": "Rejected"}, None

            async def stop() -> None:
                w.stop_session("Remote")
            return {"status": "Accepted"}, stop
        if action == "Reset":
            kind = p.get("type")
            if kind not in ("Soft", "Hard"):
                raise _CallError("TypeConstraintViolation", "type must be Soft or Hard")

            async def reset() -> None:
                await self.vsleep(0.5)
                if w.session is not None:
                    w.stop_session("HardReset" if kind == "Hard" else "SoftReset")
                    await self.vsleep(1.0)
                if kind == "Hard":
                    w.mains_set(False)
                    await self.vsleep(2.0)
                    w.mains_set(True)
                else:
                    w.soft_reset("ocpp_soft")
            return {"status": "Accepted"}, reset
        if action == "ChangeAvailability":
            want = str(p.get("type", "Operative"))
            if want == "Inoperative":
                if w.session is not None:
                    self.unavailable_pending = True
                    return {"status": "Scheduled"}, None
                w.available = False
            else:
                self.unavailable_pending = False
                w.available = True
            w.update()
            w._evaluate(w.t)
            self._poke()
            return {"status": "Accepted"}, None
        if action == "GetConfiguration":
            keys = p.get("key") or list(self.config)
            known, unknown = [], []
            for k in keys:
                if k in self.config:
                    known.append({"key": k, "readonly": self.config[k]["readonly"], "value": self.config[k]["value"]})
                else:
                    unknown.append(k)
            return {"configurationKey": known, "unknownKey": unknown}, None
        if action == "ChangeConfiguration":
            k, v = str(p.get("key", "")), str(p.get("value", ""))
            if k not in self.config:
                return {"status": "NotSupported"}, None
            if self.config[k]["readonly"]:
                return {"status": "Rejected"}, None
            if k.endswith("Interval") or k in ("ConnectionTimeOut", "ResetRetries", "TransactionMessageAttempts"):
                try:
                    if int(float(v)) < 0:
                        return {"status": "Rejected"}, None
                except ValueError:
                    return {"status": "Rejected"}, None
            if k in ("LocalAuthorizeOffline", "LocalPreAuthorize", "AuthorizeRemoteTxRequests", "AllowOfflineTxForUnknownId",
                     "StopTransactionOnInvalidId", "StopTransactionOnEVSideDisconnect", "UnlockConnectorOnEVSideDisconnect",
                     "LocalAuthListEnabled") and v.lower() not in ("true", "false"):
                return {"status": "Rejected"}, None
            self.config[k]["value"] = v
            w.eeprom_writes += 1
            self._poke()
            return {"status": "Accepted"}, None
        if action == "UnlockConnector":
            return {"status": "NotSupported" if w.flags.get("name", "").startswith("SPIN_AIR") else "Unlocked"}, None
        if action == "TriggerMessage":
            msg = str(p.get("requestedMessage", ""))
            supported = {"BootNotification", "Heartbeat", "MeterValues", "StatusNotification",
                         "DiagnosticsStatusNotification", "FirmwareStatusNotification"}
            if msg not in supported:
                return {"status": "NotImplemented"}, None

            async def trig() -> None:
                if msg == "BootNotification":
                    await self.call("BootNotification", {"chargePointVendor": "Exicom", "chargePointModel": str(w.flags.get("name")),
                                                         "chargePointSerialNumber": w.serial_no, "firmwareVersion": self.fw_string()})
                elif msg == "Heartbeat":
                    await self.call("Heartbeat", {})
                elif msg == "MeterValues":
                    await self.call("MeterValues", self._meter_values())
                elif msg == "StatusNotification":
                    self.last_status = None
                    await self._status(1, force=True)
                elif msg == "DiagnosticsStatusNotification":
                    await self.call("DiagnosticsStatusNotification", {"status": "Idle"})
                elif msg == "FirmwareStatusNotification":
                    await self.call("FirmwareStatusNotification", {"status": "Idle"})
            return {"status": "Accepted"}, trig
        if action == "DataTransfer":
            # D-29: the vendorId is not checked; CC_CONFIG -> Accepted with the reply frame,
            # Stop_Time / Stop_Energy -> Accepted only during a session, anything else -> Rejected
            msg = str(p.get("messageId", ""))
            if msg == "CC_CONFIG":
                data = str(p.get("data", ""))
                return {"status": "Accepted", "data": "_".join(data[i:i + 2] for i in range(0, len(data), 2))}, None
            if msg in ("Stop_Time", "Stop_Energy"):
                return {"status": "Accepted" if w.session is not None else "Rejected"}, None
            return {"status": "Rejected", "data": "Unidentified MessageId"}, None
        if action == "SendLocalList":
            v = int(p.get("listVersion", 0))
            if p.get("updateType") == "Full":
                self.local_list = {}
            for entry in p.get("localAuthorizationList") or []:
                tag = str(entry.get("idTag"))
                info = entry.get("idTagInfo")
                if info is None:
                    self.local_list.pop(tag, None)
                else:
                    self.local_list[tag] = str(info.get("status", "Accepted"))
            self.local_list_version = v
            return {"status": "Accepted"}, None
        if action == "GetLocalListVersion":
            return {"listVersion": self.local_list_version}, None
        if action == "ReserveNow":
            if w.ev != "A" or w.session is not None:
                return {"status": "Occupied"}, None
            self.reservation = dict(p)
            expiry = 120.0
            try:
                when = dt.datetime.strptime(str(p.get("expiryDate", ""))[:19], "%Y-%m-%dT%H:%M:%S")
                expiry = when.replace(tzinfo=dt.timezone.utc).timestamp() - self.clock.wall()
            except ValueError:
                pass
            rid = p.get("reservationId")

            async def expire() -> None:
                await self.vsleep(expiry)
                if self.reservation and self.reservation.get("reservationId") == rid:
                    self.reservation = None
                    self._poke()
            self._poke()
            return {"status": "Accepted"}, expire
        if action == "CancelReservation":
            if self.reservation and self.reservation.get("reservationId") == p.get("reservationId"):
                self.reservation = None
                self._poke()
                return {"status": "Accepted"}, None
            return {"status": "Rejected"}, None
        if action == "SetChargingProfile":
            prof = p.get("csChargingProfiles") or {}
            if prof.get("chargingProfilePurpose") == "TxProfile" and w.session is None:
                return {"status": "Rejected"}, None
            self._install_profile(prof)
            return {"status": "Accepted"}, None
        if action == "ClearChargingProfile":
            self.profiles.clear()
            self._apply_limit()
            return {"status": "Accepted"}, None
        if action == "GetCompositeSchedule":
            return {"status": "Accepted", "connectorId": 1, "scheduleStart": iso(self.clock.wall()),
                    "chargingSchedule": self.composite(int(p.get("duration", 3600)))}, None
        if action == "UpdateFirmware":
            url = str(p.get("location", ""))
            return {}, (lambda: self._update_firmware(url))
        if action == "GetDiagnostics":
            loc = str(p.get("location", ""))
            return {"fileName": f"diag_{self.cp_id}.log"}, (lambda: self._diagnostics(loc))
        raise _CallError("NotImplemented", f"{action} not supported")

    # ------------------------------------------------------------------ smart charging
    def _install_profile(self, prof: dict[str, Any], tx: bool = False) -> None:
        purpose = prof.get("chargingProfilePurpose", "TxProfile")
        key = {"ChargePointMaxProfile": 0, "TxDefaultProfile": 1, "TxProfile": 2}.get(purpose, 2)
        prof = dict(prof)
        prof["_installed_t"] = self.clock.now()
        self.profiles[key] = prof
        self._apply_limit()

    def _limit_of(self, prof: dict[str, Any] | None, now: float) -> float | None:
        if not prof:
            return None
        sched = prof.get("chargingSchedule") or {}
        periods = sched.get("chargingSchedulePeriod") or []
        elapsed = now - prof.get("_installed_t", now)
        value = None
        for per in sorted(periods, key=lambda x: x.get("startPeriod", 0)):
            if elapsed >= float(per.get("startPeriod", 0)):
                value = float(per.get("limit"))
        return value

    def current_limit(self, now: float | None = None) -> float | None:
        now = self.clock.now() if now is None else now
        cp_max = self._limit_of(self.profiles.get(0), now)
        tx = self._limit_of(self.profiles.get(2), now)
        txd = self._limit_of(self.profiles.get(1), now)
        lim = tx if tx is not None else txd
        vals = [v for v in (cp_max, lim) if v is not None]
        return min(vals) if vals else None

    def _apply_limit(self) -> None:
        self.w.update()
        self.w.ocpp_limit = self.current_limit()
        self.w._evaluate(self.w.t)
        tx = self.profiles.get(2)
        if tx:
            periods = (tx.get("chargingSchedule") or {}).get("chargingSchedulePeriod") or []
            for per in periods:
                start = float(per.get("startPeriod", 0))
                if start > 0:
                    self.w._schedule(tx["_installed_t"] + start, lambda t: self._reapply())

    def _reapply(self) -> None:
        self.w.ocpp_limit = self.current_limit()
        self.w._evaluate(self.w.t)

    def composite(self, duration: int) -> dict[str, Any]:
        now = self.clock.now()
        points = {0.0}
        for prof in self.profiles.values():
            for per in (prof.get("chargingSchedule") or {}).get("chargingSchedulePeriod") or []:
                start = prof.get("_installed_t", now) + float(per.get("startPeriod", 0)) - now
                if 0 < start < duration:
                    points.add(start)
        periods = []
        for start in sorted(points):
            lim = self.current_limit(now + start + 1e-6)
            if lim is None:
                lim = float(self.w.i_max)
            if not periods or periods[-1]["limit"] != lim:
                periods.append({"startPeriod": int(round(start)), "limit": lim})
        return {"duration": duration, "chargingRateUnit": "A", "chargingSchedulePeriod": periods}

    # ------------------------------------------------------------------ firmware / diagnostics
    def fw_string(self) -> str:
        """D-33: BootNotification firmwareVersion 'B:<module fw>_M:<a.b.c.d>_EM1:<x.y.z>_EM2:<x.y.z>'."""
        return f"B:{self.w.fw.get('wifi_fw')}_M:{self.w.fw_version}_EM1:1.0.3_EM2:1.0.3"

    async def _update_firmware(self, url: str) -> None:
        await self.vsleep(1.0)
        await self.call("FirmwareStatusNotification", {"status": "Downloading"})
        if not url.startswith("ftp://"):
            log.debug("sim CP: %s is not ftp:// (D-86: only FTP is supported)", url)
            await self.call("FirmwareStatusNotification", {"status": "DownloadFailed"})
            return
        info = self.w.file_info(url)
        if not info.get("exists") or info.get("short"):
            self.w._uart(self.w.t, "FTP :  Incomplete_file_deleted  :O)")
            await self.call("FirmwareStatusNotification", {"status": "DownloadFailed"})
            return
        from .. import paths
        data = (paths.APP_DIR / "sim_assets" / url.rsplit("/", 1)[-1]).read_bytes()
        await self.vsleep(20.0)
        await self.call("FirmwareStatusNotification", {"status": "Downloaded"})
        await self.vsleep(2.0)
        await self.call("FirmwareStatusNotification", {"status": "Installing"})
        await self.vsleep(30.0)
        text = data[:64].decode("ascii", "replace")
        if not text.startswith("EVACSIM GOOD"):
            await self.call("FirmwareStatusNotification", {"status": "InstallationFailed"})
            return
        parts = text.split()
        await self.call("FirmwareStatusNotification", {"status": "Installed"})
        if len(parts) > 2:
            self.w.fw_version = parts[2]
        await self.vsleep(1.0)
        self.w.soft_reset("fota")

    async def _diagnostics(self, location: str) -> None:
        await self.vsleep(1.0)
        await self.call("DiagnosticsStatusNotification", {"status": "Uploading"})
        body = ("SIMULATED diagnostics\n" + "\n".join(f"{t:.1f} {a}" for t, a in self.w.alarm_log[-50:])).encode()
        target = location.rstrip("/") + f"/diag_{self.cp_id}.log"

        def put() -> int:
            req = urllib.request.Request(target, data=body, method="PUT")
            return urllib.request.urlopen(req, timeout=10).status
        try:
            await asyncio.get_running_loop().run_in_executor(None, put)
        except Exception as exc:
            log.debug("sim CP upload failed: %s", exc)
            await self.call("DiagnosticsStatusNotification", {"status": "UploadFailed"})
            return
        await self.vsleep(10.0)
        self.diag_uploads += 1
        await self.call("DiagnosticsStatusNotification", {"status": "Uploaded"})


class _CallError(Exception):
    def __init__(self, code: str, text: str) -> None:
        super().__init__(text)
        self.code = code
        self.text = text
