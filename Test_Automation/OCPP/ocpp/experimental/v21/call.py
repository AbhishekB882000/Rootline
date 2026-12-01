"""Generated from the JSON schemas by scripts/generate_types.py. Do not edit."""

from dataclasses import dataclass
from typing import Any, Dict, List, Optional  # noqa: F401

from ocpp.experimental.v21 import datatypes, enums  # noqa: F401


@dataclass
class AdjustPeriodicEventStream:
    id: int
    params: datatypes.PeriodicEventStreamParamsType
    custom_data: Optional[datatypes.CustomDataType] = None


@dataclass
class AFRRSignal:
    signal: int
    timestamp: str
    custom_data: Optional[datatypes.CustomDataType] = None


@dataclass
class Authorize:
    id_token: datatypes.IdTokenType
    certificate: Optional[str] = None
    custom_data: Optional[datatypes.CustomDataType] = None
    iso15118_certificate_hash_data: Optional[List[datatypes.OCSPRequestDataType]] = None


@dataclass
class BatterySwap:
    battery_data: List[datatypes.BatteryDataType]
    event_type: enums.BatterySwapEventEnumType
    id_token: datatypes.IdTokenType
    request_id: int
    custom_data: Optional[datatypes.CustomDataType] = None


@dataclass
class BootNotification:
    charging_station: datatypes.ChargingStationType
    reason: enums.BootReasonEnumType
    custom_data: Optional[datatypes.CustomDataType] = None


@dataclass
class CancelReservation:
    reservation_id: int
    custom_data: Optional[datatypes.CustomDataType] = None


@dataclass
class CertificateSigned:
    certificate_chain: str
    certificate_type: Optional[enums.CertificateSigningUseEnumType] = None
    custom_data: Optional[datatypes.CustomDataType] = None
    request_id: Optional[int] = None


@dataclass
class ChangeAvailability:
    operational_status: enums.OperationalStatusEnumType
    custom_data: Optional[datatypes.CustomDataType] = None
    evse: Optional[datatypes.EVSEType] = None


@dataclass
class ChangeTransactionTariff:
    tariff: datatypes.TariffType
    transaction_id: str
    custom_data: Optional[datatypes.CustomDataType] = None


@dataclass
class ClearCache:
    custom_data: Optional[datatypes.CustomDataType] = None


@dataclass
class ClearChargingProfile:
    charging_profile_criteria: Optional[datatypes.ClearChargingProfileType] = None
    charging_profile_id: Optional[int] = None
    custom_data: Optional[datatypes.CustomDataType] = None


@dataclass
class ClearDERControl:
    is_default: bool
    control_id: Optional[str] = None
    control_type: Optional[enums.DERControlEnumType] = None
    custom_data: Optional[datatypes.CustomDataType] = None


@dataclass
class ClearDisplayMessage:
    id: int
    custom_data: Optional[datatypes.CustomDataType] = None


@dataclass
class ClearedChargingLimit:
    charging_limit_source: str
    custom_data: Optional[datatypes.CustomDataType] = None
    evse_id: Optional[int] = None


@dataclass
class ClearTariffs:
    custom_data: Optional[datatypes.CustomDataType] = None
    evse_id: Optional[int] = None
    tariff_ids: Optional[List[str]] = None


@dataclass
class ClearVariableMonitoring:
    id: List[int]
    custom_data: Optional[datatypes.CustomDataType] = None


@dataclass
class ClosePeriodicEventStream:
    id: int
    custom_data: Optional[datatypes.CustomDataType] = None


@dataclass
class CostUpdated:
    total_cost: float
    transaction_id: str
    custom_data: Optional[datatypes.CustomDataType] = None


@dataclass
class CustomerInformation:
    clear: bool
    report: bool
    request_id: int
    custom_data: Optional[datatypes.CustomDataType] = None
    customer_certificate: Optional[datatypes.CertificateHashDataType] = None
    customer_identifier: Optional[str] = None
    id_token: Optional[datatypes.IdTokenType] = None


@dataclass
class DataTransfer:
    vendor_id: str
    custom_data: Optional[datatypes.CustomDataType] = None
    data: Optional[Any] = None
    message_id: Optional[str] = None


