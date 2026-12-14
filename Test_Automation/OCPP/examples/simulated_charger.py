"""A pretend charger for trying the test CSMS without hardware.

    python examples/simulated_charger.py --version 1.6 --id SIM-001

It boots, reports its status and answers commands. A remote start begins a session that
sends meter values until a remote stop. Its behaviour is only enough to exercise the
screen, so passing against it says nothing about a real charger.
"""

import argparse
import asyncio
from datetime import timezone

import websockets
from rootline_common import timeutil
from websockets.exceptions import ConnectionClosed

from ocpp import v16, v201
from ocpp.routing import after, on
from ocpp.v16 import call as call16
from ocpp.v16 import call_result as result16
from ocpp.v201 import call as call201
from ocpp.v201 import call_result as result201


def now() -> str:
    return timeutil.now().astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


class Charger16(v16.ChargePoint):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.config = {"HeartbeatInterval": "60", "MeterValueSampleInterval": "5"}
        self.transaction_id = None
        self.energy = 1000
        self.meter_task = None

    async def boot(self):
        await self.call(
            call16.BootNotification(
                charge_point_model="SIM-1",
                charge_point_vendor="Simulator",
                firmware_version="0.0.1",
                charge_point_serial_number="SIM-SERIAL",
            )
        )
        await self.status("Available")
        while True:
            await asyncio.sleep(30)
            await self.call(call16.Heartbeat())

    async def status(self, status):
        await self.call(
            call16.StatusNotification(
                connector_id=1, error_code="NoError", status=status, timestamp=now()
            )
        )

    @on("GetConfiguration")
    def on_get_configuration(self, key=None):
        return result16.GetConfiguration(
            configuration_key=[
                {"key": name, "readonly": name == "HeartbeatInterval", "value": value}
                for name, value in self.config.items()
                if not key or name in key
            ]
        )

    @on("ChangeConfiguration")
    def on_change_configuration(self, key, value):
        if key not in self.config:
            return result16.ChangeConfiguration(status="NotSupported")
        self.config[key] = value
        return result16.ChangeConfiguration(status="Accepted")

    @on("RemoteStartTransaction")
    def on_remote_start(self, id_tag, **kwargs):
        status = "Rejected" if self.transaction_id else "Accepted"
        return result16.RemoteStartTransaction(status=status)

    @after("RemoteStartTransaction")
    async def after_remote_start(self, id_tag, **kwargs):
        if self.transaction_id:
            return
        await self.status("Charging")
        answer = await self.call(
            call16.StartTransaction(
                connector_id=1,
                id_tag=id_tag,
                meter_start=self.energy,
                timestamp=now(),
            )
        )
        self.transaction_id = answer.transaction_id
        self.meter_task = asyncio.ensure_future(self.send_meters())

    async def send_meters(self):
        while True:
            await asyncio.sleep(2)
            self.energy += 25
            await self.call(
                call16.MeterValues(
                    connector_id=1,
                    transaction_id=self.transaction_id,
                    meter_value=[
                        {
                            "timestamp": now(),
                            "sampled_value": [
                                {
                                    "value": str(self.energy),
                                    "measurand": "Energy.Active.Import.Register",
                                    "unit": "Wh",
                                },
                                {
                                    "value": "16.0",
                                    "measurand": "Current.Import",
                                    "phase": "L1",
                                    "unit": "A",
                                },
                            ],
                        }
                    ],
                )
            )

    @on("RemoteStopTransaction")
    def on_remote_stop(self, transaction_id):
        known = transaction_id == self.transaction_id
        return result16.RemoteStopTransaction(
            status="Accepted" if known else "Rejected"
        )

    @after("RemoteStopTransaction")
    async def after_remote_stop(self, transaction_id):
        if transaction_id != self.transaction_id:
            return
        self.meter_task.cancel()
        self.transaction_id = None
        await self.call(
            call16.StopTransaction(
                meter_stop=self.energy,
                timestamp=now(),
                transaction_id=transaction_id,
                reason="Remote",
            )
        )
        await self.status("Available")

    @on("Reset")
    def on_reset(self, type):
        return result16.Reset(status="Accepted")

    @on("UnlockConnector")
    def on_unlock(self, connector_id):
        return result16.UnlockConnector(status="Unlocked")

    @on("TriggerMessage")
    def on_trigger(self, requested_message, connector_id=None):
        return result16.TriggerMessage(status="Accepted")


