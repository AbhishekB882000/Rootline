"""Generated from the JSON schemas by scripts/generate_types.py. Do not edit."""

from dataclasses import dataclass
from typing import Any, Dict, List, Optional  # noqa: F401

from ocpp.v201 import enums  # noqa: F401


@dataclass
class CustomDataType:
    vendor_id: str


@dataclass
class ACChargingParametersType:
    energy_amount: int
    ev_max_current: int
    ev_max_voltage: int
    ev_min_current: int
    custom_data: Optional["CustomDataType"] = None


@dataclass
class APNType:
    apn: str
    apn_authentication: enums.APNAuthenticationEnumType
    apn_password: Optional[str] = None
    apn_user_name: Optional[str] = None
    custom_data: Optional["CustomDataType"] = None
    preferred_network: Optional[str] = None
    sim_pin: Optional[int] = None
    use_only_preferred_network: Optional[bool] = None


@dataclass
class AdditionalInfoType:
    additional_id_token: str
    type: str
    custom_data: Optional["CustomDataType"] = None


@dataclass
class IdTokenType:
    id_token: str
    type: enums.IdTokenEnumType
    additional_info: Optional[List["AdditionalInfoType"]] = None
    custom_data: Optional["CustomDataType"] = None


@dataclass
class MessageContentType:
    content: str
    format: enums.MessageFormatEnumType
    custom_data: Optional["CustomDataType"] = None
    language: Optional[str] = None


@dataclass
class IdTokenInfoType:
    status: enums.AuthorizationStatusEnumType
    cache_expiry_date_time: Optional[str] = None
    charging_priority: Optional[int] = None
    custom_data: Optional["CustomDataType"] = None
    evse_id: Optional[List[int]] = None
    group_id_token: Optional["IdTokenType"] = None
    language1: Optional[str] = None
    language2: Optional[str] = None
    personal_message: Optional["MessageContentType"] = None


@dataclass
class AuthorizationData:
    id_token: "IdTokenType"
    custom_data: Optional["CustomDataType"] = None
    id_token_info: Optional["IdTokenInfoType"] = None


@dataclass
class CertificateHashDataType:
    hash_algorithm: enums.HashAlgorithmEnumType
    issuer_key_hash: str
    issuer_name_hash: str
    serial_number: str
    custom_data: Optional["CustomDataType"] = None


@dataclass
class CertificateHashDataChainType:
    certificate_hash_data: "CertificateHashDataType"
    certificate_type: enums.GetCertificateIdUseEnumType
    child_certificate_hash_data: Optional[List["CertificateHashDataType"]] = None
    custom_data: Optional["CustomDataType"] = None


@dataclass
class ChargingLimitType:
    charging_limit_source: enums.ChargingLimitSourceEnumType
    custom_data: Optional["CustomDataType"] = None
    is_grid_critical: Optional[bool] = None


@dataclass
class DCChargingParametersType:
    ev_max_current: int
    ev_max_voltage: int
    bulk_soc: Optional[int] = None
    custom_data: Optional["CustomDataType"] = None
    energy_amount: Optional[int] = None
    ev_energy_capacity: Optional[int] = None
    ev_max_power: Optional[int] = None
    full_soc: Optional[int] = None
    state_of_charge: Optional[int] = None


@dataclass
class ChargingNeedsType:
    requested_energy_transfer: enums.EnergyTransferModeEnumType
    ac_charging_parameters: Optional["ACChargingParametersType"] = None
    custom_data: Optional["CustomDataType"] = None
    dc_charging_parameters: Optional["DCChargingParametersType"] = None
    departure_time: Optional[str] = None


@dataclass
class ChargingProfileCriterionType:
    charging_limit_source: Optional[List[enums.ChargingLimitSourceEnumType]] = None
    charging_profile_id: Optional[List[int]] = None
    charging_profile_purpose: Optional[enums.ChargingProfilePurposeEnumType] = None
    custom_data: Optional["CustomDataType"] = None
    stack_level: Optional[int] = None


@dataclass
class ChargingSchedulePeriodType:
    limit: float
    start_period: int
    custom_data: Optional["CustomDataType"] = None
    number_phases: Optional[int] = None
    phase_to_use: Optional[int] = None


@dataclass
class CostType:
    amount: int
    cost_kind: enums.CostKindEnumType
    amount_multiplier: Optional[int] = None
    custom_data: Optional["CustomDataType"] = None


@dataclass
class ConsumptionCostType:
    cost: List["CostType"]
    start_value: float
    custom_data: Optional["CustomDataType"] = None


@dataclass
class RelativeTimeIntervalType:
    start: int
    custom_data: Optional["CustomDataType"] = None
    duration: Optional[int] = None


@dataclass
class SalesTariffEntryType:
    relative_time_interval: "RelativeTimeIntervalType"
    consumption_cost: Optional[List["ConsumptionCostType"]] = None
    custom_data: Optional["CustomDataType"] = None
    e_price_level: Optional[int] = None


