"""The charge point test cases of "Test case document OCTT for OCPP 1.6" (2026-02).

Each function follows the numbered scenario and the tool validations of its case. The
certification column and the conditions are from Appendix C of "OCPP 1.6 Test Procedure
& Test Plans" V2.4.1: M mandatory, C conditional, O optional, and "-" for a case the
document describes but certification doesn't list.
"""

from __future__ import annotations

import json
import random
import secrets
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Callable

from rootline_common import timeutil

from csms.oca.engine import Context, Failed, Inconclusive, iso, parse_time

TEST_ROOTS = json.loads(
    (Path(__file__).parent / "test_roots.json").read_text(encoding="utf-8")
)
NEEDS = ("car", "card", "power", "fault", "firmware", "certificate", "setup")
UNKNOWN_ID = 2_000_000_000  # a transaction or reservation ID nobody has given out
NEEDS_TLS = "Needs a secure connection (wss://), and this CSMS only offers ws://"

TEST_CASES: list["TestCase"] = []


@dataclass
class TestCase:
    __test__ = False  # not a pytest class

    id: str
    name: str
    group: str
    certification: str
    purpose: str
    run: Callable
    needs: tuple
    when: tuple
    config: Callable | None
    values: tuple
    start: str
    blocked: str

    def order(self) -> tuple:
        """Cases that need no one first, then the ones that share a plugged-in car."""
        effort = {"car": 1, "card": 3, "setup": 0, "certificate": 0, "firmware": 6}
        most = max([{**effort, "power": 4, "fault": 5}[n] for n in self.needs] or [0])
        unplugged = self.start == "unplugged"
        return most + (most == 1 and unplugged), TEST_CASES.index(self)

    def describe(self, features: dict, config: dict, values: dict) -> dict:
        return {
            "id": self.id,
            "name": self.name,
            "group": self.group,
            "certification": self.certification,
            "purpose": self.purpose,
            "needs": list(self.needs),
            "skip": self._skip(features, config),
            "setup": self._setup(values),
            "blocked": self.blocked,
        }

    def _skip(self, features, config) -> str:
        """Why the case doesn't apply to this charge point, or nothing."""
        for names, wanted, why in self.when:
            if any(features[name] for name in names.split("|")) != wanted:
                return why
        return (self.config(config) if self.config and config else None) or ""

    def _setup(self, values) -> str:
        missing = [label for name, label in self.values if not values.get(name)]
        return f"Set first: {', '.join(missing)}" if missing else ""


# Conditions: (feature, value it must have, why the case is left out otherwise)
LOCAL_START = ("local_start", True, "No local start")
LOCAL_STOP = ("local_stop", True, "No local stop")
NO_LOCAL_START = ("local_start", False, "For chargers without local start")
READER = ("reader", True, "Authorising needs the car plugged in")
NO_CABLE_LOCK = ("cable_lock", False, "The car can't be plugged in first")
CACHE = ("cache", True, "No authorization cache")
FIXED = ("fixed_cable", True, "For chargers with a fixed cable")
LOOSE = ("fixed_cable", False, "The cable is fixed")
SOCKET_LOCK = ("socket_lock", True, "No automatic socket lock")
LIST = ("local_list", True, "No local authorization list")
NO_LIST = ("local_list", False, "The local list is supported")
RESERVE = ("reservation", True, "No reservations")
NO_RESERVE = ("reservation", False, "Reservations are supported")
RESERVE_ALL = ("reserve_zero", True, "Can't reserve the whole charger")
TRIGGER = ("trigger", True, "No remote trigger")
SMART = ("smart_charging", True, "No smart charging")
FIRMWARE = ("firmware", True, "No firmware management")
SECURITY = ("security", True, "No security extension")
BEFORE_DOWN = ("stops_before_power_off", True, "Reports the stop after the power cut")
AFTER_DOWN = ("stops_before_power_off", False, "Reports the stop before power off")
OFFLINE = (
    "local_list|unknown_offline|cache",
    True,
    "No local list, cache or unknown tags, so nothing can start offline",
)
# Values the tester has to give first: (name, what to call it)
CARD1 = ("tag1", "ID of card 1")
CARD2 = ("tag2", "ID of card 2")
UPLOAD = ("upload_url", "upload address")
FIRMWARE_URL = ("firmware_url", "firmware address")
PASSWORD = ("password", "Basic auth password")


def _fixed_at(**keys):
    """Not applicable when a key is read-only with the value the case can't use."""

    def check(config):
        for key, value in keys.items():
            item = config.get(key) or {}
            if item.get("readonly") and str(item.get("value")).lower() == value:
                return f"{key} is fixed at {value}"
        return None

    return check


REMOTE_AUTH = _fixed_at(AuthorizeRemoteTxRequests="false")


def case(
    case_id,
    name,
    group,
    certification,
    purpose,
    needs=(),
    when=(),
    config=None,
    values=(),
    start="any",
    blocked="",
):
    def add(run):
        TEST_CASES.append(
            TestCase(
                case_id,
                name,
                group,
                certification,
                purpose,
                run,
                tuple(needs),
                tuple(when),
                config,
                tuple(values),
                start,
                blocked,
            )
        )
        return run

    return add


# 2.1 Cold boot


async def _heartbeats(c: Context, interval: float) -> None:
    first = await c.expect("Heartbeat", timeout=interval + c.deviation + 10)
    second = await c.expect("Heartbeat", timeout=interval + c.deviation + 10)
    gap = second.at - first.at
    c.check(
        abs(gap - interval) <= c.deviation,
        f"Heartbeats are {gap:.1f} s apart, as set ({interval} s)",
        f"Heartbeats are {gap:.1f} s apart, expected {interval} s",
    )


async def _second_boot(c: Context, first, interval: float) -> None:
    second = await c.expect("BootNotification", timeout=interval * 2 + 30)
    gap = second.at - first.at
    c.check(
        abs(gap - interval) <= c.deviation,
        f"It booted again after {gap:.1f} s, as told ({interval} s)",
        f"It booted again after {gap:.1f} s, and was told {interval} s",
    )


POWER_CYCLE = ("Switch the charger's power off and on again", "power_cycle")


@case(
    "TC_001_CS",
    "Cold boot",
    "Cold boot",
    "M",
    "After a power cycle it registers, accepts being refused once, reports every "
    "connector and sends heartbeats at the interval it was given.",
    needs=["power"],
    start="unplugged",
)
async def cold_boot(c: Context):
    retry, beat = min(c.v["heartbeat"], 20), c.v["heartbeat"]
    await c.keep_config("HeartbeatInterval")  # the boot answer changes it
    c.overrides.boot = [
        {"status": "Rejected", "interval": retry},
        {"status": "Accepted", "interval": beat},
    ]
    c.start_here()
    first = await c.expect(
        "BootNotification", ask=POWER_CYCLE, timeout=c.v["reboot_timeout"]
    )
    c.info(f"Answered Rejected, try again after {retry} s")
    await _second_boot(c, first, retry)
    await c.expect_all(c.every_connector("Available", "Available"))
    await _heartbeats(c, beat)


@case(
    "TC_002_CS",
    "Cold boot, pending",
    "Cold boot",
    "M",
    "While its registration is pending it still gives and takes configuration, and it "
    "registers again after the interval it was given.",
    needs=["power"],
    start="unplugged",
)
async def cold_boot_pending(c: Context):
    retry, beat = max(15, c.v["heartbeat"]), c.v["heartbeat"]
    await c.keep_config("HeartbeatInterval")  # the boot answer changes it
    await c.keep_config("MeterValueSampleInterval")
    c.overrides.boot = [
        {"status": "Pending", "interval": retry},
        {"status": "Accepted", "interval": beat},
    ]
    c.start_here()
    first = await c.expect(
        "BootNotification", ask=POWER_CYCLE, timeout=c.v["reboot_timeout"]
    )
    await c.answered(first)
    c.info(f"Answered Pending, try again after {retry} s")
    await c.call("GetConfiguration", {})
    await c.call(
        "ChangeConfiguration",
        {"key": "MeterValueSampleInterval", "value": str(c.v["meter_interval"])},
        "Accepted",
    )
    await _second_boot(c, first, retry)
    await c.expect_all(c.every_connector("Available", "Available"))
    await _heartbeats(c, beat)


# 2.2 Start a session


def _plug(c: Context) -> tuple[str, str]:
    return f"Plug in the car (connector {c.connector})", "plug"


@case(
    "TC_003_CS",
    "Start at the charger, car first",
    "Start a session",
    "C",
    "A session starts when the car is plugged in first and the card follows.",
    needs=["car", "card"],
    when=[LOCAL_START, LOCAL_STOP, NO_CABLE_LOCK],
    values=[CARD1],
    start="unplugged",
)
async def plug_in_first(c: Context):
    await c.expect_status("Preparing", ask=_plug(c))
    await c.authorized()
    await c.expect_start(c.tag1, plugged=True)


@case(
    "TC_004_1_CS",
    "Start at the charger, card first",
    "Start a session",
    "C",
    "A session starts when the card is presented first and the car is plugged in "
    "after.",
    needs=["car", "card"],
    when=[LOCAL_START, LOCAL_STOP, READER],
    values=[CARD1],
    start="unplugged",
)
async def card_first(c: Context):
    await c.set_config("MeterValueSampleInterval", c.v["meter_interval"])
    c.start_here()
    await c.authorized()
    await c.expect_start(c.tag1, plugged=False)


async def _available_after_timeout(c: Context, since: float) -> None:
    wait = c.v["connection_timeout"]
    message = await c.expect_status("Available", timeout=wait * 2 + 30)
    took = message.at - since
    c.check(
        abs(took - wait) <= c.deviation,
        f"Available again after {took:.1f} s, as set ({wait} s)",
        f"Available again after {took:.1f} s, expected {wait} s",
    )


@case(
    "TC_004_2_CS",
    "Card first, but no car comes",
    "Start a session",
    "C",
    "The connector is available again after ConnectionTimeOut when nobody plugs in.",
    needs=["card"],
    when=[LOCAL_START, READER],
    values=[CARD1],
    start="unplugged",
)
async def card_first_timeout(c: Context):
    await c.set_config("ConnectionTimeOut", c.v["connection_timeout"])
    c.start_here()
    await c.authorized()
    c.info("Don't plug in the car")
    await _available_after_timeout(c, c.inbox[-1].at)


# 2.3 Stop a session


def _card(c: Context, number: int, why: str = "") -> tuple[str, str]:
    tag = c.tag1 if number == 1 else c.tag2
    return f"Tap card {number} ({tag}) on the charger{why}", f"tap{number}"


