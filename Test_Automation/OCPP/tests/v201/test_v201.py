from ocpp.charge_point import remove_nones, serialize_as_dict, snake_to_camel_case
from ocpp.experimental import v21
from ocpp.messages import Call, CallResult, _validate_payload
from ocpp.routing import on
from ocpp.v201 import ChargePoint, call, call_result, datatypes, enums
from tests.conftest import sent


def wire(payload):
    return snake_to_camel_case(remove_nones(serialize_as_dict(payload)))


def valid(payload, version="2.0.1"):
    _validate_payload(Call("1", type(payload).__name__, wire(payload)), version)


def test_boot_notification_with_datatypes():
    payload = call.BootNotification(
        charging_station=datatypes.ChargingStationType(
            model="Wallbox XYZ", vendor_name="V"
        ),
        reason=enums.BootReasonEnumType.power_up,
    )
    assert wire(payload) == {
        "chargingStation": {"model": "Wallbox XYZ", "vendorName": "V"},
        "reason": "PowerUp",
    }
    valid(payload)


def test_boot_notification_with_plain_dicts_as_in_the_docs():
    valid(
        call.BootNotification(
            charging_station={"model": "Wallbox XYZ", "vendor_name": "anewone"},
            reason="PowerUp",
        )
    )


def test_custom_data_reaches_the_wire():
    payload = call.Heartbeat(custom_data={"vendor_id": "V"})
    assert wire(payload) == {"customData": {"vendorId": "V"}}
    valid(payload)


def test_network_profile_uses_the_spec_spelling_of_the_csms_url():
    profile = datatypes.NetworkConnectionProfileType(
        ocpp_version=enums.OCPPVersionEnumType.ocpp20,
        ocpp_transport=enums.OCPPTransportEnumType.json,
        ocpp_csms_url="wss://x",
        message_timeout=30,
        security_profile=1,
        ocpp_interface=enums.OCPPInterfaceEnumType.wired0,
    )
    payload = call.SetNetworkProfile(configuration_slot=1, connection_data=profile)
    assert wire(payload)["connectionData"]["ocppCsmsUrl"] == "wss://x"
    valid(payload)


def test_get_variables_list_of_datatypes():
    payload = call.GetVariables(
        get_variable_data=[
            datatypes.GetVariableDataType(
                component=datatypes.ComponentType(
                    name="c", evse=datatypes.EVSEType(id=1)
                ),
                variable=datatypes.VariableType(name="v1"),
            ),
            datatypes.GetVariableDataType(
                component=datatypes.ComponentType(name="c"),
                variable=datatypes.VariableType(name="v2"),
            ),
        ]
    )
    data = wire(payload)["getVariableData"]
    assert [d["variable"]["name"] for d in data] == ["v1", "v2"]
    assert data[0]["component"]["evse"] == {"id": 1}
    valid(payload)


def test_transaction_event():
    valid(
        call.TransactionEvent(
            event_type=enums.TransactionEventEnumType.started,
            timestamp="2024-01-15T10:00:00Z",
            trigger_reason=enums.TriggerReasonEnumType.authorized,
            seq_no=0,
            transaction_info=datatypes.TransactionType(transaction_id="tx-1"),
            id_token=datatypes.IdTokenType(
                id_token="T", type=enums.IdTokenEnumType.central
            ),
            evse=datatypes.EVSEType(id=1, connector_id=1),
        )
    )


def test_meter_value_float_samples():
    valid(
        call.MeterValues(
            evse_id=1,
            meter_value=[
                datatypes.MeterValueType(
                    timestamp="2024-01-15T10:00:00Z",
                    sampled_value=[datatypes.SampledValueType(value=7.4)],
                )
            ],
        )
    )


def test_responses_validate():
    result = call_result.GetVariables(
        get_variable_result=[
            datatypes.GetVariableResultType(
                attribute_status=enums.GetVariableStatusEnumType.accepted,
                component=datatypes.ComponentType(name="c"),
                variable=datatypes.VariableType(name="v"),
            )
        ]
    )
    _validate_payload(CallResult("1", wire(result), "GetVariables"), "2.0.1")


async def test_boot_notification_exchange_from_the_docs(connection):
    class Csms(ChargePoint):
        @on(enums.Action.boot_notification)
        def on_boot(self, charging_station, reason, **kwargs):
            assert charging_station == {
                "model": "Wallbox XYZ",
                "vendor_name": "AnEVCompany",
            }
            assert reason == "PowerUp"
            return call_result.BootNotification(
                current_time="2024-01-15T10:00:00.000Z",
                interval=300,
                status=enums.RegistrationStatusEnumType.accepted,
            )

    await Csms("CP", connection).route_message(
        '[2,"19223201","BootNotification",{"chargingStation":{"model":"Wallbox XYZ",'
        '"vendorName":"AnEVCompany"},"reason":"PowerUp"}]'
    )
    assert sent(connection) == [
        3,
        "19223201",
        {
            "status": "Accepted",
            "currentTime": "2024-01-15T10:00:00.000Z",
            "interval": 300,
        },
    ]


async def test_unknown_in_201_but_known_in_21(connection):
    await ChargePoint("CP", connection).route_message('[2,"1","AFRRSignal",{}]')
    assert sent(connection)[2] == "NotSupported"

    class Station21(v21.ChargePoint):
        pass

    await Station21("CP", connection).route_message('[2,"2","AFRRSignal",{}]')
    assert sent(connection)[2] == "NotImplemented"


def test_v21_tricky_field_names_reach_the_wire():
    assert snake_to_camel_case({"limit_l2": 1, "setpoint_l3": 2}) == {
        "limit_L2": 1,
        "setpoint_L3": 2,
    }
    period = v21.datatypes.ChargingSchedulePeriodType(
        start_period=0, limit=16, limit_l2=8
    )
    assert wire(period) == {"startPeriod": 0, "limit": 16, "limit_L2": 8}


def test_v21_boot_notification():
    valid(
        v21.call.BootNotification(
            charging_station={"model": "M", "vendor_name": "V"}, reason="PowerUp"
        ),
        "2.1",
    )
