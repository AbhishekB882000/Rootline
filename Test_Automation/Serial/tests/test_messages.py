"""Live Decoder tests (``python -m unittest`` from the Serial folder). Secrets in here are fake."""
from __future__ import annotations

import unittest
from datetime import datetime, timedelta

from serial_dbg import config
from serial_dbg.decode.messages import Message, normalise, split_interleaved
from serial_dbg.decode.replay import read_log
from serial_dbg.session import Session

T0 = datetime(2026, 11, 8, 11, 43, 34)


def decode(*lines: str, step_ms: int = 10) -> tuple[Session, list[Message]]:
    """Feed lines (one per 10 ms) and return the session and its live messages in order."""
    session = Session()
    seen: dict[int, Message] = {}
    for index, text in enumerate(lines):
        session.feed(text.encode("latin-1") + b"\n", T0 + timedelta(milliseconds=index * step_ms))
        for message in session.take_messages():
            seen[message.seq] = message
    session.end_of_stream(T0 + timedelta(seconds=60))
    for message in session.take_messages():
        seen[message.seq] = message
    return session, [m for m in sorted(seen.values(), key=lambda m: m.seq) if not m.removed]


def titles(messages: list[Message]) -> list[str]:
    return [m.title for m in messages]


class NormaliseTest(unittest.TestCase):
    def test_prefix_markers_and_trailing_noise(self) -> None:
        self.assertEqual(normalise("#exicom:[WebSocket: Gracefully Closed!!!      :o)").text,
                         "WebSocket: Gracefully Closed")
        self.assertEqual(normalise("#exicom:[Initializing DP83825..., !!:o( ").mood, "sad")
        self.assertEqual(normalise("####MQTT:[ publish System-Setting : NO_ERROR").text,
                         "MQTT: publish System-Setting : NO_ERROR")
        self.assertEqual(normalise("Gun 1 Parameter :  #exicom[Gun PWM State -> C1 State").text,
                         "Gun 1 Parameter : Gun PWM State -> C1 State")
        self.assertEqual(normalise("GET_DNS_CFG: no DNS <E2><80><94> skipping").text, "GET_DNS_CFG: no DNS — skipping")

    def test_split_where_a_second_task_starts(self) -> None:
        parts = split_interleaved('WorldNetworkCommTask Send:  :  [2,"1200#exicom:[WS-DIAG: OCPP resumed -> OCPP_READY')
        self.assertEqual(len(parts), 2)
        self.assertTrue(parts[1].startswith("#exicom:[WS-DIAG"))
        self.assertEqual(split_interleaved("####MQTT:[ publish : NO_ERROR"), ["####MQTT:[ publish : NO_ERROR"])
        self.assertEqual(split_interleaved('Code":"NoError"MQTT: Initializing client')[1], "MQTT: Initializing client")


