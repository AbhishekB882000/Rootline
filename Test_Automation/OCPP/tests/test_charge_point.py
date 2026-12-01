import asyncio
import json
import logging
from dataclasses import dataclass, fields
from typing import List, Optional

import pytest

from ocpp.charge_point import (
    _is_dataclass_instance,
    _is_optional_field,
    _raise_key_error,
    camel_to_snake_case,
    extract_charge_point_id,
    remove_nones,
    serialize_as_dict,
    snake_to_camel_case,
)
from ocpp.exceptions import (
    GenericError,
    NotImplementedError,
    NotSupportedError,
    OCPPError,
    ProtocolError,
)
from ocpp.experimental.v21 import ChargePoint as ChargePoint21
from ocpp.messages import CallResult
from ocpp.routing import after, on
from ocpp.v16 import ChargePoint as ChargePoint16
from ocpp.v16 import call, call_result
from ocpp.v16.enums import Action, ResetStatus, ResetType
from tests.conftest import QueueConnection, sent


class TestChargePointId:
    @pytest.mark.parametrize(
        "path,expected",
        [
            ("/CP001", "CP001"),
            ("/ocpp/CP001", "CP001"),
            ("/ocpp/CP001/", "CP001"),
            ("/ocpp/CP001?token=abc", "CP001"),
            ("/CP001#frag", "CP001"),
            ("/ CP001 ", "CP001"),
            ("/", None),
            ("", None),
            (None, None),
            ("/   ", None),
        ],
    )
    def test_extract(self, path, expected):
        assert extract_charge_point_id(path) == expected


class TestKeyConversion:
    @pytest.mark.parametrize(
        "camel,snake",
        [
            ("chargePointVendor", "charge_point_vendor"),
            ("idTagInfo", "id_tag_info"),
            ("iso15118CertificateHashData", "iso15118_certificate_hash_data"),
            ("ocppCsmsUrl", "ocpp_csms_url"),
            ("responderURL", "responder_url"),
            ("receiptUrl", "receipt_url"),
            ("fullSoC", "full_soc"),
            ("SOCLimitReached", "soc_limit_reached"),
            ("evMaxV2XEnergyRequest", "ev_max_v2x_energy_request"),
            ("v2xBaseline", "v2x_baseline"),
            ("limit_L2", "limit_l2"),
            ("taxRuleID", "tax_rule_id"),
            ("evseId", "evse_id"),
        ],
    )
    def test_both_directions(self, camel, snake):
        assert camel_to_snake_case({camel: 1}) == {snake: 1}
        assert snake_to_camel_case({snake: 1}) == {camel: 1}

    def test_legacy_spelling_is_accepted_inbound(self):
        assert camel_to_snake_case({"ocppCSMSURL": 1}) == {"ocpp_csms_url": 1}

    def test_substrings_are_not_mangled(self):
        assert snake_to_camel_case({"evse_socket": 1}) == {"evseSocket": 1}
        assert snake_to_camel_case({"my_urls": 1}) == {"myUrls": 1}
        assert snake_to_camel_case({"associated": 1}) == {"associated": 1}

    def test_recursive(self):
        camel = {"aB": {"cD": [{"eF": 1}, 2]}}
        assert camel_to_snake_case(camel) == {"a_b": {"c_d": [{"e_f": 1}, 2]}}
        assert snake_to_camel_case(camel_to_snake_case(camel)) == camel

    def test_values_are_untouched(self):
        assert camel_to_snake_case({"aB": "cD"}) == {"a_b": "cD"}
        assert camel_to_snake_case("aB") == "aB"


def test_remove_nones():
    assert remove_nones(
        {"a": None, "b": {"c": None, "d": 1}, "e": [None, {"f": None}, 2]}
    ) == {
        "b": {"d": 1},
        "e": [{}, 2],
    }
    assert remove_nones(5) == 5
    assert remove_nones({"zero": 0, "empty": "", "no": False}) == {
        "zero": 0,
        "empty": "",
        "no": False,
    }


