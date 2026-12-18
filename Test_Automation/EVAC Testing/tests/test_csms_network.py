"""Who can reach the mock CSMS [B5-003, A1-004]: the bench adapter only, the charger under test
only, and through a tunnel only with the run's random path segment.

The WebSocket tests start the real server on 127.0.0.1 with a free port and connect the way a
charger would."""
from __future__ import annotations

import asyncio
import os
import socket
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

import helpers  # noqa: F401  (puts the app folder on sys.path)
from rootline_common.errors import ConfigError

from evac import profile
from evac.clock import Clock
from evac.drivers import csms_driver
from evac.ocpp.csms import MockCsms, charge_point_id, handshake_refusal


def free_port() -> int:
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    port = s.getsockname()[1]
    s.close()
    return port


def handshake(port: int, path: str) -> int:
    """HTTP status of a WebSocket handshake to ``path`` (101 = accepted)."""
    async def go() -> int:
        from websockets.asyncio.client import connect
        from websockets.exceptions import InvalidStatus
        try:
            async with connect(f"ws://127.0.0.1:{port}{path}", subprotocols=["ocpp1.6"], open_timeout=5):
                return 101
        except InvalidStatus as exc:
            return exc.response.status_code
    return asyncio.run(go())


class Refusal(unittest.TestCase):
    def test_charge_point_id_is_the_last_segment(self) -> None:
        self.assertEqual(charge_point_id("/ocpp/CP%2001/"), "CP 01")
        self.assertEqual(charge_point_id("/tok/ocpp/SN123?x=1"), "SN123")

    def test_allow_list(self) -> None:
        self.assertIsNone(handshake_refusal("/ocpp/ANY", None))
        self.assertIn("no charger ID is known", handshake_refusal("/ocpp/SN1", set()) or "")
        self.assertIsNone(handshake_refusal("/ocpp/SN1", {"SN1"}))
        self.assertIn("not the charger under test", handshake_refusal("/ocpp/SN2", {"SN1"}) or "")

    def test_tunnel_path_needs_the_token(self) -> None:
        self.assertIsNone(handshake_refusal("/abc/ocpp/SN1", {"SN1"}, tunnel_token="abc"))
        self.assertIn("tunnel token", handshake_refusal("/ocpp/SN1", {"SN1"}, tunnel_token="abc") or "")
        self.assertIn("tunnel token", handshake_refusal("/abcd/ocpp/SN1", {"SN1"}, tunnel_token="abc") or "")


class LiveHandshake(unittest.TestCase):
    def setUp(self) -> None:
        self.csms = MockCsms(Clock(1.0), host="127.0.0.1", port=free_port(), http_port=0)
        self.csms.allowed_ids = set()
        self.csms.allow("SN1", "", None)

    def tearDown(self) -> None:
        self.csms.close()

    def test_unknown_charger_is_refused_and_not_recorded(self) -> None:
        self.csms.start()
        self.assertEqual(handshake(self.csms.port, "/ocpp/INTRUDER"), 404)
        self.assertEqual(self.csms.connects, [])
        self.assertEqual(len(self.csms.refused), 1)
        self.assertEqual(handshake(self.csms.port, "/ocpp/SN1"), 101)
        self.assertEqual(len(self.csms.connects), 1)

    def test_a_refusal_is_kept_for_the_run_report(self) -> None:
        self.csms.start()
        self.assertIsNone(self.csms.last_refusal)
        self.assertEqual(handshake(self.csms.port, "/ocpp/OTHER"), 404)
        r = self.csms.last_refusal or {}
        self.assertEqual(r.get("cp"), "OTHER")
        self.assertIn("not the charger under test", r.get("reason", ""))

    def test_tunnel_run_accepts_only_the_token_path(self) -> None:
        self.csms.start()
        self.csms.tunnel_token = "Rnd-Token_1"
        self.assertEqual(handshake(self.csms.port, "/ocpp/SN1"), 404)
        self.assertEqual(handshake(self.csms.port, "/Rnd-Token_1/ocpp/SN1"), 101)

    def test_basic_auth_profile_1(self) -> None:
        self.csms.start(profile=1, password="key123")
        self.assertEqual(handshake(self.csms.port, "/ocpp/SN1"), 401)

    def test_listen_line(self) -> None:
        self.csms.start()
        line = self.csms.listen_line()
        self.assertTrue(line.startswith(f"CSMS listening on ws://127.0.0.1:{self.csms.port} (http uploads 127.0.0.1:"), line)
        self.assertTrue(line.endswith("allow-list=[SN1]; auth=none"), line)