@case(
    "TC_068_CS",
    "Stop with the card that started it",
    "Stop a session",
    "C",
    "Only the card that started the session can stop it.",
    needs=["car", "card"],
    when=[LOCAL_START, LOCAL_STOP],
    values=[CARD1, CARD2],
)
async def stop_same_card(c: Context):
    await c.charging()
    c.start_here()
    await c.confirm(*_card(c, 2, ". The session must go on"))
    await c.absent("StopTransaction", c.v["transaction_duration"])
    if c.find("Authorize"):
        c.warn("It asked to authorise card 2: fine if one reader serves more sockets")
    c.start_here()
    stop = await c.expect("StopTransaction", ask=_card(c, 1))
    c.equal("StopTransaction idTag", stop.payload.get("idTag"), c.tag1)
    await c.expect_status("Finishing")


def _same_parent(c: Context) -> None:
    info = {"status": "Accepted", "parent_id_tag": c.v["parent_tag"]}
    c.overrides.tags[c.tag1] = c.overrides.tags[c.tag2] = info


@case(
    "TC_069_CS",
    "Stop with a card of the same group",
    "Stop a session",
    "C",
    "A card with the same parent ID as the one that started the session can stop it.",
    needs=["car", "card"],
    when=[LOCAL_START, LOCAL_STOP],
    values=[CARD1, CARD2],
)
async def stop_parent(c: Context):
    _same_parent(c)
    await c.charging()
    c.start_here()
    message = await c.expect("Authorize", ask=_card(c, 2))
    c.equal("Authorize idTag", message.payload.get("idTag"), c.tag2)
    stop = await c.expect("StopTransaction")
    c.equal("StopTransaction idTag", stop.payload.get("idTag"), c.tag2)
    await c.expect_status("Finishing")


async def _disconnect_config(c: Context, stop: bool, unlock: bool) -> None:
    await c.set_config("MinimumStatusDuration", 0, optional=True)
    await c.set_config("StopTransactionOnEVSideDisconnect", stop)
    await c.set_config("UnlockConnectorOnEVSideDisconnect", unlock)


EV_SIDE = ("Unplug the cable at the car's side, not at the charger", "unplug_ev")
CHARGER_SIDE = ("Now unplug the cable from the charger too", "unplug")


@case(
    "TC_005_1_CS",
    "Car unplugged: stop and unlock",
    "Stop a session",
    "C",
    "Unplugging at the car ends the session and frees the cable when it is set to.",
    needs=["car"],
    when=[LOOSE, SOCKET_LOCK],
    config=_fixed_at(
        StopTransactionOnEVSideDisconnect="false",
        UnlockConnectorOnEVSideDisconnect="false",
    ),
)
async def ev_disconnect_unlock(c: Context):
    await _disconnect_config(c, True, True)
    await c.charging()
    c.start_here()
    stop = await c.expect("StopTransaction", ask=EV_SIDE)
    c.equal("StopTransaction reason", stop.payload.get("reason"), "EVDisconnected")
    await c.expect_status("Finishing")
    await c.expect_status("Available", ask=CHARGER_SIDE)


@case(
    "TC_005_2_CS",
    "Car unplugged: stop, stay locked",
    "Stop a session",
    "C",
    "Unplugging at the car ends the session, and the cable stays locked until the CSMS "
    "unlocks it.",
    needs=["car"],
    config=_fixed_at(
        StopTransactionOnEVSideDisconnect="false",
        UnlockConnectorOnEVSideDisconnect="true",
    ),
)
async def ev_disconnect_locked(c: Context):
    await _disconnect_config(c, True, False)
    await c.charging()
    c.start_here()
    stop = await c.expect("StopTransaction", ask=EV_SIDE)
    c.equal("StopTransaction reason", stop.payload.get("reason"), "EVDisconnected")
    await c.expect_status(("Finishing", "Available"))
    await c.call(
        "UnlockConnector",
        {"connectorId": c.connector},
        ("Unlocked", "NotSupported"),
    )
    if not c.features["fixed_cable"]:
        await c.expect_status("Available", ask=CHARGER_SIDE)


@case(
    "TC_005_3_CS",
    "Car unplugged: session goes on",
    "Stop a session",
    "C",
    "The session stays open when the car is unplugged and it is set not to stop.",
    needs=["car"],
    config=_fixed_at(
        StopTransactionOnEVSideDisconnect="true",
        UnlockConnectorOnEVSideDisconnect="true",
    ),
)
async def ev_disconnect_continue(c: Context):
    await _disconnect_config(c, False, False)
    await c.charging()
    c.start_here()
    message = await c.expect_status(("SuspendedEV", "SuspendedEVSE"), ask=EV_SIDE)
    info = message.payload.get("info")
    c.equal("StatusNotification info", info, "EV side disconnected")
    fixed = c.features["fixed_cable"]
    await c.remote_stop(("Finishing", "Available") if fixed else "Finishing")


# 2.4 Authorization cache


async def _cache_config(c: Context, remote: bool = False) -> None:
    await c.set_config("AuthorizationCacheEnabled", True)
    await c.set_config("LocalPreAuthorize", True)
    if remote:
        await c.set_config("AuthorizeRemoteTxRequests", True)


@case(
    "TC_007_1_CS",
    "Start with a cached card",
    "Authorization cache",
    "C",
    "A card it already knows starts a session without asking the CSMS first.",
    needs=["car", "card"],
    when=[CACHE, LOCAL_START],
    values=[CARD1],
    start="unplugged",
)
async def cached_local(c: Context):
    await _cache_config(c)
    await c.cached(c.tag1)
    c.start_here()
    await c.expect_status("Preparing", ask=_card(c, 1))
    await c.expect_start(c.tag1, plugged=False)
    _no_authorize(c)


def _no_authorize(c: Context) -> None:
    c.check(
        c.find("Authorize") is None,
        "It didn't ask the CSMS: the card was already known",
        "It sent Authorize.req, although the card was already known",
    )


@case(
    "TC_007_2_CS",
    "Remote start with a cached tag",
    "Authorization cache",
    "C",
    "A tag it already knows starts a remote session without asking the CSMS first.",
    needs=["car"],
    when=[CACHE, NO_LOCAL_START],
    config=REMOTE_AUTH,
    start="unplugged",
)
async def cached_remote(c: Context):
    await _cache_config(c, remote=True)
    await c.cached(c.tag1)
    await c.charging(authorize="forbidden")


@case(
    "TC_061_1_CS",
    "Clear the cache, with a card",
    "Authorization cache",
    "C",
    "After the cache is cleared it asks the CSMS about a card it knew before.",
    needs=["card"],
    when=[CACHE, LOCAL_START],
    values=[CARD1],
    start="unplugged",
)
async def clear_cache_local(c: Context):
    await _cache_config(c)
    await c.set_config("ConnectionTimeOut", c.v["connection_timeout"])
    c.start_here()
    await c.authorized()
    await c.expect_status("Available", timeout=c.v["connection_timeout"] * 2 + 30)
    await c.call("ClearCache", {}, "Accepted")
    message = await c.expect("Authorize", ask=_card(c, 1, " again"))
    c.equal("Authorize idTag", message.payload.get("idTag"), c.tag1)
    c.info("Waiting until the connector is available again")
    timeout = c.v["connection_timeout"] * 2 + 30
    await c.expect_status("Available", timeout=timeout, optional=True)


@case(
    "TC_061_2_CS",
    "Clear the cache, remotely",
    "Authorization cache",
    "C",
    "After the cache is cleared it asks the CSMS about a tag it knew before.",
    needs=["car"],
    when=[CACHE, NO_LOCAL_START],
    config=REMOTE_AUTH,
    start="unplugged",
)
async def clear_cache_remote(c: Context):
    await _cache_config(c, remote=True)
    await c.cached(c.tag1)
    await c.call("ClearCache", {}, "Accepted")
    await c.charging()


# 2.5 Remote start and stop


@case(
    "TC_010_CS",
    "Remote start, car first",
    "Remote start and stop",
    "C",
    "A remote start works with the car already plugged in.",
    needs=["car"],
    when=[NO_CABLE_LOCK],
    start="unplugged",
)
async def remote_start_plugged(c: Context):
    asks_first = await c.is_true("AuthorizeRemoteTxRequests")
    c.start_here()
    await c.expect_status("Preparing", ask=_plug(c))
    await c.call(
        "RemoteStartTransaction",
        {"connectorId": c.connector, "idTag": c.tag1},
        "Accepted",
    )
    if asks_first:
        message = await c.expect("Authorize")
        c.equal("Authorize idTag", message.payload.get("idTag"), c.tag1)
    await c.expect_start(c.tag1, plugged=True)


@case(
    "TC_011_1_CS",
    "Remote start, then the car",
    "Remote start and stop",
    "M",
    "A remote start waits for the car and then starts the session.",
    needs=["car"],
    start="unplugged",
)
async def remote_start_first(c: Context):
    await c.charging()


@case(
    "TC_011_2_CS",
    "Remote start, but no car comes",
    "Remote start and stop",
    "M",
    "The connector is available again after ConnectionTimeOut when nobody plugs in.",
    start="unplugged",
)
async def remote_start_timeout(c: Context):
    await c.set_config("ConnectionTimeOut", c.v["connection_timeout"])
    asks_first = await c.is_true("AuthorizeRemoteTxRequests")
    await c.call(
        "RemoteStartTransaction",
        {"connectorId": c.connector, "idTag": c.tag1},
        "Accepted",
    )
    if asks_first:
        await c.expect("Authorize")
    message = await c.expect_status("Preparing")
    await _available_after_timeout(c, message.at)


@case(
    "TC_012_CS",
    "Remote stop",
    "Remote start and stop",
    "M",
    "A remote stop ends the session, with Remote as the reason.",
    needs=["car"],
)
async def remote_stop(c: Context):
    await c.charging()
    await c.remote_stop()


# 2.6 Reset


async def _reset_idle(c: Context, kind: str) -> None:
    await c.unavailable(c.connector)
    await c.call("Reset", {"type": kind}, "Accepted")
    hard = kind == "Hard"
    boot = await c.expect(
        "BootNotification", timeout=c.v["reboot_timeout"], optional=not hard
    )
    if boot:
        await c.expect_all(c.every_connector("Unavailable", "Available"))
    else:
        c.info("No BootNotification, which is allowed after a soft reset")
    await c.available(c.connector)


@case(
    "TC_013_CS",
    "Hard reset, idle",
    "Reset",
    "M",
    "It restarts when told to, and a connector out of service stays so.",
    start="unplugged",
)
async def hard_reset(c: Context):
    await _reset_idle(c, "Hard")


@case(
    "TC_014_CS",
    "Soft reset, idle",
    "Reset",
    "M",
    "It restarts when told to, and a connector out of service stays so.",
    start="unplugged",
)
async def soft_reset(c: Context):
    await _reset_idle(c, "Soft")


