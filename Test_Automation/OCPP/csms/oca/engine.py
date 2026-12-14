"""Runs the test cases against one charge point.

A case is an async function that gets a Context. It sends commands, waits for messages,
asks the tester to do things at the charger, and checks what comes back. Everything here
runs in the CSMS's own event loop, so no message can slip past between two steps. The
web threads only start and stop a run, answer a prompt, and read a snapshot.
"""

from __future__ import annotations

import asyncio
import copy
import json
import logging
import re
import threading
import time
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from pathlib import Path

from rootline_common import timeutil

LOGGER = logging.getLogger("csms")

PASS, FAIL, INCONC, NOT_APPLICABLE = "PASS", "FAIL", "INCONC", "N/A"
MAX_MESSAGES = 400  # kept per case, as evidence for the report
MAX_RAW = 4000
PLUGGED = ("Preparing", "Charging", "SuspendedEV", "SuspendedEVSE", "Finishing")
CHARGING_TIMEOUT_S = 60  # a car may take its time to draw power
DEFAULT_TAG, DEFAULT_TAG_2 = "TEST-TAG", "TEST-TAG-2"


class Verdict(Exception):
    """Ends a case early."""

    verdict = INCONC


class Failed(Verdict):
    verdict = FAIL


class Inconclusive(Verdict):
    verdict = INCONC


class NotApplicable(Verdict):
    verdict = NOT_APPLICABLE


@dataclass
class Message:
    """A request from the charge point."""

    id: str
    action: str
    payload: dict
    at: float  # time.monotonic(), for intervals as the CSMS sees them
    used: bool = False


@dataclass
class Answer:
    """The charge point's answer to a command: a payload, or a CALLERROR code."""

    payload: dict = field(default_factory=dict)
    error: str | None = None

    @property
    def status(self):
        return self.payload.get("status")


@dataclass
class Overrides:
    """How the CSMS answers this charge point while a case runs, instead of the
    settings on the screen."""

    boot: list[dict] = field(default_factory=list)  # in turn; the last one stays
    tags: dict[str, dict] = field(default_factory=dict)
    other_tags: dict = field(default_factory=lambda: {"status": "Accepted"})

    def boot_answer(self) -> dict | None:
        if not self.boot:
            return None
        return self.boot.pop(0) if len(self.boot) > 1 else self.boot[0]

    def tag(self, id_tag: str) -> dict:
        return self.tags.get(id_tag, self.other_tags)


def iso(moment: datetime) -> str:
    return moment.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def parse_time(text) -> datetime | None:
    try:
        moment = datetime.fromisoformat(str(text))
    except ValueError:
        return None
    return moment if moment.tzinfo else moment.replace(tzinfo=timezone.utc)


def _brief(payload: dict) -> str:
    text = json.dumps(payload, ensure_ascii=False)
    return text if len(text) <= 300 else text[:300] + " ..."


