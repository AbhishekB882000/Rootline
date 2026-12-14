"""The CSMS end of a connection: answers the charge point and sends it commands."""

from __future__ import annotations

import asyncio
import uuid
from datetime import timezone

from rootline_common import timeutil

from ocpp import v16, v201
from ocpp.exceptions import OCPPError
from ocpp.messages import Call, MessageType, validate_payload
from ocpp.routing import on
from ocpp.v16 import call_result as result16
from ocpp.v201 import call_result as result201


def _now() -> str:
    return timeutil.now().astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _ack(action: str):
    """A handler for a message that only needs an empty confirmation."""

    @on(action)
    def handler(self, **payload):
        return getattr(self._call_result, action)()

    return handler


class StationBase:
    """Shared by the OCPP versions. Goes first in the bases, before ChargePoint."""

    def __init__(self, station_id, connection, store):
        super().__init__(
            station_id, connection, response_timeout=store.setting("response_timeout")
        )
        self.store = store

    def _boot_answer(self) -> dict:
        overrides = self.store.overrides(self.id)
        return {
            "current_time": _now(),
            "interval": self.store.setting("heartbeat_interval"),
            "status": self.store.setting("boot_status"),
            **((overrides and overrides.boot_answer()) or {}),
        }

    async def send_command(self, action, payload, validate=True) -> dict:
        """Send a request exactly as given, and report how the charge point answered.

        Works on the wire's own camelCase, so vendor data reaches the charge point
        unchanged. validate=False lets a test send a wrong message on purpose.
        """
        message = Call(str(uuid.uuid4()), action, payload)
        if validate:
            try:
                await validate_payload(message, self._ocpp_version)
            except OCPPError as error:
                cause = (error.details or {}).get("cause") or error.description
                return {"outcome": "not_sent", "error": f"{error.code}: {cause}"}

        started = asyncio.get_running_loop().time()
        async with self._call_lock:
            await self._send(message.to_json())
            try:
                response = await self._get_specific_response(
                    message.unique_id, self._response_timeout
                )
            except asyncio.TimeoutError:
                text = f"{action}: no answer within {self._response_timeout} s"
                self.store.add_note(self.id, text, problem=True)
                return {"outcome": "timeout", "error": text}
        latency = round((asyncio.get_running_loop().time() - started) * 1000)

        if response.message_type_id == MessageType.CallError:
            return {
                "outcome": "call_error",
                "latency_ms": latency,
                "error": f"{response.error_code}: {response.error_description}",
                "details": response.error_details,
            }

        problem = None
        response.action = action
        try:
            await validate_payload(response, self._ocpp_version)
        except OCPPError as error:
            cause = (error.details or {}).get("cause") or error.description
            problem = f"The answer to {action} breaks the schema: {cause}"
            self.store.add_note(self.id, problem, problem=True)
        if problem is None:
            try:
                self._command_answered(action, payload, response.payload)
            except (AttributeError, KeyError, TypeError):
                pass  # a command sent wrong on purpose can have any shape
        return {
            "outcome": "result",
            "latency_ms": latency,
            "payload": response.payload,
            "problem": problem,
        }

    def _command_answered(self, action, sent, answer) -> None:
        """Remember what an answer revealed, for the Configuration tab."""


