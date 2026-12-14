"""A minimal OCPP 2.1 CSMS (experimental).

Listens on 127.0.0.1:9000 (this PC only) unless CSMS_HOST / CSMS_PORT are set.

There is no authentication: use it on a test network only.
"""

import asyncio
import logging
import os
from datetime import timezone

import websockets
from rootline_common import timeutil
from websockets.exceptions import ConnectionClosed

from ocpp.charge_point import extract_charge_point_id
from ocpp.experimental.v21 import ChargePoint as cp
from ocpp.experimental.v21 import call_result
from ocpp.experimental.v21.enums import Action, RegistrationStatusEnumType
from ocpp.routing import on

logging.basicConfig(level=logging.INFO)


class ChargePoint(cp):
    @on(Action.boot_notification)
    def on_boot_notification(self, charging_station, reason, **kwargs):
        return call_result.BootNotification(
            current_time=timeutil.now().astimezone(timezone.utc).isoformat(),
            interval=10,
            status=RegistrationStatusEnumType.accepted,
        )

    @on(Action.heartbeat)
    def on_heartbeat(self):
        print("Got a Heartbeat!", flush=True)
        return call_result.Heartbeat(
            current_time=timeutil.now()
            .astimezone(timezone.utc)
            .strftime("%Y-%m-%dT%H:%M:%S")
            + "Z"
        )


async def on_connect(websocket):
    if not websocket.subprotocol:
        logging.error("Client hasn't requested any subprotocol. Closing connection")
        return await websocket.close()
    logging.info("Protocols Matched: %s", websocket.subprotocol)

    charge_point_id = extract_charge_point_id(websocket.path)
    if not charge_point_id:
        logging.error("No charge point id in the path. Closing connection")
        return await websocket.close()
    logging.info("Charge point %s connected", charge_point_id)

    try:
        await ChargePoint(charge_point_id, websocket).start()
    except ConnectionClosed:
        logging.info("Charge point %s disconnected", charge_point_id)


async def main():
    server = await websockets.serve(
        on_connect,
        os.environ.get("CSMS_HOST", "127.0.0.1"),
        int(os.environ.get("CSMS_PORT", "9000")),
        subprotocols=["ocpp2.1"],
        max_size=1_048_576,  # 1 MB; see "Security" in README.md
    )
    logging.info("Server Started listening to new connections...")
    await server.wait_closed()


if __name__ == "__main__":
    asyncio.run(main())
