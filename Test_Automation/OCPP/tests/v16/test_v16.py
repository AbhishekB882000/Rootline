import json

import pytest

from ocpp.charge_point import remove_nones, serialize_as_dict, snake_to_camel_case
from ocpp.messages import Call, _validate_payload
from ocpp.routing import on
from ocpp.v16 import ChargePoint, call, call_result, datatypes, enums
from tests.conftest import sent


def wire(payload):
    return snake_to_camel_case(remove_nones(serialize_as_dict(payload)))


def valid(payload):
    _validate_payload(Call("1", type(payload).__name__, wire(payload)), "1.6")


def test_tech_info_is_optional():
    event = call.SecurityEventNotification(type="T", timestamp="2024-01-15T10:00:00Z")
    assert event.tech_info is None
    valid(event)


def test_key_value_limits():
    assert datatypes.KeyValue(key="a" * 50, readonly=True, value="b" * 500)
    with pytest.raises(ValueError):
        datatypes.KeyValue(key="a" * 51, readonly=True)
    with pytest.raises(ValueError):
        datatypes.KeyValue(key="a", readonly=True, value="b" * 501)


def test_enums_compare_and_serialise_as_their_wire_values():
    assert enums.ResetType.hard == "Hard"
    assert json.dumps(enums.Action.boot_notification) == '"BootNotification"'
    assert enums.Measurand.power_active_import == "Power.Active.Import"
    assert enums.Phase.l1_n == "L1-N"
    assert enums.UnitOfMeasure.kwh == "kWh"
    assert enums.ChargePointErrorCode.ev_communication_error == "EVCommunicationError"


def test_documented_enum_names_exist():
    for name in (
        "AuthorizationStatus AvailabilityStatus AvailabilityType "
        "CancelReservationStatus "
        "CertificateSignedStatus CertificateStatus CertificateUse ChargePointErrorCode "
        "ChargePointStatus ChargingProfileKindType ChargingProfilePurposeType "
        "ChargingProfileStatus ChargingRateUnitType ClearCacheStatus "
        "ClearChargingProfileStatus ConfigurationStatus DataTransferStatus "
        "DeleteCertificateStatus DiagnosticsStatus FirmwareStatus GenericStatus "
        "GetInstalledCertificateStatus HashAlgorithm Location Log LogStatus Measurand "
        "MessageTrigger Phase ReadingContext Reason RecurrencyKind RegistrationStatus "
        "RemoteStartStopStatus ReservationStatus ResetStatus ResetType "
        "TriggerMessageStatus "
        "UnitOfMeasure UnlockStatus UpdateFirmwareStatus UpdateStatus UpdateType "
        "UploadLogStatus ValueFormat"
    ).split():
        assert issubclass(getattr(enums, name), enums.StrEnum), name


def test_firmware_status_covers_both_notifications():
    assert enums.FirmwareStatus.installed == "Installed"
    assert enums.FirmwareStatus.invalid_signature == "InvalidSignature"


class TestChargingProfiles:
    def profile(self, limit=21.3):
        return datatypes.ChargingProfile(
            charging_profile_id=8,
            stack_level=0,
            charging_profile_purpose=enums.ChargingProfilePurposeType.tx_profile,
            charging_profile_kind=enums.ChargingProfileKindType.relative,
            charging_schedule=datatypes.ChargingSchedule(
                charging_rate_unit=enums.ChargingRateUnitType.a,
                charging_schedule_period=[
                    datatypes.ChargingSchedulePeriod(start_period=0, limit=limit),
                    datatypes.ChargingSchedulePeriod(
                        start_period=60, limit=16, number_phases=3
                    ),
                ],
            ),
        )

    def test_every_nested_period_reaches_the_wire(self):
        payload = wire(
            call.SetChargingProfile(connector_id=1, cs_charging_profiles=self.profile())
        )
        schedule = payload["csChargingProfiles"]["chargingSchedule"]
        assert schedule["chargingRateUnit"] == "A"
        assert schedule["chargingSchedulePeriod"] == [
            {"startPeriod": 0, "limit": 21.3},
            {"startPeriod": 60, "limit": 16, "numberPhases": 3},
        ]
        assert "validFrom" not in payload["csChargingProfiles"]

    def test_set_charging_profile_validates(self):
        valid(
            call.SetChargingProfile(connector_id=1, cs_charging_profiles=self.profile())
        )

    def test_remote_start_with_profile_validates(self):
        valid(call.RemoteStartTransaction(id_tag="T", charging_profile=self.profile()))

    def test_nested_dicts_work_as_well_as_dataclasses(self):
        as_dict = serialize_as_dict(self.profile())
        assert wire(
            call.SetChargingProfile(connector_id=1, cs_charging_profiles=as_dict)
        ) == wire(
            call.SetChargingProfile(connector_id=1, cs_charging_profiles=self.profile())
        )

    async def test_composite_schedule_response_with_tenths(self, connection):
        class Station(ChargePoint):
            @on(enums.Action.get_composite_schedule)
            def on_schedule(self, connector_id, duration, **kwargs):
                return call_result.GetCompositeSchedule(
                    status=enums.GetCompositeScheduleStatus.accepted,
                    connector_id=connector_id,
                    charging_schedule={
                        "charging_rate_unit": "A",
                        "charging_schedule_period": [
                            {"start_period": 0, "limit": 32.3}
                        ],
                    },
                )

        await Station("CP", connection).route_message(
            '[2,"1","GetCompositeSchedule",{"connectorId":1,"duration":60}]'
        )
        frame = sent(connection)
        assert frame[0] == 3, frame
        assert (
            frame[2]["chargingSchedule"]["chargingSchedulePeriod"][0]["limit"] == 32.3
        )