@case(
    "TC_015_CS",
    "Hard reset during a session",
    "Reset",
    "M",
    "A hard reset ends the session with HardReset as the reason, before or after the "
    "restart.",
    needs=["car"],
)
async def hard_reset_charging(c: Context):
    await c.charging()
    await c.call("Reset", {"type": "Hard"}, "Accepted")
    boot = await c.expect("BootNotification", timeout=c.v["reboot_timeout"])
    stop = await c.expect("StopTransaction", timeout=c.v["message_timeout"] * 2)
    c.equal("StopTransaction reason", stop.payload.get("reason"), "HardReset")
    c.start_after(boot)
    await c.expect_all(c.every_connector(("Finishing", "Preparing"), "Available"))


@case(
    "TC_016_CS",
    "Soft reset during a session",
    "Reset",
    "M",
    "A soft reset ends the session with SoftReset as the reason, and then restarts.",
    needs=["car"],
)
async def soft_reset_charging(c: Context):
    await c.charging()
    await c.call("Reset", {"type": "Soft"}, "Accepted")
    stop = await c.expect("StopTransaction")
    c.equal("StopTransaction reason", stop.payload.get("reason"), "SoftReset")
    await c.expect_status("Finishing")
    boot = await c.expect(
        "BootNotification", timeout=c.v["reboot_timeout"], optional=True
    )
    if boot:
        await c.expect_all(c.every_connector(("Finishing", "Preparing"), "Available"))
    else:
        c.info("No BootNotification, which is allowed after a soft reset")


# 2.7 Unlock


async def _unlock(c: Context, want: str, connector: int | None = None) -> None:
    number = c.connector if connector is None else connector
    await c.call("UnlockConnector", {"connectorId": number}, want)


@case(
    "TC_017_1_CS",
    "Unlock, idle",
    "Unlock",
    "C",
    "It unlocks the socket when told to.",
    when=[LOOSE, SOCKET_LOCK],
)
async def unlock_idle(c: Context):
    await _unlock(c, "Unlocked")


@case(
    "TC_017_2_CS",
    "Unlock a fixed cable, idle",
    "Unlock",
    "C",
    "It says that a fixed cable can't be unlocked.",
    when=[FIXED, ("socket_lock", False, "The socket locks the plug")],
)
async def unlock_fixed_idle(c: Context):
    await _unlock(c, "NotSupported")


@case(
    "TC_018_1_CS",
    "Unlock during a session",
    "Unlock",
    "C",
    "Unlocking ends the session, with UnlockCommand as the reason.",
    needs=["car"],
    when=[LOOSE, SOCKET_LOCK],
)
async def unlock_charging(c: Context):
    await c.charging()
    await _unlock(c, "Unlocked")
    stop = await c.expect("StopTransaction")
    c.equal("StopTransaction reason", stop.payload.get("reason"), "UnlockCommand")
    await c.expect_status("Finishing")
    await c.unplug()


@case(
    "TC_018_2_CS",
    "Unlock a fixed cable during a session",
    "Unlock",
    "C",
    "It says that a fixed cable can't be unlocked.",
    needs=["car"],
    when=[FIXED, ("socket_lock", False, "The socket locks the plug")],
)
async def unlock_fixed_charging(c: Context):
    await c.charging()
    await _unlock(c, "NotSupported")


# 2.8 Configuration

PROFILES = {
    "Core",
    "FirmwareManagement",
    "LocalAuthListManagement",
    "Reservation",
    "SmartCharging",
    "RemoteTrigger",
}
# Required keys per profile: True is read-only, False is changeable, None is either.
REQUIRED_KEYS = {
    "Core": {
        "AuthorizeRemoteTxRequests": None,
        "ClockAlignedDataInterval": False,
        "ConnectionTimeOut": False,
        "ConnectorPhaseRotation": False,
        "GetConfigurationMaxKeys": True,
        "HeartbeatInterval": False,
        "LocalAuthorizeOffline": False,
        "LocalPreAuthorize": False,
        "MeterValuesAlignedData": False,
        "MeterValuesSampledData": False,
        "MeterValueSampleInterval": False,
        "NumberOfConnectors": True,
        "ResetRetries": False,
        "StopTransactionOnInvalidId": False,
        "StopTxnAlignedData": False,
        "StopTxnSampledData": False,
        "SupportedFeatureProfiles": True,
        "TransactionMessageAttempts": False,
        "TransactionMessageRetryInterval": False,
        "UnlockConnectorOnEVSideDisconnect": None,
    },
    "LocalAuthListManagement": {
        "LocalAuthListEnabled": False,
        "LocalAuthListMaxLength": True,
        "SendLocalListMaxLength": True,
    },
    "SmartCharging": {
        "ChargeProfileMaxStackLevel": True,
        "ChargingScheduleAllowedChargingRateUnit": True,
        "ChargingScheduleMaxPeriods": True,
        "MaxChargingProfilesInstalled": True,
    },
}


async def _read_keys(c: Context, payload: dict) -> dict[str, dict]:
    answer = (await c.call("GetConfiguration", payload)).payload
    if payload:
        unknown = ", ".join(map(str, answer.get("unknownKey") or []))
        c.check(not unknown, "No key is unknown", f"Unknown to it: {unknown}")
    return {i["key"]: i for i in answer.get("configurationKey") or [] if "key" in i}


@case(
    "TC_019_CS",
    "Read the configuration",
    "Configuration",
    "M",
    "Every required key is there, with the right access, and can be read one at a time "
    "or together.",
)
async def read_configuration(c: Context):
    found = await _read_keys(c, {"key": ["SupportedFeatureProfiles"]})
    value = str((found.get("SupportedFeatureProfiles") or {}).get("value") or "")
    profiles = [p.strip() for p in value.split(",") if p.strip()]
    c.check("Core" in profiles, f"Profiles: {value}", f"No Core profile in {value!r}")
    strange = set(profiles) - PROFILES
    if strange:
        c.bad(f"Unknown profiles: {', '.join(sorted(strange))}")

    everything = await _read_keys(c, {})
    for profile in profiles:
        for key, readonly in REQUIRED_KEYS.get(profile, {}).items():
            item = everything.get(key)
            if item is None:
                c.bad(f"{key} is missing ({profile})")
            elif readonly is not None and bool(item.get("readonly")) != readonly:
                must = "read-only" if readonly else "changeable"
                c.bad(f"{key} must be {must} ({profile})")
    if not c.failed:
        c.ok("All required keys are there, with the right access")
    shown = (everything.get("AuthorizationKey") or {}).get("value")
    if shown and c.password:
        secret = {c.password.lower(), c.password.encode().hex()}
        c.check(
            shown.lower() not in secret,
            "AuthorizationKey doesn't show the password",
            "AuthorizationKey shows the Basic auth password",
        )

    found = await _read_keys(c, {"key": ["GetConfigurationMaxKeys"]})
    try:
        most = int((found.get("GetConfigurationMaxKeys") or {}).get("value"))
    except (TypeError, ValueError):
        raise Failed("GetConfigurationMaxKeys isn't a number") from None
    keys = list(everything)[: max(1, most)]
    got = await _read_keys(c, {"key": keys})
    missing = [key for key in keys if key not in got]
    c.check(
        not missing,
        f"All {len(keys)} keys asked for together were given",
        f"Asked for together but not given: {', '.join(missing)}",
    )


@case(
    "TC_021_CS",
    "Change a configuration value",
    "Configuration",
    "M",
    "A changed value is taken, and reads back as set.",
)
async def change_configuration(c: Context):
    key, value = "MeterValueSampleInterval", str(c.v["meter_interval"])
    await c.set_config(key, int(value) + 1)
    c.config_before.setdefault(key, str(int(value) + 1))
    await c.call("ChangeConfiguration", {"key": key, "value": value}, "Accepted")
    item = await c.get_config(key)
    c.equal(f"{key} read back", (item or {}).get("value"), value)


# 2.9 Meter values

ENERGY = "Energy.Active.Import.Register"


def _samples(message) -> list[tuple[datetime | None, dict]]:
    return [
        (parse_time(reading.get("timestamp")), sample)
        for reading in message.payload.get("meterValue") or []
        for sample in reading.get("sampledValue") or []
    ]


def _has_context(message, *contexts) -> bool:
    return any(
        s.get("context", "Sample.Periodic") in contexts for _, s in _samples(message)
    )


def _check_format(c: Context, message) -> None:
    for _, sample in _samples(message):
        if sample.get("format", "Raw") != "Raw":
            c.bad(f"sampledValue.format is {sample['format']}, expected Raw")
        measurand = sample.get("measurand", ENERGY)
        if sample.get("location") == "EV" and measurand != "SoC":
            c.bad(f"{measurand} has location EV, which is only for SoC")


def _check_measurands(c: Context, message, configured: str) -> None:
    wanted = {m.strip() for m in configured.split(",") if m.strip()} or {ENERGY}
    sent = set()
    for _, sample in _samples(message):
        measurand = sample.get("measurand", ENERGY)
        sent |= {measurand, f"{measurand}.{sample.get('phase')}"}
    missing = sorted(wanted - sent)
    c.check(
        not missing,
        "All configured measurands are there",
        f"Configured but not sent: {', '.join(missing)}",
    )


def _check_spacing(c: Context, times: list, interval: float, what: str) -> None:
    allowed = c.v["meter_deviation"]
    for before, after in zip(times, times[1:]):
        gap = (after - before).total_seconds()
        c.check(
            abs(gap - interval) <= allowed,
            f"{what} are {gap:g} s apart",
            f"{what} are {gap:g} s apart, expected {interval} s",
        )


def _time_of(c: Context, message) -> datetime:
    times = [t for t, _ in _samples(message) if t]
    if not times:
        raise Failed("A meter value has no readable timestamp")
    return times[0]


async def _metering(c: Context, context: tuple, interval: int, key: str) -> list:
    item = await c.get_config(key)
    configured = str((item or {}).get("value") or "")
    c.info(f"{key} is {configured or 'empty, so ' + ENERGY}")
    await c.charging()
    times = []
    for _ in range(3):
        message = await c.expect(
            "MeterValues",
            lambda p: p.get("connectorId") == c.connector
            and any(
                s.get("context", "Sample.Periodic") in context
                for r in p.get("meterValue") or []
                for s in r.get("sampledValue") or []
            ),
            what=context[0],
            timeout=interval * 2 + c.v["message_timeout"],
        )
        _check_format(c, message)
        _check_measurands(c, message, configured)
        if message.payload.get("transactionId") != c.transaction_id:
            c.warn("MeterValues doesn't name the running session")
        times.append(_time_of(c, message))
    _check_spacing(c, times, interval, "Meter values")
    return times


@case(
    "TC_070_CS",
    "Meter values at an interval",
    "Meter values",
    "M",
    "While charging it sends the configured readings at the configured interval.",
    needs=["car"],
)
async def sampled_meter_values(c: Context):
    interval = c.v["meter_interval"]
    await c.set_config("MeterValueSampleInterval", interval)
    await c.set_config("ClockAlignedDataInterval", 0)
    await _metering(c, ("Sample.Periodic",), interval, "MeterValuesSampledData")


