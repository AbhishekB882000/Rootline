"""The test CSMS over real WebSockets. The charger here sends hand-written frames, so a
mistake in the library can't hide itself by appearing on both ends."""

import asyncio
import base64
import json
import re
from pathlib import Path

import pytest
import websockets
from rootline_common import config
from rootline_common.testing import sessions, snapshot
from websockets.exceptions import ConnectionClosed
from websockets.legacy.client import WebSocketClientProtocol

from csms import files
from csms import server as server_module
from csms.catalog import COMMANDS, request_schema
from csms.server import CsmsServer
from csms.state import DEFAULT_SETTINGS, Store
from csms.stations import Station16, Station201
from csms.web import create_app
from ocpp import v16, v201
from ocpp.messages import Call, _validate_payload

TIME = "2026-01-15T10:00:00Z"


class Rig:
    def __init__(self, folder, port=0):
        self.folder = folder
        self.store = Store(folder / "state")
        self.store.update_settings({"response_timeout": 1, "accept_any_id": True})
        self.server = CsmsServer(self.store, host="127.0.0.1", port=port)
        self.server.start()
        self.web = create_app(self.store, self.server).test_client()

    def log(self, station_id="CP1", name="ocpp_messages.log"):
        """A file of the charger's (last) session."""
        folder = Path(self.store.session_folder(station_id))
        return (folder / name).read_text(encoding="utf-8")

    def connect(self, station_id="CP1", protocol="ocpp1.6", **kwargs):
        protocols = [protocol] if protocol else None
        return Connected(
            self,
            station_id,
            websockets.connect(
                f"ws://127.0.0.1:{self.server.port}/{station_id}",
                subprotocols=protocols,
                **kwargs,
            ),
        )

    async def command(self, station_id, action, payload, **extra):
        response = await asyncio.to_thread(
            self.web.post,
            f"/api/stations/{station_id}/commands",
            json={"action": action, "payload": payload, **extra},
        )
        return response.get_json()

    def station(self, station_id="CP1"):
        return self.store.station(station_id)

    def problems(self, station_id="CP1"):
        return [
            frame["problem"]
            for frame in self.store.frames(station_id)
            if frame.get("problem")
        ]


class Connected:
    """websockets.connect that also waits until the CSMS has taken the charger in (its
    session is open), or has closed the connection: as an operator would see it
    connected before sending a command."""

    def __init__(self, rig, station_id, connecting):
        self.rig = rig
        self.station_id = station_id
        self.connecting = connecting

    async def _open(self):
        ws = await self.connecting
        sessions_before = self.rig.store.last_sessions.get(self.station_id)

        def ready():
            now = self.rig.store.last_sessions.get(self.station_id)
            taken_in = now is not None and now != sessions_before
            return ws.closed or (taken_in and self.rig.station(self.station_id))

        await until(ready)
        return ws

    def __await__(self):
        return self._open().__await__()

    async def __aenter__(self):
        self.ws = await self._open()
        return self.ws

    async def __aexit__(self, *exc):
        await self.ws.close()


@pytest.fixture
def rig(tmp_path):
    instance = Rig(tmp_path)
    yield instance
    instance.server.stop()


async def ask(ws, action, payload, unique_id="1"):
    await ws.send(json.dumps([2, unique_id, action, payload]))
    return json.loads(await asyncio.wait_for(ws.recv(), 5))


async def until(condition, timeout=5):
    end = asyncio.get_running_loop().time() + timeout
    while not condition():
        assert asyncio.get_running_loop().time() < end, "Condition never became true"
        await asyncio.sleep(0.01)


BOOT16 = {"chargePointVendor": "V", "chargePointModel": "M"}


class DeafToPings(WebSocketClientProtocol):
    """A charger whose firmware never answers a ping."""

    async def pong(self, data=b""):
        return None


class TestBoot:
    async def test_answer_uses_the_settings(self, rig):
        rig.store.update_settings({"heartbeat_interval": 77})
        async with rig.connect() as ws:
            reply = await ask(
                ws,
                "BootNotification",
                {**BOOT16, "firmwareVersion": "1.2", "chargePointSerialNumber": "S"},
            )
        assert reply[0] == 3
        assert reply[2]["status"] == "Accepted"
        assert reply[2]["interval"] == 77
        boot = rig.station()["boot"]
        assert (boot["vendor"], boot["model"], boot["firmware"]) == ("V", "M", "1.2")
        assert boot["serial"] == "S"

    @pytest.mark.parametrize("status", ["Pending", "Rejected"])
    async def test_can_refuse_a_boot_for_testing(self, rig, status):
        rig.store.update_settings({"boot_status": status})
        async with rig.connect() as ws:
            reply = await ask(ws, "BootNotification", BOOT16)
        assert reply[2]["status"] == status
        assert rig.station()["boot_status"] == status


class TestAuthorization:
    async def test_listed_tag_gets_its_status(self, rig):
        rig.store.update_settings({"id_tags": {"BAD": "Blocked"}})
        async with rig.connect() as ws:
            reply = await ask(ws, "Authorize", {"idTag": "BAD"})
        assert reply[2]["idTagInfo"]["status"] == "Blocked"

    @pytest.mark.parametrize("setting", ["Accepted", "Invalid"])
    async def test_unknown_tag_follows_the_setting(self, rig, setting):
        rig.store.update_settings({"unknown_tag_status": setting})
        async with rig.connect() as ws:
            reply = await ask(ws, "Authorize", {"idTag": "WHO"})
        assert reply[2]["idTagInfo"]["status"] == setting


