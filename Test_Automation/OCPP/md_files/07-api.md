# API — OCPP Message Actions

This library is a **protocol library**, not a web API. There are no HTTP
endpoints. Instead, the "API" is the set of OCPP actions exchanged over
WebSocket. This file documents every action for each supported OCPP version.

All messages follow the wire format described in [03-design-system.md](03-design-system.md).

---

## Transport

| Property | Value |
|----------|-------|
| Protocol | WebSocket |
| Encoding | JSON (UTF-8) |
| Message format | JSON array: `[MessageTypeId, UniqueId, ...]` |
| Subprotocol (1.6) | `ocpp1.6` |
| Subprotocol (2.0.1) | `ocpp2.0.1` |
| Subprotocol (2.1) | `ocpp2.1` |

---

## OCPP 1.6 Actions

### Central System → Charge Point

| Action | Request Key Fields | Response Key Fields |
|--------|--------------------|---------------------|
| `CancelReservation` | `reservationId: int` | `status: CancelReservationStatus` |
| `CertificateSigned` | `certificateChain: str` | `status: CertificateSignedStatus` |
| `ChangeAvailability` | `connectorId: int`, `type: AvailabilityType` | `status: AvailabilityStatus` |
| `ChangeConfiguration` | `key: str`, `value: str` | `status: ConfigurationStatus` |
| `ClearCache` | _(empty)_ | `status: ClearCacheStatus` |
| `ClearChargingProfile` | optional `id`, `connectorId`, `chargingProfilePurpose`, `stackLevel` | `status: ClearChargingProfileStatus` |
| `DeleteCertificate` | `certificateHashData: {...}` | `status: DeleteCertificateStatus` |
| `ExtendedTriggerMessage` | `requestedMessage: MessageTrigger`, opt. `connectorId` | `status: TriggerMessageStatus` |
| `GetCompositeSchedule` | `connectorId: int`, `duration: int`, opt. `chargingRateUnit` | `status`, opt. `connectorId`, `scheduleStart`, `chargingSchedule` |
| `GetConfiguration` | opt. `key: [str]` | `configurationKey: [KeyValue]`, `unknownKey: [str]` |
| `GetDiagnostics` | `location: str`, opt. `retries`, `retryInterval`, `startTime`, `stopTime` | opt. `fileName: str` |
| `GetInstalledCertificateIds` | `certificateType: CertificateUse` | `status`, opt. `certificateHashData` |
| `GetLocalListVersion` | _(empty)_ | `listVersion: int` |
| `GetLog` | `log: {...}`, `logType: Log`, `requestId: int`, opt. `retries`, `retryInterval` | `status: LogStatus`, opt. `filename` |
| `InstallCertificate` | `certificateType: CertificateUse`, `certificate: str` | `status: CertificateStatus` |
| `RemoteStartTransaction` | `idTag: str`, opt. `connectorId`, `chargingProfile` | `status: RemoteStartStopStatus` |
| `RemoteStopTransaction` | `transactionId: int` | `status: RemoteStartStopStatus` |
| `ReserveNow` | `connectorId`, `expiryDate`, `idTag`, `reservationId`, opt. `parentIdTag` | `status: ReservationStatus` |
| `Reset` | `type: ResetType` (Hard / Soft) | `status: ResetStatus` |
| `SendLocalList` | `listVersion: int`, `updateType: UpdateType`, opt. `localAuthorizationList` | `status: UpdateStatus` |
| `SetChargingProfile` | `connectorId: int`, `csChargingProfiles: {...}` | `status: ChargingProfileStatus` |
| `SignedUpdateFirmware` | `requestId: int`, `firmware: {...}`, opt. `retries`, `retryInterval` | `status: UpdateFirmwareStatus` |
| `TriggerMessage` | `requestedMessage: MessageTrigger`, opt. `connectorId` | `status: TriggerMessageStatus` |
| `UnlockConnector` | `connectorId: int` | `status: UnlockStatus` |
| `UpdateFirmware` | `location: str`, `retrieveDate: str`, opt. `retries`, `retryInterval` | _(empty)_ |

### Charge Point → Central System

