"""Generated from the JSON schemas by scripts/generate_types.py. Do not edit."""

from dataclasses import dataclass
from typing import Any, Dict, List, Optional  # noqa: F401

from ocpp.experimental.v21 import datatypes, enums  # noqa: F401


@dataclass
class AdjustPeriodicEventStream:
    status: enums.GenericStatusEnumType
    custom_data: Optional[datatypes.CustomDataType] = None
    status_info: Optional[datatypes.StatusInfoType] = None


@dataclass
class AFRRSignal:
    status: enums.GenericStatusEnumType
    custom_data: Optional[datatypes.CustomDataType] = None
    status_info: Optional[datatypes.StatusInfoType] = None


@dataclass
class Authorize:
    id_token_info: datatypes.IdTokenInfoType
    allowed_energy_transfer: Optional[List[enums.EnergyTransferModeEnumType]] = None
    certificate_status: Optional[enums.AuthorizeCertificateStatusEnumType] = None
    custom_data: Optional[datatypes.CustomDataType] = None
    tariff: Optional[datatypes.TariffType] = None


@dataclass
class BatterySwap:
    custom_data: Optional[datatypes.CustomDataType] = None


@dataclass
class BootNotification:
    current_time: str
    interval: int
    status: enums.RegistrationStatusEnumType
    custom_data: Optional[datatypes.CustomDataType] = None
    status_info: Optional[datatypes.StatusInfoType] = None


@dataclass
class CancelReservation:
    status: enums.CancelReservationStatusEnumType
    custom_data: Optional[datatypes.CustomDataType] = None
    status_info: Optional[datatypes.StatusInfoType] = None


@dataclass
class CertificateSigned:
    status: enums.CertificateSignedStatusEnumType
    custom_data: Optional[datatypes.CustomDataType] = None
    status_info: Optional[datatypes.StatusInfoType] = None


@dataclass
class ChangeAvailability:
    status: enums.ChangeAvailabilityStatusEnumType
    custom_data: Optional[datatypes.CustomDataType] = None
    status_info: Optional[datatypes.StatusInfoType] = None


@dataclass
class ChangeTransactionTariff:
    status: enums.TariffChangeStatusEnumType
    custom_data: Optional[datatypes.CustomDataType] = None
    status_info: Optional[datatypes.StatusInfoType] = None


@dataclass
class ClearCache:
    status: enums.ClearCacheStatusEnumType
    custom_data: Optional[datatypes.CustomDataType] = None
    status_info: Optional[datatypes.StatusInfoType] = None


@dataclass
class ClearChargingProfile:
    status: enums.ClearChargingProfileStatusEnumType
    custom_data: Optional[datatypes.CustomDataType] = None
    status_info: Optional[datatypes.StatusInfoType] = None


@dataclass
class ClearDERControl:
    status: enums.DERControlStatusEnumType
    custom_data: Optional[datatypes.CustomDataType] = None
    status_info: Optional[datatypes.StatusInfoType] = None


@dataclass
class ClearDisplayMessage:
    status: enums.ClearMessageStatusEnumType
    custom_data: Optional[datatypes.CustomDataType] = None
    status_info: Optional[datatypes.StatusInfoType] = None


@dataclass
class ClearedChargingLimit:
    custom_data: Optional[datatypes.CustomDataType] = None


@dataclass
class ClearTariffs:
    clear_tariffs_result: List[datatypes.ClearTariffsResultType]
    custom_data: Optional[datatypes.CustomDataType] = None


@dataclass
class ClearVariableMonitoring:
    clear_monitoring_result: List[datatypes.ClearMonitoringResultType]
    custom_data: Optional[datatypes.CustomDataType] = None


@dataclass
class ClosePeriodicEventStream:
    custom_data: Optional[datatypes.CustomDataType] = None


@dataclass
class CostUpdated:
    custom_data: Optional[datatypes.CustomDataType] = None


@dataclass
class CustomerInformation:
    status: enums.CustomerInformationStatusEnumType
    custom_data: Optional[datatypes.CustomDataType] = None
    status_info: Optional[datatypes.StatusInfoType] = None


@dataclass
class DataTransfer:
    status: enums.DataTransferStatusEnumType
    custom_data: Optional[datatypes.CustomDataType] = None
    data: Optional[Any] = None
    status_info: Optional[datatypes.StatusInfoType] = None


@dataclass
class DeleteCertificate:
    status: enums.DeleteCertificateStatusEnumType
    custom_data: Optional[datatypes.CustomDataType] = None
    status_info: Optional[datatypes.StatusInfoType] = None