@case(
    "TC_071_CS",
    "Meter values on the clock",
    "Meter values",
    "M",
    "It sends the configured readings at fixed times of the clock.",
    needs=["car"],
)
async def clock_meter_values(c: Context):
    interval = c.v["clock_interval"]
    await c.set_config("MeterValueSampleInterval", 0)
    await c.set_config("ClockAlignedDataInterval", interval)
    times = await _metering(c, ("Sample.Clock",), interval, "MeterValuesAlignedData")
    for moment in times:
        off = moment.timestamp() % interval
        off = min(off, interval - off)
        c.check(
            off <= c.v["meter_deviation"],
            f"{iso(moment)} is on the clock",
            f"{iso(moment)} is {off:g} s off the {interval} s clock",
        )


# 2.10, 2.11 Refused at the start


async def _settle(c: Context) -> None:
    """So that only the car being plugged in can count as the Preparing to come."""
    await c.pause(min(3, c.v["transaction_duration"]), "what it does after the refusal")
    if c.status() != "Available":
        c.warn(f"Connector {c.connector} is {c.status()} although the tag was refused")
    c.start_here()


@case(
    "TC_023_4_CS",
    "Card refused",
    "Refused starts",
    "C",
    "No session starts with a card the CSMS refuses.",
    needs=["car", "card"],
    when=[LOCAL_START, CACHE],
    start="unplugged",
)
async def refused_card(c: Context):
    await c.set_config("MinimumStatusDuration", 10, optional=True)
    await c.set_config("LocalPreAuthorize", True)
    c.overrides.tags.clear()
    c.overrides.other_tags = {"status": "Invalid"}
    c.start_here()
    ask = ("Tap any card. This time the CSMS refuses it", "tap_any")
    await c.expect("Authorize", ask=ask)
    await _settle(c)
    await c.expect_status("Preparing", ask=_plug(c))
    await c.absent("StartTransaction", c.v["transaction_duration"])


@case(
    "TC_023_5_CS",
    "Remote start with a refused tag",
    "Refused starts",
    "C",
    "No session starts with a tag the CSMS refuses.",
    needs=["car"],
    when=[NO_LOCAL_START, CACHE],
    config=REMOTE_AUTH,
    start="unplugged",
)
async def refused_remote(c: Context):
    await c.set_config("MinimumStatusDuration", 10, optional=True)
    await c.set_config("LocalPreAuthorize", True)
    await c.set_config("AuthorizeRemoteTxRequests", True)
    await c.call(
        "RemoteStartTransaction",
        {"connectorId": c.connector, "idTag": c.v["invalid_tag"]},
        "Accepted",
    )
    message = await c.expect("Authorize")
    c.equal("Authorize idTag", message.payload.get("idTag"), c.v["invalid_tag"])
    await _settle(c)
    await c.expect_status("Preparing", ask=_plug(c))
    await c.absent("StartTransaction", c.v["transaction_duration"])


@case(
    "TC_024_CS",
    "The socket can't lock",
    "Refused starts",
    "O",
    "A lock failure is reported, and no session starts.",
    needs=["fault"],
    when=[LOOSE],
    start="unplugged",
)
async def lock_failure(c: Context):
    asks_first = await c.is_true("AuthorizeRemoteTxRequests")
    await c.call(
        "RemoteStartTransaction",
        {"connectorId": c.connector, "idTag": c.tag1},
        "Accepted",
    )
    if asks_first:
        await c.expect("Authorize")
    await c.expect_status("Preparing")
    ask = ("Plug the cable in only halfway, so that it can't lock", "lock_failure")
    message = await c.expect_status("Faulted", ask=ask)
    code = message.payload.get("errorCode")
    c.equal("StatusNotification errorCode", code, "ConnectorLockFailure")
    await c.absent("StartTransaction", c.v["transaction_duration"])


# 2.12 Refused remote commands


@case(
    "TC_026_CS",
    "Remote start while charging",
    "Refused commands",
    "M",
    "A second remote start on a connector in use is refused.",
    needs=["car"],
)
async def remote_start_rejected(c: Context):
    await c.set_config("LocalPreAuthorize", False)
    await c.charging()
    await c.call(
        "RemoteStartTransaction",
        {"connectorId": c.connector, "idTag": c.tag1},
        "Rejected",
    )


@case(
    "TC_027_CS",
    "Remote start on connector 0",
    "Refused commands",
    "-",
    "A remote start on connector 0 is refused.",
)
async def remote_start_zero(c: Context):
    await c.call(
        "RemoteStartTransaction",
        {"connectorId": 0, "idTag": c.tag1},
        "Rejected",
        errors=ANY_ERROR,
    )


@case(
    "TC_028_CS",
    "Remote stop of an unknown session",
    "Refused commands",
    "M",
    "A remote stop with a wrong transaction ID is refused.",
    needs=["car"],
)
async def remote_stop_rejected(c: Context):
    await c.charging()
    payload = {"transactionId": UNKNOWN_ID}
    await c.call("RemoteStopTransaction", payload, "Rejected")


@case(
    "TC_030_CS",
    "Unlock fails",
    "Refused commands",
    "O",
    "It reports when the socket can't be unlocked.",
    needs=["fault"],
)
async def unlock_failure(c: Context):
    text = "Make unlocking fail, for example by blocking the socket's lock"
    await c.confirm(text, "unlock_failure")
    await _unlock(c, "UnlockFailed")


@case(
    "TC_031_CS",
    "Unlock an unknown connector",
    "Refused commands",
    "M",
    "Unlocking a connector that doesn't exist is answered with NotSupported.",
)
async def unlock_unknown(c: Context):
    await _unlock(c, "NotSupported", c.connectors + 1)


# 2.14 Power failure


@case(
    "TC_032_1_CS",
    "Power cut during a session, stop before",
    "Power cut",
    "C",
    "With backup power it ends the session before it goes down.",
    needs=["car", "power"],
    when=[BEFORE_DOWN],
)
async def power_cut_stop_before(c: Context):
    await c.charging()
    c.start_here()
    ask = ("Switch the charger's power off, and leave it off", "power_off")
    stop = await c.expect("StopTransaction", ask=ask)
    c.equal("StopTransaction reason", stop.payload.get("reason"), "PowerLoss")
    await c.expect_status("Finishing")
    ask = ("Switch the charger's power on again", "power_on")
    await c.expect("BootNotification", ask=ask, timeout=c.v["reboot_timeout"])
    await c.expect_all(c.every_connector(("Finishing", "Preparing"), "Available"))


@case(
    "TC_032_2_CS",
    "Power cut during a session, stop after",
    "Power cut",
    "C",
    "Once the power is back it ends the session, or goes on with it.",
    needs=["car", "power"],
    when=[AFTER_DOWN],
)
async def power_cut_stop_after(c: Context):
    await c.charging()
    c.start_here()
    await c.expect("BootNotification", ask=POWER_CYCLE, timeout=c.v["reboot_timeout"])
    states = ("Preparing", "Finishing", "Charging")
    await c.expect_all(c.every_connector(states, "Available"))
    stop = await c.expect("StopTransaction", optional=True)
    if stop:
        reason = stop.payload.get("reason")
        c.equal("StopTransaction reason", reason, "PowerLoss")
    elif c.status() == "Charging":
        c.info("It went on with the session")
        stop = await c.expect("StopTransaction", ask=_card(c, 1, " to stop"))
        c.equal("StopTransaction reason", stop.payload.get("reason"), "Local", None)
    else:
        raise Failed("The session was neither ended nor continued after the power cut")
    got = stop.payload.get("transactionId")
    c.equal("StopTransaction transactionId", got, c.transaction_id)
    if c.status() not in ("Preparing", "Finishing"):
        await c.expect_status(("Preparing", "Finishing"))


@case(
    "TC_034_CS",
    "Power cut while out of service",
    "Power cut",
    "M",
    "Connectors out of service stay so after a power cut.",
    needs=["power"],
    start="unplugged",
)
async def power_cut_unavailable(c: Context):
    await c.unavailable(0)
    c.start_here()
    await c.expect("BootNotification", ask=POWER_CYCLE, timeout=c.v["reboot_timeout"])
    await c.expect_all(c.every_connector("Unavailable", "Unavailable"))


# 2.15 Offline


@case(
    "TC_036_CS",
    "Connection lost during a session",
    "Offline",
    "M",
    "Meter values from while it was offline are kept, and sent in order afterwards.",
    needs=["car"],
)
async def offline_meter_values(c: Context):
    interval = c.v["meter_interval"]
    await c.set_config("MeterValueSampleInterval", interval)
    await c.charging()
    c.start_here()
    last = await c.expect("MeterValues", timeout=interval * 2 + c.v["message_timeout"])
    previous = _time_of(c, last)
    await c.go_offline()
    await c.pause(interval * 3.5, "at least 3 meter values while offline")
    await c.go_online(keep_anchor=True)
    back = timeutil.now().astimezone(timezone.utc)
    times = [previous]
    while times[-1] < back - timedelta(seconds=interval + c.v["meter_deviation"]):
        message = await c.expect(
            "MeterValues", timeout=interval * 2 + c.v["message_timeout"]
        )
        _check_format(c, message)
        if not _has_context(message, "Sample.Periodic"):
            c.bad("sampledValue.context must be Sample.Periodic or omitted")
        moment = _time_of(c, message)
        if moment == times[-1]:
            c.info("A meter value was sent again, which is fine")
            continue
        if moment < times[-1]:
            raise Failed("The kept meter values didn't come in order of time")
        times.append(moment)
    c.check(
        len(times) > 3,
        f"{len(times) - 1} meter values cover the time offline",
        f"Only {len(times) - 1} meter values cover the time offline",
    )
    _check_spacing(c, times, interval, "Meter values")


async def _allow_offline(c: Context, tag: str) -> None:
    """All the ways to know a tag offline that the charge point has."""
    await c.set_config("LocalAuthorizeOffline", True)
    if c.features["unknown_offline"]:
        await c.set_config("AllowOfflineTxForUnknownId", True, optional=True)
    if c.features["cache"]:
        await c.set_config("AuthorizationCacheEnabled", True, optional=True)
    if c.features["local_list"]:
        await c.set_config("LocalAuthListEnabled", True)
        await c.send_list(1, [tag])
    elif c.features["cache"]:
        await c.cached(tag)


OFFLINE_START = (
    "The charger is offline. Tap card 1, plug in the car and wait until it charges",
    "offline_start",
)


async def _offline_start(c: Context, status: str) -> None:
    await _allow_offline(c, c.tag1)
    c.overrides.tags[c.tag1] = {"status": status}
    await c.go_offline()
    await c.confirm(*OFFLINE_START)
    await c.go_online()
    start = await c.expect("StartTransaction", timeout=c.v["message_timeout"] * 2)
    c.equal("StartTransaction idTag", start.payload.get("idTag"), c.tag1)
    c.transaction_id = (await c.answered(start)).get("transactionId")
    c.info(f"Answered StartTransaction with idTagInfo.status {status}")
    await c.expect_status("Charging")


