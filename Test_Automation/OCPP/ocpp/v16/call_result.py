"""Generated from the JSON schemas by scripts/generate_types.py. Do not edit."""

from dataclasses import dataclass
from typing import Any, Dict, List, Optional  # noqa: F401

from ocpp.v16 import datatypes, enums  # noqa: F401


@dataclass
class Authorize:
    id_tag_info: datatypes.IdTagInfo


@dataclass
class BootNotification:
    current_time: str
    interval: int
    status: enums.RegistrationStatus


@dataclass
class CancelReservation:
    status: enums.CancelReservationStatus


@dataclass
class CertificateSigned:
    status: enums.CertificateSignedStatus


@dataclass
class ChangeAvailability:
    status: enums.AvailabilityStatus


@dataclass
class ChangeConfiguration:
    status: enums.ConfigurationStatus


@dataclass
class ClearCache:
    status: enums.ClearCacheStatus


@dataclass
class ClearChargingProfile:
    status: enums.ClearChargingProfileStatus


@dataclass
class DataTransfer:
    status: enums.DataTransferStatus
    data: Optional[str] = None


@dataclass
class DeleteCertificate:
    status: enums.DeleteCertificateStatus


@dataclass
class DiagnosticsStatusNotification:
    pass


@dataclass
class ExtendedTriggerMessage:
    status: enums.TriggerMessageStatus


@dataclass
class FirmwareStatusNotification:
    pass


@dataclass
class GetCompositeSchedule:
    status: enums.GetCompositeScheduleStatus
    charging_schedule: Optional[datatypes.ChargingSchedule] = None
    connector_id: Optional[int] = None
    schedule_start: Optional[str] = None


@dataclass
class GetConfiguration:
    configuration_key: Optional[List[datatypes.KeyValue]] = None
    unknown_key: Optional[List[str]] = None


@dataclass
class GetDiagnostics:
    file_name: Optional[str] = None


@dataclass
class GetInstalledCertificateIds:
    status: enums.GetInstalledCertificateStatus
    certificate_hash_data: Optional[List[datatypes.CertificateHashData]] = None


@dataclass
class GetLocalListVersion:
    list_version: int


@dataclass
class GetLog:
    status: enums.LogStatus
    filename: Optional[str] = None


@dataclass
class Heartbeat:
    current_time: str


@dataclass
class InstallCertificate:
    status: enums.CertificateStatus


@dataclass
class LogStatusNotification:
    pass


@dataclass
class MeterValues:
    pass


@dataclass
class RemoteStartTransaction:
    status: enums.RemoteStartStopStatus


@dataclass
class RemoteStopTransaction:
    status: enums.RemoteStartStopStatus


@dataclass
class ReserveNow:
    status: enums.ReservationStatus


@dataclass
class Reset:
    status: enums.ResetStatus


@dataclass
class SecurityEventNotification:
    pass


@dataclass
class SendLocalList:
    status: enums.UpdateStatus


@dataclass
class SetChargingProfile:
    status: enums.ChargingProfileStatus


@dataclass
class SignCertificate:
    status: enums.GenericStatus


@dataclass
class SignedFirmwareStatusNotification:
    pass


@dataclass
class SignedUpdateFirmware:
    status: enums.UpdateFirmwareStatus


@dataclass
class StartTransaction:
    id_tag_info: datatypes.IdTagInfo
    transaction_id: int


@dataclass
class StatusNotification:
    pass


@dataclass
class StopTransaction:
    id_tag_info: Optional[datatypes.IdTagInfo] = None


@dataclass
class TriggerMessage:
    status: enums.TriggerMessageStatus


@dataclass
class UnlockConnector:
    status: enums.UnlockStatus


@dataclass
class UpdateFirmware:
    pass
