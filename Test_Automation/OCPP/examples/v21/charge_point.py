"""A minimal OCPP 2.1 charging station (experimental). Boots, then sends heartbeats
until stopped."""

import asyncio
import logging
import os

import websockets

from ocpp.experimental.v21 import ChargePoint as cp
from ocpp.experimental.v21 import call
from ocpp.experimental.v21.enums import RegistrationStatusEnumType

logging.basicConfig(level=logging.INFO)


class ChargePoint(cp):
    async def send_heartbeat(self, interval):
        while True:
            await self.call(call.Heartbeat())
            await asyncio.sleep(interval)

    async def send_boot_notification(self):
        response = await self.call(
            call.BootNotification(
                charging_station={"model": "Wallbox XYZ", "vendor_name": "anewone"},
                reason="PowerUp",
            )
        )
        if response.status == RegistrationStatusEnumType.accepted:
            print("Connected to central system.", flush=True)
            await self.send_heartbeat(response.interval)


async def main():
    host = os.environ.get("CSMS_HOST", "localhost")
    port = os.environ.get("CSMS_PORT", "9000")
    async with websockets.connect(
        f"ws://{host}:{port}/CP_1", subprotocols=["ocpp2.1"]
    ) as ws:
        charge_point = ChargePoint("CP_1", ws)
        await asyncio.gather(
            charge_point.start(), charge_point.send_boot_notification()
        )


if __name__ == "__main__":
    asyncio.run(main())