class WifiModuleTest(unittest.TestCase):
    def test_at_exchange_is_one_message(self) -> None:
        session, messages = decode(
            "#exicom:[WorldNetworkCommTask Receive:  :  ATI",
            "#exicom:[WorldNetworkCommTask Receive data-length:  :  4",
            "#exicom:[WorldNetworkCommTask Receive:  :  ",
            "Quectel", "FCM266D", "Revision: FCM266DAAR01A01M04", "OK",
            "#exicom:[WorldNetworkCommTask Receive data-length:  :  56",
        )
        self.assertEqual(len(messages), 1)
        self.assertEqual(messages[0].category, "wifi")
        self.assertTrue(messages[0].title.startswith("ATI → Quectel"))
        self.assertEqual(messages[0].fields["result"], "OK")
        self.assertEqual(session.messages.state.get("Device", "Wi-Fi/BLE module"), "Quectel FCM266D")

    def test_identical_exchanges_are_counted(self) -> None:
        lines = []
        for _ in range(4):
            lines += ["#exicom:[WorldNetworkCommTask Receive:  :  AT+QIDNSCFG?", "ERROR",
                      "#exicom:[WorldNetworkCommTask Receive data-length:  :  22"]
        _session, messages = decode(*lines, step_ms=200)
        self.assertEqual(len(messages), 1)
        self.assertEqual(messages[0].count, 4)
        self.assertEqual(messages[0].severity, "error")
        self.assertEqual(messages[0].fields["command meaning"], "DNS server configuration")

    def test_alternating_repeats_fold_into_their_own_rows(self) -> None:
        lines = []
        for _ in range(3):
            lines += ["WNCommTask: WiFi-PPP not connected, (re)starting reconnect",
                      "#exicom:[WorldNetworkCommTask Receive:  :  AT+QSTAAPINFO?", "ERROR",
                      "#exicom:[WorldNetworkCommTask Receive data-length:  :  24",
                      "#exicom:[WorldNetworkCommTask Receive:  :  AT+QIDNSCFG?", "ERROR",
                      "#exicom:[WorldNetworkCommTask Receive data-length:  :  22"]
        _session, messages = decode(*lines, step_ms=300)
        self.assertEqual([(m.title, m.count) for m in messages],
                         [("Wi-Fi: WiFi-PPP not connected, (re)starting reconnect", 3),
                          ("AT+QSTAAPINFO? → ERROR", 3), ("AT+QIDNSCFG? → ERROR", 3)])

    def test_events_are_never_folded(self) -> None:
        connected = "#exicom:[WebSocket: Connected to server,OK :o)"
        _session, messages = decode(connected, "#exicom:[WS: receive error 204 - reconnecting immediately]", connected)
        self.assertEqual([m.title for m in messages],
                         ["WebSocket connected", "WebSocket receive error 204 - reconnecting immediately",
                          "WebSocket connected"])

    def test_wifi_password_is_masked_and_flagged(self) -> None:
        _session, messages = decode(
            '#exicom:[WorldNetworkCommTask Receive:  :  AT+QSTAAPINFO="LAB","NotARealPass"',
            "#exicom:[WorldNetworkCommTask Receive data-length:  :  46",
            "#exicom:[WorldNetworkCommTask Receive:  :  ", "OK",
            "#exicom:[WorldNetworkCommTask Receive data-length:  :  6",
        )
        message = messages[0]
        shown = " ".join([message.title, *message.lines, *message.fields.values()])
        self.assertNotIn("NotARealPass", shown)
        self.assertIn('"LAB","******"', message.title)
        self.assertEqual(message.severity, "warning")
        self.assertTrue(any("password" in note for note in message.notes))

    def test_rdy_without_restart_command_is_a_module_restart(self) -> None:
        rdy = ["#exicom:[WorldNetworkCommTask Receive:  :  ", "RDY", "#exicom:[WorldNetworkCommTask Receive data-length:  :  7"]
        session, messages = decode(*rdy)
        self.assertEqual(messages[0].severity, "warning")
        self.assertIn("restarted by itself", messages[0].title)
        self.assertEqual(session.messages.state.get("Health", "Wi-Fi/BLE module restarts"), "1")

        _session, messages = decode("#exicom:[WorldNetworkCommTask Receive:  :  AT+QRST", "OK",
                                    "#exicom:[WorldNetworkCommTask Receive data-length:  :  6", *rdy)
        self.assertEqual(messages[-1].severity, "info")
        self.assertIn("after AT+QRST", messages[-1].title)


class ChargingTest(unittest.TestCase):
    def test_gun_state_changes(self) -> None:
        session, messages = decode("Gun 1 Parameter :  Gun State -> BOOTING", "Gun 1 Parameter :  Gun State -> BOOTING",
                                   "Gun 1 Parameter :  Gun State -> GUN_CONNECTED")
        self.assertEqual(titles(messages), ["Gun 1 state BOOTING", "Gun 1 state BOOTING (unchanged)",
                                            "Gun 1 state BOOTING → GUN_CONNECTED"])
        self.assertEqual(messages[1].severity, "debug")
        self.assertEqual(session.messages.state.get("Charging", "Gun 1 state"), "GUN_CONNECTED")

    def test_pilot_state_spellings_are_the_same_state(self) -> None:
        _session, messages = decode("Gun 1 Parameter :  Gun PWM State -> STATE_C1",
                                    "Gun 1 Parameter :  #exicom[Gun PWM State -> C1 State",
                                    "Gun 1 Parameter :  Gun PWM State -> STATE_F")
        self.assertIn("C1: vehicle ready", messages[0].title)
        self.assertIn("(unchanged)", messages[1].title)
        self.assertEqual(messages[2].severity, "error")

    def test_derate_is_an_event(self) -> None:
        _session, messages = decode("TRACK_DERATE : DERATE 32->30 A ntc=51.80 I_allowed=30.0")
        self.assertEqual(messages[0].category, "temperature")
        self.assertEqual(messages[0].severity, "warning")
        self.assertTrue(messages[0].event)