class Station16(StationBase, v16.ChargePoint):
    @on("BootNotification")
    def on_boot(self, charge_point_vendor, charge_point_model, **payload):
        answer = self._boot_answer()
        self.store.boot(
            self.id,
            {
                "vendor": charge_point_vendor,
                "model": charge_point_model,
                "serial": payload.get("charge_point_serial_number")
                or payload.get("charge_box_serial_number"),
                "firmware": payload.get("firmware_version"),
                "meter_type": payload.get("meter_type"),
                "meter_serial": payload.get("meter_serial_number"),
                "iccid": payload.get("iccid"),
                "imsi": payload.get("imsi"),
            },
            answer["status"],
        )
        return result16.BootNotification(**answer)

    @on("Heartbeat")
    def on_heartbeat(self):
        self.store.heartbeat(self.id)
        return result16.Heartbeat(current_time=_now())

    def _id_tag_info(self, id_tag) -> dict:
        overrides = self.store.overrides(self.id)
        if overrides:
            return dict(overrides.tag(id_tag))
        return {"status": self.store.tag_status(id_tag)}

    @on("Authorize")
    def on_authorize(self, id_tag):
        self.store.tag_seen(self.id, id_tag)
        return result16.Authorize(id_tag_info=self._id_tag_info(id_tag))

    @on("StartTransaction")
    def on_start_transaction(
        self, connector_id, id_tag, meter_start, timestamp, **payload
    ):
        info = self._id_tag_info(id_tag)
        transaction_id = self.store.start_transaction(
            self.id, connector_id, id_tag, meter_start, timestamp
        )
        return result16.StartTransaction(
            id_tag_info=info, transaction_id=transaction_id
        )

    @on("StopTransaction")
    def on_stop_transaction(
        self, meter_stop, timestamp, transaction_id, reason=None, **payload
    ):
        if not self.store.stop_transaction(
            self.id, transaction_id, meter_stop, timestamp, reason
        ):
            self.store.add_note(
                self.id,
                f"StopTransaction for transaction {transaction_id}, "
                "which this CSMS never issued",
                problem=True,
            )
        id_tag = payload.get("id_tag")
        return result16.StopTransaction(
            id_tag_info=self._id_tag_info(id_tag) if id_tag else None
        )

    @on("MeterValues")
    def on_meter_values(self, connector_id, meter_value, transaction_id=None):
        self.store.meter_values(self.id, connector_id, meter_value, transaction_id)
        return result16.MeterValues()

    @on("StatusNotification")
    def on_status_notification(self, connector_id, error_code, status, **payload):
        self.store.connector_status(
            self.id,
            connector_id,
            None,
            {
                "status": status,
                "error_code": error_code,
                "info": payload.get("info"),
                "vendor_error_code": payload.get("vendor_error_code"),
                "vendor_id": payload.get("vendor_id"),
                "timestamp": payload.get("timestamp"),
            },
        )
        return result16.StatusNotification()

    @on("DataTransfer")
    def on_data_transfer(self, vendor_id, **payload):
        return result16.DataTransfer(status=self.store.setting("data_transfer_status"))

    @on("SignCertificate")
    def on_sign_certificate(self, csr):
        # This test CSMS has no certificate authority behind it.
        return result16.SignCertificate(status="Rejected")

    on_diagnostics_status = _ack("DiagnosticsStatusNotification")
    on_firmware_status = _ack("FirmwareStatusNotification")
    on_log_status = _ack("LogStatusNotification")
    on_security_event = _ack("SecurityEventNotification")
    on_signed_firmware_status = _ack("SignedFirmwareStatusNotification")

    def _command_answered(self, action, sent, answer) -> None:
        if action == "GetConfiguration":
            items = [
                {
                    "key": item["key"],
                    "value": item.get("value"),
                    "readonly": item.get("readonly", False),
                }
                for item in answer.get("configurationKey", [])
            ]
            # Asking for chosen keys mustn't drop the rest of an earlier full read.
            self.store.set_config(self.id, items, replace=not sent.get("key"))
        elif action == "ChangeConfiguration" and answer.get("status") in (
            "Accepted",
            "RebootRequired",
        ):
            self.store.set_config_value(self.id, sent["key"], sent["value"])