@dataclass
class FirmwareStatusNotification:
    custom_data: Optional[datatypes.CustomDataType] = None


@dataclass
class Get15118EVCertificate:
    exi_response: str
    status: enums.Iso15118EVCertificateStatusEnumType
    custom_data: Optional[datatypes.CustomDataType] = None
    remaining_contracts: Optional[int] = None
    status_info: Optional[datatypes.StatusInfoType] = None


@dataclass
class GetBaseReport:
    status: enums.GenericDeviceModelStatusEnumType
    custom_data: Optional[datatypes.CustomDataType] = None
    status_info: Optional[datatypes.StatusInfoType] = None


@dataclass
class GetCertificateChainStatus:
    certificate_status: List[datatypes.CertificateStatusType]
    custom_data: Optional[datatypes.CustomDataType] = None


@dataclass
class GetCertificateStatus:
    status: enums.GetCertificateStatusEnumType
    custom_data: Optional[datatypes.CustomDataType] = None
    ocsp_result: Optional[str] = None
    status_info: Optional[datatypes.StatusInfoType] = None


@dataclass
class GetChargingProfiles:
    status: enums.GetChargingProfileStatusEnumType
    custom_data: Optional[datatypes.CustomDataType] = None
    status_info: Optional[datatypes.StatusInfoType] = None


@dataclass
class GetCompositeSchedule:
    status: enums.GenericStatusEnumType
    custom_data: Optional[datatypes.CustomDataType] = None
    schedule: Optional[datatypes.CompositeScheduleType] = None
    status_info: Optional[datatypes.StatusInfoType] = None


@dataclass
class GetDERControl:
    status: enums.DERControlStatusEnumType
    custom_data: Optional[datatypes.CustomDataType] = None
    status_info: Optional[datatypes.StatusInfoType] = None


@dataclass
class GetDisplayMessages:
    status: enums.GetDisplayMessagesStatusEnumType
    custom_data: Optional[datatypes.CustomDataType] = None
    status_info: Optional[datatypes.StatusInfoType] = None


@dataclass
class GetInstalledCertificateIds:
    status: enums.GetInstalledCertificateStatusEnumType
    certificate_hash_data_chain: Optional[
        List[datatypes.CertificateHashDataChainType]
    ] = None
    custom_data: Optional[datatypes.CustomDataType] = None
    status_info: Optional[datatypes.StatusInfoType] = None


@dataclass
class GetLocalListVersion:
    version_number: int
    custom_data: Optional[datatypes.CustomDataType] = None


@dataclass
class GetLog:
    status: enums.LogStatusEnumType
    custom_data: Optional[datatypes.CustomDataType] = None
    filename: Optional[str] = None
    status_info: Optional[datatypes.StatusInfoType] = None


@dataclass
class GetMonitoringReport:
    status: enums.GenericDeviceModelStatusEnumType
    custom_data: Optional[datatypes.CustomDataType] = None
    status_info: Optional[datatypes.StatusInfoType] = None


@dataclass
class GetPeriodicEventStream:
    constant_stream_data: Optional[List[datatypes.ConstantStreamDataType]] = None
    custom_data: Optional[datatypes.CustomDataType] = None


@dataclass
class GetReport:
    status: enums.GenericDeviceModelStatusEnumType
    custom_data: Optional[datatypes.CustomDataType] = None
    status_info: Optional[datatypes.StatusInfoType] = None


@dataclass
class GetTariffs:
    status: enums.TariffGetStatusEnumType
    custom_data: Optional[datatypes.CustomDataType] = None
    status_info: Optional[datatypes.StatusInfoType] = None
    tariff_assignments: Optional[List[datatypes.TariffAssignmentType]] = None


@dataclass
class GetTransactionStatus:
    messages_in_queue: bool
    custom_data: Optional[datatypes.CustomDataType] = None
    ongoing_indicator: Optional[bool] = None


@dataclass
class GetVariables:
    get_variable_result: List[datatypes.GetVariableResultType]
    custom_data: Optional[datatypes.CustomDataType] = None


@dataclass
class Heartbeat:
    current_time: str
    custom_data: Optional[datatypes.CustomDataType] = None


@dataclass
class InstallCertificate:
    status: enums.InstallCertificateStatusEnumType
    custom_data: Optional[datatypes.CustomDataType] = None
    status_info: Optional[datatypes.StatusInfoType] = None


@dataclass
class LogStatusNotification:
    custom_data: Optional[datatypes.CustomDataType] = None


