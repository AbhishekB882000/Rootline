import json
from unittest.mock import AsyncMock

import pytest


@pytest.fixture
def connection():
    class Connection:
        pass

    conn = Connection()
    conn.send = AsyncMock()
    return conn


def sent(connection, index=-1):
    """The JSON frame passed to connection.send."""
    return json.loads(connection.send.call_args_list[index].args[0])


class QueueConnection:
    """One end of an in-memory connection."""

    def __init__(self, inbox, outbox):
        self._inbox = inbox
        self._outbox = outbox
        self.frames = []

    async def send(self, message):
        self.frames.append(json.loads(message))
        await self._outbox.put(message)

    async def recv(self):
        return await self._inbox.get()