class Station201(StationBase, v201.ChargePoint):
    @on("BootNotification")
    def on_boot(self, charging_station, reason, **payload):
        answer = self._boot_answer()
        modem = charging_station.get("modem") or {}
        self.store.boot(
            self.id,
            {
                "vendor": charging_station["vendor_name"],
                "model": charging_station["model"],
                "serial": charging_station.get("serial_number"),
                "firmware": charging_station.get("firmware_version"),
                "iccid": modem.get("iccid"),
                "imsi": modem.get("imsi"),
                "boot_reason": reason,
            },
            answer["status"],
        )
        return result201.BootNotification(**answer)

    @on("Heartbeat")
    def on_heartbeat(self, **payload):
        self.store.heartbeat(self.id)
        return result201.Heartbeat(current_time=_now())

    def _token_info(self, id_token) -> dict:
        status = self.store.tag_status(id_token["id_token"])
        return {"status": status}

    @on("Authorize")
    def on_authorize(self, id_token, **payload):
        return result201.Authorize(id_token_info=self._token_info(id_token))

    @on("StatusNotification")
    def on_status_notification(
        self, timestamp, connector_status, evse_id, connector_id, **payload
    ):
        self.store.connector_status(
            self.id,
            evse_id,
            connector_id,
            {"status": connector_status, "timestamp": timestamp},
        )
        return result201.StatusNotification()

    @on("TransactionEvent")
    def on_transaction_event(self, **event):
        problem = self.store.transaction_event(self.id, event)
        if problem:
            self.store.add_note(self.id, problem, problem=True)
        transaction_id = event["transaction_info"]["transaction_id"]
        if event.get("meter_value"):
            evse = (event.get("evse") or {}).get("id")
            self.store.meter_values(self.id, evse, event["meter_value"], transaction_id)
        token = event.get("id_token")
        return result201.TransactionEvent(
            id_token_info=self._token_info(token) if token else None
        )

    @on("MeterValues")
    def on_meter_values(self, evse_id, meter_value, **payload):
        self.store.meter_values(self.id, evse_id, meter_value)
        return result201.MeterValues()

    @on("NotifyReport")
    def on_notify_report(self, report_data=None, **payload):
        items = []
        for entry in report_data or []:
            component = entry["component"]
            variable = entry["variable"]
            for attribute in entry.get("variable_attribute", []):
                kind = attribute.get("type", "Actual")
                items.append(
                    {
                        "key": _variable_key(component, variable, kind),
                        "value": attribute.get("value"),
                        "readonly": attribute.get("mutability") == "ReadOnly",
                        # Sent back as they came, for SetVariables.
                        "component": {
                            "name": component["name"],
                            **_present(instance=component.get("instance")),
                        },
                        "variable": {
                            "name": variable["name"],
                            **_present(instance=variable.get("instance")),
                        },
                        "attribute_type": kind,
                    }
                )
        self.store.set_config(self.id, items)
        return result201.NotifyReport()

    @on("DataTransfer")
    def on_data_transfer(self, vendor_id, **payload):
        return result201.DataTransfer(status=self.store.setting("data_transfer_status"))

    @on("SignCertificate")
    def on_sign_certificate(self, csr, **payload):
        # This test CSMS has no certificate authority behind it.
        return result201.SignCertificate(status="Rejected")

    @on("Get15118EVCertificate")
    def on_get_15118_certificate(self, **payload):
        return result201.Get15118EVCertificate(status="Failed", exi_response="")

    @on("GetCertificateStatus")
    def on_get_certificate_status(self, **payload):
        return result201.GetCertificateStatus(status="Failed")

    @on("NotifyEVChargingNeeds")
    def on_ev_charging_needs(self, **payload):
        return result201.NotifyEVChargingNeeds(status="Rejected")

    @on("NotifyEVChargingSchedule")
    def on_ev_charging_schedule(self, **payload):
        return result201.NotifyEVChargingSchedule(status="Accepted")

    on_cleared_charging_limit = _ack("ClearedChargingLimit")
    on_firmware_status = _ack("FirmwareStatusNotification")
    on_log_status = _ack("LogStatusNotification")
    on_charging_limit = _ack("NotifyChargingLimit")
    on_customer_information = _ack("NotifyCustomerInformation")
    on_display_messages = _ack("NotifyDisplayMessages")
    on_event = _ack("NotifyEvent")
    on_monitoring_report = _ack("NotifyMonitoringReport")
    on_publish_firmware_status = _ack("PublishFirmwareStatusNotification")
    on_charging_profiles = _ack("ReportChargingProfiles")
    on_reservation_status = _ack("ReservationStatusUpdate")
    on_security_event = _ack("SecurityEventNotification")

    def _command_answered(self, action, sent, answer) -> None:
        if action == "GetBaseReport" and answer.get("status") == "Accepted":
            # NotifyReport messages will fill the table again from empty.
            self.store.set_config(self.id, [], replace=True)
        elif action == "SetVariables":
            taken = {
                _variable_key(
                    result["component"],
                    result["variable"],
                    result.get("attributeType", "Actual"),
                )
                for result in answer.get("setVariableResult", [])
                if result.get("attributeStatus") in ("Accepted", "RebootRequired")
            }
            for entry in sent.get("setVariableData", []):
                key = _variable_key(
                    entry["component"],
                    entry["variable"],
                    entry.get("attributeType", "Actual"),
                )
                if key in taken:
                    self.store.set_config_value(self.id, key, entry["attributeValue"])


def _present(**values) -> dict:
    return {name: value for name, value in values.items() if value is not None}


def _variable_key(component: dict, variable: dict, kind: str) -> str:
    """The Configuration tab's name for a 2.0.1 variable. Its keys read the same in
    snake_case and camelCase, so this works on reports and on commands."""
    parts = (
        component["name"],
        component.get("instance"),
        variable["name"],
        variable.get("instance"),
    )
    label = ".".join(part for part in parts if part)
    return label if kind == "Actual" else f"{label} ({kind})"
