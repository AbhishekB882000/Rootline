"""Runs the example programs for real, over WebSocket, as separate processes (rebuild
Step 14)."""

import os
import socket
import subprocess
import sys
import time
from pathlib import Path

import pytest
import websockets
from websockets.exceptions import ConnectionClosed, WebSocketException

ROOT = Path(__file__).resolve().parents[1]


def free_port():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def env(port):
    return {
        **os.environ,
        "CSMS_HOST": "127.0.0.1",
        "CSMS_PORT": str(port),
        "PYTHONPATH": str(ROOT),
        "PYTHONUNBUFFERED": "1",
        "PYTHONIOENCODING": "utf-8",
    }


def wait_for_port(port, timeout=30):
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        with socket.socket() as s:
            if s.connect_ex(("127.0.0.1", port)) == 0:
                return
        time.sleep(0.05)
    raise AssertionError("The central system didn't start listening")


class Program:
    """A running example whose output can be read while it runs."""

    def __init__(self, script, port, folder):
        self.path = folder / f"{script.replace('/', '_')}.log"
        self._file = open(self.path, "w", encoding="utf-8")
        self.process = subprocess.Popen(
            [sys.executable, str(ROOT / "examples" / script)],
            env=env(port),
            stdout=self._file,
            stderr=subprocess.STDOUT,
        )

    def output(self):
        return self.path.read_text(encoding="utf-8")

    def wait_for(self, text, timeout=30):
        end = time.monotonic() + timeout
        while time.monotonic() < end:
            if text in self.output():
                return
            time.sleep(0.05)
        raise AssertionError(f"{text!r} never appeared. Output:\n{self.output()}")

    def stop(self):
        self.process.kill()
        self.process.wait(timeout=10)
        self._file.close()


@pytest.fixture
def run(tmp_path):
    started = []

    def starter(script, port):
        program = Program(script, port, tmp_path)
        started.append(program)
        return program

    yield starter
    for program in started:
        program.stop()


def test_v16_examples(run):
    port = free_port()
    server = run("v16/central_system.py", port)
    wait_for_port(port)
    client = run("v16/charge_point.py", port)
    client.wait_for("Connected to central system.")
    assert client.process.wait(timeout=30) == 0, client.output()
    server.wait_for("INFO:root:Charge point CP_1 disconnected")
    output = server.output()
    assert "INFO:root:Server Started listening to new connections..." in output
    assert "INFO:root:Protocols Matched: ocpp1.6" in output
    assert "INFO:root:Charge point CP_1 connected" in output
    assert "Traceback" not in output, output


@pytest.mark.parametrize("folder,protocol", [("v201", "ocpp2.0.1"), ("v21", "ocpp2.1")])
def test_v201_and_v21_examples(run, folder, protocol):
    port = free_port()
    server = run(f"{folder}/central_system.py", port)
    wait_for_port(port)
    client = run(f"{folder}/charge_point.py", port)
    client.wait_for("Connected to central system.")
    server.wait_for("Got a Heartbeat!")
    assert f"INFO:root:Protocols Matched: {protocol}" in server.output()
    assert client.process.poll() is None, client.output()


def test_demo_runs_to_the_end():
    result = subprocess.run(
        [sys.executable, str(ROOT / "examples" / "demo.py")],
        env=env(0),
        capture_output=True,
        text=True,
        encoding="utf-8",
        timeout=60,
    )
    assert result.returncode == 0, result.stdout + result.stderr
    assert "all three exchanges worked" in result.stdout
    assert "NotImplemented" in result.stdout


async def test_server_closes_clients_without_a_subprotocol(run):
    port = free_port()
    server = run("v16/central_system.py", port)
    wait_for_port(port)
    with pytest.raises(WebSocketException):
        async with websockets.connect(f"ws://127.0.0.1:{port}/CP_1") as ws:
            await ws.recv()
    server.wait_for("hasn't requested any subprotocol")


async def test_server_closes_clients_without_a_charge_point_id(run):
    port = free_port()
    server = run("v16/central_system.py", port)
    wait_for_port(port)
    with pytest.raises(WebSocketException):
        async with websockets.connect(
            f"ws://127.0.0.1:{port}/", subprotocols=["ocpp1.6"]
        ) as ws:
            await ws.recv()
    server.wait_for("No charge point id in the path")


async def test_server_refuses_oversized_messages(run):
    port = free_port()
    run("v16/central_system.py", port)
    wait_for_port(port)
    async with websockets.connect(
        f"ws://127.0.0.1:{port}/CP_1", subprotocols=["ocpp1.6"]
    ) as ws:
        await ws.send("x" * 1_048_577)
        with pytest.raises(ConnectionClosed) as info:
            await ws.recv()
    assert info.value.rcvd.code == 1009


async def test_server_survives_garbage_and_answers_afterwards(run):
    port = free_port()
    run("v16/central_system.py", port)
    wait_for_port(port)
    async with websockets.connect(
        f"ws://127.0.0.1:{port}/CP_1", subprotocols=["ocpp1.6"]
    ) as ws:
        await ws.send("this is not json")
        await ws.send('[2,"a","Heartbeat",{}]')
        reply = await ws.recv()
    assert reply.startswith('[4,"a","NotImplemented"')