class TestTransactions16:
    async def run_session(self, ws):
        reply = await ask(
            ws,
            "StartTransaction",
            {"connectorId": 1, "idTag": "T", "meterStart": 1000, "timestamp": TIME},
        )
        return reply[2]["transactionId"]

    async def test_a_whole_session(self, rig):
        async with rig.connect() as ws:
            transaction_id = await self.run_session(ws)
            await ask(
                ws,
                "MeterValues",
                {
                    "connectorId": 1,
                    "transactionId": transaction_id,
                    "meterValue": [
                        {
                            "timestamp": TIME,
                            "sampledValue": [
                                {"value": "1500"},
                                {
                                    "value": "16.5",
                                    "measurand": "Current.Import",
                                    "phase": "L1",
                                    "unit": "A",
                                },
                            ],
                        }
                    ],
                },
            )
            live = rig.station()["transactions"][0]
            assert live["active"] and live["meter_last"] == 1500
            meters = rig.station()["meters"]["1"]
            assert meters["Current.Import|L1|"]["value"] == "16.5"

            reply = await ask(
                ws,
                "StopTransaction",
                {"meterStop": 2500, "timestamp": TIME, "transactionId": transaction_id},
            )
        assert reply[0] == 3
        done = rig.station()["transactions"][0]
        assert not done["active"]
        assert done["meter_last"] - done["meter_start"] == 1500
        assert done["reason"] == "Local"  # what 1.6 says a missing reason means

    async def test_kwh_readings_become_wh(self, rig):
        async with rig.connect() as ws:
            transaction_id = await self.run_session(ws)
            await ask(
                ws,
                "MeterValues",
                {
                    "connectorId": 1,
                    "transactionId": transaction_id,
                    "meterValue": [
                        {
                            "timestamp": TIME,
                            "sampledValue": [{"value": "1.5", "unit": "kWh"}],
                        }
                    ],
                },
            )
        assert rig.station()["transactions"][0]["meter_last"] == 1500

    async def test_ids_are_not_reused_after_a_restart(self, tmp_path):
        first = Rig(tmp_path)
        async with first.connect() as ws:
            one = await self.run_session(ws)
        first.server.stop()
        second = Rig(tmp_path)
        async with second.connect() as ws:
            two = await self.run_session(ws)
        second.server.stop()
        assert two == one + 1

    async def test_stop_for_an_unknown_transaction_is_answered_and_flagged(self, rig):
        async with rig.connect() as ws:
            reply = await ask(
                ws,
                "StopTransaction",
                {"meterStop": 1, "timestamp": TIME, "transactionId": 999},
            )
        assert reply[0] == 3
        assert any("never issued" in problem for problem in rig.problems())


class TestWhatATesterNeedsToSee:
    async def test_a_message_that_breaks_the_schema(self, rig):
        async with rig.connect() as ws:
            reply = await ask(ws, "BootNotification", {"chargePointVendor": "V"})
        assert reply[0] == 4
        assert any("chargePointModel" in problem for problem in rig.problems())
        assert rig.station()["problem_count"] == 1

    async def test_garbage_is_flagged_and_the_connection_survives(self, rig):
        async with rig.connect() as ws:
            await ws.send("this is not json")
            await ws.send('{"not": "a list"}')
            reply = await ask(ws, "Heartbeat", {})
        assert reply[0] == 3
        assert rig.problems() == ["Not a valid OCPP-J message"] * 2

    async def test_a_long_message_id_is_flagged(self, rig):
        async with rig.connect() as ws:
            await ask(ws, "Heartbeat", {}, unique_id="x" * 37)
        assert any("longer than 36" in problem for problem in rig.problems())

    async def test_an_answer_to_nothing_is_flagged(self, rig):
        async with rig.connect() as ws:
            await ws.send('[3,"never-asked",{}]')
            await ask(ws, "Heartbeat", {})
        assert rig.problems() == ["Answers a request that was never sent"]

    async def test_answers_carry_the_action_and_timing(self, rig):
        async with rig.connect() as ws:
            await ask(ws, "Heartbeat", {})
        answer = [f for f in rig.store.frames("CP1") if f["type"] == "RESULT"][0]
        assert answer["action"] == "Heartbeat"
        assert answer["latency_ms"] >= 0

    async def test_every_frame_reaches_the_log_file(self, rig):
        async with rig.connect() as ws:
            await ask(ws, "Heartbeat", {})
        log = rig.log()
        assert '[2, "1", "Heartbeat", {}]' in log  # as the charger spaced it
        assert '[3,"1",{"currentTime"' in log

    async def test_clearing_the_screen_keeps_the_log_file(self, rig):
        async with rig.connect() as ws:
            await ask(ws, "Heartbeat", {})
            rig.web.post("/api/stations/CP1/frames/clear", json={})
            assert rig.store.frames("CP1") == []
            assert rig.station()["message_count"] == 0
        log = rig.log()
        assert "Heartbeat" in log

    async def test_basic_auth_shows_the_user_but_never_the_password(self, rig):
        secret = base64.b64encode(b"cp-user:top-secret").decode()
        headers = {"Authorization": f"Basic {secret}"}
        async with rig.connect(extra_headers=headers) as ws:
            await ask(ws, "Heartbeat", {})
        assert rig.station()["basic_user"] == "cp-user"
        log = rig.log()
        assert "cp-user" in log
        assert "top-secret" not in log and secret not in log