@case(
    "TC_037_1_CS",
    "Start while offline",
    "Offline",
    "C",
    "A session started offline is reported once the connection is back.",
    needs=["car", "card"],
    when=[LOCAL_START, LOCAL_STOP, OFFLINE],
    values=[CARD1],
    start="unplugged",
)
async def offline_start(c: Context):
    await _offline_start(c, "Accepted")


@case(
    "TC_037_2_CS",
    "Offline start, then refused: no energy",
    "Offline",
    "C",
    "When the CSMS refuses the card afterwards, the session stays open without energy "
    "(StopTransactionOnInvalidId is false).",
    needs=["car", "card"],
    when=[LOCAL_START, LOCAL_STOP, OFFLINE],
    values=[CARD1],
    start="unplugged",
)
async def offline_start_suspended(c: Context):
    await c.set_config("StopTransactionOnInvalidId", False)
    await c.set_config("MaxEnergyOnInvalidId", 0, optional=True)
    await _offline_start(c, "Invalid")
    await c.expect_status("SuspendedEVSE")


@case(
    "TC_037_3_CS",
    "Offline start, then refused: stop",
    "Offline",
    "C",
    "When the CSMS refuses the card afterwards, the session ends with DeAuthorized as "
    "the reason (StopTransactionOnInvalidId is true).",
    needs=["car", "card"],
    when=[LOCAL_START, LOCAL_STOP, OFFLINE],
    values=[CARD1],
    start="unplugged",
)
async def offline_start_stopped(c: Context):
    await c.set_config("StopTransactionOnInvalidId", True)
    await c.set_config("MaxEnergyOnInvalidId", 0, optional=True)
    await _offline_start(c, "Invalid")
    stop = await c.expect("StopTransaction")
    c.equal("StopTransaction reason", stop.payload.get("reason"), "DeAuthorized")
    await c.expect_status("Finishing")


@case(
    "TC_038_CS",
    "Stop while offline",
    "Offline",
    "C",
    "A session stopped offline is reported once the connection is back.",
    needs=["car", "card"],
    when=[LOCAL_STOP],
    values=[CARD1],
)
async def offline_stop(c: Context):
    await c.charging()
    await c.go_offline()
    text = "The charger is offline. Stop the session with card 1, and leave the car in"
    await c.confirm(text, "offline_stop")
    await c.go_online()
    stop = await c.expect("StopTransaction", timeout=c.v["message_timeout"] * 2)
    c.equal("StopTransaction reason", stop.payload.get("reason"), "Local", None)
    await c.expect_status("Finishing")


@case(
    "TC_039_CS",
    "A whole session while offline",
    "Offline",
    "C",
    "A session that started and stopped offline is reported once the connection is "
    "back.",
    needs=["car", "card"],
    when=[LOCAL_START, LOCAL_STOP, OFFLINE],
    values=[CARD1],
    start="unplugged",
)
async def offline_session(c: Context):
    await _allow_offline(c, c.tag1)
    await c.go_offline()
    text = (
        "The charger is offline. Tap card 1, plug in the car, wait until it charges, "
        "stop with card 1 and unplug the car"
    )
    await c.confirm(text, "offline_session")
    await c.go_online()
    start = await c.expect("StartTransaction", timeout=c.v["message_timeout"] * 2)
    transaction = (await c.answered(start)).get("transactionId")
    stop = await c.expect("StopTransaction")
    c.equal("StopTransaction reason", stop.payload.get("reason"), "Local", None)
    got = stop.payload.get("transactionId")
    c.equal("StopTransaction transactionId", got, transaction)


# 2.16, 2.17 Wrong configuration, and faults


@case(
    "TC_040_1_CS",
    "Change an unknown key",
    "Configuration",
    "M",
    "A key that doesn't exist is answered with NotSupported.",
)
async def unknown_key(c: Context):
    payload = {"key": "Testing", "value": "true"}
    await c.call("ChangeConfiguration", payload, "NotSupported")


@case(
    "TC_040_2_CS",
    "Change a key to a wrong value",
    "Configuration",
    "M",
    "A value that makes no sense is refused.",
)
async def invalid_value(c: Context):
    key = "MeterValueSampleInterval"
    await c.keep_config(key)  # in case the charger takes it
    await c.call(
        "ChangeConfiguration",
        {"key": key, "value": "-1"},
        "Rejected",
        errors=("PropertyConstraintViolation",),
    )


CONNECTOR_FAULT = ("Put the connector into a fault state", "fault")


@case(
    "TC_041_CS",
    "No session during a fault",
    "Faults",
    "-",
    "It reports a fault, and no session can start meanwhile.",
    needs=["fault"],
    start="unplugged",
)
async def fault_behaviour(c: Context):
    await c.expect_status("Faulted", ask=CONNECTOR_FAULT)
    await c.confirm("Try to start a session at the charger", "fault_start")
    await c.absent("StartTransaction", c.v["transaction_duration"])
    await _fault_cleared(c)


async def _fault_cleared(c: Context) -> None:
    await c.confirm("Remove the fault", "fault_clear")


# 2.18 Local authorization list


async def _list_version(c: Context, want: int) -> None:
    answer = await c.call("GetLocalListVersion", {})
    c.equal("GetLocalListVersion listVersion", answer.payload.get("listVersion"), want)


@case(
    "TC_042_1_CS",
    "List version, without a list",
    "Local list",
    "C",
    "A charger without a local list says so.",
    when=[NO_LIST],
)
async def list_version_unsupported(c: Context):
    await c.set_config("LocalAuthListEnabled", False, optional=True)
    answer = await c.call("GetLocalListVersion", {}, errors=("NotSupported",))
    if answer.error is None:
        got = answer.payload.get("listVersion")
        c.equal("GetLocalListVersion listVersion", got, -1)


@case(
    "TC_042_2_CS",
    "List version of an empty list",
    "Local list",
    "C",
    "The version of an empty list is 0.",
    when=[LIST],
)
async def list_version_empty(c: Context):
    await c.set_config("LocalAuthListEnabled", True)
    await c.send_list(1, None)
    await _list_version(c, 0)


@case(
    "TC_043_CS",
    "Send a local list",
    "Local list",
    "C",
    "It takes a full list, and a change to it.",
    when=[LIST],
)
async def send_list(c: Context):
    await c.set_config("LocalAuthListEnabled", True)
    await c.send_list(1, [c.tag1])
    await c.send_list(2, [c.tag2], "Differential")


@case(
    "TC_043_1_CS",
    "Send a local list, without support",
    "Local list",
    "C",
    "A charger without a local list refuses one with NotSupported.",
    when=[NO_LIST],
)
async def send_list_unsupported(c: Context):
    await c.send_list(1, [c.tag1], want="NotSupported", errors=("NotSupported",))


@case(
    "TC_043_2_CS",
    "Send an old local list",
    "Local list",
    "C",
    "A change with a lower version number than the list it has is refused.",
    when=[LIST],
)
async def send_list_mismatch(c: Context):
    await c.set_config("LocalAuthListEnabled", True)
    await c.send_list(2, [c.tag1])
    await _list_version(c, 2)
    await c.send_list(5, [c.tag2], "Differential")
    await _list_version(c, 5)
    await c.send_list(4, [c.tag2], "Differential", want="VersionMismatch")
    await _list_version(c, 5)


@case(
    "TC_043_3_CS",
    "The local list can't be stored",
    "Local list",
    "O",
    "It reports when storing the list fails.",
    needs=["fault"],
    when=[LIST],
)
async def send_list_failed(c: Context):
    await c.set_config("LocalAuthListEnabled", True)
    await c.confirm("Make storing the local list fail", "list_failure")
    await c.send_list(2, [c.tag1], want="Failed")


async def _known_from_list(c: Context, remote: bool) -> None:
    await c.set_config("LocalPreAuthorize", True)
    await c.set_config("AuthorizationCacheEnabled", False, optional=True)
    await c.set_config("LocalAuthListEnabled", True)
    if remote:
        await c.set_config("AuthorizeRemoteTxRequests", True)
    answer = await c.call("GetLocalListVersion", {})
    version = answer.payload.get("listVersion")
    await c.send_list(version + 1 if isinstance(version, int) else 1, [c.tag1])


@case(
    "TC_008_1_CS",
    "Start with a card from the list",
    "Local list",
    "C",
    "A card on the local list starts a session without asking the CSMS first.",
    needs=["car", "card"],
    when=[LIST, LOCAL_START],
    values=[CARD1],
    start="unplugged",
)
async def listed_local(c: Context):
    await _known_from_list(c, remote=False)
    c.start_here()
    await c.expect_status("Preparing", ask=_card(c, 1))
    await c.expect_start(c.tag1, plugged=False)
    _no_authorize(c)


@case(
    "TC_008_2_CS",
    "Remote start with a tag from the list",
    "Local list",
    "C",
    "A tag on the local list starts a remote session without asking the CSMS first.",
    needs=["car"],
    when=[LIST, NO_LOCAL_START],
    config=REMOTE_AUTH,
    start="unplugged",
)
async def listed_remote(c: Context):
    await _known_from_list(c, remote=True)
    await c.charging(authorize="forbidden")


# 2.19 Firmware


async def _firmware_status(c: Context, status: str, signed=False, **kw):
    prefix = "Signed" if signed else ""
    return await c.expect(
        f"{prefix}FirmwareStatusNotification",
        lambda p: p.get("status") == status,
        what=status,
        timeout=c.v["reboot_timeout"],
        **kw,
    )


async def _installed(c: Context, signed=False) -> None:
    """The restart and "Installed", which may come in either order."""
    boot = await c.expect(
        "BootNotification", timeout=c.v["reboot_timeout"], optional=True
    )
    if boot is None:
        c.info("It didn't restart by itself, so the CSMS restarts it")
        await c.call("Reset", {"type": "Hard"}, "Accepted", keep_anchor=True)
        await c.expect("BootNotification", timeout=c.v["reboot_timeout"])
    await c.expect_all(c.every_connector("Available", "Available"))
    await _firmware_status(c, "Installed", signed)


def _update(location: str, **extra) -> dict:
    return {
        "location": location,
        "retrieveDate": iso(timeutil.now().astimezone(timezone.utc)),
        **extra,
    }


@case(
    "TC_044_1_CS",
    "Update the firmware",
    "Firmware",
    "-",
    "It downloads and installs firmware, and reports each step.",
    needs=["firmware"],
    when=[FIRMWARE],
    values=[FIRMWARE_URL],
    start="unplugged",
)
async def firmware_update(c: Context):
    await c.call("UpdateFirmware", _update(c.v["firmware_url"]))
    for status in ("Downloading", "Downloaded", "Installing"):
        await _firmware_status(c, status)
    await _installed(c)