@dataclass
class DeleteCertificate:
    certificate_hash_data: datatypes.CertificateHashDataType
    custom_data: Optional[datatypes.CustomDataType] = None


@dataclass
class FirmwareStatusNotification:
    status: enums.FirmwareStatusEnumType
    custom_data: Optional[datatypes.CustomDataType] = None
    request_id: Optional[int] = None
    status_info: Optional[datatypes.StatusInfoType] = None


@dataclass
class Get15118EVCertificate:
    action: enums.CertificateActionEnumType
    exi_request: str
    iso15118_schema_version: str
    custom_data: Optional[datatypes.CustomDataType] = None
    maximum_contract_certificate_chains: Optional[int] = None
    prioritized_emaids: Optional[List[str]] = None


@dataclass
class GetBaseReport:
    report_base: enums.ReportBaseEnumType
    request_id: int
    custom_data: Optional[datatypes.CustomDataType] = None


@dataclass
class GetCertificateChainStatus:
    certificate_status_requests: List[datatypes.CertificateStatusRequestInfoType]
    custom_data: Optional[datatypes.CustomDataType] = None


@dataclass
class GetCertificateStatus:
    ocsp_request_data: datatypes.OCSPRequestDataType
    custom_data: Optional[datatypes.CustomDataType] = None


@dataclass
class GetChargingProfiles:
    charging_profile: datatypes.ChargingProfileCriterionType
    request_id: int
    custom_data: Optional[datatypes.CustomDataType] = None
    evse_id: Optional[int] = None


@dataclass
class GetCompositeSchedule:
    duration: int
    evse_id: int
    charging_rate_unit: Optional[enums.ChargingRateUnitEnumType] = None
    custom_data: Optional[datatypes.CustomDataType] = None


@dataclass
class GetDERControl:
    request_id: int
    control_id: Optional[str] = None
    control_type: Optional[enums.DERControlEnumType] = None
    custom_data: Optional[datatypes.CustomDataType] = None
    is_default: Optional[bool] = None


@dataclass
class GetDisplayMessages:
    request_id: int
    custom_data: Optional[datatypes.CustomDataType] = None
    id: Optional[List[int]] = None
    priority: Optional[enums.MessagePriorityEnumType] = None
    state: Optional[enums.MessageStateEnumType] = None


@dataclass
class GetInstalledCertificateIds:
    certificate_type: Optional[List[enums.GetCertificateIdUseEnumType]] = None
    custom_data: Optional[datatypes.CustomDataType] = None


@dataclass
class GetLocalListVersion:
    custom_data: Optional[datatypes.CustomDataType] = None


@dataclass
class GetLog:
    log: datatypes.LogParametersType
    log_type: enums.LogEnumType
    request_id: int
    custom_data: Optional[datatypes.CustomDataType] = None
    retries: Optional[int] = None
    retry_interval: Optional[int] = None


@dataclass
class GetMonitoringReport:
    request_id: int
    component_variable: Optional[List[datatypes.ComponentVariableType]] = None
    custom_data: Optional[datatypes.CustomDataType] = None
    monitoring_criteria: Optional[List[enums.MonitoringCriterionEnumType]] = None


@dataclass
class GetPeriodicEventStream:
    custom_data: Optional[datatypes.CustomDataType] = None


@dataclass
class GetReport:
    request_id: int
    component_criteria: Optional[List[enums.ComponentCriterionEnumType]] = None
    component_variable: Optional[List[datatypes.ComponentVariableType]] = None
    custom_data: Optional[datatypes.CustomDataType] = None


@dataclass
class GetTariffs:
    evse_id: int
    custom_data: Optional[datatypes.CustomDataType] = None


@dataclass
class GetTransactionStatus:
    custom_data: Optional[datatypes.CustomDataType] = None
    transaction_id: Optional[str] = None


@dataclass
class GetVariables:
    get_variable_data: List[datatypes.GetVariableDataType]
    custom_data: Optional[datatypes.CustomDataType] = None


@dataclass
class Heartbeat:
    custom_data: Optional[datatypes.CustomDataType] = None


@dataclass
class InstallCertificate:
    certificate: str
    certificate_type: enums.InstallCertificateUseEnumType
    custom_data: Optional[datatypes.CustomDataType] = None