class TestConnections:
    async def test_disconnect_records_why(self, rig):
        async with rig.connect() as ws:
            await ask(ws, "Heartbeat", {})
        await until(lambda: not rig.station()["connected"])
        assert "1000" in rig.station()["close_reason"]

    async def test_a_new_connection_replaces_the_old_one(self, rig):
        old = await rig.connect()
        await ask(old, "Heartbeat", {})
        async with rig.connect() as new:
            with pytest.raises(ConnectionClosed):
                await asyncio.wait_for(old.recv(), 5)
            # The old connection ending must not mark the new one as gone.
            await asyncio.sleep(0.1)
            assert rig.station()["connected"]
            assert (await ask(new, "Heartbeat", {}))[0] == 3
        await old.close()

    async def test_a_wrong_subprotocol_is_refused_visibly(self, rig):
        with pytest.raises(ConnectionClosed):
            async with rig.connect(protocol="ocpp1.5") as ws:
                await ws.recv()
        refused = rig.store.overview()["refused"]
        assert "Unsupported subprotocol" in refused[0]["reason"]
        assert rig.store.overview()["stations"] == []

    async def test_no_subprotocol_is_taken_as_ocpp16(self, rig):
        """As the older in-house CSMS did: some chargers never offer one."""
        async with rig.connect(protocol=None) as ws:
            reply = await ask(ws, "BootNotification", BOOT16)
            assert reply[0] == 3 and reply[2]["status"] == "Accepted"
        assert rig.station()["version"] == "1.6"
        notes = [f["summary"] for f in rig.store.frames("CP1") if f["dir"] == "note"]
        assert any("offered no subprotocol" in n for n in notes)
        assert not rig.store.overview()["refused"]

    @pytest.mark.parametrize("path", ["", "/", "//"])
    async def test_no_id_in_the_url_is_named_after_the_address(self, rig, path):
        """As the older in-house CSMS did, which ignored the path."""
        uri = f"ws://127.0.0.1:{rig.server.port}{path}"
        async with websockets.connect(uri, subprotocols=["ocpp1.6"]) as ws:
            assert (await ask(ws, "Heartbeat", {}))[0] == 3
        assert rig.station("CP-127.0.0.1") is not None
        assert any("No charge point ID" in p for p in rig.problems("CP-127.0.0.1"))

    async def test_an_unanswered_ping_does_not_drop_the_charger(
        self, tmp_path, monkeypatch
    ):
        """Some charger firmware ignores pings; the older CSMS never sent any."""
        assert server_module.PING_TIMEOUT_S is None
        monkeypatch.setattr(server_module, "PING_INTERVAL_S", 0.05)
        quick = Rig(tmp_path)
        try:
            async with quick.connect(create_protocol=DeafToPings) as ws:
                await asyncio.sleep(0.5)  # about ten pings go unanswered
                assert (await ask(ws, "Heartbeat", {}))[0] == 3
                assert quick.station()["connected"]
        finally:
            quick.server.stop()

    @pytest.mark.parametrize("station_id", ["a" * 129, "bad\\id"])
    async def test_a_bad_id_is_refused_visibly(self, rig, station_id):
        uri = f"ws://127.0.0.1:{rig.server.port}/{station_id}"
        with pytest.raises(ConnectionClosed):
            async with websockets.connect(uri, subprotocols=["ocpp1.6"]) as ws:
                await asyncio.wait_for(ws.recv(), 5)
        assert rig.store.overview()["stations"] == []
        assert rig.store.overview()["refused"]

    async def test_a_long_but_workable_id_connects_and_is_flagged(self, rig):
        station_id = "a" * 49
        async with rig.connect(station_id) as ws:
            assert (await ask(ws, "Heartbeat", {}))[0] == 3
        assert any("48 characters" in p for p in rig.problems(station_id))

    async def test_an_id_cannot_write_outside_the_data_folder(self, rig, data_root):
        async with rig.connect("..") as ws:
            await ask(ws, "Heartbeat", {})
        folder = Path(rig.store.session_folder(".."))
        assert folder.resolve().is_relative_to((data_root / "OCPP").resolve())
        assert "Heartbeat" in rig.log("..")

    async def test_oversized_messages_close_the_connection(self, rig):
        async with rig.connect() as ws:
            await ws.send("x" * 1_048_577)
            with pytest.raises(ConnectionClosed) as info:
                await ws.recv()
        assert info.value.rcvd.code == 1009

    async def test_forget_only_works_when_disconnected(self, rig):
        async with rig.connect() as ws:
            await ask(ws, "Heartbeat", {})
            answer = rig.web.post("/api/stations/CP1/forget", json={}).get_json()
            assert not answer["ok"]
        await until(lambda: not rig.station()["connected"])
        assert rig.web.post("/api/stations/CP1/forget", json={}).get_json()["ok"]
        assert rig.station() is None

    async def test_the_second_port_user_gets_an_error(self, rig):
        other = CsmsServer(rig.store, host="127.0.0.1", port=rig.server.port)
        with pytest.raises(OSError):
            other.start()


async def answering(ws, handler):
    """Plays the charger's side of one command."""
    message = json.loads(await asyncio.wait_for(ws.recv(), 5))
    reply = handler(message)
    if reply is not None:
        await ws.send(json.dumps(reply))
    return message