class TestSerialize:
    @dataclass
    class Inner:
        value: int

    @dataclass
    class Outer:
        one: "TestSerialize.Inner"
        many: list
        mapping: dict
        maybe: Optional[int] = None

    def test_nested_dataclasses_all_survive(self):
        inner = self.Inner
        outer = self.Outer(inner(1), [inner(2), inner(3)], {"k": inner(4)})
        assert serialize_as_dict(outer) == {
            "one": {"value": 1},
            "many": [{"value": 2}, {"value": 3}],
            "mapping": {"k": {"value": 4}},
            "maybe": None,
        }

    def test_is_dataclass_instance(self):
        assert _is_dataclass_instance(self.Inner(1))
        assert not _is_dataclass_instance(self.Inner)
        assert not _is_dataclass_instance({"value": 1})

    def test_is_optional_field(self):
        @dataclass
        class Sample:
            required: int
            optional: Optional[int] = None
            pipe: int | None = None
            items: List[int] | None = None

        by_name = {f.name: _is_optional_field(f) for f in fields(Sample)}
        assert by_name == {
            "required": False,
            "optional": True,
            "pipe": True,
            "items": True,
        }


class TestRaiseKeyError:
    @pytest.mark.parametrize(
        "action,version",
        [
            ("Heartbeat", "1.6"),
            ("Heartbeat", "2.0.1"),
            ("Heartbeat", "2.0"),
            ("Heartbeat", "2.1"),
            ("AFRRSignal", "2.1"),
        ],
    )
    def test_known_action(self, action, version):
        with pytest.raises(NotImplementedError) as info:
            _raise_key_error(action, version)
        assert info.value.details["cause"] == f"No handler for {action} registered."

    @pytest.mark.parametrize(
        "action,version",
        [
            ("Nope", "1.6"),
            ("Nope", "2.0.1"),
            ("AFRRSignal", "2.0.1"),
            ("Heartbeat", "9"),
        ],
    )
    def test_unknown_action(self, action, version):
        with pytest.raises(NotSupportedError) as info:
            _raise_key_error(action, version)
        assert (
            info.value.details["cause"] == f"{action} not supported by OCPP{version}."
        )


class Station(ChargePoint16):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.events = []

    @on(Action.heartbeat)
    def on_heartbeat(self):
        return call_result.Heartbeat(current_time="2024-01-15T10:00:00.000Z")

    @on(Action.authorize)
    async def on_authorize(self, id_tag, call_unique_id):
        self.events.append(("authorize", id_tag, call_unique_id))
        return call_result.Authorize(id_tag_info={"status": "Accepted"})

    @after(Action.authorize, inject_response=True)
    def after_authorize(self, id_tag, call_response, call_unique_id):
        self.events.append(("after", call_response, call_unique_id))

    @on(Action.reset)
    def on_reset(self, type):
        raise GenericError("Refused", {"why": "busy"})

    @on(Action.clear_cache)
    def on_clear_cache(self):
        raise ValueError("private detail")

    @on(Action.get_local_list_version)
    def on_bad_response(self):
        return call_result.GetLocalListVersion(list_version="not a number")

    @on(Action.data_transfer, skip_schema_validation=True)
    def on_data_transfer(self, **kwargs):
        self.events.append(("data", kwargs))
        return call_result.DataTransfer(status="NotARealStatus")

    @after(Action.status_notification)
    async def only_an_after_hook(self, **kwargs):
        pass


