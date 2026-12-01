# Data Models

This file documents all dataclass schemas used by the `ocpp` library.
Every dataclass maps directly to an OCPP message payload or a complex type
within a payload. Fields typed `Optional[X]` default to `None` and are
**omitted from the wire payload** (the `remove_nones()` function strips them).

---

## OCPP 1.6 — `ocpp.v16.datatypes`

### `IdTagInfo`
Status about an identifier. Returned in Authorize, StartTransaction, StopTransaction responses.

| Field | Type | Required | Description |
|-------|------|----------|-------------|
| `status` | `enums.AuthorizationStatus` | Yes | Authorization result |
| `parent_id_tag` | `Optional[str]` | No | Parent ID tag |
| `expiry_date` | `Optional[str]` | No | ISO 8601 datetime |

### `AuthorizationData`
Entry in a Local Authorization List update.

| Field | Type | Required |
|-------|------|----------|
| `id_tag` | `str` | Yes |
| `id_tag_info` | `Optional[IdTagInfo]` | No |

### `ChargingSchedulePeriod`
One period in a charging schedule.

| Field | Type | Required |
|-------|------|----------|
| `start_period` | `int` | Yes |
| `limit` | `float` | Yes |
| `number_phases` | `Optional[int]` | No |

### `ChargingSchedule`

| Field | Type | Required |
|-------|------|----------|
| `charging_rate_unit` | `enums.ChargingRateUnitType` | Yes |
| `charging_schedule_period` | `List[ChargingSchedulePeriod]` | Yes |
| `duration` | `Optional[int]` | No |
| `start_schedule` | `Optional[str]` | No |
| `min_charging_rate` | `Optional[float]` | No |

### `ChargingProfile`

| Field | Type | Required |
|-------|------|----------|
| `charging_profile_id` | `int` | Yes |
| `stack_level` | `int` | Yes |
| `charging_profile_purpose` | `enums.ChargingProfilePurposeType` | Yes |
| `charging_profile_kind` | `enums.ChargingProfileKindType` | Yes |
| `charging_schedule` | `ChargingSchedule` | Yes |
| `transaction_id` | `Optional[int]` | No |
| `recurrency_kind` | `Optional[enums.RecurrencyKind]` | No |
| `valid_from` | `Optional[str]` | No |
| `valid_to` | `Optional[str]` | No |

### `KeyValue`
Configuration key/value pair. Returned in `GetConfiguration` response.

| Field | Type | Required | Constraint |
|-------|------|----------|-----------|
| `key` | `str` | Yes | max 50 chars |
| `readonly` | `bool` | Yes | |
| `value` | `Optional[str]` | No | max 500 chars |

Note: A `ValueError` is raised in `__post_init__` if constraints are violated.

### `SampledValue`
One measurement in a `MeterValues` payload.

| Field | Type | Required |
|-------|------|----------|
| `value` | `str` | Yes |
| `context` | `Optional[enums.ReadingContext]` | No |
| `format` | `Optional[enums.ValueFormat]` | No |
| `measurand` | `Optional[enums.Measurand]` | No |
| `phase` | `Optional[enums.Phase]` | No |
| `location` | `Optional[enums.Location]` | No |
| `unit` | `Optional[enums.UnitOfMeasure]` | No |

### `MeterValue`
Collection of sampled values at a single point in time.

| Field | Type | Required |
|-------|------|----------|
| `timestamp` | `str` | Yes |
| `sampled_value` | `List[SampledValue]` | Yes |

### `CertificateHashData` (Security Extension)

| Field | Type | Required |
|-------|------|----------|
| `hash_algorithm` | `enums.HashAlgorithm` | Yes |
| `issuer_name_hash` | `str` | Yes |
| `issuer_key_hash` | `str` | Yes |
| `serial_number` | `str` | Yes |

### `Firmware` (Security Extension)

| Field | Type | Required |
|-------|------|----------|
| `location` | `str` | Yes |
| `retrieve_date_time` | `str` | Yes |
| `signing_certificate` | `str` | Yes |
| `install_date_time` | `Optional[str]` | No |
| `signature` | `Optional[str]` | No |

### `LogParameters` (Security Extension)

| Field | Type | Required |
|-------|------|----------|
| `remote_location` | `str` | Yes |
| `oldest_timestamp` | `Optional[str]` | No |
| `latest_timestamp` | `Optional[str]` | No |

---

## OCPP 1.6 — `ocpp.v16.call` (Request Dataclasses)

### CS → CP Messages

