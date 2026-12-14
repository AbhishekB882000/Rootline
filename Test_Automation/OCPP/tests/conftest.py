import json
from unittest.mock import AsyncMock

import pytest
from rootline_common.testing import cfg_dir, data_root  # noqa: F401  (fixtures)


@pytest.fixture(autouse=True)
def _private_rootline(data_root):  # noqa: F811
    """Every test gets its own config.json folder (ROOTLINE_CONFIG_DIR) and data folder,
    never the PC's real %APPDATA%\\Rootline: the CSMS settings live in config.json and
    every charger connection is a session in the data folder."""
    return data_root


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