class BindAddress(unittest.TestCase):
    def test_profile_default_is_the_bench_adapter_not_all_networks(self) -> None:
        self.assertEqual(profile.INSTRUMENT_DEFAULTS["csms"]["host"], "adapter")

    def test_adapter_mode_goes_through_netsel(self) -> None:
        csms = MockCsms(Clock(1.0), host="adapter", port=free_port(), http_port=0, public_host="192.168.137.1")
        try:
            with mock.patch("rootline_common.netsel.csms_bind", return_value="192.168.137.1") as bind:
                self.assertEqual(csms.bind_hosts(), ["127.0.0.1", "192.168.137.1"])
            bind.assert_called_once_with(None, preferred_ip="192.168.137.1")
            csms.net_mode = "sim"
            with mock.patch("rootline_common.netsel.csms_bind", return_value="127.0.0.1") as bind:
                self.assertEqual(csms.bind_hosts(), ["127.0.0.1"])
            bind.assert_called_once_with("sim", preferred_ip="192.168.137.1")
        finally:
            csms.close()

    def test_no_adapter_chosen_is_a_clear_error(self) -> None:
        csms = MockCsms(Clock(1.0), host="adapter", port=free_port(), http_port=0, public_host="10.9.9.9")
        try:
            with mock.patch("rootline_common.netsel.list_adapters", return_value=[]):
                with self.assertRaises(ConfigError) as caught:
                    csms.start()
            self.assertIn("Choose the bench network adapter", str(caught.exception))
        finally:
            csms.close()

    def test_old_profile_with_all_networks_uses_the_adapter(self) -> None:
        run = SimpleNamespace(clock=Clock(1.0), bus=None, run_dir=None,
                              cfg={"dut_serial": "SN7", "ocpp_cpid": "CP7", "net_mode": "sim"})
        drv = csms_driver.BuiltinCsms(run, {"host": "0.0.0.0", "port": free_port(), "http_port": 0})
        drv.open()
        try:
            assert drv.server is not None
            self.assertEqual(drv.server.host, "adapter")
            self.assertEqual(drv.server.net_mode, "sim")
            self.assertEqual(drv.server.allowed_ids, {"SN7", "CP7"})
        finally:
            drv.close()