class BootAndNetworkTest(unittest.TestCase):
    def test_reset_cause_flags(self) -> None:
        _session, messages = decode("BOOT: reset cause RSR=0x00000000")
        self.assertIn("no reset flags", messages[0].title)
        session, messages = decode("BOOT: reset cause RSR=0x04000000")  # bit 26: IWDG
        self.assertEqual(messages[0].severity, "error")
        self.assertIn("watchdog", messages[0].title)
        self.assertEqual(session.decoder.stats.malformed, 0)  # not mistaken for a key=value block

    def test_modem_command_with_replies(self) -> None:
        session, messages = decode("Sending modem data :  :  AT+CPIN?", "+CPIN: READY", "GSM_Reply: :  READY",
                                   "Receiving modem data :  :  SIM PRESENT", "Sending modem data :  :  AT+CREG?",
                                   "+CREG: 0,1")
        self.assertEqual(len(messages), 2)
        self.assertEqual(messages[0].category, "cellular")
        self.assertIn("SIM PRESENT", messages[0].title)
        self.assertIn("registered (home)", messages[1].title)
        self.assertEqual(session.messages.state.get("Connectivity", "SIM"), "READY")

    def test_indented_details_join_the_previous_message(self) -> None:
        session, messages = decode("IPCP This-Layer-Up callback", "  Local IP Addr = 10.0.0.23", "  Primary DNS = 10.0.0.1")
        self.assertEqual(len(messages), 1)
        self.assertEqual(messages[0].fields["Local IP Addr"], "10.0.0.23")
        self.assertEqual(session.messages.state.get("Connectivity", "DNS"), "10.0.0.1")

    def test_private_key_is_hidden_and_flagged(self) -> None:
        _session, messages = decode("MQTT-CERT: ===== CLIENT-KEY (in use) BEGIN (1676 bytes) =====",
                                    "-----BEGIN PRIVATE KEY-----FAKEKEYFAKEKEYFAKEKEYFAKEKEYFAKEKEYFAKEKEY",
                                    "MQTT-CERT: ===== CLIENT-KEY (in use) END =====")
        self.assertEqual(len(messages), 1)
        self.assertEqual(messages[0].severity, "error")
        self.assertNotIn("FAKEKEY", " ".join(messages[0].lines))
        self.assertIn("[hidden]", " ".join(messages[0].lines))

    def test_full_ocpp_frame(self) -> None:
        session, messages = decode('WorldNetworkCommTask Send:  :  [2,"42","StatusNotification",'
                                   '{"connectorId":1,"errorCode":"NoError","status":"Preparing"}]')
        self.assertEqual(messages[0].title, "OCPP → StatusNotification · Preparing · NoError")
        self.assertEqual(session.messages.state.get("Charging", "OCPP status"), "Preparing")

    def test_cut_ocpp_frame_collects_its_fragments(self) -> None:
        session, messages = decode(
            'WorldNetworkCommTask Send:  :  [2,"1200#exicom:[WS-DIAG: OCPP resumed -> OCPP_READY (resync sent)]',
            'Code":"NoError"MQTT: Initializing client',
            ',"info":"GsmConnected","status":"Preparing","timestamp": "2026',
        )
        kinds = [m.kind for m in messages]
        self.assertEqual(kinds, ["ocpp", "ws_diag", "mqtt_other"])
        self.assertEqual(messages[0].fields["status"], "Preparing")
        self.assertEqual(session.messages.state.get("Charging", "OCPP"), "OCPP_READY")

    def test_reprinted_tail_is_a_fragment_not_a_warning(self) -> None:
        _session, messages = decode("#exicom:[WS-DIAG: OCPP resumed -> OCPP_READY (reconnect resync sent)]",
                                    "PP_READY (reconnect resync sent)]")
        self.assertEqual(messages[1].kind, "fragment")
        self.assertEqual(messages[1].severity, "debug")

    def test_replay_skips_session_notes(self) -> None:
        import tempfile
        from pathlib import Path
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "capture.log"
            path.write_text("08-11-2026 11:43:34.050 [--] - Logging started (COM12 · 115200 8N1)\n"
                            "08-11-2026 11:43:34.764 [RX] - BOOT: reset cause RSR=0x00000000\n", encoding="utf-8")
            chunks = read_log(path)
        self.assertEqual([c.data for c in chunks], [b"BOOT: reset cause RSR=0x00000000\n"])

    def test_at_line_is_not_joined_to_a_temperature_block(self) -> None:
        session, _messages = decode("TRACK_TEMP :  ntc=30.0 I_RPH=0.00 heat",
                                    "#exicom:[WorldNetworkCommTask Receive:  :  AT+QBLEADVPARAM=80,80")
        self.assertNotIn("QBLEADVPARAM", session.telemetry.blocks["TRACK_TEMP"].fields)


class SampleSessionTest(unittest.TestCase):
    def test_sample_session_decodes_without_unrecognised_lines(self) -> None:
        session = Session()
        seen: dict[int, Message] = {}
        for chunk in read_log(config.SAMPLE_SESSION_LOG):
            session.feed(chunk.data, chunk.at or T0)
            seen.update((m.seq, m) for m in session.take_messages())
        session.end_of_stream(T0)
        seen.update((m.seq, m) for m in session.take_messages())
        unexplained = [m.title for m in seen.values() if not m.removed and m.kind == "unknown"]
        self.assertEqual(unexplained, [])  # only marked fragments of cut lines may stay "other"
        decoder = session.messages
        state = decoder.state
        self.assertEqual(state.get("Device", "Software"), "35.32.9.65")
        self.assertEqual(state.get("Charging", "Gun 1 state"), "GUN_CONNECTED")
        self.assertEqual(state.get("Connectivity", "MQTT (RMS)"), "connected · auth OK")
        self.assertEqual(state.get("Connectivity", "Operator"), "demo-operator · LTE")
        self.assertGreater(decoder.severity_counts["error"], 0)  # AT+QIDNSCFG? ERROR, private key


if __name__ == "__main__":
    unittest.main()