@dataclass
class MeterValues:
    custom_data: Optional[datatypes.CustomDataType] = None


@dataclass
class NotifyAllowedEnergyTransfer:
    status: enums.NotifyAllowedEnergyTransferStatusEnumType
    custom_data: Optional[datatypes.CustomDataType] = None
    status_info: Optional[datatypes.StatusInfoType] = None


@dataclass
class NotifyChargingLimit:
    custom_data: Optional[datatypes.CustomDataType] = None


@dataclass
class NotifyCustomerInformation:
    custom_data: Optional[datatypes.CustomDataType] = None


@dataclass
class NotifyDERAlarm:
    custom_data: Optional[datatypes.CustomDataType] = None


@dataclass
class NotifyDERStartStop:
    custom_data: Optional[datatypes.CustomDataType] = None


@dataclass
class NotifyDisplayMessages:
    custom_data: Optional[datatypes.CustomDataType] = None


@dataclass
class NotifyEVChargingNeeds:
    status: enums.NotifyEVChargingNeedsStatusEnumType
    custom_data: Optional[datatypes.CustomDataType] = None
    status_info: Optional[datatypes.StatusInfoType] = None


@dataclass
class NotifyEVChargingSchedule:
    status: enums.GenericStatusEnumType
    custom_data: Optional[datatypes.CustomDataType] = None
    status_info: Optional[datatypes.StatusInfoType] = None


@dataclass
class NotifyEvent:
    custom_data: Optional[datatypes.CustomDataType] = None


@dataclass
class NotifyMonitoringReport:
    custom_data: Optional[datatypes.CustomDataType] = None


@dataclass
class NotifyPriorityCharging:
    custom_data: Optional[datatypes.CustomDataType] = None


@dataclass
class NotifyReport:
    custom_data: Optional[datatypes.CustomDataType] = None


@dataclass
class NotifySettlement:
    custom_data: Optional[datatypes.CustomDataType] = None
    receipt_id: Optional[str] = None
    receipt_url: Optional[str] = None


@dataclass
class NotifyWebPaymentStarted:
    custom_data: Optional[datatypes.CustomDataType] = None


@dataclass
class OpenPeriodicEventStream:
    status: enums.GenericStatusEnumType
    custom_data: Optional[datatypes.CustomDataType] = None
    status_info: Optional[datatypes.StatusInfoType] = None


@dataclass
class PublishFirmware:
    status: enums.GenericStatusEnumType
    custom_data: Optional[datatypes.CustomDataType] = None
    status_info: Optional[datatypes.StatusInfoType] = None


@dataclass
class PublishFirmwareStatusNotification:
    custom_data: Optional[datatypes.CustomDataType] = None


@dataclass
class PullDynamicScheduleUpdate:
    status: enums.ChargingProfileStatusEnumType
    custom_data: Optional[datatypes.CustomDataType] = None
    schedule_update: Optional[datatypes.ChargingScheduleUpdateType] = None
    status_info: Optional[datatypes.StatusInfoType] = None


@dataclass
class ReportChargingProfiles:
    custom_data: Optional[datatypes.CustomDataType] = None


@dataclass
class ReportDERControl:
    custom_data: Optional[datatypes.CustomDataType] = None


@dataclass
class RequestBatterySwap:
    status: enums.GenericStatusEnumType
    custom_data: Optional[datatypes.CustomDataType] = None
    status_info: Optional[datatypes.StatusInfoType] = None


@dataclass
class RequestStartTransaction:
    status: enums.RequestStartStopStatusEnumType
    custom_data: Optional[datatypes.CustomDataType] = None
    status_info: Optional[datatypes.StatusInfoType] = None
    transaction_id: Optional[str] = None


@dataclass
class RequestStopTransaction:
    status: enums.RequestStartStopStatusEnumType
    custom_data: Optional[datatypes.CustomDataType] = None
    status_info: Optional[datatypes.StatusInfoType] = None


@dataclass
class ReservationStatusUpdate:
    custom_data: Optional[datatypes.CustomDataType] = None


@dataclass
class ReserveNow:
    status: enums.ReserveNowStatusEnumType
    custom_data: Optional[datatypes.CustomDataType] = None
    status_info: Optional[datatypes.StatusInfoType] = None


@dataclass
class Reset:
    status: enums.ResetStatusEnumType
    custom_data: Optional[datatypes.CustomDataType] = None
    status_info: Optional[datatypes.StatusInfoType] = None


@dataclass
class SecurityEventNotification:
    custom_data: Optional[datatypes.CustomDataType] = None