class TestInbound:
    async def test_sync_handler(self, connection):
        cp = Station("CP", connection)
        await cp.route_message('[2,"1","Heartbeat",{}]')
        assert sent(connection) == [3, "1", {"currentTime": "2024-01-15T10:00:00.000Z"}]

    async def test_async_handler_gets_unique_id_and_after_hook_gets_response(
        self, connection
    ):
        cp = Station("CP", connection)
        await cp.route_message('[2,"7","Authorize",{"idTag":"T"}]')
        assert sent(connection)[2] == {"idTagInfo": {"status": "Accepted"}}
        assert cp.events == [
            ("authorize", "T", "7"),
            ("after", {"id_tag_info": {"status": "Accepted"}}, "7"),
        ]

    async def test_response_goes_out_before_the_after_hook(self, connection):
        order = []

        class Ordered(ChargePoint16):
            @on(Action.heartbeat)
            def on_heartbeat(self):
                return call_result.Heartbeat(current_time="2024-01-15T10:00:00Z")

            @after(Action.heartbeat)
            def done(self):
                order.append(connection.send.await_count)

        await Ordered("CP", connection).route_message('[2,"1","Heartbeat",{}]')
        assert order == [1]

    async def test_async_after_hook_does_not_block_the_loop(self, connection):
        release = asyncio.Event()
        finished = []

        class Slow(ChargePoint16):
            @on(Action.heartbeat)
            def on_heartbeat(self):
                return call_result.Heartbeat(current_time="2024-01-15T10:00:00Z")

            @after(Action.heartbeat)
            async def slow(self):
                await release.wait()
                finished.append(True)

        cp = Slow("CP", connection)
        await asyncio.wait_for(cp.route_message('[2,"1","Heartbeat",{}]'), 1)
        assert finished == [] and len(cp._after_tasks) == 1
        release.set()
        await asyncio.sleep(0)
        await asyncio.sleep(0)
        assert finished == [True] and not cp._after_tasks

    async def test_failing_after_hooks_are_logged_not_sent(self, connection, caplog):
        class Failing(ChargePoint16):
            @on(Action.heartbeat)
            def on_heartbeat(self):
                return call_result.Heartbeat(current_time="2024-01-15T10:00:00Z")

            @after(Action.heartbeat)
            def fails(self):
                raise RuntimeError("sync hook")

            @on(Action.authorize)
            def on_authorize(self, id_tag):
                return call_result.Authorize(id_tag_info={"status": "Accepted"})

            @after(Action.authorize)
            async def fails_later(self, id_tag):
                raise RuntimeError("async hook")

        cp = Failing("CP", connection)
        with caplog.at_level(logging.ERROR, logger="ocpp"):
            await cp.route_message('[2,"1","Heartbeat",{}]')
            await cp.route_message('[2,"2","Authorize",{"idTag":"T"}]')
            await asyncio.sleep(0)
            await asyncio.sleep(0)
        assert [sent(connection, i)[0] for i in range(2)] == [3, 3]
        assert "sync hook" in caplog.text and "async hook" in caplog.text

    async def test_invalid_request_gets_call_error_and_handler_is_skipped(
        self, connection
    ):
        cp = Station("CP", connection)
        await cp.route_message('[2,"1","Authorize",{}]')
        frame = sent(connection)
        assert frame[:3] == [4, "1", "ProtocolError"]
        assert cp.events == []

    async def test_ocpp_error_from_a_handler(self, connection):
        await Station("CP", connection).route_message('[2,"1","Reset",{"type":"Hard"}]')
        assert sent(connection) == [4, "1", "GenericError", "Refused", {"why": "busy"}]

    async def test_unexpected_error_from_a_handler_stays_private(self, connection):
        await Station("CP", connection).route_message('[2,"1","ClearCache",{}]')
        frame = sent(connection)
        assert frame[:2] == [4, "1"] and frame[2] == "InternalError"
        assert "private" not in json.dumps(frame)

    async def test_handler_returning_an_invalid_response(self, connection):
        await Station("CP", connection).route_message(
            '[2,"1","GetLocalListVersion",{}]'
        )
        assert sent(connection)[0] == 4
        assert sent(connection)[2] == "TypeConstraintViolation"

    async def test_skip_schema_validation_covers_request_and_response(self, connection):
        cp = Station("CP", connection)
        await cp.route_message('[2,"1","DataTransfer",{"notInSchema":1}]')
        assert sent(connection) == [3, "1", {"status": "NotARealStatus"}]
        assert cp.events == [("data", {"not_in_schema": 1})]

    async def test_known_action_without_a_handler(self, connection):
        await Station("CP", connection).route_message('[2,"1","UnlockConnector",{}]')
        assert sent(connection)[:3] == [4, "1", "NotImplemented"]
        assert "No handler for UnlockConnector" in sent(connection)[4]["cause"]

    async def test_after_hook_alone_is_not_a_handler(self, connection):
        await Station("CP", connection).route_message('[2,"1","StatusNotification",{}]')
        assert sent(connection)[:3] == [4, "1", "NotImplemented"]

    async def test_unknown_action(self, connection):
        await Station("CP", connection).route_message('[2,"1","Nope",{}]')
        assert sent(connection)[:3] == [4, "1", "NotSupported"]

    @pytest.mark.parametrize("raw", ["{bad", "[]", '[9,"1",{}]', "5"])
    async def test_unparseable_messages_are_logged_and_dropped(
        self, connection, raw, caplog
    ):
        with caplog.at_level(logging.ERROR, logger="ocpp"):
            await Station("CP", connection).route_message(raw)
        connection.send.assert_not_called()
        assert "Unable to parse message" in caplog.text

    @pytest.mark.parametrize(
        "raw",
        [
            '[2,"1",["Heartbeat"],{}]',
            '[2,"1","Heartbeat",5]',
            '[2,"1","Authorize",[1]]',
        ],
    )
    async def test_strange_call_frames_get_an_error_not_a_crash(self, connection, raw):
        await Station("CP", connection).route_message(raw)
        assert sent(connection)[0] == 4

    async def test_responses_go_to_the_queue(self, connection):
        cp = Station("CP", connection)
        await cp.route_message('[3,"1",{}]')
        await cp.route_message('[4,"2","GenericError","d",{}]')
        assert cp._response_queue.qsize() == 2
        connection.send.assert_not_called()