| Action | Request Key Fields | Response Key Fields |
|--------|--------------------|---------------------|
| `Authorize` | `idTag: str` | `idTagInfo: {status, ...}` |
| `BootNotification` | `chargePointVendor: str` (max 20), `chargePointModel: str` (max 20), opt. serial/firmware fields | `currentTime: str`, `interval: int`, `status: RegistrationStatus` |
| `DiagnosticsStatusNotification` | `status: DiagnosticsStatus` | _(empty)_ |
| `FirmwareStatusNotification` | `status: FirmwareStatus` | _(empty)_ |
| `Heartbeat` | _(empty)_ | `currentTime: str` |
| `LogStatusNotification` | `status: UploadLogStatus`, `requestId: int` | _(empty)_ |
| `MeterValues` | `connectorId: int`, opt. `meterValue: [...]`, `transactionId` | _(empty)_ |
| `SecurityEventNotification` | `type: str`, `timestamp: str`, opt. `techInfo` | _(empty)_ |
| `SignCertificate` | `csr: str` | `status: GenericStatus` |
| `SignedFirmwareStatusNotification` | `status: FirmwareStatus`, `requestId: int` | _(empty)_ |
| `StartTransaction` | `connectorId`, `idTag`, `meterStart`, `timestamp`, opt. `reservationId` | `transactionId: int`, `idTagInfo` |
| `StatusNotification` | `connectorId`, `errorCode: ChargePointErrorCode`, `status: ChargePointStatus`, opt. fields | _(empty)_ |
| `StopTransaction` | `meterStop: int`, `timestamp: str`, `transactionId: int`, opt. `reason`, `idTag`, `transactionData` | opt. `idTagInfo` |

### Bidirectional

| Action | Request Fields | Response Fields |
|--------|---------------|----------------|
| `DataTransfer` | `vendorId: str`, opt. `messageId`, `data` | `status: DataTransferStatus`, opt. `data` |

---

## OCPP 1.6 Example — BootNotification

### Request (CP → CS)
```json
[
  2,
  "19223201",
  "BootNotification",
  {
    "chargePointVendor": "VendorX",
    "chargePointModel": "SingleSocketCharger"
  }
]
```

### Response (CS → CP)
```json
[
  3,
  "19223201",
  {
    "status": "Accepted",
    "currentTime": "2024-01-15T10:00:00.000Z",
    "interval": 300
  }
]
```

### Error Response
```json
[
  4,
  "19223201",
  "NotImplemented",
  "Request Action is recognized but not supported by the receiver",
  {}
]
```

---

## OCPP 2.0.1 Actions

OCPP 2.0.1 adds many new actions and restructures existing ones.
Every request payload includes an optional `custom_data` field.

### CS → CP (CSMS-initiated)

| Action | Key Required Fields |
|--------|---------------------|
| `CancelReservation` | `reservationId: int` |
| `CertificateSigned` | `certificateChain: str`, opt. `certificateType` |
| `ChangeAvailability` | `operationalStatus`, opt. `evse: {id, connectorId}` |
| `ClearCache` | _(empty)_ |
| `ClearChargingProfile` | opt. `chargingProfileId`, `chargingProfileCriteria` |
| `ClearDisplayMessage` | `id: int` |
| `ClearVariableMonitoring` | `id: [int]` |
| `ClearedChargingLimit` | `chargingLimitSource`, opt. `evseId` |
| `DeleteCertificate` | `certificateHashData: {...}` |
| `Get15118EVCertificate` | `iso15118SchemaVersion`, `action`, `exiRequest` |
| `GetBaseReport` | `requestId: int`, `reportBase` |
| `GetCertificateStatus` | `ocspRequestData: {...}` |
| `GetChargingProfiles` | `requestId: int`, `chargingProfile`, opt. `evseId` |
| `GetCompositeSchedule` | `duration: int`, `evseId: int`, opt. `chargingRateUnit` |
| `GetDisplayMessages` | `requestId: int`, opt. `id`, `priority`, `state` |
| `GetInstalledCertificateIds` | opt. `certificateType: [...]` |
| `GetLocalListVersion` | _(empty)_ |
| `GetLog` | `log: {...}`, `logType`, `requestId: int`, opt. `retries`, `retryInterval` |
| `GetMonitoringReport` | `requestId: int`, opt. `componentVariable`, `monitoringCriteria` |
| `GetReport` | `requestId: int`, opt. `componentVariable`, `componentCriteria` |
| `GetTransactionStatus` | opt. `transactionId` |
| `GetVariables` | `getVariableData: [GetVariableDataType]` |
| `InstallCertificate` | `certificateType`, `certificate: str` |
| `PublishFirmware` | `location: str`, `checksum: str`, `requestId: int`, opt. fields |
| `PublishFirmwareStatusNotification` | `status`, opt. `location`, `requestId` |
| `RequestStartTransaction` | `idToken`, `remoteStartId: int`, opt. `evseId`, `groupIdToken`, `chargingProfile` |
| `RequestStopTransaction` | `transactionId: str` |
| `ReserveNow` | `id: int`, `expiryDateTime: str`, `idToken`, opt. `connectorType`, `evseId`, `groupIdToken` |
| `Reset` | `type: ResetEnumType`, opt. `evseId` |
| `SendLocalList` | `versionNumber: int`, `updateType`, opt. `localAuthorizationList` |
| `SetChargingProfile` | `evseId: int`, `chargingProfile: {...}` |
| `SetDisplayMessage` | `message: MessageInfoType` |
| `SetMonitoringBase` | `monitoringBase` |
| `SetMonitoringLevel` | `severity: int` |
| `SetNetworkProfile` | `configurationSlot: int`, `connectionData: NetworkConnectionProfileType` |
| `SetVariableMonitoring` | `setMonitoringData: [SetMonitoringDataType]` |
| `SetVariables` | `setVariableData: [SetVariableDataType]` |
| `TriggerMessage` | `requestedMessage: MessageTriggerEnumType`, opt. `evse`, `customTrigger` |
| `UnlockConnector` | `evseId: int`, `connectorId: int` |
| `UnpublishFirmware` | `checksum: str` |
| `UpdateFirmware` | `requestId: int`, `firmware: FirmwareType`, opt. `retries`, `retryInterval` |

