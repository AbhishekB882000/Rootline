"""A minimal OCPP 1.6 Charge Point. Connects to ws://localhost:9000/CP_1 unless CSMS_*
are set."""

import asyncio
import logging
import os

import websockets

from ocpp.v16 import ChargePoint as cp
from ocpp.v16 import call
from ocpp.v16.enums import RegistrationStatus

logging.basicConfig(level=logging.INFO)


class ChargePoint(cp):
    async def send_boot_notification(self):
        response = await self.call(
            call.BootNotification(
                charge_point_model="Optimus", charge_point_vendor="VendorX"
            )
        )
        if response.status == RegistrationStatus.accepted:
            print("Connected to central system.", flush=True)


async def main():
    host = os.environ.get("CSMS_HOST", "localhost")
    port = os.environ.get("CSMS_PORT", "9000")
    async with websockets.connect(
        f"ws://{host}:{port}/CP_1", subprotocols=["ocpp1.6"]
    ) as ws:
        charge_point = ChargePoint("CP_1", ws)
        listener = asyncio.create_task(charge_point.start())
        await charge_point.send_boot_notification()
        listener.cancel()


if __name__ == "__main__":
    asyncio.run(main())