class Context:
    """What a test case works with."""

    def __init__(self, runner: "Runner", case, station_id: str, features: dict):
        self.runner = runner
        self.case = case
        self.station_id = station_id
        self.features = features
        self.v = runner.settings.values()
        self.password = runner.settings.password
        self.connector = self.v["connector_id"]
        self.tag1 = self.v["tag1"] or DEFAULT_TAG
        self.tag2 = self.v["tag2"] or DEFAULT_TAG_2
        self.deviation = self.v["deviation"]
        self.inbox: list[Message] = []
        self.answers: dict[str, dict] = {}
        self.messages: list[dict] = []
        self.steps: list[dict] = []
        self.timings: dict[str, float] = {}
        self.failed = False
        self.restoring = False
        self.anchor = 0
        self.prompt: dict | None = None
        self.prompt_answer: str | None = None
        self.transaction_id: int | None = None
        self.last_start: Message | None = None
        self.handshakes: list[tuple[str, bytes] | None] = []
        self.changed = asyncio.Event()
        self.overrides = Overrides(
            boot=[{"status": "Accepted"}],
            tags={self.v["invalid_tag"]: {"status": "Invalid"}},
        )
        # What restore() has to put back.
        self.config_before: dict[str, str] = {}
        self._reservations: set[int] = set()
        self.profiles_sent = self._list_sent = False
        self._unavailable: set[int] = set()
        self.installed_roots: list[dict] = []

    # The log of the case

    def _step(self, state: str, text: str) -> None:
        self.steps.append(
            {"t": iso(timeutil.now().astimezone(timezone.utc)), "state": state}
        )
        self.steps[-1]["text"] = text

    def info(self, text: str) -> None:
        self._step("info", text)

    def warn(self, text: str) -> None:
        self._step("warn", text)

    def ok(self, text: str) -> None:
        self._step("ok", text)

    def bad(self, text: str) -> None:
        """A failed check. The case goes on, to find everything that is wrong."""
        self.failed = True
        self._step("fail", text)

    def check(self, condition, good: str, bad: str) -> bool:
        if condition:
            self.ok(good)
        else:
            self.bad(bad)
        return bool(condition)

    def equal(self, what: str, got, *wanted) -> bool:
        names = " or ".join("omitted" if w is None else repr(w) for w in wanted)
        shown = "omitted" if got is None else repr(got)
        return self.check(
            got in wanted, f"{what} is {shown}", f"{what} is {shown}, expected {names}"
        )

    # The connection

    @property
    def store(self):
        return self.runner.store

    def station(self) -> dict:
        return self.store.station(self.station_id) or {}

    def live(self):
        return self.runner.server.live_station(self.station_id)

    def status(self, connector: int | None = None) -> str | None:
        number = self.connector if connector is None else connector
        found = self.station().get("connectors", {}).get(str(number)) or {}
        return found.get("status")

    @property
    def plugged(self) -> bool:
        return self.status() in PLUGGED

    @property
    def connectors(self) -> int:
        item = self.station().get("config", {}).get("NumberOfConnectors") or {}
        try:
            return max(1, min(100, int(item.get("value"))))
        except (TypeError, ValueError):
            known = self.station().get("connectors", {})
            return max([1, *(int(k) for k in known if k.isdigit())])

    async def _wait(self, find, timeout: float, after_done: float | None = None):
        """The first value ``find`` gives, or None when the time is up.

        With a prompt showing, "Done" starts the shorter ``after_done`` time: the tester
        has acted, so it is now the charge point's turn.
        """
        end = time.monotonic() + timeout
        self.prompt_answer = None
        while True:
            if self.runner.stopping() and not self.restoring:
                # A cancellation can get lost in the library, so it is checked here too.
                raise asyncio.CancelledError
            found = find()
            if found is not None:
                return found
            if self.prompt_answer == "skip":
                raise Inconclusive("The tester couldn't do: " + self.prompt["text"])
            if self.prompt_answer == "done" and after_done is not None:
                end = time.monotonic() + after_done
                self.prompt_answer = "waiting"
            left = end - time.monotonic()
            if left <= 0:
                return None
            self.changed.clear()
            try:
                await asyncio.wait_for(self.changed.wait(), min(left, 1))
            except asyncio.TimeoutError:
                pass

    def _show(self, text: str, action: str, button: str) -> None:
        self.info(f"Asked the tester: {text}")
        self.prompt = {
            "id": self.runner.next_prompt_id(),
            "text": text,
            "action": action,
            "button": button,
        }

    async def confirm(self, text: str, action: str) -> None:
        """Ask for something no message proves. Goes on when the tester says so."""
        self._show(text, action, "Done")
        try:
            done = await self._wait(
                lambda: True if self.prompt_answer == "done" else None,
                self.v["manual_timeout"],
            )
        finally:
            self.prompt = None
        if not done:
            raise Inconclusive(f"The tester didn't answer: {text}")

    async def pause(self, seconds: float, why: str) -> None:
        self.info(f"Waiting {seconds:g} s: {why}")
        await self._wait(lambda: None, seconds)

    # Messages from the charge point

    def find(self, action: str, test=None):
        for message in self.inbox[self.anchor :]:
            if message.action == action and not message.used:
                if test is None or test(message.payload):
                    return message
        return None

    def start_here(self) -> None:
        """Ignore what came before this moment."""
        self.anchor = len(self.inbox)

    def start_after(self, message: Message) -> None:
        self.anchor = next(i for i, m in enumerate(self.inbox) if m is message) + 1

    async def expect(
        self,
        action: str,
        test=None,
        *,
        what: str = "",
        ask: tuple[str, str] | None = None,
        timeout: float | None = None,
        optional: bool = False,
    ) -> Message | None:
        """Wait for a request. ``ask`` is (text for the tester, name of the action)."""
        patience = timeout or self.v["message_timeout"]
        if ask:
            self._show(*ask, "I've done this")
        try:
            message = await self._wait(
                lambda: self.find(action, test),
                self.v["manual_timeout"] if ask else patience,
                patience,
            )
            waited_for_tester = ask and self.prompt_answer != "waiting"
        finally:
            self.prompt = None
        name = f"{action}.req{f' ({what})' if what else ''}"
        if message is None:
            if optional:
                return None
            if waited_for_tester:
                raise Inconclusive(
                    f"No {name} arrived, and the tester didn't confirm: {ask[0]}"
                )
            raise Failed(f"No {name} within {patience:g} s")
        message.used = True
        self.ok(f"Received {name}")
        await self.answered(message)  # by then the CSMS has also taken note of it
        return message

    async def expect_status(
        self,
        statuses,
        connector: int | None = None,
        *,
        ask: tuple[str, str] | None = None,
        timeout: float | None = None,
        optional: bool = False,
    ) -> Message | None:
        """Wait for a StatusNotification with one of the statuses. Others on the way are
        noted, as the OCTT shows them to the tester."""
        number = self.connector if connector is None else connector
        wanted = (statuses,) if isinstance(statuses, str) else tuple(statuses)
        start = self.anchor

        def others():
            return [
                m
                for m in self.inbox[start:]
                if m.action == "StatusNotification"
                and not m.used
                and m.payload.get("connectorId") == number
                and m.payload.get("status") not in wanted
            ]

        names = " or ".join(wanted)
        try:
            message = await self.expect(
                "StatusNotification",
                lambda p: p.get("connectorId") == number and p.get("status") in wanted,
                what=f"connector {number}: {names}",
                ask=ask,
                timeout=timeout,
                optional=optional,
            )
        except Verdict as end:
            seen = [m.payload.get("status") for m in others()]
            if seen:
                raise type(end)(
                    f"{end}. Connector {number} reported {', '.join(map(str, seen))}"
                ) from None
            raise
        if message is not None:
            for other in others():
                if other.at <= message.at:
                    other.used = True
                    text = other.payload.get("status")
                    self.warn(f"Connector {number} also reported {text} on the way")
            if len(wanted) > 1:
                self.info(f"The status is {message.payload.get('status')}")
        return message

    async def expect_all(self, wanted: dict[int, tuple], timeout=None) -> None:
        """The status of every connector, and connector 0, as sent after a boot."""
        for number, statuses in wanted.items():
            await self.expect_status(statuses, number, timeout=timeout)

    def every_connector(self, mine, others) -> dict[int, tuple]:
        def as_tuple(value):
            return (value,) if isinstance(value, str) else tuple(value)

        wanted = {n: as_tuple(others) for n in range(self.connectors + 1)}
        wanted[self.connector] = as_tuple(mine)
        return wanted

    async def absent(self, action: str, seconds: float, test=None) -> bool:
        """Check that a request does not arrive."""
        message = await self._wait(lambda: self.find(action, test), seconds)
        if message:
            message.used = True
        return self.check(
            message is None,
            f"No {action}.req within {seconds:g} s, as it should be",
            f"{action}.req arrived, and it must not: "
            f"{_brief(message.payload) if message else ''}",
        )

    async def answered(self, message: Message) -> dict:
        """What the CSMS answered to a request, such as the transaction ID it gave."""
        end = time.monotonic() + 5
        while message.id not in self.answers and time.monotonic() < end:
            await asyncio.sleep(0.005)
        return self.answers.get(message.id) or {}

    # Commands to the charge point

    async def call(
        self,
        action: str,
        payload: dict,
        want=None,
        *,
        errors: tuple = (),
        keep_anchor: bool = False,
        quiet: bool = False,
    ) -> Answer:
        """Send a command. ``want`` lists the statuses that pass, and ``errors`` the
        CALLERROR codes the test case accepts instead."""
        if not keep_anchor:
            self.start_here()
        if self.live() is None:
            await self.wait_connected()
        self.info(f"Sent {action}.req {self._masked(_brief(payload))}")
        started = time.monotonic()
        result = await self.live().send_command(action, payload)
        seconds = time.monotonic() - started
        outcome = result["outcome"]
        if outcome == "timeout":
            raise Failed(result["error"])
        if outcome == "not_sent" and "connect" in result["error"]:
            raise Failed(f"The charger disconnected before it answered {action}")
        if outcome == "not_sent":
            raise Inconclusive(f"{action} was not sent: {result['error']}")
        self.measure("Longest answer to a command", seconds)
        if outcome == "call_error":
            code = result["error"].split(":", 1)[0]
            if code in errors:
                self.ok(f"{action} was refused with CALLERROR {code}, which is allowed")
                return Answer(error=code)
            if want is None and not quiet:
                raise Failed(f"{action} was answered with CALLERROR {result['error']}")
            if want is not None:
                raise Failed(
                    f"{action} was answered with CALLERROR {result['error']}, "
                    f"expected {self._names(want)}"
                )
            return Answer(error=code)
        if result.get("problem"):
            self.bad(result["problem"])
        answer = Answer(
            result["payload"] if isinstance(result["payload"], dict) else {}
        )
        if want is not None:
            wanted = (want,) if isinstance(want, str) else tuple(want)
            if answer.status not in wanted:
                raise Failed(
                    f"{action}.conf status is {answer.status!r}, "
                    f"expected {self._names(want)}"
                )
            self.ok(f"{action}.conf status is {answer.status}")
        return answer

    @staticmethod
    def _names(want) -> str:
        return want if isinstance(want, str) else " or ".join(want)

    def _masked(self, text: str) -> str:
        """The configured password stays out of the results and the report."""
        if self.password:
            for secret in (self.password, self.password.encode().hex()):
                text = re.sub(re.escape(secret), "******", text, flags=re.IGNORECASE)
        return text

    def measure(self, name: str, seconds: float) -> None:
        self.timings[name] = round(max(seconds, self.timings.get(name, 0)), 2)

    async def wait_connected(self, count: int | None = None) -> None:
        """Until the charge point is connected, or has connected ``count`` times."""
        limit = self.v["reboot_timeout"]

        def ready():
            enough = count is None or len(self.handshakes) >= count
            return True if enough and self.live() is not None else None

        if ready() is None:
            self.info("Waiting for the charger to connect")
        if not await self._wait(ready, limit):
            raise Failed(f"The charger didn't connect within {limit:g} s")

    async def go_offline(self) -> None:
        """Cut the connection and refuse new ones, as if the network were gone."""
        self.info("Connection cut: the CSMS refuses this charger until further notice")
        await self.runner.server.block(self.station_id)

    async def go_online(self, keep_anchor: bool = False) -> None:
        if not keep_anchor:
            self.start_here()
        count = len(self.handshakes) + 1
        self.runner.server.unblock(self.station_id)
        self.info("Connection allowed again")
        await self.wait_connected(count)
        self.ok("The charger reconnected")

    # Configuration

    async def get_config(self, key: str) -> dict | None:
        answer = await self.call("GetConfiguration", {"key": [key]})
        for item in answer.payload.get("configurationKey") or []:
            if item.get("key") == key:
                return item
        return None

    async def keep_config(self, key: str) -> None:
        """Remember a value the case may change by the way, to put it back."""
        item = await self.get_config(key)
        if item and not item.get("readonly") and item.get("value") is not None:
            self.config_before.setdefault(key, str(item["value"]))

    async def is_true(self, key: str) -> bool:
        item = await self.get_config(key)
        return str((item or {}).get("value")).strip().lower() == "true"

    async def set_config(self, key: str, value, optional: bool = False) -> bool:
        """Prepare a configuration value. restore() puts the old one back."""
        text = str(value).lower() if isinstance(value, bool) else str(value)
        item = await self.get_config(key)
        if item is None:
            if optional:
                self.info(f"{key} isn't implemented, which is allowed")
                return False
            raise Failed(f"{key} isn't implemented, and this test needs it")
        before = str(item.get("value") or "")
        if before.strip().lower() == text.lower():
            return True
        if item.get("readonly"):
            if optional:
                self.warn(f"{key} is read-only and stays {before!r}")
                return False
            raise NotApplicable(f"{key} is read-only with value {before!r}")
        self.config_before.setdefault(key, before)
        answer = await self.call(
            "ChangeConfiguration",
            {"key": key, "value": text},
            ("Accepted", "RebootRequired"),
        )
        if answer.status == "RebootRequired":
            await self.reboot()
        return True

    async def reboot(self) -> None:
        await self.call("Reset", {"type": "Hard"}, "Accepted")
        await self.expect("BootNotification", timeout=self.v["reboot_timeout"])
        await self.pause(min(5, self.v["message_timeout"]), "settling after the boot")

    # Reusable states of the test case document

    async def authorized(self, tag: str | None = None, card: int = 1) -> None:
        """State "Authorized": the card is presented and accepted."""
        tag = tag or self.tag1
        was_preparing = self.status() == "Preparing"
        message = await self.expect(
            "Authorize", ask=(f"Tap card {card} ({tag}) on the charger", f"tap{card}")
        )
        self.equal("Authorize idTag", message.payload.get("idTag"), tag)
        if not was_preparing:
            await self.expect_status("Preparing")

    async def charging(
        self,
        tag: str | None = None,
        *,
        authorize: str = "normal",
        reservation: int | None = None,
        profile: dict | None = None,
    ) -> Message:
        """State "Charging": a remote start, then the car is plugged in.

        If the car is still plugged in from the case before, it stays that way, and the
        Preparing status the charge point then has no reason to send is not expected.
        ``authorize``: normal (follows AuthorizeRemoteTxRequests), optional, forbidden.
        """
        tag = tag or self.tag1
        asks_first = await self.is_true("AuthorizeRemoteTxRequests")
        plugged = self.plugged
        payload = {"connectorId": self.connector, "idTag": tag}
        if profile:
            payload["chargingProfile"] = profile
        if plugged:
            self.info("The car is already plugged in, so it stays plugged in")
            answer = await self.call("RemoteStartTransaction", payload)
            if answer.status != "Accepted":
                self.info("Refused with the car plugged in since the last session")
                await self.unplug()
                plugged = False
        if not plugged:
            await self.call("RemoteStartTransaction", payload, "Accepted")
        else:
            self.ok("RemoteStartTransaction.conf status is Accepted")
        started = time.monotonic()
        if authorize == "normal" and asks_first:
            message = await self.expect("Authorize")
            self.equal("Authorize idTag", message.payload.get("idTag"), tag)
        if not plugged:
            await self.expect_status("Preparing")
        start = await self.expect_start(tag, plugged, reservation)
        if plugged:
            self.measure("Remote start to StartTransaction", start.at - started)
        if authorize == "forbidden":
            self.check(
                self.find("Authorize") is None,
                "No Authorize.req was sent: the tag was already known to the charger",
                "Authorize.req was sent, although the charger already knew the tag",
            )
        return start

    async def expect_start(
        self, tag: str | None, plugged: bool, reservation: int | None = None
    ) -> Message:
        """StartTransaction and the status Charging, which may come in either order."""
        ask = None if plugged else (f"Plug in the car (connector {self.connector})",)
        start = await self.expect(
            "StartTransaction", ask=(*ask, "plug") if ask else None
        )
        self.equal(
            "StartTransaction connectorId",
            start.payload.get("connectorId"),
            self.connector,
        )
        if tag:
            self.equal("StartTransaction idTag", start.payload.get("idTag"), tag)
        if reservation is not None:
            got = start.payload.get("reservationId")
            self.equal("StartTransaction reservationId", got, reservation)
        self.last_start = start
        self.transaction_id = (await self.answered(start)).get("transactionId")
        await self.expect_status(
            "Charging", timeout=max(self.v["message_timeout"], CHARGING_TIMEOUT_S)
        )
        return start

    async def remote_stop(self, statuses="Finishing") -> Message:
        await self.call(
            "RemoteStopTransaction", {"transactionId": self.transaction_id}, "Accepted"
        )
        sent = time.monotonic()
        stop = await self.expect("StopTransaction")
        self.measure("Remote stop to StopTransaction", stop.at - sent)
        self.equal("StopTransaction reason", stop.payload.get("reason"), "Remote")
        got = stop.payload.get("transactionId")
        self.equal("StopTransaction transactionId", got, self.transaction_id)
        await self.expect_status(statuses)
        return stop

    async def unplug(self) -> None:
        await self.expect_status(
            "Available", ask=("Unplug the car from the charger", "unplug")
        )

    async def occupied(self, connector: int | None = None) -> None:
        number = self.connector if connector is None else connector
        if self.status(number) == "Preparing":
            self.info(f"Connector {number} is already occupied")
            return
        ask = (f"Plug a car into connector {number}, and don't start", "plug")
        await self.expect_status("Preparing", number, ask=ask)

    async def unavailable(self, connector: int) -> None:
        self._unavailable.add(connector)
        await self.call(
            "ChangeAvailability",
            {"connectorId": connector, "type": "Inoperative"},
            "Accepted",
        )
        numbers = range(self.connectors + 1) if connector == 0 else [connector]
        for number in numbers:
            await self.expect_status("Unavailable", number)

    async def available(self, connector: int) -> None:
        await self.call(
            "ChangeAvailability",
            {"connectorId": connector, "type": "Operative"},
            "Accepted",
        )
        await self.expect_status("Available", connector)
        self._unavailable.discard(connector)

    async def unused_unavailable(self) -> None:
        """State "SetConnectorUnavailable for all unused connectors"."""
        for number in range(1, self.connectors + 1):
            if number != self.connector:
                await self.unavailable(number)

    async def reserve(
        self,
        want,
        connector: int | None = None,
        tag: str | None = None,
        seconds: float | None = None,
        parent: str | None = None,
    ) -> int:
        number = self.connector if connector is None else connector
        reservation = self.runner.next_reservation_id()
        seconds = seconds or max(3600, self.v["reservation_s"])
        payload = {
            "connectorId": number,
            "expiryDate": iso(
                timeutil.now().astimezone(timezone.utc) + timedelta(seconds=seconds)
            ),
            "idTag": tag or self.tag1,
            "reservationId": reservation,
        }
        if parent:
            payload["parentIdTag"] = parent
        self._reservations.add(reservation)
        await self.call("ReserveNow", payload, want)
        return reservation

    async def send_list(self, version: int, tags, update="Full", want="Accepted", **kw):
        """SendLocalList. ``tags`` None leaves the list out, which empties it."""
        payload: dict = {"listVersion": version, "updateType": update}
        if tags is not None:
            payload["localAuthorizationList"] = [
                {"idTag": tag, "idTagInfo": {"status": "Accepted"}} for tag in tags
            ]
        self._list_sent = True
        return await self.call("SendLocalList", payload, want, **kw)

    async def cached(self, tag: str) -> None:
        """Memory state "IdTagCached": one whole session with the tag."""
        await self.set_config("AuthorizationCacheEnabled", True)
        await self.charging(tag, authorize="optional")
        await self.remote_stop()
        await self.unplug()

    async def set_profile(self, connector: int, profile: dict, want="Accepted", **kw):
        self.profiles_sent = True
        payload = {"connectorId": connector, "csChargingProfiles": profile}
        return await self.call("SetChargingProfile", payload, want, **kw)

    async def install_root(self, kind: str, root: dict) -> None:
        self.installed_roots.append({"kind": kind, "root": root})
        await self.call(
            "InstallCertificate",
            {"certificateType": kind, "certificate": root["pem"]},
            "Accepted",
        )

    # Before and after a case

    async def prepare(self) -> None:
        """The general preconditions of the test case document (1.3)."""
        await self.wait_connected()
        if self.status() is None and self.features.get("trigger"):
            await self.call(
                "TriggerMessage",
                {
                    "requestedMessage": "StatusNotification",
                    "connectorId": self.connector,
                },
                quiet=True,
            )
            await self._wait(lambda: self.status(), self.v["message_timeout"])
        if self.status() == "Faulted":
            raise Inconclusive(f"Connector {self.connector} is Faulted")
        if self.case.start == "unplugged" and self.plugged:
            # Preparing can also mean that a card was tapped and no car has come.
            text = "Unplug the car. If none is plugged in, wait until this goes on"
            await self.expect_status("Available", ask=(text, "unplug"))
        if self.status() == "Unavailable":
            await self.available(self.connector)
        self.start_here()

    async def restore(self) -> None:
        """Put the charge point back to its idle state, like the OCTT's 000_RESET. What
        can't be put back is reported, and doesn't change the verdict."""
        self.prompt = None
        self.restoring = True
        self.runner.server.unblock(self.station_id)
        self.overrides.boot = [{"status": "Accepted"}]
        self.overrides.other_tags = {"status": "Accepted"}
        if self.live() is None:
            if self.runner.stopping():
                self.warn("The charger is offline, so its settings were not put back")
                return
            try:
                await self.wait_connected()
            except Verdict as end:
                self.warn(f"Putting the charger back: {end}")
                return
        steps = [
            self._stop_sessions,
            self._cancel_reservations,
            self._clear_profiles,
            self._make_available,
            self._empty_list,
            self._remove_certificates,
            self._config_back,
        ]
        for step in steps:
            try:
                await step()
            except Verdict as end:
                self._step("warn", f"Putting the charger back: {end}")

    async def _stop_sessions(self) -> None:
        for transaction in self.station().get("transactions", []):
            if transaction["active"]:
                payload = {"transactionId": transaction["id"]}
                answer = await self.call("RemoteStopTransaction", payload, quiet=True)
                if answer.status != "Accepted":
                    self.warn(f"Session {transaction['id']} could not be stopped")
                    continue
                await self._wait(
                    lambda: None if self._is_active(transaction["id"]) else True,
                    self.v["message_timeout"],
                )

    def _is_active(self, transaction_id) -> bool:
        found = self.station().get("transactions", [])
        return any(t["active"] and t["id"] == transaction_id for t in found)

    async def _cancel_reservations(self) -> None:
        for reservation in sorted(self._reservations):
            if self.features.get("reservation"):
                # Rejected is fine: it was used, refused or has expired.
                payload = {"reservationId": reservation}
                await self.call("CancelReservation", payload, quiet=True)

    async def _clear_profiles(self) -> None:
        if self.profiles_sent and self.features.get("smart_charging"):
            await self.call("ClearChargingProfile", {}, quiet=True)

    async def _make_available(self) -> None:
        for number in sorted(self._unavailable):
            payload = {"connectorId": number, "type": "Operative"}
            await self.call("ChangeAvailability", payload, quiet=True)

    async def _empty_list(self) -> None:
        if self._list_sent and self.features.get("local_list"):
            await self.send_list(1, None, want=None, quiet=True)

    async def _remove_certificates(self) -> None:
        for installed in self.installed_roots:
            for algorithm, hashes in installed["root"]["hashes"].items():
                data = {"hashAlgorithm": algorithm, **hashes}
                data["serialNumber"] = installed["root"]["serialNumber"]
                payload = {"certificateHashData": data}
                answer = await self.call("DeleteCertificate", payload, quiet=True)
                if answer.status == "Accepted":
                    break
            else:
                self.warn(f"The test {installed['kind']} may still be installed")

    async def _config_back(self) -> None:
        for key, value in self.config_before.items():
            payload = {"key": key, "value": value}
            answer = await self.call("ChangeConfiguration", payload, quiet=True)
            if answer.status not in ("Accepted", "RebootRequired"):
                self.warn(f"{key} could not be set back to {value!r}")

    # Hooks, called from the CSMS's event loop

    def on_frame(self, frame: dict) -> None:
        if len(self.messages) < MAX_MESSAGES:
            self.messages.append(
                {
                    "t": frame["t"],
                    "dir": frame["dir"],
                    "action": frame["action"],
                    "raw": self._masked(frame["raw"][:MAX_RAW]),
                }
            )
        if frame.get("problem"):
            self.bad(f"{frame['action'] or 'Message'}: {frame['problem']}")
        try:
            body = json.loads(frame["raw"])
        except ValueError:
            body = None
        if frame["type"] == "CALL" and frame["dir"] == "rx":
            payload = body[3] if isinstance(body[3], dict) else {}
            self.inbox.append(
                Message(frame["id"], frame["action"], payload, time.monotonic())
            )
        elif frame["type"] == "RESULT" and frame["dir"] == "tx":
            self.answers[frame["id"]] = body[2]
        elif frame["type"] == "ERROR" and frame["dir"] == "tx":
            self.answers[frame["id"]] = {}
        self.changed.set()

    def on_connect(self, basic: tuple[str, bytes] | None) -> None:
        self.handshakes.append(basic)
        self.changed.set()