### CP → CS (Charge-Station-initiated)

| Action | Key Required Fields |
|--------|---------------------|
| `Authorize` | `idToken: IdTokenType`, opt. `certificate`, `iso15118CertificateHashData` |
| `BootNotification` | `chargingStation: {model, vendorName}`, `reason: BootReasonEnumType` |
| `FirmwareStatusNotification` | `status: FirmwareStatusEnumType`, opt. `requestId` |
| `Heartbeat` | _(empty)_ |
| `LogStatusNotification` | `status: UploadLogStatusEnumType`, opt. `requestId` |
| `MeterValues` | `evseId: int`, `meterValue: [MeterValueType]` |
| `NotifyChargingLimit` | `chargingLimit`, opt. `chargingSchedule`, `evseId` |
| `NotifyCustomerInformation` | `data: str`, `seqNo: int`, `generatedAt: str`, `requestId: int`, opt. `tbc` |
| `NotifyDisplayMessages` | `requestId: int`, opt. `messageInfo`, `tbc` |
| `NotifyEVChargingNeeds` | `chargingNeeds`, `evseId: int`, opt. `maxScheduleTuples` |
| `NotifyEVChargingSchedule` | `timeBase: str`, `chargingSchedule`, `evseId: int` |
| `NotifyEvent` | `generatedAt: str`, `seqNo: int`, `eventData: [EventDataType]`, opt. `tbc` |
| `NotifyMonitoringReport` | `requestId: int`, `seqNo: int`, `generatedAt: str`, opt. `monitor`, `tbc` |
| `NotifyReport` | `requestId: int`, `generatedAt: str`, `seqNo: int`, opt. `reportData` |
| `SecurityEventNotification` | `type: str`, `timestamp: str`, opt. `techInfo` |
| `SignCertificate` | `csr: str`, opt. `certificateType` |
| `StatusNotification` | `timestamp: str`, `connectorStatus`, `evseId: int`, `connectorId: int` |
| `TransactionEvent` | `eventType`, `timestamp`, `triggerReason`, `seqNo`, `transactionInfo`, opt. fields |

### Bidirectional

| Action | Fields |
|--------|--------|
| `DataTransfer` | `vendorId: str`, opt. `messageId`, `data`, `customData` |
| `CostUpdated` | `totalCost: float`, `transactionId: str` |

---

## OCPP 2.0.1 Example — BootNotification

### Request (CP → CS)
```json
[
  2,
  "19223201",
  "BootNotification",
  {
    "chargingStation": {
      "model": "Wallbox XYZ",
      "vendorName": "AnEVCompany"
    },
    "reason": "PowerUp"
  }
]
```

### Response (CS → CP)
```json
[
  3,
  "19223201",
  {
    "status": "Accepted",
    "currentTime": "2024-01-15T10:00:00.000Z",
    "interval": 300
  }
]
```

---

## Error Codes

OCPP defines these `errorCode` strings for CallError messages:

| errorCode | Meaning |
|-----------|---------|
| `NotImplemented` | Action known but not implemented by receiver |
| `NotSupported` | Action not known by receiver |
| `InternalError` | Internal error prevented processing |
| `ProtocolError` | Payload incomplete |
| `SecurityError` | Security issue prevented processing |
| `FormatViolation` | Payload syntactically incorrect (2.0.1) |
| `FormationViolation` | Payload syntactically incorrect (1.6 typo) |
| `PropertyConstraintViolation` | Field value invalid |
| `OccurenceConstraintViolation` | Occurrence constraint violated (1.6 typo) |
| `OccurrenceConstraintViolation` | Occurrence constraint violated (2.1) |
| `TypeConstraintViolation` | Field type constraint violated |
| `GenericError` | Any other error |