def answer(cp, connection, payload=None, delay=0):
    """Replies to the next CALL the way the other side would."""

    async def reply(message):
        frame = json.loads(message)
        await asyncio.sleep(delay)
        await cp.route_message(json.dumps([3, frame[1], payload or {}]))

    connection.send.side_effect = reply


class TestOutbound:
    async def test_payload_on_the_wire_and_typed_response(self, connection):
        cp = ChargePoint16("CP", connection)
        answer(
            cp,
            connection,
            {
                "status": "Accepted",
                "currentTime": "2024-01-15T10:00:00Z",
                "interval": 300,
            },
        )
        response = await cp.call(
            call.BootNotification(charge_point_model="M", charge_point_vendor="V")
        )
        frame = sent(connection)
        assert frame[0] == 2 and frame[2] == "BootNotification"
        assert frame[3] == {"chargePointModel": "M", "chargePointVendor": "V"}
        assert isinstance(response, call_result.BootNotification)
        assert (response.status, response.interval) == ("Accepted", 300)

    async def test_unique_id_is_a_new_uuid_string_each_time(self, connection):
        cp = ChargePoint16("CP", connection)
        answer(cp, connection, {"currentTime": "2024-01-15T10:00:00Z"})
        await cp.call(call.Heartbeat())
        await cp.call(call.Heartbeat())
        first, second = sent(connection, 0)[1], sent(connection, 1)[1]
        assert first != second and len(first) == 36

    async def test_unique_id_can_be_given_or_generated_by_a_custom_function(
        self, connection
    ):
        cp = ChargePoint16("CP", connection)
        answer(cp, connection, {"currentTime": "2024-01-15T10:00:00Z"})
        await cp.call(call.Heartbeat(), unique_id="mine")
        assert sent(connection)[1] == "mine"
        cp._unique_id_generator = lambda: 1234
        await cp.call(call.Heartbeat())
        assert sent(connection)[1] == "1234"

    async def test_invalid_call_is_refused_before_sending(self, connection):
        cp = ChargePoint16("CP", connection)
        with pytest.raises(ProtocolError):
            await cp.call(call.Reset(type=None))
        connection.send.assert_not_called()

    async def test_skip_schema_validation(self, connection):
        cp = ChargePoint16("CP", connection)
        answer(cp, connection, {"status": "NotARealStatus"})
        response = await cp.call(call.Reset(type=None), skip_schema_validation=True)
        assert sent(connection)[3] == {}
        assert response.status == "NotARealStatus"

    async def test_invalid_response_raises(self, connection):
        cp = ChargePoint16("CP", connection)
        answer(cp, connection, {"status": "Nope"})
        with pytest.raises(OCPPError):
            await cp.call(call.Reset(type=ResetType.soft))

    async def test_call_error_suppressed_or_raised(self, connection):
        cp = ChargePoint16("CP", connection)

        async def fail(message):
            frame = json.loads(message)
            await cp.route_message(json.dumps([4, frame[1], "GenericError", "no", {}]))

        connection.send.side_effect = fail
        assert await cp.call(call.Heartbeat()) is None
        with pytest.raises(GenericError):
            await cp.call(call.Heartbeat(), suppress=False)

    async def test_timeout_message(self, connection):
        cp = ChargePoint16("CP", connection, response_timeout=0.01)
        with pytest.raises(
            asyncio.TimeoutError, match=r'Waited 0.01s for response on \[2,"'
        ):
            await cp.call(call.Heartbeat())

    async def test_lock_is_released_after_a_timeout(self, connection):
        cp = ChargePoint16("CP", connection, response_timeout=0.01)
        with pytest.raises(asyncio.TimeoutError):
            await cp.call(call.Heartbeat())
        assert not cp._call_lock.locked()

    async def test_only_one_call_in_flight(self, connection):
        cp = ChargePoint16("CP", connection)
        in_flight = peak = 0

        async def reply(message):
            nonlocal in_flight, peak
            in_flight += 1
            peak = max(peak, in_flight)
            await asyncio.sleep(0.005)
            in_flight -= 1
            frame = json.loads(message)
            await cp.route_message(
                json.dumps([3, frame[1], {"currentTime": "2024-01-15T10:00:00Z"}])
            )

        connection.send.side_effect = reply
        await asyncio.gather(*(cp.call(call.Heartbeat()) for _ in range(5)))
        assert peak == 1
        assert connection.send.await_count == 5

    async def test_mismatched_responses_are_discarded(self, connection, caplog):
        cp = ChargePoint16("CP", connection)
        for i in range(3):
            cp._response_queue.put_nowait(CallResult(f"other{i}", {}))
        cp._response_queue.put_nowait(CallResult("wanted", {"a": 1}))
        with caplog.at_level(logging.ERROR, logger="ocpp"):
            response = await cp._get_specific_response("wanted", 1)
        assert response.payload == {"a": 1}
        assert caplog.text.count("Ignoring response with unknown unique id") == 3

    async def test_thousands_of_mismatched_responses_cannot_overflow(self, connection):
        cp = ChargePoint16("CP", connection)
        cp.logger = logging.getLogger("ocpp.tests.quiet")
        cp.logger.disabled = True
        for i in range(5000):
            cp._response_queue.put_nowait(CallResult(str(i), {}))
        cp._response_queue.put_nowait(CallResult("wanted", {}))
        assert (await cp._get_specific_response("wanted", 5)).unique_id == "wanted"

    async def test_timeout_when_nothing_matches(self, connection):
        cp = ChargePoint16("CP", connection)
        cp._response_queue.put_nowait(CallResult("other", {}))
        with pytest.raises(asyncio.TimeoutError):
            await cp._get_specific_response("wanted", 0.01)