@dataclass
class SalesTariffType:
    id: int
    sales_tariff_entry: List["SalesTariffEntryType"]
    custom_data: Optional["CustomDataType"] = None
    num_e_price_levels: Optional[int] = None
    sales_tariff_description: Optional[str] = None


@dataclass
class ChargingScheduleType:
    charging_rate_unit: enums.ChargingRateUnitEnumType
    charging_schedule_period: List["ChargingSchedulePeriodType"]
    id: int
    custom_data: Optional["CustomDataType"] = None
    duration: Optional[int] = None
    min_charging_rate: Optional[float] = None
    sales_tariff: Optional["SalesTariffType"] = None
    start_schedule: Optional[str] = None


@dataclass
class ChargingProfileType:
    charging_profile_kind: enums.ChargingProfileKindEnumType
    charging_profile_purpose: enums.ChargingProfilePurposeEnumType
    charging_schedule: List["ChargingScheduleType"]
    id: int
    stack_level: int
    custom_data: Optional["CustomDataType"] = None
    recurrency_kind: Optional[enums.RecurrencyKindEnumType] = None
    transaction_id: Optional[str] = None
    valid_from: Optional[str] = None
    valid_to: Optional[str] = None


@dataclass
class ModemType:
    custom_data: Optional["CustomDataType"] = None
    iccid: Optional[str] = None
    imsi: Optional[str] = None


@dataclass
class ChargingStationType:
    model: str
    vendor_name: str
    custom_data: Optional["CustomDataType"] = None
    firmware_version: Optional[str] = None
    modem: Optional["ModemType"] = None
    serial_number: Optional[str] = None


@dataclass
class ClearChargingProfileType:
    charging_profile_purpose: Optional[enums.ChargingProfilePurposeEnumType] = None
    custom_data: Optional["CustomDataType"] = None
    evse_id: Optional[int] = None
    stack_level: Optional[int] = None


@dataclass
class StatusInfoType:
    reason_code: str
    additional_info: Optional[str] = None
    custom_data: Optional["CustomDataType"] = None


@dataclass
class ClearMonitoringResultType:
    id: int
    status: enums.ClearMonitoringStatusEnumType
    custom_data: Optional["CustomDataType"] = None
    status_info: Optional["StatusInfoType"] = None


@dataclass
class EVSEType:
    id: int
    connector_id: Optional[int] = None
    custom_data: Optional["CustomDataType"] = None


@dataclass
class ComponentType:
    name: str
    custom_data: Optional["CustomDataType"] = None
    evse: Optional["EVSEType"] = None
    instance: Optional[str] = None


@dataclass
class VariableType:
    name: str
    custom_data: Optional["CustomDataType"] = None
    instance: Optional[str] = None


@dataclass
class ComponentVariableType:
    component: "ComponentType"
    custom_data: Optional["CustomDataType"] = None
    variable: Optional["VariableType"] = None


@dataclass
class CompositeScheduleType:
    charging_rate_unit: enums.ChargingRateUnitEnumType
    charging_schedule_period: List["ChargingSchedulePeriodType"]
    duration: int
    evse_id: int
    schedule_start: str
    custom_data: Optional["CustomDataType"] = None


@dataclass
class EventDataType:
    actual_value: str
    component: "ComponentType"
    event_id: int
    event_notification_type: enums.EventNotificationEnumType
    timestamp: str
    trigger: enums.EventTriggerEnumType
    variable: "VariableType"
    cause: Optional[int] = None
    cleared: Optional[bool] = None
    custom_data: Optional["CustomDataType"] = None
    tech_code: Optional[str] = None
    tech_info: Optional[str] = None
    transaction_id: Optional[str] = None
    variable_monitoring_id: Optional[int] = None


@dataclass
class FirmwareType:
    location: str
    retrieve_date_time: str
    custom_data: Optional["CustomDataType"] = None
    install_date_time: Optional[str] = None
    signature: Optional[str] = None
    signing_certificate: Optional[str] = None


@dataclass
class GetVariableDataType:
    component: "ComponentType"
    variable: "VariableType"
    attribute_type: Optional[enums.AttributeEnumType] = None
    custom_data: Optional["CustomDataType"] = None


@dataclass
class GetVariableResultType:
    attribute_status: enums.GetVariableStatusEnumType
    component: "ComponentType"
    variable: "VariableType"
    attribute_status_info: Optional["StatusInfoType"] = None
    attribute_type: Optional[enums.AttributeEnumType] = None
    attribute_value: Optional[str] = None
    custom_data: Optional["CustomDataType"] = None


@dataclass
class LogParametersType:
    remote_location: str
    custom_data: Optional["CustomDataType"] = None
    latest_timestamp: Optional[str] = None
    oldest_timestamp: Optional[str] = None


