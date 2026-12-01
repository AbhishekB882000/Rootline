"""Generated from the JSON schemas by scripts/generate_types.py. Do not edit."""

from dataclasses import dataclass
from typing import Any, Dict, List, Optional  # noqa: F401

from ocpp.v16 import datatypes, enums  # noqa: F401


@dataclass
class Authorize:
    id_tag: str


@dataclass
class BootNotification:
    charge_point_model: str
    charge_point_vendor: str
    charge_box_serial_number: Optional[str] = None
    charge_point_serial_number: Optional[str] = None
    firmware_version: Optional[str] = None
    iccid: Optional[str] = None
    imsi: Optional[str] = None
    meter_serial_number: Optional[str] = None
    meter_type: Optional[str] = None


@dataclass
class CancelReservation:
    reservation_id: int


@dataclass
class CertificateSigned:
    certificate_chain: str


@dataclass
class ChangeAvailability:
    connector_id: int
    type: enums.AvailabilityType


@dataclass
class ChangeConfiguration:
    key: str
    value: str


@dataclass
class ClearCache:
    pass


@dataclass
class ClearChargingProfile:
    charging_profile_purpose: Optional[enums.ChargingProfilePurposeType] = None
    connector_id: Optional[int] = None
    id: Optional[int] = None
    stack_level: Optional[int] = None


@dataclass
class DataTransfer:
    vendor_id: str
    data: Optional[str] = None
    message_id: Optional[str] = None


@dataclass
class DeleteCertificate:
    certificate_hash_data: datatypes.CertificateHashData


@dataclass
class DiagnosticsStatusNotification:
    status: enums.DiagnosticsStatus


@dataclass
class ExtendedTriggerMessage:
    requested_message: enums.MessageTrigger
    connector_id: Optional[int] = None


@dataclass
class FirmwareStatusNotification:
    status: enums.FirmwareStatus


@dataclass
class GetCompositeSchedule:
    connector_id: int
    duration: int
    charging_rate_unit: Optional[enums.ChargingRateUnitType] = None


@dataclass
class GetConfiguration:
    key: Optional[List[str]] = None


@dataclass
class GetDiagnostics:
    location: str
    retries: Optional[int] = None
    retry_interval: Optional[int] = None
    start_time: Optional[str] = None
    stop_time: Optional[str] = None


@dataclass
class GetInstalledCertificateIds:
    certificate_type: enums.CertificateUse


@dataclass
class GetLocalListVersion:
    pass


@dataclass
class GetLog:
    log: datatypes.LogParameters
    log_type: enums.Log
    request_id: int
    retries: Optional[int] = None
    retry_interval: Optional[int] = None


@dataclass
class Heartbeat:
    pass


@dataclass
class InstallCertificate:
    certificate: str
    certificate_type: enums.CertificateUse


@dataclass
class LogStatusNotification:
    status: enums.UploadLogStatus
    request_id: Optional[int] = None


@dataclass
class MeterValues:
    connector_id: int
    meter_value: List[datatypes.MeterValue]
    transaction_id: Optional[int] = None


@dataclass
class RemoteStartTransaction:
    id_tag: str
    charging_profile: Optional[datatypes.ChargingProfile] = None
    connector_id: Optional[int] = None


@dataclass
class RemoteStopTransaction:
    transaction_id: int


@dataclass
class ReserveNow:
    connector_id: int
    expiry_date: str
    id_tag: str
    reservation_id: int
    parent_id_tag: Optional[str] = None


@dataclass
class Reset:
    type: enums.ResetType


@dataclass
class SecurityEventNotification:
    timestamp: str
    type: str
    tech_info: Optional[str] = None


@dataclass
class SendLocalList:
    list_version: int
    update_type: enums.UpdateType
    local_authorization_list: Optional[List[datatypes.AuthorizationData]] = None


@dataclass
class SetChargingProfile:
    connector_id: int
    cs_charging_profiles: datatypes.ChargingProfile


@dataclass
class SignCertificate:
    csr: str


@dataclass
class SignedFirmwareStatusNotification:
    status: enums.FirmwareStatus
    request_id: Optional[int] = None


@dataclass
class SignedUpdateFirmware:
    firmware: datatypes.Firmware
    request_id: int
    retries: Optional[int] = None
    retry_interval: Optional[int] = None


@dataclass
class StartTransaction:
    connector_id: int
    id_tag: str
    meter_start: int
    timestamp: str
    reservation_id: Optional[int] = None


@dataclass
class StatusNotification:
    connector_id: int
    error_code: enums.ChargePointErrorCode
    status: enums.ChargePointStatus
    info: Optional[str] = None
    timestamp: Optional[str] = None
    vendor_error_code: Optional[str] = None
    vendor_id: Optional[str] = None


@dataclass
class StopTransaction:
    meter_stop: int
    timestamp: str
    transaction_id: int
    id_tag: Optional[str] = None
    reason: Optional[enums.Reason] = None
    transaction_data: Optional[List[datatypes.MeterValue]] = None


@dataclass
class TriggerMessage:
    requested_message: enums.MessageTrigger
    connector_id: Optional[int] = None


@dataclass
class UnlockConnector:
    connector_id: int


@dataclass
class UpdateFirmware:
    location: str
    retrieve_date: str
    retries: Optional[int] = None
    retry_interval: Optional[int] = None