@dataclass
class LogStatusNotification:
    status: enums.UploadLogStatusEnumType
    custom_data: Optional[datatypes.CustomDataType] = None
    request_id: Optional[int] = None
    status_info: Optional[datatypes.StatusInfoType] = None


@dataclass
class MeterValues:
    evse_id: int
    meter_value: List[datatypes.MeterValueType]
    custom_data: Optional[datatypes.CustomDataType] = None


@dataclass
class NotifyAllowedEnergyTransfer:
    allowed_energy_transfer: List[enums.EnergyTransferModeEnumType]
    transaction_id: str
    custom_data: Optional[datatypes.CustomDataType] = None


@dataclass
class NotifyChargingLimit:
    charging_limit: datatypes.ChargingLimitType
    charging_schedule: Optional[List[datatypes.ChargingScheduleType]] = None
    custom_data: Optional[datatypes.CustomDataType] = None
    evse_id: Optional[int] = None


@dataclass
class NotifyCustomerInformation:
    data: str
    generated_at: str
    request_id: int
    seq_no: int
    custom_data: Optional[datatypes.CustomDataType] = None
    tbc: Optional[bool] = None


@dataclass
class NotifyDERAlarm:
    control_type: enums.DERControlEnumType
    timestamp: str
    alarm_ended: Optional[bool] = None
    custom_data: Optional[datatypes.CustomDataType] = None
    extra_info: Optional[str] = None
    grid_event_fault: Optional[enums.GridEventFaultEnumType] = None


@dataclass
class NotifyDERStartStop:
    control_id: str
    started: bool
    timestamp: str
    custom_data: Optional[datatypes.CustomDataType] = None
    superseded_ids: Optional[List[str]] = None


@dataclass
class NotifyDisplayMessages:
    request_id: int
    custom_data: Optional[datatypes.CustomDataType] = None
    message_info: Optional[List[datatypes.MessageInfoType]] = None
    tbc: Optional[bool] = None


@dataclass
class NotifyEVChargingNeeds:
    charging_needs: datatypes.ChargingNeedsType
    evse_id: int
    custom_data: Optional[datatypes.CustomDataType] = None
    max_schedule_tuples: Optional[int] = None
    timestamp: Optional[str] = None


@dataclass
class NotifyEVChargingSchedule:
    charging_schedule: datatypes.ChargingScheduleType
    evse_id: int
    time_base: str
    custom_data: Optional[datatypes.CustomDataType] = None
    power_tolerance_acceptance: Optional[bool] = None
    selected_charging_schedule_id: Optional[int] = None


@dataclass
class NotifyEvent:
    event_data: List[datatypes.EventDataType]
    generated_at: str
    seq_no: int
    custom_data: Optional[datatypes.CustomDataType] = None
    tbc: Optional[bool] = None


@dataclass
class NotifyMonitoringReport:
    generated_at: str
    request_id: int
    seq_no: int
    custom_data: Optional[datatypes.CustomDataType] = None
    monitor: Optional[List[datatypes.MonitoringDataType]] = None
    tbc: Optional[bool] = None


@dataclass
class NotifyPeriodicEventStream:
    basetime: str
    data: List[datatypes.StreamDataElementType]
    id: int
    pending: int
    custom_data: Optional[datatypes.CustomDataType] = None


@dataclass
class NotifyPriorityCharging:
    activated: bool
    transaction_id: str
    custom_data: Optional[datatypes.CustomDataType] = None


@dataclass
class NotifyReport:
    generated_at: str
    request_id: int
    seq_no: int
    custom_data: Optional[datatypes.CustomDataType] = None
    report_data: Optional[List[datatypes.ReportDataType]] = None
    tbc: Optional[bool] = None


@dataclass
class NotifySettlement:
    psp_ref: str
    settlement_amount: float
    settlement_time: str
    status: enums.PaymentStatusEnumType
    custom_data: Optional[datatypes.CustomDataType] = None
    receipt_id: Optional[str] = None
    receipt_url: Optional[str] = None
    status_info: Optional[str] = None
    transaction_id: Optional[str] = None
    vat_company: Optional[datatypes.AddressType] = None
    vat_number: Optional[str] = None


@dataclass
class NotifyWebPaymentStarted:
    evse_id: int
    timeout: int
    custom_data: Optional[datatypes.CustomDataType] = None