| Dataclass | Required Fields | Optional Fields |
|-----------|----------------|----------------|
| `CancelReservation` | `reservation_id: int` | |
| `CertificateSigned` | `certificate_chain: str` | |
| `ChangeAvailability` | `connector_id: int`, `type: AvailabilityType` | |
| `ChangeConfiguration` | `key: str`, `value: str` | |
| `ClearCache` | | |
| `ClearChargingProfile` | | `id`, `connector_id`, `charging_profile_purpose`, `stack_level` |
| `DeleteCertificate` | `certificate_hash_data: Dict` | |
| `ExtendedTriggerMessage` | `requested_message: MessageTrigger` | `connector_id` |
| `GetCompositeSchedule` | `connector_id: int`, `duration: int` | `charging_rate_unit` |
| `GetConfiguration` | | `key: Optional[List]` |
| `GetDiagnostics` | `location: str` | `retries`, `retry_interval`, `start_time`, `stop_time` |
| `GetInstalledCertificateIds` | `certificate_type: CertificateUse` | |
| `GetLocalListVersion` | | |
| `GetLog` | `log: Dict`, `log_type: Log`, `request_id: int` | `retries`, `retry_interval` |
| `InstallCertificate` | `certificate_type: CertificateUse`, `certificate: str` | |
| `RemoteStartTransaction` | `id_tag: str` | `connector_id`, `charging_profile` |
| `RemoteStopTransaction` | `transaction_id: int` | |
| `ReserveNow` | `connector_id`, `expiry_date`, `id_tag`, `reservation_id` | `parent_id_tag` |
| `Reset` | `type: ResetType` | |
| `SendLocalList` | `list_version: int`, `update_type: UpdateType` | `local_authorization_list` |
| `SetChargingProfile` | `connector_id: int`, `cs_charging_profiles` | |
| `SignedUpdateFirmware` | `request_id: int`, `firmware: Dict` | `retries`, `retry_interval` |
| `TriggerMessage` | `requested_message: MessageTrigger` | `connector_id` |
| `UnlockConnector` | `connector_id: int` | |
| `UpdateFirmware` | `location: str`, `retrieve_date: str` | `retries`, `retry_interval` |

### CP → CS Messages

| Dataclass | Required Fields | Optional Fields |
|-----------|----------------|----------------|
| `Authorize` | `id_tag: str` | |
| `BootNotification` | `charge_point_model: str`, `charge_point_vendor: str` | `charge_box_serial_number`, `charge_point_serial_number`, `firmware_version`, `iccid`, `imsi`, `meter_serial_number`, `meter_type` |
| `DiagnosticsStatusNotification` | `status: DiagnosticsStatus` | |
| `FirmwareStatusNotification` | `status: FirmwareStatus` | |
| `Heartbeat` | | |
| `LogStatusNotification` | `status: UploadLogStatus`, `request_id: int` | |
| `MeterValues` | `connector_id: int` | `meter_value: List`, `transaction_id` |
| `SecurityEventNotification` | `type: str`, `timestamp: str`, `tech_info: Optional[str]` | |
| `SignCertificate` | `csr: str` | |
| `SignedFirmwareStatusNotification` | `status: FirmwareStatus`, `request_id: int` | |
| `StartTransaction` | `connector_id`, `id_tag`, `meter_start`, `timestamp` | `reservation_id` |
| `StatusNotification` | `connector_id`, `error_code`, `status` | `timestamp`, `info`, `vendor_id`, `vendor_error_code` |
| `StopTransaction` | `meter_stop: int`, `timestamp: str`, `transaction_id: int` | `reason`, `id_tag`, `transaction_data` |

### Bidirectional

| Dataclass | Required Fields | Optional Fields |
|-----------|----------------|----------------|
| `DataTransfer` | `vendor_id: str` | `message_id`, `data` |

---

## OCPP 1.6 — `ocpp.v16.call_result` (Response Dataclasses)