class TestCommands:
    async def test_a_command_goes_out_and_its_answer_comes_back(self, rig):
        async with rig.connect() as ws:
            charger = asyncio.ensure_future(
                answering(ws, lambda m: [3, m[1], {"status": "Accepted"}])
            )
            result = await rig.command("CP1", "Reset", {"type": "Soft"})
            sent = await charger
        assert sent[2:] == ["Reset", {"type": "Soft"}]
        assert result["outcome"] == "result"
        assert result["payload"] == {"status": "Accepted"}
        assert result["latency_ms"] >= 0

    async def test_vendor_data_reaches_the_charger_unchanged(self, rig):
        payload = {"vendorId": "X", "data": json.dumps({"some_Key": 1})}
        async with rig.connect() as ws:
            charger = asyncio.ensure_future(
                answering(ws, lambda m: [3, m[1], {"status": "Accepted"}])
            )
            await rig.command("CP1", "DataTransfer", payload)
            assert (await charger)[3] == payload

    async def test_a_tenth_of_an_amp_passes_the_1_6_schema(self, rig):
        profile = {
            "chargingProfileId": 1,
            "stackLevel": 0,
            "chargingProfilePurpose": "TxDefaultProfile",
            "chargingProfileKind": "Absolute",
            "chargingSchedule": {
                "chargingRateUnit": "A",
                "chargingSchedulePeriod": [{"startPeriod": 0, "limit": 21.3}],
            },
        }
        async with rig.connect() as ws:
            charger = asyncio.ensure_future(
                answering(ws, lambda m: [3, m[1], {"status": "Accepted"}])
            )
            result = await rig.command(
                "CP1",
                "SetChargingProfile",
                {"connectorId": 1, "csChargingProfiles": profile},
            )
            await charger
        assert result["outcome"] == "result"

    async def test_an_invalid_command_is_stopped_here(self, rig):
        async with rig.connect():
            result = await rig.command("CP1", "Reset", {"type": "Nonsense"})
        assert result["outcome"] == "not_sent"
        assert "Nonsense" in result["error"]

    async def test_skipping_validation_sends_it_anyway(self, rig):
        async with rig.connect() as ws:
            charger = asyncio.ensure_future(
                answering(ws, lambda m: [4, m[1], "FormationViolation", "Bad", {}])
            )
            result = await rig.command(
                "CP1", "Reset", {"type": "Nonsense"}, validate=False
            )
            sent = await charger
        assert sent[3] == {"type": "Nonsense"}
        assert result["outcome"] == "call_error"
        assert result["error"] == "FormationViolation: Bad"

    async def test_a_wrong_command_the_charger_accepts_does_not_break(self, rig):
        async with rig.connect() as ws:
            charger = asyncio.ensure_future(
                answering(ws, lambda m: [3, m[1], {"status": "Accepted"}])
            )
            result = await rig.command(
                "CP1", "ChangeConfiguration", {"key": "A"}, validate=False
            )
            await charger
        assert result["outcome"] == "result"

    async def test_no_answer_times_out_and_is_flagged(self, rig):
        async with rig.connect():
            result = await rig.command("CP1", "ClearCache", {})
        assert result["outcome"] == "timeout"
        assert any("no answer" in problem for problem in rig.problems())

    async def test_an_answer_that_breaks_the_schema_is_flagged(self, rig):
        async with rig.connect() as ws:
            charger = asyncio.ensure_future(
                answering(ws, lambda m: [3, m[1], {"status": "Nonsense"}])
            )
            result = await rig.command("CP1", "ClearCache", {})
            await charger
        assert result["outcome"] == "result"
        assert "breaks the schema" in result["problem"]
        assert any("breaks the schema" in problem for problem in rig.problems())

    async def test_commands_to_a_charger_that_has_gone(self, rig):
        async with rig.connect():
            pass
        await until(lambda: not rig.station()["connected"])
        result = await rig.command("CP1", "ClearCache", {})
        assert result == {"outcome": "not_sent", "error": "CP1 is not connected"}

    async def test_a_command_from_the_wrong_version_is_refused(self, rig):
        async with rig.connect():
            result = await rig.command("CP1", "GetVariables", {})
        assert result["outcome"] == "not_sent"

    async def test_get_configuration_fills_the_table(self, rig):
        keys = [
            {"key": "A", "readonly": True, "value": "1"},
            {"key": "B", "readonly": False},
        ]
        async with rig.connect() as ws:
            charger = asyncio.ensure_future(
                answering(ws, lambda m: [3, m[1], {"configurationKey": keys}])
            )
            await rig.command("CP1", "GetConfiguration", {})
            await charger
            config = rig.station()["config"]
            assert config["A"] == {"key": "A", "value": "1", "readonly": True}
            assert config["B"]["value"] is None

            charger = asyncio.ensure_future(
                answering(ws, lambda m: [3, m[1], {"status": "Accepted"}])
            )
            await rig.command("CP1", "ChangeConfiguration", {"key": "B", "value": "9"})
            await charger
            assert rig.station()["config"]["B"]["value"] == "9"

            charger = asyncio.ensure_future(
                answering(ws, lambda m: [3, m[1], {"status": "Rejected"}])
            )
            await rig.command("CP1", "ChangeConfiguration", {"key": "B", "value": "0"})
            await charger
            assert rig.station()["config"]["B"]["value"] == "9"


BOOT201 = {
    "chargingStation": {"model": "M", "vendorName": "V", "firmwareVersion": "2"},
    "reason": "PowerUp",
}