class Cloudflared(unittest.TestCase):
    def test_found_under_program_files_from_the_environment(self) -> None:
        with tempfile.TemporaryDirectory(prefix="pf é & ") as tmp:
            exe = Path(tmp) / "cloudflared" / "cloudflared.exe"
            exe.parent.mkdir()
            exe.write_bytes(b"")
            env = {"ProgramFiles": tmp, "ProgramFiles(x86)": ""}
            with mock.patch.dict(os.environ, env), mock.patch("shutil.which", return_value=None), \
                    mock.patch.object(csms_driver, "_configured_cloudflared", return_value=""):
                self.assertEqual(csms_driver.find_cloudflared(), str(exe))

    def test_config_path_is_the_last_resort(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            exe = Path(tmp) / "cf.exe"
            exe.write_bytes(b"")
            with mock.patch.dict(os.environ, {"ProgramFiles": tmp, "ProgramFiles(x86)": tmp}), \
                    mock.patch("shutil.which", return_value=None), \
                    mock.patch.object(csms_driver.paths, "APP_DIR", Path(tmp) / "none"), \
                    mock.patch.object(csms_driver, "_configured_cloudflared", return_value=str(exe)):
                self.assertEqual(csms_driver.find_cloudflared(), str(exe))
            with mock.patch.dict(os.environ, {"ProgramFiles": tmp, "ProgramFiles(x86)": tmp}), \
                    mock.patch("shutil.which", return_value=None), \
                    mock.patch.object(csms_driver.paths, "APP_DIR", Path(tmp) / "none"), \
                    mock.patch.object(csms_driver, "_configured_cloudflared", return_value=""):
                self.assertIsNone(csms_driver.find_cloudflared())

    def test_missing_cloudflared_names_the_download_and_config_key(self) -> None:
        run = SimpleNamespace(clock=Clock(1.0), bus=None, run_dir=None, cfg={})
        drv = csms_driver.BuiltinCsms(run, {"port": 9000})
        with mock.patch.object(csms_driver, "find_cloudflared", return_value=None):
            with self.assertRaises(Exception) as caught:
                drv.open_tunnel()
        text = f"{caught.exception} {getattr(caught.exception, 'fix', '')}"
        self.assertIn(csms_driver.CLOUDFLARED_KEY, text)
        self.assertIn(csms_driver.CLOUDFLARED_DOWNLOAD, text)

    def test_close_all_tunnels_stops_every_open_one(self) -> None:
        run = SimpleNamespace(clock=Clock(1.0), bus=None, run_dir=None, cfg={})
        drv = csms_driver.BuiltinCsms(run, {"port": 9000})
        proc = mock.Mock()
        drv._tunnel = proc
        with csms_driver._OPEN_LOCK:
            csms_driver._OPEN.add(drv)
        csms_driver.close_all_tunnels("test")
        proc.terminate.assert_called_once()
        self.assertNotIn(drv, csms_driver._OPEN)
        self.assertIsNone(drv._tunnel)


if __name__ == "__main__":
    unittest.main()


class NetworkSettingsApi(unittest.TestCase):
    """The CSMS card's Bench network adapter / Allow all networks, saved in config.json."""

    def setUp(self) -> None:
        from evac.web.app import create_app
        app = create_app()
        app.config["TESTING"] = True
        self.client = app.test_client()
        self.adapters = [{"name": "Hotspot", "ip": "192.168.137.1", "is_up": True}]

    def post(self, body: dict) -> object:
        return self.client.post("/api/network", json=body, headers={"Host": "127.0.0.1:5300"})

    def test_save_and_read_back(self) -> None:
        from rootline_common import config
        with mock.patch("rootline_common.netsel.list_adapters", return_value=self.adapters):
            r = self.post({"adapter_ip": "192.168.137.1", "allow_all": False})
            self.assertEqual(r.status_code, 200, r.get_json())
            got = self.client.get("/api/network", headers={"Host": "127.0.0.1:5300"}).get_json()
        self.assertEqual(got["adapter_ip"], "192.168.137.1")
        self.assertFalse(got["allow_all"])
        self.assertEqual(got["adapters"][0]["label"], "Hotspot (192.168.137.1)")
        self.assertEqual(config.load()["network"]["csmsAdapterIp"], "192.168.137.1")

    def test_unknown_adapter_and_bad_values_are_refused(self) -> None:
        with mock.patch("rootline_common.netsel.list_adapters", return_value=self.adapters):
            self.assertEqual(self.post({"adapter_ip": "10.1.1.1", "allow_all": False}).status_code, 400)
            self.assertEqual(self.post({"adapter_ip": None, "allow_all": "yes"}).status_code, 400)


class TunnelHostDnsTest(unittest.TestCase):
    """The charger gets a new tunnel host only once public DNS resolves it (bench 2026-12-16:
    asked too early, the operator's DNS kept "not found" for 3 min and TC_02 missed OCPP)."""

    def clock(self):
        t = {"now": 0.0}
        return t, (lambda: t["now"]), (lambda s: t.__setitem__("now", t["now"] + s))

    def test_waits_until_the_host_resolves(self):
        t, now, sleep = self.clock()
        answers = iter([False, False, True])
        waited = csms_driver.wait_until_resolvable("a.trycloudflare.com", limit_s=90, every_s=3,
                                                   check=lambda h: next(answers), sleep=sleep, now=now)
        self.assertEqual(waited, 6.0)

    def test_gives_up_at_the_limit(self):
        t, now, sleep = self.clock()
        waited = csms_driver.wait_until_resolvable("a.trycloudflare.com", limit_s=10, every_s=3,
                                                   check=lambda h: False, sleep=sleep, now=now)
        self.assertIsNone(waited)
        self.assertLessEqual(t["now"], 10)

    def test_cannot_check_does_not_wait(self):
        t, now, sleep = self.clock()
        waited = csms_driver.wait_until_resolvable("a.trycloudflare.com", check=lambda h: None,
                                                   sleep=sleep, now=now)
        self.assertIsNone(waited)
        self.assertEqual(t["now"], 0.0)

    def reply(self, body: dict):
        import io
        import json as _json
        return mock.MagicMock(__enter__=lambda s: io.BytesIO(_json.dumps(body).encode()), __exit__=lambda *a: False)

    def test_resolves_publicly_needs_an_address_from_every_resolver(self):
        found = {"Status": 0, "Answer": [{"type": 1, "data": "104.16.231.132"}]}
        nxdomain = {"Status": 3}
        with mock.patch("urllib.request.urlopen", side_effect=[self.reply(found), self.reply(found)]):
            self.assertTrue(csms_driver.resolves_publicly("a.trycloudflare.com"))
        with mock.patch("urllib.request.urlopen", side_effect=[self.reply(found), self.reply(nxdomain)]):
            self.assertFalse(csms_driver.resolves_publicly("a.trycloudflare.com"))
        with mock.patch("urllib.request.urlopen", side_effect=OSError("no internet")):
            self.assertIsNone(csms_driver.resolves_publicly("a.trycloudflare.com"))
        # one resolver unreachable (e.g. its certificate cannot be verified): the other one decides
        with mock.patch("urllib.request.urlopen", side_effect=[OSError("cert"), self.reply(found)]):
            self.assertTrue(csms_driver.resolves_publicly("a.trycloudflare.com"))
        with mock.patch("urllib.request.urlopen", side_effect=[OSError("cert"), self.reply(nxdomain)]):
            self.assertFalse(csms_driver.resolves_publicly("a.trycloudflare.com"))
