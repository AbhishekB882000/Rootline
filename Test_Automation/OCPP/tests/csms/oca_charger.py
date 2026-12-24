"""A charge point that behaves as the OCTT test case document wants, and a robot tester
who does at the charger what the OCA tests ask for. For testing the tests.

It speaks plain JSON, so a mistake in the library can't hide by being on both ends.
``wrong`` switches on single faults, to prove that the tests notice them.
"""

import asyncio
import base64
import itertools
import json
import re
import time
from datetime import datetime, timezone

import websockets
from rootline_common import timeutil
from websockets.exceptions import ConnectionClosed, InvalidStatusCode

from csms.oca.cases import TEST_ROOTS

READ_ONLY = {
    "GetConfigurationMaxKeys": "20",
    "NumberOfConnectors": "1",
    "SupportedFeatureProfiles": "Core,FirmwareManagement,LocalAuthListManagement,"
    "Reservation,SmartCharging,RemoteTrigger",
    "LocalAuthListMaxLength": "20",
    "SendLocalListMaxLength": "20",
    "ChargeProfileMaxStackLevel": "5",
    "ChargingScheduleAllowedChargingRateUnit": "Current,Power",
    "ChargingScheduleMaxPeriods": "10",
    "MaxChargingProfilesInstalled": "10",
    "ReserveConnectorZeroSupported": "true",
}
# How often the charger looks at its queue, meters and waits. Longer than one step of
# the asyncio clock on Windows (time.monotonic, 15.6 ms): the loop runs a timer due
# within one step at once, so a 10 ms sleep returned at once, every charger spun its
# loop, and with many benches the times the tests check came late by seconds.
POLL = 0.02
MEASURANDS = "Energy.Active.Import.Register,Current.Import,Voltage"
CHANGEABLE = {
    "AuthorizeRemoteTxRequests": "true",
    "ClockAlignedDataInterval": "0",
    "ConnectionTimeOut": "60",
    "ConnectorPhaseRotation": "NotApplicable",
    "HeartbeatInterval": "60",
    "LocalAuthorizeOffline": "false",
    "LocalPreAuthorize": "false",
    "MeterValuesAlignedData": MEASURANDS,
    "MeterValuesSampledData": MEASURANDS,
    "MeterValueSampleInterval": "60",
    "ResetRetries": "1",
    "StopTransactionOnInvalidId": "true",
    "StopTransactionOnEVSideDisconnect": "true",
    "StopTxnAlignedData": "",
    "StopTxnSampledData": "",
    "TransactionMessageAttempts": "3",
    "TransactionMessageRetryInterval": "10",
    "UnlockConnectorOnEVSideDisconnect": "false",
    "LocalAuthListEnabled": "false",
    "AuthorizationCacheEnabled": "false",
    "AllowOfflineTxForUnknownId": "false",
    "MinimumStatusDuration": "0",
    "MaxEnergyOnInvalidId": "0",
    "AuthorizationKey": "",
    "SecurityProfile": "1",
}


def now() -> str:
    moment = timeutil.now().astimezone(timezone.utc)
    return moment.strftime("%Y-%m-%dT%H:%M:%S.") + f"{moment.microsecond // 1000:03d}Z"


def seconds_of(text) -> float:
    return datetime.fromisoformat(text).timestamp()


