import decimal
import json

import pytest

import ocpp.messages as messages
from ocpp.exceptions import (
    FormationViolationError,
    FormatViolationError,
    GenericError,
    InternalError,
    NotImplementedError,
    PropertyConstraintViolationError,
    ProtocolError,
    TypeConstraintViolationError,
    UnknownCallErrorCodeError,
    ValidationError,
)
from ocpp.messages import (
    Call,
    CallError,
    CallResult,
    MessageType,
    _DecimalEncoder,
    _validate_payload,
    get_validator,
    pack,
    unpack,
    validate_payload,
)


def boot(**fields):
    return Call(
        "1",
        "BootNotification",
        {"chargePointVendor": "V", "chargePointModel": "M", **fields},
    )


class TestUnpack:
    def test_call(self):
        msg = unpack('[2,"1","Heartbeat",{}]')
        assert isinstance(msg, Call)
        assert (msg.unique_id, msg.action, msg.payload) == ("1", "Heartbeat", {})

    def test_call_result(self):
        msg = unpack('[3,"1",{"a":1}]')
        assert isinstance(msg, CallResult)
        assert (msg.unique_id, msg.payload, msg.action) == ("1", {"a": 1}, None)

    def test_call_error(self):
        msg = unpack('[4,"1","GenericError","Bad",{"x":1}]')
        assert isinstance(msg, CallError)
        assert msg.error_code == "GenericError"
        assert msg.error_details == {"x": 1}

    def test_bytes(self):
        assert isinstance(unpack(b'[2,"1","Heartbeat",{}]'), Call)

    @pytest.mark.parametrize("raw", ["{not json", "", b"\xff\xfe", None])
    def test_invalid_json(self, raw):
        with pytest.raises(FormatViolationError):
            unpack(raw)

    @pytest.mark.parametrize(
        "raw", ['{"a":1}', "5", '"x"', "[]", '[2,"1"]', "[3]", "[4]"]
    )
    def test_wrong_shape(self, raw):
        with pytest.raises(ProtocolError):
            unpack(raw)

    @pytest.mark.parametrize("raw", ['[9,"1",{}]', '["2","1","A",{}]', '[null,"1",{}]'])
    def test_unknown_message_type(self, raw):
        with pytest.raises(PropertyConstraintViolationError):
            unpack(raw)


class TestWireFormat:
    def test_compact_json(self):
        assert boot().to_json() == (
            '[2,"1","BootNotification",'
            '{"chargePointVendor":"V","chargePointModel":"M"}]'
        )
        assert CallResult("1", {"a": 1}).to_json() == '[3,"1",{"a":1}]'
        assert CallError("1", "GenericError", "d").to_json() == (
            '[4,"1","GenericError","d",{}]'
        )

    def test_pack_is_to_json(self):
        call = boot()
        assert pack(call) == call.to_json()

    def test_round_trip(self):
        call = boot()
        assert unpack(pack(call)).payload == call.payload

    def test_create_call_result_keeps_id_and_action(self):
        result = boot().create_call_result({"a": 1})
        assert (result.unique_id, result.action, result.payload) == (
            "1",
            "BootNotification",
            {"a": 1},
        )

    def test_create_call_error_from_ocpp_error(self):
        error = boot().create_call_error(ProtocolError("why", {"k": "v"}))
        assert (error.error_code, error.error_description, error.error_details) == (
            "ProtocolError",
            "why",
            {"k": "v"},
        )

    def test_unexpected_error_details_are_not_sent(self):
        error = boot().create_call_error(ValueError("secret path C:/x"))
        assert error.error_code == "InternalError"
        assert "secret" not in error.to_json()

    def test_call_error_to_exception(self):
        exception = CallError("1", "GenericError", "d", {"a": 1}).to_exception()
        assert exception == GenericError("d", {"a": 1})
        assert isinstance(
            CallError("1", "InternalError", "d").to_exception(), InternalError
        )

    def test_unknown_error_code(self):
        with pytest.raises(UnknownCallErrorCodeError):
            CallError("1", "Nonsense", "d").to_exception()

    def test_decimal_encoded_with_one_place(self):
        assert json.dumps(decimal.Decimal("16.1"), cls=_DecimalEncoder) == "16.1"
        assert json.dumps(decimal.Decimal("16.14"), cls=_DecimalEncoder) == "16.1"

    def test_encoder_has_no_to_json_fallback(self):
        class HasToJson:
            def to_json(self):
                return "x"

        with pytest.raises(TypeError):
            json.dumps(HasToJson(), cls=_DecimalEncoder)