class TestConnected:
    """Two ChargePoint objects talking over an in-memory connection."""

    async def test_after_hook_can_call_the_other_side(self):
        to_csms: asyncio.Queue = asyncio.Queue()
        to_station: asyncio.Queue = asyncio.Queue()
        result = asyncio.get_running_loop().create_future()

        class Csms(ChargePoint16):
            @on(Action.heartbeat)
            def on_heartbeat(self):
                return call_result.Heartbeat(current_time="2024-01-15T10:00:00Z")

            @after(Action.heartbeat)
            async def ask_reset(self):
                response = await self.call(call.Reset(type=ResetType.soft))
                result.set_result(response.status)

        class Unit(ChargePoint16):
            @on(Action.reset)
            def on_reset(self, type):
                return call_result.Reset(status=ResetStatus.accepted)

        csms = Csms("CSMS", QueueConnection(to_csms, to_station))
        unit = Unit("CP", QueueConnection(to_station, to_csms))
        tasks = [asyncio.create_task(c.start()) for c in (csms, unit)]
        try:
            response = await unit.call(call.Heartbeat())
            assert response.current_time == "2024-01-15T10:00:00Z"
            assert await asyncio.wait_for(result, 2) == "Accepted"
        finally:
            for task in tasks:
                task.cancel()


def test_each_version_selects_its_own_modules():
    from ocpp.experimental.v21 import call as call21
    from ocpp.v201 import ChargePoint as ChargePoint201
    from ocpp.v201 import call as call201

    assert (ChargePoint16._ocpp_version, ChargePoint16._call) == ("1.6", call)
    assert (ChargePoint201._ocpp_version, ChargePoint201._call) == ("2.0.1", call201)
    assert (ChargePoint21._ocpp_version, ChargePoint21._call) == ("2.1", call21)