class Charger:
    def __init__(self, port, station_id="OCA1", connectors=1, wrong=()):
        self.port, self.id, self.wrong = port, station_id, set(wrong)
        self.count = connectors
        self.config = {**CHANGEABLE, **READ_ONLY, "NumberOfConnectors": str(connectors)}
        self.status = {n: "Available" for n in range(connectors + 1)}
        self.told: dict = {}
        self.plugged: set[int] = set()
        self.out_of_service: set[int] = set()
        self.authorized: tuple | None = None
        self.tx: dict | None = None
        self.cache: dict = {}
        self.list_version, self.list = 0, {}
        self.reservations: dict = {}
        self.profiles: dict = {}
        self.certificates: list = []
        self.password = b"first-password-123"
        self.energy = 1000
        self.ids = itertools.count(1)
        self.waiting: dict = {}
        self.queue: list = []
        self.ws = None
        self.registered = False
        self.powered = asyncio.Event()
        self.powered.set()
        self.must_boot = True
        self.unlock_fails = self.list_fails = self.lock_fails = False
        self.tasks: set = set()

    # Plumbing

    def spawn(self, coroutine):
        task = asyncio.ensure_future(coroutine)
        self.tasks.add(task)
        task.add_done_callback(self._ended)

    def _ended(self, task):
        self.tasks.discard(task)
        error = None if task.cancelled() else task.exception()
        if error and not isinstance(error, (ConnectionClosed, ConnectionError)):
            print("SIMULATED CHARGER ERROR", repr(error))

    def on(self, key) -> bool:
        return self.config[key] == "true"

    async def run(self):
        for work in (self.send_queue(), self.meter(), self.clock_meter()):
            self.spawn(work)
        while True:
            await self.powered.wait()
            token = base64.b64encode(self.id.encode() + b":" + self.password).decode()
            try:
                async with websockets.connect(
                    f"ws://127.0.0.1:{self.port}/{self.id}",
                    subprotocols=["ocpp1.6"],
                    extra_headers={"Authorization": f"Basic {token}"},
                ) as ws:
                    self.ws = ws
                    self.spawn(self.come_online())
                    async for raw in ws:
                        self.receive(json.loads(raw))
            except (ConnectionClosed, ConnectionError, InvalidStatusCode):
                pass
            self.ws, self.registered = None, False
            for future in self.waiting.values():
                if not future.done():
                    future.set_result(None)
            self.waiting.clear()
            await asyncio.sleep(0.05)

    def stop(self):
        for task in list(self.tasks):
            task.cancel()

    def receive(self, message):
        if message[0] == 2:
            self.spawn(self.handle(*message[1:]))
        elif message[1] in self.waiting:
            self.waiting.pop(message[1]).set_result(message)

    async def ask(self, action, payload):
        """Send a request. None if the connection is lost first."""
        if self.ws is None:
            return None
        unique = str(next(self.ids))
        future = self.waiting[unique] = asyncio.get_running_loop().create_future()
        try:
            await self.ws.send(json.dumps([2, unique, action, payload]))
            answer = await asyncio.wait_for(future, 10)
        except (ConnectionClosed, asyncio.TimeoutError):
            return None
        return answer[2] if answer else None

    async def come_online(self):
        if self.must_boot:
            while True:
                answer = await self.ask(
                    "BootNotification",
                    {
                        "chargePointVendor": "Simulator",
                        "chargePointModel": "OCA",
                        "firmwareVersion": "1.0",
                    },
                )
                if answer is None:
                    return
                if answer["status"] == "Accepted":
                    break
                await asyncio.sleep(answer["interval"])
            self.config["HeartbeatInterval"] = str(answer["interval"])
            self.must_boot = False
            self.told.clear()
        self.registered = True
        self.spawn(self.heartbeat(self.ws))
        for number in self.status:
            await self.tell(number)

    async def heartbeat(self, ws):
        # The interval runs from one Heartbeat to the next, not from the answer.
        sent = time.monotonic()
        while self.ws is ws:
            beat = int(self.config["HeartbeatInterval"])
            beat *= 3 if "slow_heartbeat" in self.wrong else 1
            await asyncio.sleep(max(0, sent + beat - time.monotonic()))
            if self.ws is ws:
                sent = time.monotonic()
                await self.ask("Heartbeat", {})

    async def send_queue(self):
        """Session messages are kept while offline, and sent in order."""
        while True:
            await asyncio.sleep(POLL)
            if not (self.queue and self.registered):
                continue
            action, payload, then = self.queue[0]
            answer = await self.ask(action, payload())
            if answer is not None:
                self.queue.pop(0)
                if then:
                    then(answer)

    def later(self, action, payload, then=None):
        self.queue.append((action, payload, then))

    # Status

    async def set_status(self, number, status, info=None, error="NoError"):
        self.status[number] = status
        await self.tell(number, info, error)

    async def tell(self, number, info=None, error="NoError"):
        status = self.status[number]
        if not self.registered or self.told.get(number) == status:
            return
        self.told[number] = status
        payload = {
            "connectorId": number,
            "errorCode": error,
            "status": status,
            "timestamp": now(),
        }
        if info:
            payload["info"] = info
        await self.ask("StatusNotification", payload)

    def idle(self, number=1) -> str:
        if number in self.out_of_service:
            return "Unavailable"
        if any(r["connector"] in (0, number) for r in self.reservations.values()):
            return "Reserved"
        return "Preparing" if number in self.plugged else "Available"

    # A session

    def known(self, tag):
        """The parent ID of a tag the charger can judge by itself, or None."""
        pre = self.on("LocalPreAuthorize") or self.ws is None
        if pre and self.on("LocalAuthListEnabled") and tag in self.list:
            return self.list[tag]
        if pre and self.on("AuthorizationCacheEnabled") and tag in self.cache:
            return self.cache[tag]
        if self.ws is None and self.on("AllowOfflineTxForUnknownId"):
            return {"status": "Accepted"}
        return None

    async def authorize(self, tag):
        info = self.known(tag)
        if info is None or "always_asks" in self.wrong:
            answer = await self.ask("Authorize", {"idTag": tag})
            info = answer["idTagInfo"] if answer else {"status": "Invalid"}
            if info["status"] == "Accepted":
                self.cache[tag] = info
        return info

    def reserved_for(self, tag, info):
        for number, r in self.reservations.items():
            if r["tag"] == tag or (
                r["parent"] and r["parent"] == info.get("parentIdTag")
            ):
                return number
        return None

    async def accept(self, tag, info):
        self.authorized = (tag, info)
        if 1 in self.plugged:
            await self.start()
            return
        # ConnectionTimeOut runs from Preparing on, not from the CSMS's answer to it.
        self.spawn(self.give_up(self.authorized))
        await self.set_status(1, "Preparing")

    async def give_up(self, authorized):
        await asyncio.sleep(int(self.config["ConnectionTimeOut"]))
        if self.authorized is authorized and self.tx is None:
            self.authorized = None
            await self.set_status(1, self.idle())

    async def start(self):
        tag, info = self.authorized
        self.authorized = None
        tx = self.tx = {"id": None, "tag": tag, "parent": info.get("parentIdTag")}
        payload = {
            "connectorId": 1,
            "idTag": tag,
            "meterStart": self.energy,
            "timestamp": now(),
        }
        reservation = self.reserved_for(tag, info)
        if reservation is not None:
            del self.reservations[reservation]
            if "forgets_reservation" not in self.wrong:
                payload["reservationId"] = reservation

        def answered(answer):
            tx["id"] = answer["transactionId"]
            self.cache[tag] = answer["idTagInfo"]
            if answer["idTagInfo"]["status"] != "Accepted":
                self.spawn(self.refused_after_all())

        self.later("StartTransaction", lambda: payload, answered)
        self.status[1] = "Charging"
        if "no_charging_status" not in self.wrong:
            await self.tell(1)

    async def refused_after_all(self):
        await asyncio.sleep(0.2)
        if self.on("StopTransactionOnInvalidId"):
            await self.stop_session("DeAuthorized")
        else:
            await self.set_status(1, "SuspendedEVSE")

    async def stop_session(self, reason, tag=None, status=None):
        tx, self.tx = self.tx, None
        if tx is None:
            return
        payload = {"meterStop": self.energy, "timestamp": now()}
        if reason != "Local":
            payload["reason"] = "Other" if "wrong_reason" in self.wrong else reason
        if tag:
            payload["idTag"] = tag
        self.later("StopTransaction", lambda: {**payload, "transactionId": tx["id"]})
        await self.set_status(
            1, status or ("Finishing" if 1 in self.plugged else "Available")
        )

    # Meter values

    def samples(self, key, context, at=None):
        """``at``: the time the sample is for (its interval or clock boundary), so
        that a busy test loop doesn't move it. None: now."""
        values = {
            "Energy.Active.Import.Register": (str(self.energy), "Wh"),
            "Current.Import": ("16.0", "A"),
            "Voltage": ("230.0", "V"),
        }
        names = self.config[key].split(",")
        if "missing_measurand" in self.wrong:
            names = names[:1]
        moment = time.time() if at is None else at
        stamp = datetime.fromtimestamp(moment, timezone.utc)
        return {
            "timestamp": stamp.strftime("%Y-%m-%dT%H:%M:%S.")
            + f"{stamp.microsecond // 1000:03d}Z",
            "sampledValue": [
                {
                    "value": values[name][0],
                    "context": context,
                    "format": "Raw",
                    "measurand": name,
                    "unit": values[name][1],
                }
                for name in names
            ],
        }

    def meter_values(self, reading):
        tx = self.tx
        self.energy += 10
        if "loses_values" in self.wrong and self.ws is None:
            return
        self.later(
            "MeterValues",
            lambda: {
                "connectorId": 1,
                "transactionId": tx["id"],
                "meterValue": [reading],
            },
        )

    async def meter(self):
        due = None
        while True:
            await asyncio.sleep(POLL)
            every = int(self.config["MeterValueSampleInterval"])
            if self.tx is None or every <= 0:
                due = None
            elif due is None or due[1] != every:
                due = (time.monotonic() + every, every)
            elif time.monotonic() >= due[0]:
                at = time.time() - (time.monotonic() - due[0])
                due = (due[0] + every, every)
                reading = self.samples("MeterValuesSampledData", "Sample.Periodic", at)
                self.meter_values(reading)

    async def clock_meter(self):
        last = None
        while True:
            await asyncio.sleep(POLL)
            every = int(self.config["ClockAlignedDataInterval"])
            if self.tx is None or every <= 0:
                last = None
                continue
            turn = int(time.time() // every)
            if last is not None and turn != last:
                reading = self.samples(
                    "MeterValuesAlignedData", "Sample.Clock", turn * every
                )
                self.meter_values(reading)
            last = turn

    # Commands from the CSMS

    async def handle(self, unique, action, payload):
        ws = self.ws
        answer, then = getattr(self, f"do_{action}")(payload)
        if isinstance(answer, str):
            await ws.send(json.dumps([4, unique, answer, "", {}]))
        else:
            await ws.send(json.dumps([3, unique, answer]))
        if then:
            await then

    @staticmethod
    def reply(status, then=None):
        return {"status": status}, then

    def do_GetConfiguration(self, p):
        keys = p.get("key") or list(self.config)
        known = [k for k in keys if k in self.config]
        answer = {
            "configurationKey": [
                {"key": k, "readonly": k in READ_ONLY, "value": self.config[k]}
                for k in known
                if not (k == "ResetRetries" and "missing_key" in self.wrong)
            ]
        }
        if len(known) < len(keys):
            answer["unknownKey"] = [k for k in keys if k not in self.config]
        return answer, None

    def do_ChangeConfiguration(self, p):
        key, value = p["key"], p["value"]
        if key not in self.config:
            return self.reply("NotSupported")
        if key in READ_ONLY:
            return self.reply("Rejected")
        if value.startswith("-") and "takes_anything" not in self.wrong:
            return self.reply("Rejected")
        if key == "AuthorizationKey":
            return self.reply("Accepted", self.new_password(bytes.fromhex(value)))
        self.config[key] = value
        return self.reply("Accepted")

    async def new_password(self, password):
        if "keeps_password" not in self.wrong:
            self.password = password
        await self.ws.close()

    def do_RemoteStartTransaction(self, p):
        profile = p.get("chargingProfile")
        wrong = profile and profile["chargingProfilePurpose"] != "TxProfile"
        if p.get("connectorId") == 0 or self.tx or wrong:
            if "starts_twice" not in self.wrong:
                return self.reply("Rejected")
        return self.reply("Accepted", self.remote_start(p["idTag"], profile))

    async def remote_start(self, tag, profile):
        if self.tx:
            return
        info = {"status": "Accepted"}
        if self.on("AuthorizeRemoteTxRequests"):
            info = await self.authorize(tag)
        if info["status"] == "Accepted":
            if profile:
                self.profiles[profile["chargingProfileId"]] = (1, profile)
            await self.accept(tag, info)

    def do_RemoteStopTransaction(self, p):
        if self.tx and self.tx["id"] == p["transactionId"]:
            return self.reply("Accepted", self.stop_session("Remote"))
        return self.reply("Rejected")

    def do_ChangeAvailability(self, p):
        return self.reply("Accepted", self.availability(p["connectorId"], p["type"]))

    async def availability(self, connector, kind):
        numbers = list(self.status) if connector == 0 else [connector]
        for number in numbers:
            if kind == "Inoperative":
                self.out_of_service.add(number)
            else:
                self.out_of_service.discard(number)
            await self.set_status(number, self.idle(number))

    def do_Reset(self, p):
        return self.reply("Accepted", self.reset(p["type"]))

    async def reset(self, kind):
        await self.stop_session(f"{kind}Reset")
        while self.queue:
            await asyncio.sleep(POLL)
        if "forgets_availability" in self.wrong:
            self.out_of_service.clear()
        await self.restart()

    async def restart(self):
        self.must_boot, self.registered = True, False
        self.authorized = None
        for number in self.status:
            self.status[number] = self.idle(number)
        if self.ws:
            await self.ws.close()

    def do_UnlockConnector(self, p):
        if p["connectorId"] not in self.status or "fixed_cable" in self.wrong:
            return self.reply("NotSupported")
        if self.unlock_fails:
            return self.reply("UnlockFailed")
        return self.reply("Unlocked", self.stop_session("UnlockCommand"))

    def do_ClearCache(self, p):
        if "keeps_cache" not in self.wrong:
            self.cache.clear()
        return self.reply("Accepted")

    def do_GetLocalListVersion(self, p):
        if "no_list" in self.wrong:
            return "NotSupported", None
        return {"listVersion": self.list_version if self.list else 0}, None

    def do_SendLocalList(self, p):
        if "no_list" in self.wrong:
            return self.reply("NotSupported")
        if self.list_fails:
            return self.reply("Failed")
        full = p["updateType"] == "Full"
        if not full and p["listVersion"] <= self.list_version:
            return self.reply("VersionMismatch")
        if full:
            self.list = {}
        for entry in p.get("localAuthorizationList", []):
            self.list[entry["idTag"]] = entry["idTagInfo"]
        self.list_version = p["listVersion"]
        return self.reply("Accepted")

    def do_ReserveNow(self, p):
        number = p["connectorId"]
        if "no_reservation" in self.wrong:
            return self.reply("Rejected")
        status = self.status[number or 1] if number else self.status[0]
        if number == 0 and status == "Available":
            status = self.status[1]
        if status == "Faulted":
            return self.reply("Faulted")
        if status == "Unavailable":
            return self.reply("Unavailable")
        if status != "Available":
            return self.reply("Occupied")
        self.reservations[p["reservationId"]] = {
            "connector": number,
            "tag": p["idTag"],
            "parent": p.get("parentIdTag"),
        }
        until = seconds_of(p["expiryDate"])
        return self.reply("Accepted", self.reserved(p["reservationId"], until))

    async def reserved(self, reservation, until):
        await self.set_status(1, "Reserved")
        self.spawn(self.expire(reservation, until))

    async def expire(self, reservation, until):
        await asyncio.sleep(max(0, until - time.time()))
        if self.reservations.pop(reservation, None) and self.status[1] == "Reserved":
            await self.set_status(1, self.idle())

    def do_CancelReservation(self, p):
        if self.reservations.pop(p["reservationId"], None) is None:
            return self.reply("Rejected")
        return self.reply("Accepted", self.set_status(1, self.idle()))

    def do_TriggerMessage(self, p):
        if p.get("connectorId", 0) > self.count:
            return self.reply("Rejected")
        return self.reply("Accepted", self.triggered(p["requestedMessage"]))

    async def triggered(self, name):
        if name == "MeterValues":
            reading = self.samples("MeterValuesSampledData", "Trigger")
            await self.ask(name, {"connectorId": 1, "meterValue": [reading]})
        elif name == "StatusNotification":
            self.told.pop(1, None)
            await self.tell(1)
        elif name == "Heartbeat":
            await self.ask(name, {})
        else:
            await self.ask(name, {"status": "Idle"})

    def do_SetChargingProfile(self, p):
        profile = p["csChargingProfiles"]
        if profile["chargingProfilePurpose"] == "TxProfile":
            if not self.tx or profile.get("transactionId") != self.tx["id"]:
                return self.reply("Rejected")
        self.profiles[profile["chargingProfileId"]] = (p["connectorId"], profile)
        return self.reply("Accepted")

    def do_ClearChargingProfile(self, p):
        def matches(number, profile):
            return (
                p.get("id") in (None, number)
                and p.get("chargingProfilePurpose")
                in (None, profile["chargingProfilePurpose"])
                and p.get("stackLevel") in (None, profile["stackLevel"])
            )

        gone = [n for n, (_, profile) in self.profiles.items() if matches(n, profile)]
        for number in gone:
            del self.profiles[number]
        return self.reply("Accepted" if gone else "Unknown")

    def limit_at(self, moment, purpose):
        best = None
        for _, profile in self.profiles.values():
            if profile["chargingProfilePurpose"] != purpose:
                continue
            schedule = profile["chargingSchedule"]
            passed = moment - seconds_of(schedule["startSchedule"])
            if not 0 <= passed < schedule["duration"]:
                continue
            period = [
                s
                for s in schedule["chargingSchedulePeriod"]
                if s["startPeriod"] <= passed
            ][-1]
            level = profile["stackLevel"]
            if "ignores_levels" in self.wrong:
                level = -level
            if best is None or level > best[0]:
                best = (level, period["limit"])
        return best[1] if best else None

    def do_GetCompositeSchedule(self, p):
        begin = int(time.time())
        unit = p["chargingRateUnit"]
        periods = []
        for second in range(p["duration"]):
            moment = begin + second
            own = self.limit_at(moment, "TxProfile") if self.tx else None
            if own is None:
                own = self.limit_at(moment, "TxDefaultProfile")
            limits = [own, self.limit_at(moment, "ChargePointMaxProfile")]
            limits = [x for x in limits if x is not None]
            limit = min(limits) if limits else (32 if unit == "A" else 22000)
            if not periods or periods[-1]["limit"] != limit:
                periods.append({"startPeriod": second, "limit": limit})
        start = datetime.fromtimestamp(begin, timezone.utc)
        stamp = start.strftime("%Y-%m-%dT%H:%M:%SZ")
        return {
            "status": "Accepted",
            "connectorId": p["connectorId"],
            "scheduleStart": stamp,
            "chargingSchedule": {
                "duration": p["duration"],
                "chargingRateUnit": unit,
                "startSchedule": stamp,
                "chargingSchedulePeriod": periods,
            },
        }, None

    async def report(self, action, *statuses, **extra):
        for status in statuses:
            await self.ask(action, {"status": status, **extra})

    def do_GetDiagnostics(self, p):
        end = "UploadFailed" if "failed" in p["location"] else "Uploaded"
        work = self.report("DiagnosticsStatusNotification", "Uploading", end)
        return {"fileName": "diagnostics.zip"}, work

    def do_GetLog(self, p):
        request = p["requestId"]
        statuses = ("Uploading", "Uploaded")
        work = self.report("LogStatusNotification", *statuses, requestId=request)
        return self.reply("Accepted", work)

    def do_UpdateFirmware(self, p):
        return {}, self.update(p["location"])

    async def update(self, location):
        action = "FirmwareStatusNotification"
        if "does_not_exist" in location:
            await self.report(action, "Downloading", "DownloadFailed")
        elif "bad" in location:
            steps = ("Downloading", "Downloaded", "Installing", "InstallationFailed")
            await self.report(action, *steps)
        else:
            await self.report(action, "Downloading", "Downloaded", "Installing")
            await self.installed(action)

    async def installed(self, action, **extra):
        await self.restart()
        while not self.registered:
            await asyncio.sleep(POLL)
        await self.report(action, "Installed", **extra)

    def do_SignedUpdateFirmware(self, p):
        return self.reply("Accepted", self.signed_update(p))

    async def signed_update(self, p):
        action, extra = "SignedFirmwareStatusNotification", {
            "requestId": p["requestId"]
        }
        await self.report(action, "Downloading", "Downloaded", **extra)
        if p["firmware"]["signature"] == "wrong":
            await self.report(action, "InvalidSignature", **extra)
            payload = {"type": "InvalidFirmwareSignature", "timestamp": now()}
            await self.ask("SecurityEventNotification", payload)
            return
        await self.report(action, "SignatureVerified", "Installing", **extra)
        await self.installed(action, **extra)

    def do_InstallCertificate(self, p):
        self.certificates.append((p["certificateType"], p["certificate"]))
        return self.reply("Accepted")

    def hash_data(self):
        for kind, pem in self.certificates:
            root = next(r for r in TEST_ROOTS.values() if r["pem"] == pem)
            yield kind, {
                "hashAlgorithm": "SHA256",
                **root["hashes"]["SHA256"],
                "serialNumber": root["serialNumber"].upper(),
            }

    def do_GetInstalledCertificateIds(self, p):
        found = [
            data for kind, data in self.hash_data() if kind == p["certificateType"]
        ]
        if not found:
            return self.reply("NotFound")
        return {"status": "Accepted", "certificateHashData": found}, None

    def do_DeleteCertificate(self, p):
        wanted = p["certificateHashData"]
        for index, (_, data) in enumerate(list(self.hash_data())):
            if data["issuerKeyHash"] == wanted["issuerKeyHash"]:
                if "keeps_certificate" not in self.wrong:
                    del self.certificates[index]
                return self.reply("Accepted")
        return self.reply("NotFound")

    def do_DataTransfer(self, p):
        return self.reply("UnknownVendorId")

    # What a person does at the charger

    async def tap(self, tag):
        if self.tx:
            if tag == self.tx["tag"]:
                await self.stop_session("Local", tag)
            elif "any_card_stops" in self.wrong:
                await self.stop_session("Local", tag)
            elif self.tx["parent"]:
                info = await self.authorize(tag)
                if info.get("parentIdTag") == self.tx["parent"]:
                    await self.stop_session("Local", tag)
            return
        if self.reservations:
            reserved = next(iter(self.reservations.values()))
            if reserved["tag"] != tag and not reserved["parent"]:
                return
        info = await self.authorize(tag)
        if info["status"] == "Accepted" or "starts_refused" in self.wrong:
            await self.accept(tag, info)

    async def plug(self, number=1):
        self.plugged.add(number)
        if number == 1 and self.lock_fails:
            await self.set_status(1, "Faulted", error="ConnectorLockFailure")
        elif number == 1 and self.authorized:
            await self.start()
        else:
            await self.set_status(number, "Preparing")

    async def unplug(self):
        await self.stop_session("EVDisconnected")
        self.plugged.clear()
        self.lock_fails = False
        for number in range(1, self.count + 1):
            await self.set_status(number, self.idle(number))

    async def unplug_at_car(self):
        if self.on("StopTransactionOnEVSideDisconnect"):
            await self.stop_session("EVDisconnected")
        else:
            await self.set_status(1, "SuspendedEV", info="EV side disconnected")

    async def power_off(self, backup=False):
        if backup:
            await self.stop_session("PowerLoss")
            while self.queue:
                await asyncio.sleep(POLL)
        self.powered.clear()
        if self.ws:
            await self.ws.close()
        while self.ws:
            await asyncio.sleep(POLL)
        if self.tx:
            await self.stop_session("PowerLoss")
        await self.restart()

    async def power_on(self):
        self.powered.set()

    async def fault(self, numbers=(1,)):
        for number in numbers:
            await self.set_status(number, "Faulted", error="InternalError")

    async def clear_fault(self):
        for number in self.status:
            if self.status[number] == "Faulted":
                await self.set_status(number, self.idle(number))


class Tester:
    """Does what the tests ask for."""

    __test__ = False  # not a pytest class

    def __init__(self, runner, charger, tag1, tag2, refuse=()):
        self.runner, self.charger = runner, charger
        self.tag1, self.tag2, self.refuse = tag1, tag2, refuse
        self.asked: list[str] = []

    async def run(self):
        seen = None
        while True:
            await asyncio.sleep(0.02)
            context = self.runner._context
            prompt = context.prompt if context else None
            if not prompt or prompt["id"] == seen:
                continue
            seen = prompt["id"]
            self.asked.append(prompt["action"])
            if prompt["action"] in self.refuse:
                self.runner.answer(seen, "skip")
                continue
            await self.act(prompt["action"], prompt["text"])
            self.runner.answer(seen, "done")

    async def act(self, action, text):
        c = self.charger
        number = re.search(r"connector (\d+)", text)
        if action == "plug":
            await c.plug(int(number.group(1)) if number else 1)
        elif action == "lock_failure":
            c.lock_fails = True
            await c.plug()
        elif action == "unlock_failure":
            c.unlock_fails = True
        elif action == "list_failure":
            c.list_fails = True
        elif action in ("tap1", "tap_any", "fault_start"):
            if c.status[1] != "Faulted":
                await c.tap(self.tag1)
        elif action == "tap2":
            await c.tap(self.tag2)
        elif action == "power_cycle":
            await c.power_off()
            await c.power_on()
        elif action == "offline_start":
            await c.tap(self.tag1)
            await c.plug()
            await asyncio.sleep(0.3)
        elif action == "offline_stop":
            await c.tap(self.tag1)
        elif action == "offline_session":
            await c.tap(self.tag1)
            await c.plug()
            await asyncio.sleep(0.3)
            await c.tap(self.tag1)
            await c.unplug()
        else:
            await {
                "unplug": c.unplug,
                "unplug_ev": c.unplug_at_car,
                "power_off": lambda: c.power_off(backup=True),
                "power_on": c.power_on,
                "fault": c.fault,
                "fault_all": lambda: c.fault(tuple(c.status)),
                "fault_clear": c.clear_fault,
            }[action]()