class TestOcpp201:
    def connect(self, rig):
        return rig.connect(protocol="ocpp2.0.1")

    async def test_boot_and_status(self, rig):
        async with self.connect(rig) as ws:
            reply = await ask(ws, "BootNotification", BOOT201)
            assert reply[2]["status"] == "Accepted"
            await ask(
                ws,
                "StatusNotification",
                {
                    "timestamp": TIME,
                    "connectorStatus": "Available",
                    "evseId": 1,
                    "connectorId": 2,
                },
            )
        station = rig.station()
        assert station["version"] == "2.0.1"
        assert station["boot"]["firmware"] == "2"
        assert station["boot"]["boot_reason"] == "PowerUp"
        assert station["connectors"]["1.2"]["status"] == "Available"

    def event(self, kind, **extra):
        return {
            "eventType": kind,
            "timestamp": TIME,
            "triggerReason": "Authorized",
            "seqNo": 0,
            "transactionInfo": {"transactionId": "TX1"},
            **extra,
        }

    async def test_a_whole_transaction(self, rig):
        rig.store.update_settings({"id_tags": {"T": "Blocked"}})
        reading = {"timestamp": TIME, "sampledValue": [{"value": 2.5}]}
        kilowatt_hours = {
            "timestamp": TIME,
            "sampledValue": [
                {"value": 4.5, "unitOfMeasure": {"unit": "kWh"}},
            ],
        }
        async with self.connect(rig) as ws:
            started = await ask(
                ws,
                "TransactionEvent",
                self.event(
                    "Started",
                    evse={"id": 1},
                    idToken={"idToken": "T", "type": "Central"},
                    meterValue=[reading],
                ),
            )
            assert started[2]["idTokenInfo"]["status"] == "Blocked"
            await ask(
                ws,
                "TransactionEvent",
                self.event("Updated", meterValue=[kilowatt_hours]),
            )
            ended = self.event("Ended")
            ended["transactionInfo"]["stoppedReason"] = "Remote"
            assert (await ask(ws, "TransactionEvent", ended))[2] == {}
        done = rig.station()["transactions"][0]
        assert done["id"] == "TX1" and done["id_tag"] == "T" and done["evse"] == 1
        assert done["reason"] == "Remote" and not done["active"]
        assert done["meter_last"] - done["meter_start"] == 4497.5
        # A reading with no EVSE of its own belongs to its transaction's EVSE.
        assert "1" in rig.station()["meters"]

    async def test_an_update_for_an_unknown_transaction_is_flagged(self, rig):
        async with self.connect(rig) as ws:
            await ask(ws, "TransactionEvent", self.event("Updated"))
        assert any("unknown transaction" in problem for problem in rig.problems())

    async def test_notify_report_fills_the_table(self, rig):
        report = {
            "requestId": 1,
            "generatedAt": TIME,
            "seqNo": 0,
            "reportData": [
                {
                    "component": {"name": "OCPPCommCtrlr"},
                    "variable": {"name": "HeartbeatInterval"},
                    "variableAttribute": [{"value": "60", "mutability": "ReadWrite"}],
                },
                {
                    "component": {"name": "EVSE", "instance": "1"},
                    "variable": {"name": "Power"},
                    "variableAttribute": [
                        {"value": "7", "mutability": "ReadOnly"},
                        {"type": "MaxSet", "value": "22", "mutability": "ReadOnly"},
                    ],
                },
            ],
        }
        async with self.connect(rig) as ws:
            assert (await ask(ws, "NotifyReport", report))[0] == 3
        config = rig.station()["config"]
        beat = config["OCPPCommCtrlr.HeartbeatInterval"]
        assert beat["value"] == "60" and not beat["readonly"]
        assert beat["component"] == {"name": "OCPPCommCtrlr"}
        assert config["EVSE.1.Power"]["readonly"]
        assert config["EVSE.1.Power (MaxSet)"]["value"] == "22"

    async def test_set_variables_only_changes_what_the_charger_took(self, rig):
        report = {
            "requestId": 1,
            "generatedAt": TIME,
            "seqNo": 0,
            "reportData": [
                {
                    "component": {"name": "C"},
                    "variable": {"name": name},
                    "variableAttribute": [{"value": "1", "mutability": "ReadWrite"}],
                }
                for name in ("Good", "Bad")
            ],
        }
        data = [
            {
                "attributeValue": "2",
                "component": {"name": "C"},
                "variable": {"name": name},
            }
            for name in ("Good", "Bad")
        ]
        answer = [
            {
                "attributeStatus": status,
                "component": {"name": "C"},
                "variable": {"name": name},
            }
            for name, status in (("Good", "Accepted"), ("Bad", "Rejected"))
        ]
        async with self.connect(rig) as ws:
            await ask(ws, "NotifyReport", report)
            charger = asyncio.ensure_future(
                answering(ws, lambda m: [3, m[1], {"setVariableResult": answer}])
            )
            await rig.command("CP1", "SetVariables", {"setVariableData": data})
            await charger
        config = rig.station()["config"]
        assert config["C.Good"]["value"] == "2"
        assert config["C.Bad"]["value"] == "1"

    async def test_commands_work_on_2_0_1(self, rig):
        async with self.connect(rig) as ws:
            charger = asyncio.ensure_future(
                answering(ws, lambda m: [3, m[1], {"status": "Accepted"}])
            )
            result = await rig.command("CP1", "Reset", {"type": "Immediate"})
            await charger
        assert result["payload"]["status"] == "Accepted"


CHARGER_MESSAGES = {
    "1.6": (
        "Authorize BootNotification DataTransfer DiagnosticsStatusNotification "
        "FirmwareStatusNotification Heartbeat LogStatusNotification MeterValues "
        "SecurityEventNotification SignCertificate SignedFirmwareStatusNotification "
        "StartTransaction StatusNotification StopTransaction"
    ),
    "2.0.1": (
        "Authorize BootNotification ClearedChargingLimit DataTransfer "
        "FirmwareStatusNotification Get15118EVCertificate GetCertificateStatus "
        "Heartbeat LogStatusNotification MeterValues NotifyChargingLimit "
        "NotifyCustomerInformation NotifyDisplayMessages NotifyEVChargingNeeds "
        "NotifyEVChargingSchedule NotifyEvent NotifyMonitoringReport NotifyReport "
        "PublishFirmwareStatusNotification ReportChargingProfiles "
        "ReservationStatusUpdate SecurityEventNotification SignCertificate "
        "StatusNotification TransactionEvent"
    ),
}