class Runner:
    """One run at a time: a list of cases against one charge point."""

    def __init__(self, store, server, settings, cases, result_dir: Path):
        self.store = store
        self.server = server
        self.settings = settings
        self.cases = {case.id: case for case in cases}
        self._dir = Path(result_dir)
        self._lock = threading.RLock()
        self._task: asyncio.Task | None = None
        self._context: Context | None = None
        self._run: dict | None = None
        self._results: dict[str, dict] = {}
        self._ids = 0
        self._reservation = int(time.time()) % 1_000_000
        store.on_frame = self._on_frame
        store.overrides_for = self._overrides_for
        server.on_connect_hook = self._on_connect

    # From the CSMS

    def _mine(self, station_id) -> Context | None:
        context = self._context
        return context if context and context.station_id == station_id else None

    def _on_frame(self, station_id: str, frame: dict) -> None:
        context = self._mine(station_id)
        if context and frame["dir"] in ("rx", "tx"):
            context.on_frame(frame)

    def _on_connect(self, station_id: str, basic) -> None:
        context = self._mine(station_id)
        if context:
            context.on_connect(basic)

    def _overrides_for(self, station_id: str) -> Overrides | None:
        context = self._mine(station_id)
        return context.overrides if context else None

    def next_prompt_id(self) -> int:
        self._ids += 1
        return self._ids

    def next_reservation_id(self) -> int:
        self._reservation += 1
        return self._reservation

    # From the web threads

    def running(self, station_id: str | None = None) -> bool:
        with self._lock:
            run = self._run
            return bool(
                run
                and run["running"]
                and (station_id is None or run["station"] == station_id)
            )

    def stopping(self) -> bool:
        with self._lock:
            return bool(self._run and self._run["stopping"])

    def features(self, station_id: str) -> dict[str, bool]:
        config = (self.store.station(station_id) or {}).get("config", {})
        found = self.settings.features(station_id, config)
        return {item["key"]: item["value"] for item in found}

    def catalogue(self, station_id: str) -> list[dict]:
        """Every case, and whether it applies to this charge point."""
        config = (self.store.station(station_id) or {}).get("config", {})
        features = self.features(station_id)
        values = {**self.settings.values(), "password": self.settings.password}
        return [case.describe(features, config, values) for case in self.cases.values()]

    def start(self, station_id: str, case_ids: list[str]) -> str | None:
        """Start a run. Returns why not, if it can't."""
        station = self.store.station(station_id)
        if station is None or not station["connected"]:
            return "The charger is not connected"
        if station["version"] != "1.6":
            return "These tests are for OCPP 1.6 chargers only"
        ready = {c["id"]: c for c in self.catalogue(station_id)}
        unknown = [c for c in case_ids if c not in ready]
        if unknown or not case_ids:
            return "Choose at least one test"
        blocked = [c for c in case_ids if ready[c]["blocked"] or ready[c]["setup"]]
        if blocked:
            return f"Not ready to run: {', '.join(blocked)}"
        order = sorted(set(case_ids), key=lambda c: self.cases[c].order())
        with self._lock:
            if self.running():
                return "A test run is already going on"
            self._run = {
                "station": station_id,
                "running": True,
                "queue": order,
                "done": [],
                "current": None,
                "stopping": False,
            }
        future = asyncio.run_coroutine_threadsafe(
            self._begin(station_id, order), self.server.loop
        )
        future.result(5)
        return None

    async def _begin(self, station_id, order) -> None:
        self._task = asyncio.ensure_future(self._run_all(station_id, order))

    def answer(self, prompt_id: int, answer: str) -> bool:
        context = self._context
        if answer not in ("done", "skip") or context is None:
            return False

        def apply():
            if context.prompt and context.prompt["id"] == prompt_id:
                context.prompt_answer = answer
                context.changed.set()

        self.server.loop.call_soon_threadsafe(apply)
        return True

    def stop(self) -> None:
        with self._lock:
            if not self.running():
                return
            self._run["stopping"] = True
            task = self._task
        if task:
            self.server.loop.call_soon_threadsafe(task.cancel)

    def brief(self) -> dict | None:
        """For every page: is a run going on, and is it the tester's turn?"""
        with self._lock:
            if not self.running():
                return None
            station = self._run["station"]
        context = self._context
        waiting = context and context.prompt_answer == "waiting"
        turn = bool(context and context.prompt and not waiting)
        return {"station": station, "your_turn": turn}

    def state(self, station_id: str) -> dict:
        """The run as it is now, and the last verdict of each case."""
        context = self._mine(station_id)
        with self._lock:
            run = None
            if self._run and self._run["station"] == station_id:
                run = copy.deepcopy(self._run)
        if run and context:
            run["steps"] = list(context.steps)[-200:]
            prompt = context.prompt
            waiting = context.prompt_answer == "waiting"
            run["prompt"] = {**prompt, "waiting": waiting} if prompt else None
        with self._lock:
            results = {
                case_id: {k: r[k] for k in ("verdict", "reason", "ended", "firmware")}
                for case_id, r in self._saved(station_id).items()
            }
        return {"run": run, "busy": self.running(), "results": results}

    # Results

    def _path(self, station_id: str) -> Path:
        return self._dir / f"{re.sub(r'[^A-Za-z0-9._-]', '_', station_id)}.json"

    def results(self, station_id: str) -> dict:
        with self._lock:
            return copy.deepcopy(self._saved(station_id))

    def _saved(self, station_id: str) -> dict:
        with self._lock:
            if station_id not in self._results:
                try:
                    text = self._path(station_id).read_text(encoding="utf-8")
                    saved = json.loads(text)
                    self._results[station_id] = {
                        k: v for k, v in saved.items() if k in self.cases
                    }
                except (OSError, ValueError, AttributeError):
                    self._results[station_id] = {}
            return self._results[station_id]

    def clear(self, station_id: str) -> None:
        with self._lock:
            self._results[station_id] = {}
            self._path(station_id).unlink(missing_ok=True)

    def _keep(self, station_id: str, case_id: str, result: dict) -> None:
        with self._lock:
            self._saved(station_id)[case_id] = result
            path = self._path(station_id)
            try:
                path.parent.mkdir(parents=True, exist_ok=True)
                temporary = path.with_suffix(".tmp")
                text = json.dumps(self._results[station_id])
                temporary.write_text(text, encoding="utf-8")
                temporary.replace(path)
            except OSError:
                LOGGER.exception("Could not save the OCA test results")

    # The run itself, in the CSMS's event loop

    async def _run_all(self, station_id: str, order: list[str]) -> None:
        try:
            for case_id in order:
                with self._lock:
                    self._run["current"] = case_id
                stopped = await self._run_one(station_id, self.cases[case_id])
                if stopped:
                    break
                with self._lock:
                    self._run["done"].append(case_id)
        except asyncio.CancelledError:
            pass  # stopped between two cases
        except Exception:
            LOGGER.exception("The OCA test run failed")
        finally:
            self._context = None
            self.server.unblock(station_id)
            with self._lock:
                self._run.update(running=False, current=None)

    async def _run_one(self, station_id: str, case) -> bool:
        """Run one case. True if the tester stopped the run."""
        context = Context(self, case, station_id, self.features(station_id))
        self._context = context
        started = timeutil.now().astimezone(timezone.utc)
        stopped = False
        verdict, reason = PASS, ""
        try:
            await context.prepare()
            await case.run(context)
        except Verdict as end:
            verdict, reason = end.verdict, str(end)
            kind = {FAIL: "fail", INCONC: "warn"}.get(verdict, "info")
            context._step(kind, reason)
        except asyncio.CancelledError:
            stopped = True
            verdict, reason = INCONC, "Stopped by the tester"
            context.warn(reason)
        except Exception as error:
            LOGGER.exception("Test case %s failed to run", case.id)
            verdict = INCONC
            reason = f"Error in the test itself, not the charger: {error!r}"
            context.warn(reason)
        if context.failed and verdict in (PASS, INCONC) and not stopped:
            verdict = FAIL
        if verdict == FAIL and not reason:
            reason = next(s["text"] for s in context.steps if s["state"] == "fail")
        restored_from = len(context.steps)
        failed = context.failed
        context.info("Putting the charger back to its idle state")
        try:
            await context.restore()
        except asyncio.CancelledError:
            stopped = True
            context.warn("Stopped while putting the charger back. Check its settings")
        except Exception:
            LOGGER.exception("Restoring after %s failed", case.id)
            context.warn("Putting the charger back failed. Check its settings")
        if context.failed and not failed:
            for step in context.steps[restored_from:]:  # not part of the test case
                step["state"] = "warn" if step["state"] == "fail" else step["state"]
        boot = (self.store.station(station_id) or {}).get("boot") or {}
        ended = timeutil.now().astimezone(timezone.utc)
        self._keep(
            station_id,
            case.id,
            {
                "verdict": verdict,
                "reason": reason,
                "started": iso(started),
                "ended": iso(ended),
                "seconds": round((ended - started).total_seconds()),
                "firmware": boot.get("firmware"),
                "steps": context.steps,
                "messages": context.messages,
                "timings": context.timings,
            },
        )
        return stopped or self.stopping()