@case(
    "TC_044_2_CS",
    "Firmware download fails",
    "Firmware",
    "-",
    "It reports when the firmware can't be downloaded, and goes on as before.",
    needs=["setup"],
    when=[FIRMWARE],
    values=[FIRMWARE_URL],
    start="unplugged",
)
async def firmware_download_failed(c: Context):
    folder, _, name = c.v["firmware_url"].rpartition("/")
    payload = _update(f"{folder}/does_not_exist_{name}", retries=0)
    await c.call("UpdateFirmware", payload)
    await _firmware_status(c, "DownloadFailed")
    if c.find("FirmwareStatusNotification", lambda p: p["status"] == "Downloading"):
        c.ok("Received FirmwareStatusNotification.req (Downloading) before that")


@case(
    "TC_044_3_CS",
    "Firmware can't be installed",
    "Firmware",
    "-",
    "It reports when the file isn't valid firmware, and goes on as before.",
    needs=["firmware"],
    when=[FIRMWARE],
    values=[("bad_firmware_url", "address of an invalid firmware file")],
    start="unplugged",
)
async def firmware_install_failed(c: Context):
    await c.call("UpdateFirmware", _update(c.v["bad_firmware_url"]))
    for status in ("Downloading", "Downloaded", "InstallationFailed"):
        await _firmware_status(c, status)


# 2.20 Diagnostics


async def _upload_status(c: Context, action: str, status: str, **match):
    return await c.expect(
        action,
        lambda p: p.get("status") == status
        and all(p.get(k) == v for k, v in match.items()),
        what=status,
        timeout=c.v["reboot_timeout"],
    )


@case(
    "TC_045_1_CS",
    "Upload diagnostics",
    "Diagnostics",
    "M",
    "It uploads its diagnostics file, and reports each step.",
    needs=["setup"],
    values=[UPLOAD],
)
async def diagnostics(c: Context):
    await c.call("GetDiagnostics", {"location": c.v["upload_url"]})
    for status in ("Uploading", "Uploaded"):
        await _upload_status(c, "DiagnosticsStatusNotification", status)


@case(
    "TC_045_2_CS",
    "Diagnostics upload fails",
    "Diagnostics",
    "M",
    "It reports when the file can't be uploaded, and goes on as before.",
)
async def diagnostics_failed(c: Context):
    location = "ftp://127.0.0.1:21/files/failedLocation"
    await c.call("GetDiagnostics", {"location": location, "retries": 0})
    for status in ("Uploading", "UploadFailed"):
        await _upload_status(c, "DiagnosticsStatusNotification", status)


# 2.21 Reservations


@case(
    "TC_046_1_CS",
    "Reserve, then start with the card",
    "Reservations",
    "C",
    "Only the card that reserved can start, and the session names the reservation.",
    needs=["car", "card"],
    when=[RESERVE, LOCAL_START],
    values=[CARD1, CARD2],
    start="unplugged",
)
async def reservation_local(c: Context):
    await c.unused_unavailable()
    reservation = await c.reserve("Accepted")
    await c.expect_status("Reserved")
    c.start_here()
    await c.confirm(*_card(c, 2, ". It must not be accepted"))
    await c.absent("Authorize", c.v["transaction_duration"])
    c.start_here()
    await c.expect_status("Preparing", ask=_card(c, 1))
    message = c.find("Authorize")
    if message:
        c.equal("Authorize idTag", message.payload.get("idTag"), c.tag1)
    await c.expect_start(c.tag1, plugged=False, reservation=reservation)


@case(
    "TC_046_2_CS",
    "Reserve, then start remotely",
    "Reservations",
    "C",
    "The tag that reserved can start, and the session names the reservation.",
    needs=["car"],
    when=[RESERVE],
    start="unplugged",
)
async def reservation_remote(c: Context):
    reservation = await c.reserve("Accepted")
    await c.expect_status("Reserved")
    await c.charging(authorize="optional", reservation=reservation)


@case(
    "TC_047_CS",
    "A reservation expires",
    "Reservations",
    "C",
    "After the expiry time the connector is available again, for any tag.",
    needs=["car"],
    when=[RESERVE],
    start="unplugged",
)
async def reservation_expires(c: Context):
    seconds = c.v["reservation_s"]
    await c.unused_unavailable()
    await c.reserve("Accepted", seconds=seconds)
    reserved = await c.expect_status("Reserved")
    free = await c.expect_status("Available", timeout=seconds + c.v["message_timeout"])
    took = free.at - reserved.at
    c.check(
        took <= seconds + c.deviation,
        f"Available again after {took:.0f} s",
        f"Available again after {took:.0f} s, and the reservation was for {seconds} s",
    )
    start = await c.charging(c.tag2)
    got = start.payload.get("reservationId")
    c.equal("StartTransaction reservationId", got, None)


@case(
    "TC_048_1_CS",
    "Reserve a faulted connector",
    "Reservations",
    "-",
    "A reservation is refused with Faulted.",
    needs=["fault"],
    when=[RESERVE],
    start="unplugged",
)
async def reserve_faulted(c: Context):
    await c.expect_status("Faulted", ask=CONNECTOR_FAULT)
    await c.reserve("Faulted")
    await _fault_cleared(c)


@case(
    "TC_048_2_CS",
    "Reserve an occupied connector",
    "Reservations",
    "C",
    "A reservation is refused with Occupied.",
    needs=["car"],
    when=[RESERVE, NO_CABLE_LOCK],
)
async def reserve_occupied(c: Context):
    await c.occupied()
    await c.reserve("Occupied")


@case(
    "TC_048_3_CS",
    "Reserve a connector out of service",
    "Reservations",
    "C",
    "A reservation is refused with Unavailable.",
    when=[RESERVE],
    start="unplugged",
)
async def reserve_unavailable(c: Context):
    await c.unavailable(c.connector)
    await c.reserve("Unavailable")


@case(
    "TC_048_4_CS",
    "Reserve, without support",
    "Reservations",
    "O",
    "A charger without reservations refuses one.",
    when=[NO_RESERVE],
)
async def reserve_rejected(c: Context):
    await c.reserve("Rejected")


@case(
    "TC_049_CS",
    "Reserve the whole charger",
    "Reservations",
    "C",
    "Any connector can be used by the tag that reserved the whole charger.",
    needs=["car"],
    when=[RESERVE, RESERVE_ALL],
    start="unplugged",
)
async def reserve_all(c: Context):
    await c.unused_unavailable()
    reservation = await c.reserve("Accepted", connector=0)
    await c.expect_status("Reserved")
    await c.charging(authorize="optional", reservation=reservation)


@case(
    "TC_050_1_CS",
    "Reserve a faulted charger",
    "Reservations",
    "-",
    "A reservation of the whole charger is refused with Faulted.",
    needs=["fault"],
    when=[RESERVE, RESERVE_ALL],
    start="unplugged",
)
async def reserve_all_faulted(c: Context):
    text = "Put the whole charger into a fault state"
    await c.expect_status("Faulted", 0, ask=(text, "fault_all"))
    await c.reserve("Faulted", connector=0)
    await _fault_cleared(c)


@case(
    "TC_050_2_CS",
    "Reserve a fully occupied charger",
    "Reservations",
    "C",
    "A reservation of the whole charger is refused with Occupied.",
    needs=["car"],
    when=[RESERVE, RESERVE_ALL, NO_CABLE_LOCK],
)
async def reserve_all_occupied(c: Context):
    for number in range(1, c.connectors + 1):
        await c.occupied(number)
    await c.reserve("Occupied", connector=0)


@case(
    "TC_050_3_CS",
    "Reserve a charger out of service",
    "Reservations",
    "C",
    "A reservation of the whole charger is refused with Unavailable.",
    when=[RESERVE, RESERVE_ALL],
    start="unplugged",
)
async def reserve_all_unavailable(c: Context):
    await c.unavailable(0)
    await c.reserve("Unavailable", connector=0)


@case(
    "TC_050_4_CS",
    "Reserve the whole charger, without support",
    "Reservations",
    "-",
    "A charger without reservations refuses one.",
    when=[NO_RESERVE],
)
async def reserve_all_rejected(c: Context):
    await c.reserve("Rejected", connector=0)


@case(
    "TC_051_CS",
    "Cancel a reservation",
    "Reservations",
    "C",
    "After the reservation is cancelled any tag can start.",
    needs=["car"],
    when=[RESERVE],
    start="unplugged",
)
async def cancel_reservation(c: Context):
    reservation = await c.reserve("Accepted")
    await c.expect_status("Reserved")
    payload = {"reservationId": reservation}
    await c.call("CancelReservation", payload, "Accepted")
    await c.expect_status("Available")
    start = await c.charging(c.tag2)
    got = start.payload.get("reservationId")
    c.equal("StartTransaction reservationId", got, None)


@case(
    "TC_052_CS",
    "Cancel an unknown reservation",
    "Reservations",
    "C",
    "Cancelling a reservation that doesn't exist is refused.",
    when=[RESERVE],
    start="unplugged",
)
async def cancel_unknown(c: Context):
    await c.reserve("Accepted")
    await c.expect_status("Reserved")
    payload = {"reservationId": UNKNOWN_ID}
    await c.call("CancelReservation", payload, "Rejected")


@case(
    "TC_053_1_CS",
    "Use a reservation with a card of the group",
    "Reservations",
    "C",
    "A card with the parent ID of the reservation can start.",
    needs=["car", "card"],
    when=[RESERVE, LOCAL_START],
    values=[CARD1, CARD2],
    start="unplugged",
)
async def reservation_parent_local(c: Context):
    _same_parent(c)
    await c.unused_unavailable()
    reservation = await c.reserve("Accepted", parent=c.v["parent_tag"])
    await c.expect_status("Reserved")
    await c.authorized(c.tag2, card=2)
    await c.expect_start(c.tag2, plugged=False, reservation=reservation)


@case(
    "TC_053_2_CS",
    "Use a reservation with a tag of the group",
    "Reservations",
    "C",
    "A tag with the parent ID of the reservation can start remotely.",
    needs=["car"],
    when=[RESERVE, NO_LOCAL_START],
    config=REMOTE_AUTH,
    start="unplugged",
)
async def reservation_parent_remote(c: Context):
    _same_parent(c)
    await c.set_config("AuthorizeRemoteTxRequests", True)
    await c.unused_unavailable()
    reservation = await c.reserve("Accepted", parent=c.v["parent_tag"])
    await c.expect_status("Reserved")
    await c.charging(c.tag2, reservation=reservation)


# 2.22 Remote trigger


async def _trigger(c: Context, message: str, want="Accepted", connector=False):
    payload = {"requestedMessage": message}
    if connector:
        payload["connectorId"] = c.connector
    return await c.call("TriggerMessage", payload, want)


