"""One charge point session against a central system on this PC, printing all frames."""

import asyncio
import logging
from datetime import timezone

import websockets
from rootline_common import timeutil

from ocpp.charge_point import extract_charge_point_id
from ocpp.exceptions import NotImplementedError as OcppNotImplemented
from ocpp.routing import after, on
from ocpp.v16 import ChargePoint, call, call_result
from ocpp.v16.datatypes import IdTagInfo
from ocpp.v16.enums import Action, AuthorizationStatus, RegistrationStatus, ResetStatus

# Step 3 causes an error on purpose. Its CALLERROR frame is printed, so no traceback.
logging.getLogger("ocpp").setLevel(logging.CRITICAL)


def now() -> str:
    return timeutil.now().astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


class Traced:
    """A connection that prints what passes through it."""

    def __init__(self, connection, label):
        self._connection = connection
        self._label = label

    async def send(self, message):
        print(f"{self._label} ->  {message}", flush=True)
        await self._connection.send(message)

    async def recv(self):
        return await self._connection.recv()


class CentralSystem(ChargePoint):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.reset_status = asyncio.get_running_loop().create_future()

    @on(Action.boot_notification)
    def on_boot(self, charge_point_vendor, charge_point_model, **kwargs):
        return call_result.BootNotification(
            current_time=now(), interval=60, status=RegistrationStatus.accepted
        )

    @after(Action.boot_notification)
    async def after_boot(self, **kwargs):
        # Requests to the charge point go in @after: a handler waiting here would
        # deadlock.
        response = await self.call(call.Reset(type="Soft"))
        self.reset_status.set_result(response.status)

    @on(Action.authorize)
    def on_authorize(self, id_tag):
        return call_result.Authorize(
            id_tag_info=IdTagInfo(status=AuthorizationStatus.accepted)
        )


class Station(ChargePoint):
    @on(Action.reset)
    def on_reset(self, type):
        return call_result.Reset(status=ResetStatus.accepted)


async def main():
    central: list[CentralSystem] = []
    done = asyncio.Event()

    async def on_connect(websocket):
        cp = CentralSystem(
            extract_charge_point_id(websocket.path), Traced(websocket, "CSMS")
        )
        central.append(cp)
        listener = asyncio.create_task(cp.start())
        await done.wait()
        listener.cancel()

    # 127.0.0.1 and a free port: the demo is not reachable from the network.
    async with websockets.serve(
        on_connect, "127.0.0.1", 0, subprotocols=["ocpp1.6"], max_size=1_048_576
    ) as server:
        port = server.sockets[0].getsockname()[1]
        async with websockets.connect(
            f"ws://127.0.0.1:{port}/CP_1", subprotocols=["ocpp1.6"]
        ) as ws:
            station = Station("CP_1", Traced(ws, "CP_1"))
            listener = asyncio.create_task(station.start())

            print("\n1. Boot; the CSMS then asks the station to reset\n", flush=True)
            await station.call(
                call.BootNotification(
                    charge_point_model="Optimus", charge_point_vendor="VendorX"
                )
            )
            status = await asyncio.wait_for(central[0].reset_status, 5)
            print(f"\n   Reset answered: {status}", flush=True)

            print("\n2. Authorize an id tag\n", flush=True)
            await station.call(call.Authorize(id_tag="RFID-001"))

            print("\n3. A valid action the CSMS has no handler for\n", flush=True)
            try:
                await station.call(call.Heartbeat(), suppress=False)
            except OcppNotImplemented as error:
                print(
                    f"\n   Raised: {error.code}: {error.details['cause']}", flush=True
                )

            done.set()
            listener.cancel()

    print("\nDemo finished: all three exchanges worked.")


if __name__ == "__main__":
    asyncio.run(main())