class TestCoverage:
    def test_every_charger_message_has_a_handler(self):
        for version, cls in (("1.6", Station16), ("2.0.1", Station201)):
            declared = {
                getattr(cls, name)._on_action
                for name in dir(cls)
                if hasattr(getattr(cls, name), "_on_action")
            }
            assert declared == set(CHARGER_MESSAGES[version].split()), version

    @pytest.mark.parametrize(
        "version,package", [("1.6", v16), ("2.0.1", v201)], ids=["1.6", "2.0.1"]
    )
    def test_requests_and_answers_cover_every_action(self, version, package):
        """Every action of the version is a command, a charger message or both."""
        commands = set(COMMANDS[version])
        charger = set(CHARGER_MESSAGES[version].split())
        actions = {member.value for member in package.enums.Action}
        assert commands | charger == actions

    @pytest.mark.parametrize(
        "version,action",
        [(v, a) for v, actions in COMMANDS.items() for a in actions],
    )
    def test_every_command_has_a_form_schema(self, version, action):
        schema = request_schema(version, action)
        assert schema["type"] == "object"
        assert "$ref" not in json.dumps(schema)
        assert "customData" not in json.dumps(schema)

    @pytest.mark.parametrize(
        "version,action", [(v, a) for v, actions in COMMANDS.items() for a in actions]
    )
    def test_every_field_of_a_form_has_a_type(self, version, action):
        """An empty or cut-off field crashes the form, or can't be filled in."""

        def check(schema, path):
            assert schema, path
            for name, field in schema.get("properties", {}).items():
                check(field, f"{path}.{name}")
            assert set(schema.get("required", ())) <= set(schema.get("properties", ()))
            if schema.get("type") == "array":
                check(schema["items"], f"{path}[]")

        check(request_schema(version, action), action)

    def test_fields_named_id_are_kept(self):
        assert "id" in request_schema("1.6", "ClearChargingProfile")["properties"]
        assert "id" in request_schema("2.0.1", "ReserveNow")["properties"]

    def test_unknown_commands_have_no_schema(self):
        assert request_schema("1.6", "../../secret") is None
        assert request_schema("9.9", "Reset") is None

    @pytest.mark.parametrize(
        "version,action,payload",
        [
            ("2.0.1", "Get15118EVCertificate", None),
            ("2.0.1", "GetCertificateStatus", None),
            ("2.0.1", "NotifyEVChargingNeeds", None),
            ("2.0.1", "NotifyEVChargingSchedule", None),
        ],
    )
    def test_fixed_answers_pass_their_own_schemas(self, version, action, payload):
        answers = {
            "Get15118EVCertificate": {"status": "Failed", "exiResponse": ""},
            "GetCertificateStatus": {"status": "Failed"},
            "NotifyEVChargingNeeds": {"status": "Rejected"},
            "NotifyEVChargingSchedule": {"status": "Accepted"},
        }
        message = Call("1", action, {}).create_call_result(answers[action])
        _validate_payload(message, version)


class TestWeb:
    def test_screen_loads(self, rig):
        assert rig.web.get("/").status_code == 200
        assert rig.web.get("/static/app.js").status_code == 200

    def test_every_command_has_a_place_on_the_commands_tab(self, rig):
        script = rig.web.get("/static/app.js").get_data(as_text=True)
        groups = script.split("const COMMAND_GROUPS = [", 1)[1].split("\n];", 1)[0]
        placed = re.findall(r'^ {4}\["(\w+)", "', groups, re.MULTILINE)
        assert len(placed) == len(set(placed))
        assert set(placed) == {a for actions in COMMANDS.values() for a in actions}

    def test_a_foreign_host_is_refused(self, rig):
        response = rig.web.get("/api/overview", headers={"Host": "evil.example"})
        assert response.status_code == 403

    def test_a_foreign_page_cannot_send_commands(self, rig):
        response = rig.web.post(
            "/api/stations/CP1/commands",
            json={"action": "Reset", "payload": {"type": "Hard"}},
            headers={"Origin": "http://evil.example"},
        )
        assert response.status_code == 403

    def test_unknown_charge_point(self, rig):
        assert rig.web.get("/api/stations/none").status_code == 404
        assert rig.web.get("/api/stations/none/frames").get_json() == []

    def test_a_payload_that_is_not_an_object(self, rig):
        rig.store.connected("CP1", "1.6", "here")
        result = rig.web.post(
            "/api/stations/CP1/commands", json={"action": "Reset", "payload": [1]}
        ).get_json()
        assert result["outcome"] == "not_sent"

    @pytest.mark.parametrize(
        "bad",
        [
            {"boot_status": "Maybe"},
            {"heartbeat_interval": -1},
            {"heartbeat_interval": True},
            {"ws_port": 70000},
            {"response_timeout": 0},
            {"id_tags": {"TAG": "Nonsense"}},
            {"id_tags": {"x" * 21: "Accepted"}},
            {"boot_status": ["Accepted"]},
            {"default_id_tag": ""},
            {"unknown_setting": 1},
        ],
    )
    def test_bad_settings_change_nothing(self, rig, bad):
        before = rig.store.settings()
        response = rig.web.post("/api/settings", json=bad)
        assert response.status_code == 400
        assert rig.store.settings() == before

    def test_good_settings_are_kept_across_a_restart(self, rig, tmp_path):
        answer = rig.web.post(
            "/api/settings",
            json={"boot_status": "Pending", "id_tags": {"A": "Expired"}},
        )
        assert answer.get_json()["ok"]
        again = Store(tmp_path / "state")
        assert again.setting("boot_status") == "Pending"
        assert again.tag_status("A") == "Expired"

    def test_a_port_change_asks_for_a_restart(self, rig):
        overview = rig.web.get("/api/overview").get_json()
        assert not overview["server"]["restart_needed"]
        rig.web.post("/api/settings", json={"ws_port": 9999})
        overview = rig.web.get("/api/overview").get_json()
        assert overview["server"]["restart_needed"]