@case(
    "TC_054_CS",
    "Ask for messages",
    "Remote trigger",
    "C",
    "It sends meter values, a heartbeat, its status and more when asked.",
    when=[TRIGGER],
)
async def trigger(c: Context):
    await _trigger(c, "MeterValues", connector=True)
    message = await c.expect("MeterValues")
    _check_format(c, message)
    contexts = {s.get("context") for _, s in _samples(message)}
    c.check(
        contexts == {"Trigger"},
        "sampledValue.context is Trigger",
        f"sampledValue.context is {contexts}, expected Trigger",
    )
    got = message.payload.get("transactionId")
    c.equal("MeterValues transactionId", got, None)
    await _trigger(c, "Heartbeat")
    await c.expect("Heartbeat")
    await _trigger(c, "StatusNotification", connector=True)
    await c.expect("StatusNotification", lambda p: p.get("connectorId") == c.connector)
    for name in ("DiagnosticsStatusNotification", "FirmwareStatusNotification"):
        answer = await _trigger(c, name, ("Accepted", "NotImplemented"))
        if answer.status == "Accepted":
            message = await c.expect(name)
            c.equal(f"{name} status", message.payload.get("status"), "Idle")


@case(
    "TC_055_CS",
    "Ask for a message of an unknown connector",
    "Remote trigger",
    "C",
    "Meter values of a connector that doesn't exist are refused.",
    when=[TRIGGER],
)
async def trigger_rejected(c: Context):
    payload = {"requestedMessage": "MeterValues", "connectorId": c.connectors + 1}
    await c.call("TriggerMessage", payload, "Rejected", errors=ANY_ERROR)


ANY_ERROR = (
    "NotImplemented",
    "NotSupported",
    "InternalError",
    "ProtocolError",
    "SecurityError",
    "FormationViolation",
    "PropertyConstraintViolation",
    "OccurenceConstraintViolation",
    "TypeConstraintViolation",
    "GenericError",
)


# 2.23 Smart charging


def _profile(
    c: Context,
    number: int,
    purpose: str,
    periods: list[tuple],
    duration: int,
    *,
    level: int = 0,
    early: bool = False,
    valid: int | None = None,
) -> dict:
    """A charging profile. ``early`` starts it "max time deviation" ago, so that it is
    surely active, and the document's tables count from there."""
    start = timeutil.now().astimezone(timezone.utc)
    if early:
        start -= timedelta(seconds=c.deviation)
    unit = c.v["rate_unit"]
    profile = {
        "chargingProfileId": number,
        "stackLevel": level,
        "chargingProfilePurpose": purpose,
        "chargingProfileKind": "Absolute",
        "chargingSchedule": {
            "duration": duration,
            "startSchedule": iso(start),
            "chargingRateUnit": unit,
            "chargingSchedulePeriod": [
                {
                    "startPeriod": at,
                    "limit": limit * 1000 if unit == "W" else limit,
                    "numberPhases": c.v["phases"],
                }
                for at, limit in periods
            ],
        },
    }
    if valid is not None:
        profile["validFrom"] = iso(start)
        end = timeutil.now().astimezone(timezone.utc) + timedelta(
            seconds=c.deviation + valid
        )
        profile["validTo"] = iso(end)
    return profile


def _started(profile: dict) -> datetime:
    return parse_time(profile["chargingSchedule"]["startSchedule"])


async def _composite(c: Context, duration: int) -> tuple[datetime, list[tuple]]:
    """Ask for the composite schedule, and check everything but the limits."""
    unit = c.v["rate_unit"]
    asked = timeutil.now().astimezone(timezone.utc)
    answer = await c.call(
        "GetCompositeSchedule",
        {"connectorId": c.connector, "duration": duration, "chargingRateUnit": unit},
        "Accepted",
    )
    payload = answer.payload
    c.equal("GetCompositeSchedule connectorId", payload.get("connectorId"), c.connector)
    schedule = payload.get("chargingSchedule")
    if not isinstance(schedule, dict):
        raise Failed("GetCompositeSchedule.conf has no chargingSchedule")
    c.equal("duration", schedule.get("duration"), duration)
    c.equal("chargingRateUnit", schedule.get("chargingRateUnit"), unit)
    text = payload.get("scheduleStart") or schedule.get("startSchedule")
    start = parse_time(text)
    if start is None:
        raise Failed(f"The schedule has no readable start: {text!r}")
    off = abs((start - asked).total_seconds())
    c.check(
        off <= c.deviation + 1,
        "The schedule starts now",
        f"The schedule starts {off:.0f} s away from now (limit {c.deviation} s)",
    )
    scale = 1000 if unit == "W" else 1
    periods: list[tuple] = []
    for period in schedule.get("chargingSchedulePeriod") or []:
        limit = period.get("limit", 0) / scale
        if not periods or periods[-1][1] != limit:  # equal neighbours are one period
            periods.append((period.get("startPeriod"), limit))
    return start, periods


def _compare(c: Context, got: list[tuple], wanted: list[tuple]) -> None:
    def show(periods):
        return ", ".join(
            f"{at:g} s: {limit:g} {c.v['rate_unit']}" for at, limit in periods
        )

    allowed = c.deviation + 1
    same = len(got) == len(wanted) and all(
        abs(a[0] - b[0]) <= allowed and abs(a[1] - b[1]) < 0.05
        for a, b in zip(got, wanted)
    )
    c.check(
        same,
        f"The schedule is right: {show(got)}",
        f"The schedule is {show(got) or 'empty'}. Expected {show(wanted)}",
    )


async def _one_limit(c: Context, purpose: str, **extra) -> None:
    duration = c.v["schedule_duration"]
    profile = _profile(
        c, 1, purpose, [(0, 6)], duration + c.deviation, level=c.v["stack_level"]
    )
    profile.update(extra)
    await c.set_profile(c.connector, profile)
    _, periods = await _composite(c, duration)
    _compare(c, periods, [(0, 6)])


@case(
    "TC_056_CS",
    "A default limit",
    "Smart charging",
    "M",
    "A default profile is taken, and shows in the composite schedule.",
    when=[SMART],
)
async def default_profile(c: Context):
    await _one_limit(c, "TxDefaultProfile")


@case(
    "TC_057_CS",
    "A limit for the session",
    "Smart charging",
    "M",
    "A profile for the running session is taken, and shows in the composite schedule.",
    needs=["car"],
    when=[SMART],
)
async def session_profile(c: Context):
    await c.charging()
    await _one_limit(c, "TxProfile", transactionId=c.transaction_id)


@case(
    "TC_058_1_CS",
    "A session limit without a session",
    "Smart charging",
    "M",
    "A profile for a session is refused when none is running.",
    when=[SMART],
)
async def session_profile_idle(c: Context):
    profile = _profile(c, 1, "TxProfile", [(0, 6)], c.v["schedule_duration"])
    profile["transactionId"] = UNKNOWN_ID
    await c.set_profile(
        c.connector, profile, "Rejected", errors=("PropertyConstraintViolation",)
    )


@case(
    "TC_058_2_CS",
    "A limit for the wrong session",
    "Smart charging",
    "M",
    "A profile with another session's ID is refused.",
    needs=["car"],
    when=[SMART],
)
async def session_profile_wrong(c: Context):
    await c.charging()
    profile = _profile(c, 1, "TxProfile", [(0, 6)], c.v["schedule_duration"])
    profile["transactionId"] = UNKNOWN_ID
    await c.set_profile(c.connector, profile, "Rejected")


@case(
    "TC_082_CS",
    "A default limit during a session",
    "Smart charging",
    "M",
    "A default profile also applies to the session that is already running.",
    needs=["car"],
    when=[SMART],
)
async def default_profile_charging(c: Context):
    await c.charging()
    await _one_limit(c, "TxDefaultProfile")


@case(
    "TC_066_CS",
    "Combine three profiles",
    "Smart charging",
    "M",
    "The charger's maximum, the default and the session's profile are combined into "
    "the right schedule.",
    needs=["car"],
    when=[SMART],
)
async def composite_schedule(c: Context):
    d = c.deviation
    await c.charging()
    top = _profile(c, 1, "ChargePointMaxProfile", [(0, 10)], 86400 + d, early=True)
    await c.set_profile(0, top)
    default = _profile(
        c,
        2,
        "TxDefaultProfile",
        [(0, 6), (60, 10), (120, 8), (180, 15), (260, 8)],
        300 + d,
        early=True,
        valid=401,
    )
    await c.set_profile(c.connector, default)
    session = _profile(
        c,
        3,
        "TxProfile",
        [(0, 8), (50, 11), (140, 16), (200, 6), (240, 12)],
        260 + d,
        early=True,
        valid=401,
    )
    session["transactionId"] = c.transaction_id
    await c.set_profile(c.connector, session)
    start, periods = await _composite(c, 400)
    x = (start - _started(session)).total_seconds()
    y = (start - _started(default)).total_seconds()
    wanted = [
        (0, 8),
        (50 - x, 10),
        (200 - x, 6),
        (240 - x, 10),
        (260 - x + d, 8),
        (300 - y + d, 10),
    ]
    _compare(c, periods, wanted)


@case(
    "TC_067_CS",
    "Remove profiles",
    "Smart charging",
    "M",
    "Profiles can be removed by ID, by purpose and level, and all together.",
    when=[SMART],
)
async def clear_profiles(c: Context):
    d = c.deviation
    first = _profile(
        c,
        1,
        "TxDefaultProfile",
        [(0, 6), (60, 8), (200, 10)],
        400 + d,
        level=1,
        early=True,
    )
    second = _profile(
        c, 2, "TxDefaultProfile", [(0, 7), (100, 9)], 400 + d, early=True, valid=401
    )
    top = _profile(
        c, 3, "ChargePointMaxProfile", [(0, 11), (200, 12)], 86400 + d, early=True
    )
    await c.set_profile(c.connector, first)
    await c.set_profile(c.connector, second)
    await c.set_profile(0, top)

    await c.call("ClearChargingProfile", {"id": 1}, "Accepted")
    start, periods = await _composite(c, 350)
    x = (start - _started(second)).total_seconds()
    _compare(c, periods, [(0, 7), (100 - x, 9)])

    payload = {"chargingProfilePurpose": "TxDefaultProfile", "stackLevel": 0}
    await c.call("ClearChargingProfile", payload, "Accepted")
    start, periods = await _composite(c, 350)
    y = (start - _started(top)).total_seconds()
    _compare(c, periods, [(0, 11), (200 - y, 12)])

    await c.call("ClearChargingProfile", {}, "Accepted")
    _, periods = await _composite(c, 350)
    c.check(
        len(periods) == 1,
        f"Only the charger's own limit is left: {periods[0][1] if periods else ''}",
        f"There is still more than the charger's own limit: {periods}",
    )


