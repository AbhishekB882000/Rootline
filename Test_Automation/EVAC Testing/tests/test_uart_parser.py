"""UART parser, against the sample boot log from EVAC_Charger_Info_Sheet.xlsx."""
from __future__ import annotations

import random
import re
import sys
import unittest
from pathlib import Path

APP = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(APP))

from evac.clock import Clock  # noqa: E402
from evac.uart_parser import UartParser  # noqa: E402

FIXTURE = APP / "tests" / "fixtures" / "sample_uart_boot.log"


def replay() -> UartParser:
    p = UartParser()
    p.feed_replay(FIXTURE.read_text(encoding="utf-8"))
    return p


class SampleLog(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.p = replay()
        cls.texts = [ln.text for ln in cls.p.lines]

    def test_split_by_capture_tool_rejoined(self) -> None:
        self.assertIn("NAND File Initialization :  Session Log File OK", self.texts)
        self.assertIn("Module Initialization :  Reading All EEPROM Values", self.texts)
        self.assertIn("NAND File Initialization :  MQTT certs active this boot ... reboot-loop guard armed", self.texts)

    def test_interleaved_tasks_separated(self) -> None:
        self.assertIn("LFS geometry: page=2048 block=131072 count=512 (64 MB)", self.texts)
        self.assertIn("MQTT: Task started", self.texts)
        self.assertIn("MQTT: RMS boot state from EEPROM: ENABLED", self.texts)
        self.assertFalse(any(t.startswith("QTT:") for t in self.texts))

    def test_prefixes_stripped(self) -> None:
        self.assertFalse(any("#exicom" in t for t in self.texts))
        self.assertIn("Gun 1 Parameter :  Gun PWM State -> C1 State", self.texts)

    def test_no_markers_or_timestamps_left(self) -> None:
        self.assertFalse(any("<CR>" in t or "<LF>" in t or "[RX]" in t for t in self.texts))

    def test_state_extracted(self) -> None:
        s = self.p.state
        self.assertEqual(s["bl_version"], "35.42.2.1")
        self.assertEqual(s["sw_version"], "35.39.4.9")
        self.assertEqual(s["reset_cause"], "0x00000000")
        self.assertEqual(s["eeprom_count"], 93)
        self.assertEqual(s["relay_count"], 180)
        self.assertEqual(s["wlmac"], "3c:1a:cc:26:06:1d")
        self.assertEqual(s["wifi_fw"], "FC41DAAR03A06.bin_202302071736")
        self.assertEqual(s["gun_state"], "GUN_CONNECTED")
        self.assertEqual(s["gun_pwm_state"], "C")
        self.assertAlmostEqual(s["track_temp"]["ntc"], 35.29)
        self.assertAlmostEqual(s["track_temp"]["I_allowed"], 33.68)
        self.assertTrue(s.get("modem_present"))
        self.assertEqual(len(self.p.boots), 1)

    def test_catalogue_patterns(self) -> None:
        """The regexes the catalogue's PWR / PCB / PROT tests use find their values."""
        cases = {r"Starting Bootloader Ver: (\S+)": "35.42.2.1", r"CURRENT SOFTWARE VERSION: (\S+)": "35.39.4.9",
                 r"Compiled: (.+)": "Nov 19 2026 15:33:47", r"reset cause RSR=(0x[0-9A-Fa-f]+)": "0x00000000",
                 r"EEPROM_WRITE_COUNT:\s+(\d+)": "93", r"Relay Switching Count:\s+(\d+)": "180",
                 r"WiFi/BLE Module Firmware Version :\s+(\S+)": "FC41DAAR03A06.bin_202302071736",
                 r"Active RCMU Trip Time.*?:-\s*(\d+)": "400", r"\+QWLMAC:(\S+)": "3c:1a:cc:26:06:1d",
                 r"\+QBLEADDR:(\S+)": "3c:1a:cc:25:de:ef", r"ntc=([\d.]+)": "35.29"}
        for rx, want in cases.items():
            hit = self.p.search(rx)
            self.assertIsNotNone(hit, rx)
            self.assertEqual(hit[0].group(1), want, rx)
        for text in ("MODEM PRESENT", "Initializing DP83825", "Initializing RFID USART", "Initializing EM1 USART",
                     r"\+CPIN: READY", r"Entering Task\s+:\s+Main_App"):
            self.assertIsNotNone(self.p.search(text), text)

    def test_module_init_lines_have_no_errors(self) -> None:
        lines = [m.group(0) for m, _ in self.p.find_all(r"(Module Initialization|NAND File Initialization).*")]
        self.assertGreaterEqual(len(lines), 20)
        self.assertFalse([x for x in lines if re.search("fail|error|not ok", x, re.I)])


class LiveFeed(unittest.TestCase):
    def test_random_chunks_same_as_whole(self) -> None:
        """Bytes arriving in arbitrary pieces give the same lines as one feed."""
        text = "\r\n".join(["#exicom:[NAND File Initialization :  Alarm Log File OK",
                            "SOFTWARE DETAILS:  :  CURRENT SOFTWARE VERSION: 35.39.4.9",
                            "Gun 1 Parameter :  #exicom[Gun PWM State -> C1 State",
                            "TRACK_TEMP :  ntc=40.10 I_RPH=16.00 Rated=32.0 Ttrk=50 Ttrk_f=50 I_allowed=32.00"]) + "\r\n"
        whole = UartParser()
        whole.feed(text.encode())
        rng = random.Random(3)
        for _ in range(5):
            p = UartParser()
            i = 0
            raw = text.encode()
            while i < len(raw):
                n = rng.randint(1, 9)
                p.feed(raw[i:i + n])
                i += n
            self.assertEqual([ln.text for ln in p.lines], [ln.text for ln in whole.lines])
        self.assertEqual(whole.state["sw_version"], "35.39.4.9")
        self.assertAlmostEqual(whole.state["track_temp"]["I_RPH"], 16.0)

    def test_split_across_two_lines_found_by_search(self) -> None:
        p = UartParser(patterns={"patterns": {}})
        p.feed("CURRENT SOFTWARE VER\nSION: 35.1.2.3\n")
        hit = p.search(r"CURRENT SOFTWARE VERSION: (\S+)")
        self.assertIsNotNone(hit)
        self.assertEqual(hit[0].group(1), "35.1.2.3")

    def test_partial_line_flush(self) -> None:
        p = UartParser()
        p.feed(b"EEPROM_WRITE_COUNT: 12")
        self.assertEqual(len(p.lines), 0)
        p.flush()
        self.assertEqual(p.state["eeprom_count"], 12)

    def test_bad_bytes_never_raise(self) -> None:
        p = UartParser()
        p.feed(bytes(range(256)) * 4)
        p.feed("\x00\x00\n\n\n")
        p.flush()

    def test_wait_for_with_clock(self) -> None:
        import threading
        clock = Clock(100.0)
        p = UartParser(clock)
        threading.Timer(0.02, lambda: p.feed("Entering Task  :  Main_App\n")).start()
        hit = p.wait_for(r"Entering Task\s+:\s+Main_App", p.mark, 30)
        self.assertIsNotNone(hit)
        self.assertIsNone(p.wait_for("never", p.mark, 0.5))


if __name__ == "__main__":
    unittest.main()