@dataclass
class OpenPeriodicEventStream:
    constant_stream_data: datatypes.ConstantStreamDataType
    custom_data: Optional[datatypes.CustomDataType] = None


@dataclass
class PublishFirmware:
    checksum: str
    location: str
    request_id: int
    custom_data: Optional[datatypes.CustomDataType] = None
    retries: Optional[int] = None
    retry_interval: Optional[int] = None


@dataclass
class PublishFirmwareStatusNotification:
    status: enums.PublishFirmwareStatusEnumType
    custom_data: Optional[datatypes.CustomDataType] = None
    location: Optional[List[str]] = None
    request_id: Optional[int] = None
    status_info: Optional[datatypes.StatusInfoType] = None


@dataclass
class PullDynamicScheduleUpdate:
    charging_profile_id: int
    custom_data: Optional[datatypes.CustomDataType] = None


@dataclass
class ReportChargingProfiles:
    charging_limit_source: str
    charging_profile: List[datatypes.ChargingProfileType]
    evse_id: int
    request_id: int
    custom_data: Optional[datatypes.CustomDataType] = None
    tbc: Optional[bool] = None


@dataclass
class ReportDERControl:
    request_id: int
    curve: Optional[List[datatypes.DERCurveGetType]] = None
    custom_data: Optional[datatypes.CustomDataType] = None
    enter_service: Optional[List[datatypes.EnterServiceGetType]] = None
    fixed_pf_absorb: Optional[List[datatypes.FixedPFGetType]] = None
    fixed_pf_inject: Optional[List[datatypes.FixedPFGetType]] = None
    fixed_var: Optional[List[datatypes.FixedVarGetType]] = None
    freq_droop: Optional[List[datatypes.FreqDroopGetType]] = None
    gradient: Optional[List[datatypes.GradientGetType]] = None
    limit_max_discharge: Optional[List[datatypes.LimitMaxDischargeGetType]] = None
    tbc: Optional[bool] = None


@dataclass
class RequestBatterySwap:
    id_token: datatypes.IdTokenType
    request_id: int
    custom_data: Optional[datatypes.CustomDataType] = None


@dataclass
class RequestStartTransaction:
    id_token: datatypes.IdTokenType
    remote_start_id: int
    charging_profile: Optional[datatypes.ChargingProfileType] = None
    custom_data: Optional[datatypes.CustomDataType] = None
    evse_id: Optional[int] = None
    group_id_token: Optional[datatypes.IdTokenType] = None


@dataclass
class RequestStopTransaction:
    transaction_id: str
    custom_data: Optional[datatypes.CustomDataType] = None


@dataclass
class ReservationStatusUpdate:
    reservation_id: int
    reservation_update_status: enums.ReservationUpdateStatusEnumType
    custom_data: Optional[datatypes.CustomDataType] = None


@dataclass
class ReserveNow:
    expiry_date_time: str
    id: int
    id_token: datatypes.IdTokenType
    connector_type: Optional[str] = None
    custom_data: Optional[datatypes.CustomDataType] = None
    evse_id: Optional[int] = None
    group_id_token: Optional[datatypes.IdTokenType] = None


@dataclass
class Reset:
    type: enums.ResetEnumType
    custom_data: Optional[datatypes.CustomDataType] = None
    evse_id: Optional[int] = None


@dataclass
class SecurityEventNotification:
    timestamp: str
    type: str
    custom_data: Optional[datatypes.CustomDataType] = None
    tech_info: Optional[str] = None


@dataclass
class SendLocalList:
    update_type: enums.UpdateEnumType
    version_number: int
    custom_data: Optional[datatypes.CustomDataType] = None
    local_authorization_list: Optional[List[datatypes.AuthorizationData]] = None


@dataclass
class SetChargingProfile:
    charging_profile: datatypes.ChargingProfileType
    evse_id: int
    custom_data: Optional[datatypes.CustomDataType] = None


@dataclass
class SetDefaultTariff:
    evse_id: int
    tariff: datatypes.TariffType
    custom_data: Optional[datatypes.CustomDataType] = None