@case(
    "TC_072_CS",
    "Stack two profiles",
    "Smart charging",
    "M",
    "The profile with the higher level wins, and the lower one follows after it.",
    when=[SMART],
)
async def stacked_profiles(c: Context):
    d = c.deviation
    low = _profile(
        c,
        1,
        "TxDefaultProfile",
        [(0, 6), (100, 8), (200, 10)],
        400 + d,
        early=True,
        valid=401,
    )
    high = _profile(
        c,
        2,
        "TxDefaultProfile",
        [(0, 7), (100, 9)],
        150 + d,
        level=1,
        early=True,
        valid=401,
    )
    await c.set_profile(c.connector, low)
    await c.set_profile(c.connector, high)
    start, periods = await _composite(c, 350)
    x = (start - _started(high)).total_seconds()
    y = (start - _started(low)).total_seconds()
    wanted = [(0, 7), (100 - x, 9), (150 - x + d, 8), (200 - y, 10)]
    _compare(c, periods, wanted)


@case(
    "TC_059_CS",
    "Remote start with a limit",
    "Smart charging",
    "M",
    "A session started with a profile follows it.",
    needs=["car"],
    when=[SMART],
)
async def remote_start_profile(c: Context):
    duration = c.v["schedule_duration"]
    # Long enough to still be active after the time it takes to plug in the car.
    length = duration + c.deviation + c.v["manual_timeout"]
    level = c.v["stack_level"]
    profile = _profile(c, 1, "TxProfile", [(0, 6)], length, level=level)
    c.profiles_sent = True
    await c.charging(profile=profile)
    _, periods = await _composite(c, duration)
    _compare(c, periods, [(0, 6)])


@case(
    "TC_060_CS",
    "Remote start with the wrong kind of limit",
    "Smart charging",
    "M",
    "A remote start with a profile that isn't for a session is refused.",
    when=[SMART],
)
async def remote_start_wrong_profile(c: Context):
    duration = c.v["schedule_duration"]
    profile = _profile(c, 1, "TxDefaultProfile", [(0, 6)], duration)
    c.profiles_sent = True
    await c.call(
        "RemoteStartTransaction",
        {"connectorId": c.connector, "idTag": c.tag1, "chargingProfile": profile},
        "Rejected",
        errors=("PropertyConstraintViolation",),
    )


# 2.24 Vendor messages


@case(
    "TC_062_CS",
    "An unknown vendor message",
    "Vendor messages",
    "M",
    "It answers a vendor message it doesn't know, and doesn't accept it.",
)
async def data_transfer(c: Context):
    payload = {"vendorId": "org.example.unknown-vendor", "messageId": "Test"}
    refused = ("Rejected", "UnknownMessageId", "UnknownVendorId")
    answer = await c.call("DataTransfer", payload, (*refused, "Accepted"))
    if answer.status == "Accepted":
        c.warn("Accepting an unknown vendor is allowed, but it isn't right")


# 2.25 Security


def _password_matches(c: Context, password: bytes, what: str) -> None:
    basic = c.handshakes[-1]
    if basic is None:
        c.bad(f"It connected without a Basic auth header ({what})")
        return
    user, sent = basic
    c.equal("Basic auth user name", user, c.station_id)
    right = secrets.compare_digest(sent, password)
    c.check(right, f"It used {what}", f"It connected, but not with {what}")


def _as_bytes(password: str) -> bytes:
    """32 to 40 hex digits stand for the bytes of the password, as in the OCTT."""
    if 32 <= len(password) <= 40:
        try:
            return bytes.fromhex(password)
        except ValueError:
            pass
    return password.encode("utf-8")


@case(
    "TC_073_CS",
    "Change the Basic auth password",
    "Security",
    "M",
    "It takes a new password, and reconnects with it.",
    needs=["setup"],
    when=[SECURITY],
    values=[PASSWORD],
)
async def new_password(c: Context):
    passwords = [b"OCA_OCTT_admin_test", secrets.token_bytes(20)]
    configured = _as_bytes(c.password)
    try:
        for password in passwords:
            await _set_password(c, password)
            _password_matches(c, password, "the new password")
    finally:
        # Never leave the charger with a password only this test knew.
        await _set_password(c, configured)
        c.info("The configured password is set again")


async def _set_password(c: Context, password: bytes) -> None:
    count = len(c.handshakes) + 1
    payload = {"key": "AuthorizationKey", "value": password.hex().upper()}
    await c.call("ChangeConfiguration", payload, "Accepted")
    await c.wait_connected(count)


def _installed_root(c: Context, answer: dict, root: dict) -> dict | None:
    for item in answer.get("certificateHashData") or []:
        hashes = root["hashes"].get(item.get("hashAlgorithm")) or {}
        if hashes and all(
            str(item.get(name)).lower() == value for name, value in hashes.items()
        ):
            number = str(item.get("serialNumber")).lower().lstrip("0")
            if number == root["serialNumber"].lstrip("0"):
                return item
    return None


async def _install(c: Context, kind: str) -> None:
    root = TEST_ROOTS[kind]
    await c.install_root(kind, root)
    payload = {"certificateType": kind}
    answer = await c.call("GetInstalledCertificateIds", payload, "Accepted")
    c.check(
        _installed_root(c, answer.payload, root),
        "The certificate is listed, with the right hashes",
        "The certificate isn't listed, or its hashes are wrong",
    )


@case(
    "TC_075_1_CS",
    "Install a manufacturer root certificate",
    "Security",
    "M",
    "It installs a root certificate for firmware, and lists it.",
    needs=["certificate"],
    when=[SECURITY],
)
async def install_manufacturer_root(c: Context):
    await _install(c, "ManufacturerRootCertificate")


@case(
    "TC_075_2_CS",
    "Install a central system root certificate",
    "Security",
    "M",
    "It installs a root certificate for the CSMS, and lists it.",
    needs=["certificate"],
    when=[SECURITY],
)
async def install_central_root(c: Context):
    await _install(c, "CentralSystemRootCertificate")


@case(
    "TC_076_CS",
    "Delete a certificate",
    "Security",
    "M",
    "It deletes the chosen certificate, and no longer lists it.",
    needs=["certificate"],
    when=[SECURITY],
)
async def delete_certificate(c: Context):
    kind = "CentralSystemRootCertificate"
    root = TEST_ROOTS[kind]
    await c.install_root(kind, root)
    payload = {"certificateType": kind}
    answer = await c.call("GetInstalledCertificateIds", payload, "Accepted")
    item = _installed_root(c, answer.payload, root)
    if item is None:
        raise Failed("The installed certificate isn't listed, or its hashes are wrong")
    await c.call("DeleteCertificate", {"certificateHashData": item}, "Accepted")
    c.installed_roots.clear()
    answer = await c.call(
        "GetInstalledCertificateIds", payload, ("Accepted", "NotFound")
    )
    c.check(
        _installed_root(c, answer.payload, root) is None,
        "The certificate is gone",
        "The certificate is still listed",
    )


@case(
    "TC_079_CS",
    "Upload the security log",
    "Security",
    "M",
    "It uploads its security log, and reports each step.",
    needs=["setup"],
    when=[SECURITY],
    values=[UPLOAD],
)
async def security_log(c: Context):
    request = random.randint(1, 1_000_000)
    payload = {
        "logType": "SecurityLog",
        "requestId": request,
        "log": {"remoteLocation": c.v["upload_url"]},
    }
    await c.call("GetLog", payload, "Accepted")
    for status in ("Uploading", "Uploaded"):
        await _upload_status(c, "LogStatusNotification", status, requestId=request)


async def _signed_update(c: Context, signature: str) -> None:
    payload = {
        "requestId": random.randint(1, 1_000_000),
        "firmware": {
            "location": c.v["firmware_url"],
            "retrieveDateTime": iso(timeutil.now().astimezone(timezone.utc)),
            "signingCertificate": c.v["signing_certificate"],
            "signature": signature,
        },
    }
    await c.call("SignedUpdateFirmware", payload, "Accepted")
    for status in ("Downloading", "Downloaded"):
        await _firmware_status(c, status, signed=True)


SIGNING = ("signing_certificate", "firmware signing certificate")


@case(
    "TC_080_CS",
    "Update with signed firmware",
    "Security",
    "M",
    "It checks the signature, installs the firmware and reports each step.",
    needs=["firmware"],
    when=[SECURITY, FIRMWARE],
    values=[FIRMWARE_URL, SIGNING, ("signature", "firmware signature")],
    start="unplugged",
)
async def signed_firmware(c: Context):
    await _signed_update(c, c.v["signature"])
    for status in ("SignatureVerified", "Installing"):
        await _firmware_status(c, status, signed=True)
    await _installed(c, signed=True)


@case(
    "TC_081_CS",
    "Refuse a wrong firmware signature",
    "Security",
    "M",
    "It doesn't install firmware with a wrong signature, and reports it.",
    needs=["firmware"],
    when=[SECURITY, FIRMWARE],
    values=[FIRMWARE_URL, SIGNING, ("bad_signature", "a wrong firmware signature")],
    start="unplugged",
)
async def signed_firmware_invalid(c: Context):
    await _signed_update(c, c.v["bad_signature"])
    await _firmware_status(c, "InvalidSignature", signed=True)
    await c.expect(
        "SecurityEventNotification",
        lambda p: p.get("type") == "InvalidFirmwareSignature",
        what="InvalidFirmwareSignature",
    )


@case(
    "TC_085_CS",
    "Basic auth",
    "Security",
    "M",
    "It connects with its own ID and the configured password.",
    needs=["setup"],
    when=[SECURITY],
    values=[PASSWORD],
    start="unplugged",
)
async def basic_auth(c: Context):
    count = len(c.handshakes) + 1
    await c.call("Reset", {"type": "Hard"}, "Accepted")
    await c.wait_connected(count)
    _password_matches(c, _as_bytes(c.password), "the configured password")
    await c.expect("BootNotification", timeout=c.v["reboot_timeout"])
    await c.expect_all(c.every_connector("Available", "Available"))


async def _not_here(c: Context):
    raise Inconclusive(NEEDS_TLS)


for _id, _name, _level, _purpose in (
    (
        "TC_074_CS",
        "Renew the charger's certificate",
        "M",
        "It asks for a new certificate, and reconnects with it (profile 3).",
    ),
    (
        "TC_077_CS",
        "Report a wrong charger certificate",
        "M",
        "It refuses a wrong certificate, and reports a security event (profile 3).",
    ),
    (
        "TC_078_CS",
        "Report a wrong server certificate",
        "M",
        "It refuses to connect to a server with a wrong certificate, and reports it.",
    ),
    (
        "TC_083_CS",
        "Raise the security profile",
        "C",
        "It changes to a higher security profile, and doesn't go back by itself.",
    ),
    (
        "TC_084_CS",
        "Refuse a lower security profile",
        "C",
        "It refuses to change to a lower security profile.",
    ),
    (
        "TC_086_CS",
        "Secure connection, server certificate",
        "M",
        "It connects over TLS 1.2 or higher, and checks the server's certificate.",
    ),
    (
        "TC_087_CS",
        "Secure connection, client certificate",
        "M",
        "It identifies itself with its own certificate (profile 3).",
    ),
):
    case(_id, _name, "Security", _level, _purpose, when=[SECURITY], blocked=NEEDS_TLS)(
        _not_here
    )