class TestSavedSettings:
    def test_one_bad_value_only_loses_itself(self):
        files.save_settings({"ws_port": "nine", "boot_status": "Pending"})
        store = Store()
        assert store.setting("ws_port") == 9091
        assert store.setting("boot_status") == "Pending"

    def test_a_damaged_old_file_is_left_and_the_defaults_used(
        self, tmp_path, monkeypatch
    ):
        old = tmp_path / "csms_data"
        old.mkdir()
        (old / "settings.json").write_text("{oops", encoding="utf-8")
        monkeypatch.setattr(files, "OLD_DATA_DIR", old)
        files.move_out_of_install_folder(list(DEFAULT_SETTINGS))
        assert (old / "settings.json").is_file()
        assert Store().setting("ws_port") == 9091

    def test_old_settings_and_oca_results_move_out_of_the_program_folder(
        self, tmp_path, monkeypatch
    ):
        old = tmp_path / "csms_data"
        (old / "oca").mkdir(parents=True)
        settings = {"boot_status": "Pending", "next_transaction_id": 41, "junk": 1}
        (old / "settings.json").write_text(json.dumps(settings), encoding="utf-8")
        oca = {"values": {"heartbeat": 45}, "features": {}}
        (old / "oca.json").write_text(json.dumps(oca), encoding="utf-8")
        (old / "oca" / "CP1.json").write_text('{"TC_001_CS": {}}', encoding="utf-8")
        monkeypatch.setattr(files, "OLD_DATA_DIR", old)
        files.move_out_of_install_folder([*DEFAULT_SETTINGS, "next_transaction_id"])

        saved = config.tool_settings("OCPP")
        assert saved["boot_status"] == "Pending" and "junk" not in saved
        assert saved["oca"]["values"]["heartbeat"] == 45
        assert Store().setting("boot_status") == "Pending"
        assert (files.state_dir() / "oca" / "CP1.json").is_file()
        assert (old / "settings.json.migrated").is_file()
        assert (old / "oca.json.migrated").is_file()
        assert (old / "oca.migrated" / "CP1.json").is_file()  # kept, not deleted
        assert not (old / "oca").exists()


class FailingFile:
    def write(self, text):
        raise OSError(28, "No space left on device")

    def flush(self):
        pass

    def close(self):
        pass


def session_doc(folder):
    return json.loads((Path(folder) / "session.json").read_text(encoding="utf-8"))


def clear_data_root():
    cfg = config.load()
    cfg["dataRoot"] = None
    config.save(cfg)


class TestRootlineSessions:
    """One Rootline session per charger connection [A3-002]."""

    async def test_a_connection_is_one_session(self, rig, data_root):
        async with rig.connect() as ws:
            await ask(ws, "Heartbeat", {})
            folder = Path(rig.store.session_folder("CP1"))
            assert session_doc(folder)["status"] == "running"
        await until(lambda: not rig.station()["connected"])
        assert sessions(data_root, "OCPP") == [folder]
        assert re.fullmatch(
            r"OCPP_CP1_\d{4}-\d\d-\d\d_\d\d-\d\d-\d\d_UTC[+-]\d{4}", folder.name
        )
        doc = session_doc(folder)
        assert doc["status"] == "completed" and doc["device"] == "CP1"
        assert doc["meta"]["ocppVersion"] == "1.6"
        assert '"Heartbeat"' in rig.log()
        network = rig.log(name="network.log")
        assert "CP1 connected" in network and "CP1 disconnected" in network
        assert rig.station()["session_dir"] == str(folder)

    async def test_an_abnormal_close_ends_it_failed(self, rig):
        async with rig.connect() as ws:
            await ask(ws, "Heartbeat", {})
            await ws.close(code=1001)
        await until(lambda: not rig.station()["connected"])
        doc = session_doc(rig.store.session_folder("CP1"))
        assert doc["status"] == "failed" and "1001" in doc["failure"]

    async def test_a_new_connection_ends_the_old_session(self, rig, data_root):
        old = await rig.connect()
        await ask(old, "Heartbeat", {})
        first = rig.store.session_folder("CP1")
        async with rig.connect() as new:
            await ask(new, "Heartbeat", {})
            second = rig.store.session_folder("CP1")
            assert second != first
            assert session_doc(first)["status"] == "completed"
            assert session_doc(second)["status"] == "running"
        await old.close()
        await until(lambda: session_doc(second)["status"] != "running")
        assert len(sessions(data_root, "OCPP")) == 2

    async def test_closing_the_csms_aborts_open_sessions(self, rig):
        async with rig.connect() as ws:
            await ask(ws, "Heartbeat", {})
            rig.store.shutdown("CSMS closed")
            assert session_doc(rig.store.session_folder("CP1"))["status"] == "aborted"

    async def test_no_data_folder_refuses_the_charger_and_says_why(self, rig):
        clear_data_root()
        with pytest.raises(ConnectionClosed):
            async with rig.connect() as ws:
                await asyncio.wait_for(ws.recv(), 5)
        refused = rig.store.overview()["refused"]
        assert "data folder is not set" in refused[0]["reason"]
        assert rig.store.overview()["stations"] == []
        assert rig.web.get("/api/overview").get_json()["data_folder"] is None

    async def test_a_write_error_shows_and_fails_the_session(self, rig):
        async with rig.connect() as ws:
            await ask(ws, "Heartbeat", {})
            rig.store._recordings["CP1"].messages._fh = FailingFile()
            await ask(ws, "Heartbeat", {}, unique_id="2")
            assert "No space left" in rig.station()["logging_error"]
            summary = rig.web.get("/api/overview").get_json()["stations"][0]
            assert "No space left" in summary["logging_error"]
        await until(lambda: not rig.station()["connected"])
        assert session_doc(rig.store.session_folder("CP1"))["status"] == "failed"

    async def test_nothing_is_written_in_the_program_folder(self, tmp_path):
        before = snapshot(files.ROOT)
        quick = Rig(tmp_path)
        try:
            quick.web.post("/api/settings", json={"boot_status": "Pending"})
            async with quick.connect() as ws:
                await ask(ws, "Heartbeat", {})
        finally:
            quick.server.stop()
        assert snapshot(files.ROOT) == before