@dataclass
class MessageInfoType:
    id: int
    message: "MessageContentType"
    priority: enums.MessagePriorityEnumType
    custom_data: Optional["CustomDataType"] = None
    display: Optional["ComponentType"] = None
    end_date_time: Optional[str] = None
    start_date_time: Optional[str] = None
    state: Optional[enums.MessageStateEnumType] = None
    transaction_id: Optional[str] = None


@dataclass
class SignedMeterValueType:
    encoding_method: str
    public_key: str
    signed_meter_data: str
    signing_method: str
    custom_data: Optional["CustomDataType"] = None


@dataclass
class UnitOfMeasureType:
    custom_data: Optional["CustomDataType"] = None
    multiplier: Optional[int] = None
    unit: Optional[str] = None


@dataclass
class SampledValueType:
    value: float
    context: Optional[enums.ReadingContextEnumType] = None
    custom_data: Optional["CustomDataType"] = None
    location: Optional[enums.LocationEnumType] = None
    measurand: Optional[enums.MeasurandEnumType] = None
    phase: Optional[enums.PhaseEnumType] = None
    signed_meter_value: Optional["SignedMeterValueType"] = None
    unit_of_measure: Optional["UnitOfMeasureType"] = None


@dataclass
class MeterValueType:
    sampled_value: List["SampledValueType"]
    timestamp: str
    custom_data: Optional["CustomDataType"] = None


@dataclass
class VariableMonitoringType:
    id: int
    severity: int
    transaction: bool
    type: enums.MonitorEnumType
    value: float
    custom_data: Optional["CustomDataType"] = None


@dataclass
class MonitoringDataType:
    component: "ComponentType"
    variable: "VariableType"
    variable_monitoring: List["VariableMonitoringType"]
    custom_data: Optional["CustomDataType"] = None


@dataclass
class VPNType:
    key: str
    password: str
    server: str
    type: enums.VPNEnumType
    user: str
    custom_data: Optional["CustomDataType"] = None
    group: Optional[str] = None


@dataclass
class NetworkConnectionProfileType:
    message_timeout: int
    ocpp_csms_url: str
    ocpp_interface: enums.OCPPInterfaceEnumType
    ocpp_transport: enums.OCPPTransportEnumType
    ocpp_version: enums.OCPPVersionEnumType
    security_profile: int
    apn: Optional["APNType"] = None
    custom_data: Optional["CustomDataType"] = None
    vpn: Optional["VPNType"] = None


@dataclass
class OCSPRequestDataType:
    hash_algorithm: enums.HashAlgorithmEnumType
    issuer_key_hash: str
    issuer_name_hash: str
    responder_url: str
    serial_number: str
    custom_data: Optional["CustomDataType"] = None


@dataclass
class VariableAttributeType:
    constant: Optional[bool] = None
    custom_data: Optional["CustomDataType"] = None
    mutability: Optional[enums.MutabilityEnumType] = None
    persistent: Optional[bool] = None
    type: Optional[enums.AttributeEnumType] = None
    value: Optional[str] = None


@dataclass
class VariableCharacteristicsType:
    data_type: enums.DataEnumType
    supports_monitoring: bool
    custom_data: Optional["CustomDataType"] = None
    max_limit: Optional[float] = None
    min_limit: Optional[float] = None
    unit: Optional[str] = None
    values_list: Optional[str] = None


@dataclass
class ReportDataType:
    component: "ComponentType"
    variable: "VariableType"
    variable_attribute: List["VariableAttributeType"]
    custom_data: Optional["CustomDataType"] = None
    variable_characteristics: Optional["VariableCharacteristicsType"] = None


@dataclass
class SetMonitoringDataType:
    component: "ComponentType"
    severity: int
    type: enums.MonitorEnumType
    value: float
    variable: "VariableType"
    custom_data: Optional["CustomDataType"] = None
    id: Optional[int] = None
    transaction: Optional[bool] = None


@dataclass
class SetMonitoringResultType:
    component: "ComponentType"
    severity: int
    status: enums.SetMonitoringStatusEnumType
    type: enums.MonitorEnumType
    variable: "VariableType"
    custom_data: Optional["CustomDataType"] = None
    id: Optional[int] = None
    status_info: Optional["StatusInfoType"] = None


@dataclass
class SetVariableDataType:
    attribute_value: str
    component: "ComponentType"
    variable: "VariableType"
    attribute_type: Optional[enums.AttributeEnumType] = None
    custom_data: Optional["CustomDataType"] = None


@dataclass
class SetVariableResultType:
    attribute_status: enums.SetVariableStatusEnumType
    component: "ComponentType"
    variable: "VariableType"
    attribute_status_info: Optional["StatusInfoType"] = None
    attribute_type: Optional[enums.AttributeEnumType] = None
    custom_data: Optional["CustomDataType"] = None


@dataclass
class TransactionType:
    transaction_id: str
    charging_state: Optional[enums.ChargingStateEnumType] = None
    custom_data: Optional["CustomDataType"] = None
    remote_start_id: Optional[int] = None
    stopped_reason: Optional[enums.ReasonEnumType] = None
    time_spent_charging: Optional[int] = None
