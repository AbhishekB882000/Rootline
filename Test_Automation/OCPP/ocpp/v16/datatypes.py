"""OCPP 1.6 complex types. See md_files/06-data-models.md."""

from dataclasses import dataclass
from typing import List, Optional

from ocpp.v16 import enums


@dataclass
class IdTagInfo:
    status: enums.AuthorizationStatus
    parent_id_tag: Optional[str] = None
    expiry_date: Optional[str] = None


@dataclass
class AuthorizationData:
    id_tag: str
    id_tag_info: Optional[IdTagInfo] = None


@dataclass
class ChargingSchedulePeriod:
    start_period: int
    limit: float
    number_phases: Optional[int] = None


@dataclass
class ChargingSchedule:
    charging_rate_unit: enums.ChargingRateUnitType
    charging_schedule_period: List[ChargingSchedulePeriod]
    duration: Optional[int] = None
    start_schedule: Optional[str] = None
    min_charging_rate: Optional[float] = None


@dataclass
class ChargingProfile:
    charging_profile_id: int
    stack_level: int
    charging_profile_purpose: enums.ChargingProfilePurposeType
    charging_profile_kind: enums.ChargingProfileKindType
    charging_schedule: ChargingSchedule
    transaction_id: Optional[int] = None
    recurrency_kind: Optional[enums.RecurrencyKind] = None
    valid_from: Optional[str] = None
    valid_to: Optional[str] = None


@dataclass
class KeyValue:
    key: str
    readonly: bool
    value: Optional[str] = None

    def __post_init__(self):
        if len(self.key) > 50:
            raise ValueError("Field key is longer than 50 characters")
        if self.value is not None and len(self.value) > 500:
            raise ValueError("Field value is longer than 500 characters")


@dataclass
class SampledValue:
    value: str
    context: Optional[enums.ReadingContext] = None
    format: Optional[enums.ValueFormat] = None
    measurand: Optional[enums.Measurand] = None
    phase: Optional[enums.Phase] = None
    location: Optional[enums.Location] = None
    unit: Optional[enums.UnitOfMeasure] = None


@dataclass
class MeterValue:
    timestamp: str
    sampled_value: List[SampledValue]


@dataclass
class CertificateHashData:
    """Security Extension."""

    hash_algorithm: enums.HashAlgorithm
    issuer_name_hash: str
    issuer_key_hash: str
    serial_number: str


@dataclass
class Firmware:
    """Security Extension."""

    location: str
    retrieve_date_time: str
    signing_certificate: str
    install_date_time: Optional[str] = None
    signature: Optional[str] = None


@dataclass
class LogParameters:
    """Security Extension."""

    remote_location: str
    oldest_timestamp: Optional[str] = None
    latest_timestamp: Optional[str] = None