class TestScreenRoutes:
    def test_a_form_post_is_refused(self, rig):
        response = rig.web.post("/api/settings", data={"boot_status": "Pending"})
        assert response.status_code == 415

    async def test_open_logs_opens_the_session_folder(self, rig, monkeypatch):
        opened = []
        monkeypatch.setattr(
            "rootline_common.platform.open_folder", lambda p: opened.append(str(p))
        )
        async with rig.connect() as ws:
            await ask(ws, "Heartbeat", {})
        answer = rig.web.post("/api/logs/open", json={"station": "CP1"}).get_json()
        assert answer["ok"] and opened == [rig.store.session_folder("CP1")]

    def test_open_logs_without_a_data_folder_says_how_to_fix_it(self, rig):
        clear_data_root()
        response = rig.web.post("/api/logs/open", json={})
        assert response.status_code == 412
        assert response.get_json()["code"] == "data_root_not_set"


class TestWhoCanConnect:
    """P5 5.2 / 5.3: only the chargers under test, maybe with a password [B5-003]."""

    @staticmethod
    async def refused_status(rig, station_id, **kwargs):
        with pytest.raises(websockets.exceptions.InvalidStatusCode) as caught:
            await websockets.connect(
                f"ws://127.0.0.1:{rig.server.port}/{station_id}",
                subprotocols=["ocpp1.6"],
                **kwargs,
            )
        return caught.value.status_code

    async def test_an_unknown_charger_id_is_refused_at_the_handshake(self, rig):
        rig.store.update_settings({"accept_any_id": False, "allowed_ids": ["CP1"]})
        assert await self.refused_status(rig, "CP9") == 404
        assert not rig.store.station("CP9")
        assert "CP9" not in rig.store.last_sessions
        async with rig.connect("CP1") as ws:
            assert (await ask(ws, "Heartbeat", {}))[0] == 3

    async def test_an_empty_list_refuses_everyone_unless_any_id_is_ticked(self, rig):
        rig.store.update_settings({"accept_any_id": False, "allowed_ids": []})
        assert await self.refused_status(rig, "CP1") == 404
        rig.store.update_settings({"accept_any_id": True})
        async with rig.connect("CP1") as ws:
            assert (await ask(ws, "Heartbeat", {}))[0] == 3

    async def test_security_profile_1_checks_the_basic_password(self, rig, cfg_dir):
        from rootline_common import secretstore

        secretstore.put(server_module.PASSWORD_SECRET, "s3cret-key")
        rig.store.update_settings({"require_password": True})

        def basic(user, password):
            token = base64.b64encode(f"{user}:{password}".encode()).decode()
            return {"Authorization": f"Basic {token}"}

        assert await self.refused_status(rig, "CP1") == 401
        assert (
            await self.refused_status(rig, "CP1", extra_headers=basic("CP1", "wrong"))
            == 401
        )
        assert (
            await self.refused_status(
                rig, "CP1", extra_headers=basic("CP2", "s3cret-key")
            )
            == 401
        )
        async with rig.connect("CP1", extra_headers=basic("CP1", "s3cret-key")) as ws:
            assert (await ask(ws, "Heartbeat", {}))[0] == 3
        assert "s3cret-key" not in rig.log("CP1", "ocpp_messages.log")

    def test_the_startup_line_names_address_allow_list_and_auth(self, rig):
        rig.store.update_settings(
            {"accept_any_id": False, "allowed_ids": ["CP1", "CP2"]}
        )
        line = rig.server.listen_line()
        assert line.startswith(f"CSMS listening on ws://127.0.0.1:{rig.server.port}")
        assert "allow-list=[CP1, CP2]" in line and line.endswith("auth=none")


def test_ui_port_order_cli_then_config_then_default(tmp_path, monkeypatch):
    """[AUDIT B2] The screen's port: --ui-port, then config.json ports.ocpp, then 5100.
    main() stops at the busy-port check, so nothing is bound. The charger port (9091)
    is not part of this."""
    from csms import __main__ as entry
    from rootline_common.testing import temp_rootline

    used = []
    monkeypatch.setattr(entry, "_port_free", lambda port: used.append(port) or False)
    monkeypatch.setattr(entry, "_already_running", lambda port: False)
    with temp_rootline(tmp_path):
        assert entry.main([]) == 1
        cfg = config.load()
        cfg["ports"]["ocpp"] = 5199
        config.save(cfg)
        assert entry.main([]) == 1
        assert entry.main(["--ui-port", "5177"]) == 1
    assert used == [5100, 5199, 5177]