class Charger201(v201.ChargePoint):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.variables = {"OCPPCommCtrlr.HeartbeatInterval": "60"}
        self.transaction_id = None
        self.sequence = 0
        self.energy = 1000.0
        self.meter_task = None

    async def boot(self):
        await self.call(
            call201.BootNotification(
                charging_station={
                    "model": "SIM-2",
                    "vendor_name": "Simulator",
                    "firmware_version": "0.0.1",
                },
                reason="PowerUp",
            )
        )
        await self.status("Available")
        while True:
            await asyncio.sleep(30)
            await self.call(call201.Heartbeat())

    async def status(self, status):
        await self.call(
            call201.StatusNotification(
                timestamp=now(), connector_status=status, evse_id=1, connector_id=1
            )
        )

    @on("GetBaseReport")
    def on_base_report(self, request_id, report_base):
        return result201.GetBaseReport(status="Accepted")

    @after("GetBaseReport")
    async def after_base_report(self, request_id, report_base):
        data = []
        for name, value in self.variables.items():
            component, variable = name.split(".")
            data.append(
                {
                    "component": {"name": component},
                    "variable": {"name": variable},
                    "variable_attribute": [{"value": value, "mutability": "ReadWrite"}],
                }
            )
        await self.call(
            call201.NotifyReport(
                request_id=request_id, generated_at=now(), seq_no=0, report_data=data
            )
        )

    @on("SetVariables")
    def on_set_variables(self, set_variable_data):
        results = []
        for entry in set_variable_data:
            name = f"{entry['component']['name']}.{entry['variable']['name']}"
            known = name in self.variables
            if known:
                self.variables[name] = entry["attribute_value"]
            results.append(
                {
                    "attribute_status": "Accepted" if known else "UnknownVariable",
                    "component": entry["component"],
                    "variable": entry["variable"],
                }
            )
        return result201.SetVariables(set_variable_result=results)

    @on("RequestStartTransaction")
    def on_request_start(self, id_token, remote_start_id, **kwargs):
        status = "Rejected" if self.transaction_id else "Accepted"
        return result201.RequestStartTransaction(status=status)

    @after("RequestStartTransaction")
    async def after_request_start(self, id_token, remote_start_id, **kwargs):
        if self.transaction_id:
            return
        self.transaction_id = f"SIM-{remote_start_id}"
        await self.status("Occupied")
        await self.event("Started", "RemoteStart", id_token=id_token)
        self.meter_task = asyncio.ensure_future(self.send_meters())

    async def event(self, kind, trigger, **extra):
        self.sequence += 1
        await self.call(
            call201.TransactionEvent(
                event_type=kind,
                timestamp=now(),
                trigger_reason=trigger,
                seq_no=self.sequence,
                transaction_info={
                    "transaction_id": self.transaction_id,
                    **extra.pop("info", {}),
                },
                evse={"id": 1, "connector_id": 1},
                meter_value=[
                    {
                        "timestamp": now(),
                        "sampled_value": [{"value": self.energy}],
                    }
                ],
                **extra,
            )
        )

    async def send_meters(self):
        while True:
            await asyncio.sleep(2)
            self.energy += 25
            await self.event("Updated", "MeterValuePeriodic")

    @on("RequestStopTransaction")
    def on_request_stop(self, transaction_id):
        known = transaction_id == self.transaction_id
        return result201.RequestStopTransaction(
            status="Accepted" if known else "Rejected"
        )

    @after("RequestStopTransaction")
    async def after_request_stop(self, transaction_id):
        if transaction_id != self.transaction_id:
            return
        self.meter_task.cancel()
        await self.event("Ended", "RemoteStop", info={"stopped_reason": "Remote"})
        self.transaction_id = None
        await self.status("Available")

    @on("Reset")
    def on_reset(self, type, evse_id=None):
        return result201.Reset(status="Accepted")

    @on("UnlockConnector")
    def on_unlock(self, evse_id, connector_id):
        return result201.UnlockConnector(status="Unlocked")

    @on("TriggerMessage")
    def on_trigger(self, requested_message, evse=None):
        return result201.TriggerMessage(status="Accepted")


async def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--url", default="ws://127.0.0.1:9000")
    parser.add_argument("--id", default="SIM-001")
    parser.add_argument("--version", choices=["1.6", "2.0.1"], default="1.6")
    args = parser.parse_args()

    charger, protocol = {
        "1.6": (Charger16, "ocpp1.6"),
        "2.0.1": (Charger201, "ocpp2.0.1"),
    }[args.version]
    try:
        async with websockets.connect(
            f"{args.url}/{args.id}", subprotocols=[protocol]
        ) as connection:
            station = charger(args.id, connection)
            await asyncio.gather(station.start(), station.boot())
    except ConnectionClosed as error:
        print(f"Connection closed: {error}")


if __name__ == "__main__":
    asyncio.run(main())