| Dataclass | Fields |
|-----------|--------|
| `Authorize` | `id_tag_info: IdTagInfo` |
| `BootNotification` | `current_time: str`, `interval: int`, `status: RegistrationStatus` |
| `DiagnosticsStatusNotification` | _(empty)_ |
| `FirmwareStatusNotification` | _(empty)_ |
| `Heartbeat` | `current_time: str` |
| `LogStatusNotification` | _(empty)_ |
| `SecurityEventNotification` | _(empty)_ |
| `SignCertificate` | `status: GenericStatus` |
| `MeterValues` | _(empty)_ |
| `StartTransaction` | `transaction_id: int`, `id_tag_info: IdTagInfo` |
| `StatusNotification` | _(empty)_ |
| `StopTransaction` | `id_tag_info: Optional[IdTagInfo]` |
| `CancelReservation` | `status: CancelReservationStatus` |
| `CertificateSigned` | `status: CertificateSignedStatus` |
| `ChangeAvailability` | `status: AvailabilityStatus` |
| `ChangeConfiguration` | `status: ConfigurationStatus` |
| `ClearCache` | `status: ClearCacheStatus` |
| `ClearChargingProfile` | `status: ClearChargingProfileStatus` |
| `DeleteCertificate` | `status: DeleteCertificateStatus` |
| `ExtendedTriggerMessage` | `status: TriggerMessageStatus` |
| `GetInstalledCertificateIds` | `status: GetInstalledCertificateStatus`, `certificate_hash_data: Optional[List]` |
| `GetCompositeSchedule` | `status`, `connector_id`, `schedule_start`, `charging_schedule` |
| `GetConfiguration` | `configuration_key: Optional[List]`, `unknown_key: Optional[List]` |
| `GetDiagnostics` | `file_name: Optional[str]` |
| `GetLocalListVersion` | `list_version: int` |
| `GetLog` | `status: LogStatus`, `filename: Optional[str]` |
| `InstallCertificate` | `status: CertificateStatus` |
| `RemoteStartTransaction` | `status: RemoteStartStopStatus` |
| `RemoteStopTransaction` | `status: RemoteStartStopStatus` |
| `ReserveNow` | `status: ReservationStatus` |
| `Reset` | `status: ResetStatus` |
| `SendLocalList` | `status: UpdateStatus` |
| `SetChargingProfile` | `status: ChargingProfileStatus` |
| `SignedFirmwareStatusNotification` | _(empty)_ |
| `SignedUpdateFirmware` | `status: UpdateFirmwareStatus` |
| `TriggerMessage` | `status: TriggerMessageStatus` |
| `UnlockConnector` | `status: UnlockStatus` |
| `UpdateFirmware` | _(empty)_ |
| `DataTransfer` | `status: DataTransferStatus`, `data: Optional[str]` |

---

## OCPP 2.0.1 — `ocpp.v201.datatypes` (Selected Types)

| Dataclass | Key Fields |
|-----------|-----------|
| `ACChargingParametersType` | `energy_amount`, `ev_min_current`, `ev_max_current`, `ev_max_voltage` |
| `AdditionalInfoType` | `additional_id_token: str`, `type: str` |
| `APNType` | `apn: str`, `apn_authentication` + optional fields |
| `CertificateHashDataType` | `hash_algorithm`, `issuer_name_hash`, `issuer_key_hash`, `serial_number` |
| `CertificateHashDataChainType` | `certificate_type`, `certificate_hash_data`, `child_certificate_hash_data` |
| `ChargingLimitType` | `charging_limit_source`, `is_grid_critical` |
| `DCChargingParametersType` | `ev_max_current`, `ev_max_voltage` + optional EV parameters |
| `ChargingNeedsType` | `requested_energy_transfer` + optional ac/dc params |
| `ComponentType` | `name: str`, `instance`, `evse` |
| `EVSEType` | `id: int`, `connector_id: Optional[int]` |
| `VariableType` | `name: str`, `instance: Optional[str]` |
| `IdTokenType` | `id_token: str`, `type: IdTokenEnumType`, `additional_info` |
| `MeterValueType` | `timestamp: str`, `sampled_value: List[SampledValueType]` |
| `SampledValueType` | `value: float` + optional measurand, phase, location, unit |
| `ChargingStationType` | `model: str`, `vendor_name: str` + optional firmware/serial fields |
| `NetworkConnectionProfileType` | `ocpp_version`, `ocpp_transport`, `ocpp_csms_url`, `message_timeout`, `security_profile`, `ocpp_interface`, optional `vpn`, `apn` |
| `LogParametersType` | `remote_location: str` + optional timestamps |
| `GetVariableDataType` | `component: ComponentType`, `variable: VariableType`, optional `attribute_type` |
| `SetVariableResultType` | `attribute_status`, `component`, `variable`, `attribute_type`, `attribute_status_info` |

---

## JSON Schema Location

Schemas are stored as JSON files under the package:

```
ocpp/v16/schemas/{Action}.json
ocpp/v16/schemas/{Action}Response.json
ocpp/v201/schemas/{Action}Request.json
ocpp/v201/schemas/{Action}Response.json
ocpp/experimental/v21/schemas/{Action}Request.json
ocpp/experimental/v21/schemas/{Action}Response.json
```

All schemas use **JSON Schema Draft-4** (`"$schema": "http://json-schema.org/draft-04/schema#"`).

Validators are cached in `ocpp.messages._validators` keyed by `"{schema_name}_{version}"`.