@dataclass
class SendLocalList:
    status: enums.SendLocalListStatusEnumType
    custom_data: Optional[datatypes.CustomDataType] = None
    status_info: Optional[datatypes.StatusInfoType] = None


@dataclass
class SetChargingProfile:
    status: enums.ChargingProfileStatusEnumType
    custom_data: Optional[datatypes.CustomDataType] = None
    status_info: Optional[datatypes.StatusInfoType] = None


@dataclass
class SetDefaultTariff:
    status: enums.TariffSetStatusEnumType
    custom_data: Optional[datatypes.CustomDataType] = None
    status_info: Optional[datatypes.StatusInfoType] = None


@dataclass
class SetDERControl:
    status: enums.DERControlStatusEnumType
    custom_data: Optional[datatypes.CustomDataType] = None
    status_info: Optional[datatypes.StatusInfoType] = None
    superseded_ids: Optional[List[str]] = None


@dataclass
class SetDisplayMessage:
    status: enums.DisplayMessageStatusEnumType
    custom_data: Optional[datatypes.CustomDataType] = None
    status_info: Optional[datatypes.StatusInfoType] = None


@dataclass
class SetMonitoringBase:
    status: enums.GenericDeviceModelStatusEnumType
    custom_data: Optional[datatypes.CustomDataType] = None
    status_info: Optional[datatypes.StatusInfoType] = None


@dataclass
class SetMonitoringLevel:
    status: enums.GenericStatusEnumType
    custom_data: Optional[datatypes.CustomDataType] = None
    status_info: Optional[datatypes.StatusInfoType] = None


@dataclass
class SetNetworkProfile:
    status: enums.SetNetworkProfileStatusEnumType
    custom_data: Optional[datatypes.CustomDataType] = None
    status_info: Optional[datatypes.StatusInfoType] = None


@dataclass
class SetVariableMonitoring:
    set_monitoring_result: List[datatypes.SetMonitoringResultType]
    custom_data: Optional[datatypes.CustomDataType] = None


@dataclass
class SetVariables:
    set_variable_result: List[datatypes.SetVariableResultType]
    custom_data: Optional[datatypes.CustomDataType] = None


@dataclass
class SignCertificate:
    status: enums.GenericStatusEnumType
    custom_data: Optional[datatypes.CustomDataType] = None
    status_info: Optional[datatypes.StatusInfoType] = None


@dataclass
class StatusNotification:
    custom_data: Optional[datatypes.CustomDataType] = None


@dataclass
class TransactionEvent:
    charging_priority: Optional[int] = None
    custom_data: Optional[datatypes.CustomDataType] = None
    id_token_info: Optional[datatypes.IdTokenInfoType] = None
    total_cost: Optional[float] = None
    transaction_limit: Optional[datatypes.TransactionLimitType] = None
    updated_personal_message: Optional[datatypes.MessageContentType] = None
    updated_personal_message_extra: Optional[List[datatypes.MessageContentType]] = None


@dataclass
class TriggerMessage:
    status: enums.TriggerMessageStatusEnumType
    custom_data: Optional[datatypes.CustomDataType] = None
    status_info: Optional[datatypes.StatusInfoType] = None


@dataclass
class UnlockConnector:
    status: enums.UnlockStatusEnumType
    custom_data: Optional[datatypes.CustomDataType] = None
    status_info: Optional[datatypes.StatusInfoType] = None


@dataclass
class UnpublishFirmware:
    status: enums.UnpublishFirmwareStatusEnumType
    custom_data: Optional[datatypes.CustomDataType] = None


@dataclass
class UpdateDynamicSchedule:
    status: enums.ChargingProfileStatusEnumType
    custom_data: Optional[datatypes.CustomDataType] = None
    status_info: Optional[datatypes.StatusInfoType] = None


@dataclass
class UpdateFirmware:
    status: enums.UpdateFirmwareStatusEnumType
    custom_data: Optional[datatypes.CustomDataType] = None
    status_info: Optional[datatypes.StatusInfoType] = None


@dataclass
class UsePriorityCharging:
    status: enums.PriorityChargingStatusEnumType
    custom_data: Optional[datatypes.CustomDataType] = None
    status_info: Optional[datatypes.StatusInfoType] = None


@dataclass
class VatNumberValidation:
    status: enums.GenericStatusEnumType
    vat_number: str
    company: Optional[datatypes.AddressType] = None
    custom_data: Optional[datatypes.CustomDataType] = None
    evse_id: Optional[int] = None
    status_info: Optional[datatypes.StatusInfoType] = None