class TestValidation:
    def test_valid_request_passes(self):
        _validate_payload(boot(), "1.6")

    def test_missing_required_field(self):
        with pytest.raises(ProtocolError):
            _validate_payload(Call("1", "BootNotification", {}), "1.6")

    def test_wrong_type(self):
        with pytest.raises(TypeConstraintViolationError):
            _validate_payload(boot(chargeBoxSerialNumber=5), "1.6")

    def test_max_length(self):
        with pytest.raises(TypeConstraintViolationError):
            _validate_payload(boot(chargeBoxSerialNumber="x" * 26), "1.6")

    def test_additional_property_uses_each_versions_spelling(self):
        with pytest.raises(FormationViolationError):
            _validate_payload(boot(nope=1), "1.6")
        call = Call("1", "Heartbeat", {"nope": 1})
        with pytest.raises(FormatViolationError):
            _validate_payload(call, "2.0.1")

    def test_bad_enum_value(self):
        result = CallResult("1", {"status": "Nope"}, "Reset")
        with pytest.raises(FormationViolationError):
            _validate_payload(result, "1.6")

    def test_response_uses_response_schema(self):
        _validate_payload(CallResult("1", {"status": "Accepted"}, "Reset"), "1.6")
        _validate_payload(CallResult("1", {"status": "Accepted"}, "Reset"), "2.0.1")

    def test_version_specific_request_schema(self):
        v201 = {
            "chargingStation": {"model": "M", "vendorName": "V"},
            "reason": "PowerUp",
        }
        _validate_payload(Call("1", "BootNotification", v201), "2.0.1")
        _validate_payload(Call("1", "BootNotification", v201), "2.1")
        with pytest.raises(FormationViolationError):
            _validate_payload(Call("1", "BootNotification", v201), "1.6")

    def test_missing_schema(self):
        with pytest.raises(NotImplementedError):
            _validate_payload(Call("1", "NoSuchAction", {}), "1.6")
        with pytest.raises(NotImplementedError):
            _validate_payload(Call("1", "Heartbeat", {}), "9.9")

    def test_action_cannot_leave_the_schema_folder(self):
        with pytest.raises(NotImplementedError):
            _validate_payload(Call("1", "../../secret", {}), "1.6")

    def test_call_error_is_not_validated(self):
        with pytest.raises(ValidationError):
            _validate_payload(CallError("1", "GenericError", "d"), "1.6")

    def test_validators_are_cached(self):
        first = get_validator(MessageType.Call, "Heartbeat", "1.6")
        assert get_validator(MessageType.Call, "Heartbeat", "1.6") is first
        assert get_validator(MessageType.CallResult, "Heartbeat", "1.6") is not first

    async def test_async_and_sync_modes(self, monkeypatch):
        await validate_payload(boot(), "1.6")
        monkeypatch.setattr(messages, "ASYNC_VALIDATION", False)
        await validate_payload(boot(), "1.6")
        with pytest.raises(ProtocolError):
            await validate_payload(Call("1", "BootNotification", {}), "1.6")


class TestDecimalPrecision:
    """multipleOf: 0.1 on these 1.6 messages can't be checked reliably with binary
    floats."""

    @staticmethod
    def profile(limit):
        return {
            "connectorId": 1,
            "csChargingProfiles": {
                "chargingProfileId": 1,
                "stackLevel": 0,
                "chargingProfilePurpose": "TxDefaultProfile",
                "chargingProfileKind": "Relative",
                "chargingSchedule": {
                    "chargingRateUnit": "A",
                    "chargingSchedulePeriod": [{"startPeriod": 0, "limit": limit}],
                },
            },
        }

    @pytest.mark.parametrize("limit", [16, 16.1, 21.3, 0.1, 32.0, 1.1, 2.2, 3.3])
    def test_one_decimal_place_is_valid(self, limit):
        _validate_payload(Call("1", "SetChargingProfile", self.profile(limit)), "1.6")

    def test_two_decimal_places_are_refused(self):
        with pytest.raises(FormationViolationError):
            _validate_payload(
                Call("1", "SetChargingProfile", self.profile(16.15)), "1.6"
            )

    def test_payload_is_not_changed_by_validation(self):
        call = Call("1", "SetChargingProfile", self.profile(21.3))
        _validate_payload(call, "1.6")
        schedule = call.payload["csChargingProfiles"]["chargingSchedule"]
        assert schedule["chargingSchedulePeriod"][0]["limit"] == 21.3
        assert isinstance(schedule["chargingSchedulePeriod"][0]["limit"], float)