@dataclass
class SetDERControl:
    control_id: str
    control_type: enums.DERControlEnumType
    is_default: bool
    curve: Optional[datatypes.DERCurveType] = None
    custom_data: Optional[datatypes.CustomDataType] = None
    enter_service: Optional[datatypes.EnterServiceType] = None
    fixed_pf_absorb: Optional[datatypes.FixedPFType] = None
    fixed_pf_inject: Optional[datatypes.FixedPFType] = None
    fixed_var: Optional[datatypes.FixedVarType] = None
    freq_droop: Optional[datatypes.FreqDroopType] = None
    gradient: Optional[datatypes.GradientType] = None
    limit_max_discharge: Optional[datatypes.LimitMaxDischargeType] = None


@dataclass
class SetDisplayMessage:
    message: datatypes.MessageInfoType
    custom_data: Optional[datatypes.CustomDataType] = None


@dataclass
class SetMonitoringBase:
    monitoring_base: enums.MonitoringBaseEnumType
    custom_data: Optional[datatypes.CustomDataType] = None


@dataclass
class SetMonitoringLevel:
    severity: int
    custom_data: Optional[datatypes.CustomDataType] = None


@dataclass
class SetNetworkProfile:
    configuration_slot: int
    connection_data: datatypes.NetworkConnectionProfileType
    custom_data: Optional[datatypes.CustomDataType] = None


@dataclass
class SetVariableMonitoring:
    set_monitoring_data: List[datatypes.SetMonitoringDataType]
    custom_data: Optional[datatypes.CustomDataType] = None


@dataclass
class SetVariables:
    set_variable_data: List[datatypes.SetVariableDataType]
    custom_data: Optional[datatypes.CustomDataType] = None


@dataclass
class SignCertificate:
    csr: str
    certificate_type: Optional[enums.CertificateSigningUseEnumType] = None
    custom_data: Optional[datatypes.CustomDataType] = None
    hash_root_certificate: Optional[datatypes.CertificateHashDataType] = None
    request_id: Optional[int] = None


@dataclass
class StatusNotification:
    connector_id: int
    connector_status: enums.ConnectorStatusEnumType
    evse_id: int
    timestamp: str
    custom_data: Optional[datatypes.CustomDataType] = None


@dataclass
class TransactionEvent:
    event_type: enums.TransactionEventEnumType
    seq_no: int
    timestamp: str
    transaction_info: datatypes.TransactionType
    trigger_reason: enums.TriggerReasonEnumType
    cable_max_current: Optional[int] = None
    cost_details: Optional[datatypes.CostDetailsType] = None
    custom_data: Optional[datatypes.CustomDataType] = None
    evse: Optional[datatypes.EVSEType] = None
    evse_sleep: Optional[bool] = None
    id_token: Optional[datatypes.IdTokenType] = None
    meter_value: Optional[List[datatypes.MeterValueType]] = None
    number_of_phases_used: Optional[int] = None
    offline: Optional[bool] = None
    preconditioning_status: Optional[enums.PreconditioningStatusEnumType] = None
    reservation_id: Optional[int] = None


@dataclass
class TriggerMessage:
    requested_message: enums.MessageTriggerEnumType
    custom_data: Optional[datatypes.CustomDataType] = None
    custom_trigger: Optional[str] = None
    evse: Optional[datatypes.EVSEType] = None


@dataclass
class UnlockConnector:
    connector_id: int
    evse_id: int
    custom_data: Optional[datatypes.CustomDataType] = None


@dataclass
class UnpublishFirmware:
    checksum: str
    custom_data: Optional[datatypes.CustomDataType] = None


@dataclass
class UpdateDynamicSchedule:
    charging_profile_id: int
    schedule_update: datatypes.ChargingScheduleUpdateType
    custom_data: Optional[datatypes.CustomDataType] = None


@dataclass
class UpdateFirmware:
    firmware: datatypes.FirmwareType
    request_id: int
    custom_data: Optional[datatypes.CustomDataType] = None
    retries: Optional[int] = None
    retry_interval: Optional[int] = None


@dataclass
class UsePriorityCharging:
    activate: bool
    transaction_id: str
    custom_data: Optional[datatypes.CustomDataType] = None


@dataclass
class VatNumberValidation:
    vat_number: str
    custom_data: Optional[datatypes.CustomDataType] = None
    evse_id: Optional[int] = None