@pytest.mark.parametrize(
    "payload",
    [
        call.Authorize(id_tag="T"),
        call.BootNotification(
            charge_point_model="M", charge_point_vendor="V", firmware_version="1.0"
        ),
        call.ChangeAvailability(connector_id=1, type=enums.AvailabilityType.operative),
        call.ChangeConfiguration(key="k", value="v"),
        call.ClearChargingProfile(id=1, stack_level=0),
        call.DataTransfer(vendor_id="V", message_id="m", data="d"),
        call.GetConfiguration(key=["a", "b"]),
        call.GetDiagnostics(location="ftp://x", retries=1),
        call.Heartbeat(),
        call.MeterValues(
            connector_id=1,
            meter_value=[
                datatypes.MeterValue(
                    timestamp="2024-01-15T10:00:00Z",
                    sampled_value=[
                        datatypes.SampledValue(
                            value="1",
                            measurand=enums.Measurand.voltage,
                            phase=enums.Phase.l1,
                            unit=enums.UnitOfMeasure.v,
                        )
                    ],
                )
            ],
        ),
        call.RemoteStopTransaction(transaction_id=1),
        call.ReserveNow(
            connector_id=1,
            expiry_date="2024-01-15T10:00:00Z",
            id_tag="T",
            reservation_id=1,
        ),
        call.Reset(type=enums.ResetType.hard),
        call.SendLocalList(
            list_version=1,
            update_type=enums.UpdateType.full,
            local_authorization_list=[
                datatypes.AuthorizationData(
                    id_tag="T",
                    id_tag_info=datatypes.IdTagInfo(
                        status=enums.AuthorizationStatus.accepted
                    ),
                )
            ],
        ),
        call.StartTransaction(
            connector_id=1, id_tag="T", meter_start=0, timestamp="2024-01-15T10:00:00Z"
        ),
        call.StatusNotification(
            connector_id=1,
            error_code=enums.ChargePointErrorCode.no_error,
            status=enums.ChargePointStatus.available,
        ),
        call.StopTransaction(
            meter_stop=1,
            timestamp="2024-01-15T10:00:00Z",
            transaction_id=1,
            reason=enums.Reason.local,
        ),
        call.TriggerMessage(requested_message=enums.MessageTrigger.heartbeat),
        call.UnlockConnector(connector_id=1),
        call.UpdateFirmware(location="ftp://x", retrieve_date="2024-01-15T10:00:00Z"),
        call.DeleteCertificate(
            certificate_hash_data=datatypes.CertificateHashData(
                hash_algorithm=enums.HashAlgorithm.sha256,
                issuer_name_hash="a",
                issuer_key_hash="b",
                serial_number="c",
            )
        ),
        call.GetLog(
            log=datatypes.LogParameters(remote_location="ftp://x"),
            log_type=enums.Log.diagnostics_log,
            request_id=1,
        ),
        call.SignedUpdateFirmware(
            request_id=1,
            firmware=datatypes.Firmware(
                location="ftp://x",
                retrieve_date_time="2024-01-15T10:00:00Z",
                signing_certificate="c",
                signature="s",  # optional in md_files, but the schema requires it
            ),
        ),
    ],
    ids=lambda p: type(p).__name__,
)
def test_documented_messages_validate(payload):
    valid(payload)


async def test_boot_notification_exchange_from_the_docs(connection):
    class Csms(ChargePoint):
        @on(enums.Action.boot_notification)
        def on_boot(self, charge_point_vendor, charge_point_model, **kwargs):
            assert (charge_point_vendor, charge_point_model) == (
                "VendorX",
                "SingleSocketCharger",
            )
            return call_result.BootNotification(
                current_time="2024-01-15T10:00:00.000Z",
                interval=300,
                status=enums.RegistrationStatus.accepted,
            )

    await Csms("CP", connection).route_message(
        '[2,"19223201","BootNotification",'
        '{"chargePointVendor":"VendorX","chargePointModel":"SingleSocketCharger"}]'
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


async def test_boot_vendor_length_limit_gets_a_call_error(connection):
    class Csms(ChargePoint):
        @on(enums.Action.boot_notification)
        def on_boot(self, **kwargs):
            raise AssertionError("must not run")

    payload = {"chargePointVendor": "x" * 21, "chargePointModel": "M"}
    await Csms("CP", connection).route_message(
        json.dumps([2, "1", "BootNotification", payload])
    )
    assert sent(connection)[:3] == [4, "1", "TypeConstraintViolation"]
