import tempfile
import unittest
from pathlib import Path

from tests.helpers import FakeSerial, frame

import app as web
from address_loader import AddressLoader
from monitor_session import MonitorSession
from settings_manager import SettingsManager

TS = "26-08-2026 12:44:05.123"


class WebCase(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        folder = Path(temp.name)
        settings = SettingsManager(folder / "settings.json").load()
        settings.set("log_folder", str(folder / "Logs"))
        self.serial = FakeSerial()
        self.session = MonitorSession(settings, self.serial, AddressLoader("missing.xlsx"))
        self.addCleanup(self.session.shutdown)
        self.original = web.session
        self.addCleanup(setattr, web, "session", self.original)
        web.session = self.session
        self.session.on_packet = lambda card: web.socketio.emit("packet_update", card)
        self.session.on_raw = lambda entry: web.socketio.emit("raw_entry", entry)
        self.session.on_clear = lambda: web.socketio.emit("clear_all")
        self.client = web.app.test_client()


class PagesTest(WebCase):
    def test_pages_render(self):
        for path, marker in (("/", b"DLB Intercharger Monitor"), ("/cards", b"DLB Chargers")):
            response = self.client.get(path)
            self.assertEqual(response.status_code, 200)
            self.assertIn(marker, response.data)
            self.assertIn(b'id="charger-card"', response.data)

    def test_socket_client_is_served_locally(self):
        response = self.client.get("/static/js/socket.io.min.js")
        self.assertEqual(response.status_code, 200)
        response.close()


class ApiTest(WebCase):
    def test_connect_and_disconnect(self):
        result = self.client.post("/api/connect", json={"port": "COM3", "baud": 115200, "databits": 8, "stopbits": "1", "parity": "None"})
        self.assertEqual(result.json, {"ok": True, "message": ""})
        self.assertTrue(self.serial.connected)
        self.assertEqual(self.client.post("/api/disconnect").json, {"ok": True})
        self.assertFalse(self.serial.connected)

    def test_connect_failure(self):
        self.serial.fail_open = True
        result = self.client.post("/api/connect", json={"port": "COM3"}).json
        self.assertFalse(result["ok"])
        self.assertIn("Failed to open COM3", result["message"])

    def test_settings(self):
        self.assertEqual(self.client.post("/api/settings", json={"baud": 9600, "auto_log": True}).json, {"ok": True})
        values = self.client.get("/api/settings").json
        self.assertEqual((values["baud"], values["auto_log"]), (9600, True))
        self.assertNotIn("commands", values)
        self.assertEqual(self.client.post("/api/settings", json={"baud": "fast"}).status_code, 400)

    def test_ports_is_a_list(self):
        self.assertIsInstance(self.client.get("/api/ports").json, list)

    def test_logging(self):
        started = self.client.post("/api/log/start").json
        self.assertTrue(started["ok"])
        self.assertRegex(started["filename"], r"^dlb_log_\d{8}_\d{6}\.txt$")
        self.assertEqual(self.client.post("/api/log/stop").json, {"ok": True})

    def test_watch_dir_without_files(self):
        result = self.client.post("/api/watch_dir").json
        self.assertFalse(result["ok"])
        self.assertIn("No .txt files", result["error"])

    def test_clear(self):
        self.session.feed_bytes(frame(), TS)
        self.assertEqual(self.client.post("/api/clear").json, {"ok": True})
        self.assertEqual(self.session.status()["total_pkts"], 0)

    def test_commands_lifecycle(self):
        created = self.client.post("/api/commands", json={"name": "Poll All", "fmt": "HEX", "data": "AA BB CC FF", "interval": 60.0}).json
        cmd_id = created["id"]
        self.assertEqual(len(cmd_id), 8)
        self.assertEqual(self.client.get("/api/commands").json[0]["name"], "Poll All")

        updated = self.client.put(f"/api/commands/{cmd_id}", json={"name": "Renamed"}).json
        self.assertEqual((updated["name"], updated["data"]), ("Renamed", "AA BB CC FF"))

        self.assertEqual(self.client.post(f"/api/commands/{cmd_id}/send").json["ok"], False)
        self.client.post("/api/settings", json={"mode": "send_receive"})
        self.assertEqual(self.client.post(f"/api/commands/{cmd_id}/send").json, {"ok": False, "error": "Not connected"})
        self.client.post("/api/connect", json={"port": "COM3"})
        self.assertEqual(self.client.post(f"/api/commands/{cmd_id}/send").json, {"ok": True})
        self.assertEqual(self.serial.sent, [bytes.fromhex("AABBCCFF")])
        self.assertEqual(self.client.post(f"/api/commands/{cmd_id}/start").json, {"ok": True})
        self.assertTrue(self.client.get("/api/commands").json[0]["periodic"])
        self.assertEqual(self.client.post(f"/api/commands/{cmd_id}/stop").json, {"ok": True})
        self.assertEqual(self.client.delete(f"/api/commands/{cmd_id}").json, {"ok": True})
        self.assertEqual(self.client.get("/api/commands").json, [])

    def test_bad_command_requests(self):
        self.assertEqual(self.client.post("/api/commands", json={"name": "x", "data": "ZZ"}).status_code, 400)
        self.assertEqual(self.client.put("/api/commands/none", json={"name": "x"}).status_code, 404)
        self.assertEqual(self.client.delete("/api/commands/none").status_code, 404)

    def test_other_sites_cannot_drive_the_api(self):
        response = self.client.post("/api/connect", json={"port": "COM3"}, headers={"Origin": "http://evil.example"})
        self.assertEqual(response.status_code, 403)
        self.assertFalse(self.serial.connected)
        response = self.client.get("/api/settings", headers={"Host": "evil.example"})
        self.assertEqual(response.status_code, 403)
        same = self.client.post("/api/clear", headers={"Origin": "http://localhost"}, base_url="http://localhost")
        self.assertEqual(same.status_code, 200)


class SocketTest(WebCase):
    def test_connect_gets_status_then_cards(self):
        self.session.feed_bytes(frame(addr=1) + frame(addr=2) + frame(addr=9, good=False), TS)
        client = web.socketio.test_client(web.app)
        self.addCleanup(client.disconnect)
        events = client.get_received()
        names = [e["name"] for e in events]
        self.assertEqual(names, ["status_update", "packet_update", "packet_update"])
        status = events[0]["args"][0]
        for key in ("mode", "source", "total_pkts", "total_errs", "tx_count", "rx_bytes", "connected", "port", "baud",
                    "logging", "log_file", "addr_loader", "chargers", "first_ts", "latest_ts", "noise"):
            self.assertIn(key, status)
        self.assertEqual((status["chargers"], status["noise"]), ([1, 2, 9], 1))

    def test_live_events_and_clear(self):
        client = web.socketio.test_client(web.app)
        self.addCleanup(client.disconnect)
        client.get_received()
        self.session.feed_bytes(frame(addr=3), TS)
        self.session.clear()
        events = client.get_received()
        self.assertEqual([e["name"] for e in events], ["packet_update", "raw_entry", "clear_all"])
        card = events[0]["args"][0]
        self.assertEqual((card["addr"], card["gun_name"], card["actual_pwr"], card["cs_ok"]), (3, "CHARGING", 25.0, True))

    def test_request_status(self):
        client = web.socketio.test_client(web.app)
        self.addCleanup(client.disconnect)
        client.get_received()
        client.emit("request_status")
        self.assertEqual([e["name"] for e in client.get_received()], ["status_update"])


if __name__ == "__main__":
    unittest.main()
