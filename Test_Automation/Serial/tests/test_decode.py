"""Decoder tests against the sample debug log (``python -m unittest`` from the Serial folder)."""
from __future__ import annotations

import unittest
from datetime import datetime, timedelta

from serial_dbg import config, params
from serial_dbg.capture import CaptureLog
from serial_dbg.decode.blocks import CALENDAR, HEAP, BlockDecoder, parse_pairs
from serial_dbg.decode.framer import Line, LineFramer
from serial_dbg.decode.replay import read_log
from serial_dbg.params import Source
from serial_dbg.session import Session

T0 = datetime(2026, 11, 2, 10, 53, 11)


def replay_sample() -> Session:
    session = Session()
    for chunk in read_log(config.SAMPLE_LOG):
        session.feed(chunk.data, chunk.at or T0)
    session.end_of_stream(T0)
    return session


class SampleLogTest(unittest.TestCase):
    def setUp(self) -> None:
        self.session = replay_sample()
        self.t = self.session.telemetry

    def value(self, block: str, key: str) -> float | None:
        f = self.t.field(block, key)
        return f.number if f else None

    def test_track_temp_is_joined_across_the_heap_block(self) -> None:
        block = self.t.blocks["TRACK_TEMP"]
        self.assertEqual(block.issues, [])
        self.assertEqual(self.value("TRACK_TEMP", "heat"), 4.5)
        self.assertEqual(self.value("TRACK_TEMP", "Ttrk"), 46.5)
        self.assertEqual(self.value("TRACK_TEMP", "Ttrk_f"), 47.0)
        self.assertEqual(self.value("TRACK_TEMP", "ntc"), 35.4)
        self.assertEqual(self.value("TRACK_TEMP", "slp"), -0.036)
        self.assertEqual(self.value("TRACK_TEMP", "I"), 10.6)
        self.assertEqual(self.session.decoder.stats.continuations, 1)

    def test_heap(self) -> None:
        heap = self.t.blocks[HEAP]
        self.assertTrue(heap.complete)
        self.assertEqual(self.value(HEAP, "total"), 268288)
        self.assertEqual(self.value(HEAP, "used"), 155272)
        self.assertEqual(self.value(HEAP, "free"), 113016)
        self.assertEqual(self.value(HEAP, "min_ever_free"), 104384)

    def test_estimators(self) -> None:
        self.assertEqual(self.value("AMBIENT_EST", "Tamb"), 25.0)
        self.assertEqual(self.t.field("AMBIENT_EST", "B").raw, "0.00(v0 x0)")
        self.assertEqual(self.value("AMBIENT_EST", "B"), 0.0)
        self.assertEqual(self.value("AMBIENT_EST", "dflt"), 1)
        self.assertEqual(self.value("LOCAL_TRACK_EST", "Ttrk_est"), 60.12)
        self.assertEqual(self.value("LOCAL_TRACK_EST", "risecal"), 1)
        self.assertEqual(self.value("LOCAL_TRACK_EST", "ambsus"), 0)
        self.assertTrue(self.t.blocks["AMBIENT_EST"].complete)
        self.assertTrue(self.t.blocks["LOCAL_TRACK_EST"].complete)

    def test_calendar(self) -> None:
        cal = self.t.blocks[CALENDAR]
        self.assertEqual(cal.device_time, datetime(2026, 11, 2, 10, 53, 45, 230000))

    def test_nothing_unknown_or_malformed(self) -> None:
        stats = self.session.decoder.stats
        self.assertEqual((stats.unknown, stats.malformed), (0, 0))

    def test_history_has_one_point_per_block(self) -> None:
        self.assertEqual(len(self.t.series("TRACK_TEMP", "ntc")), 1)
        self.assertEqual(len(self.t.series("TRACK_TEMP", "Ttrk")), 1)


class NewTrackTempFormatTest(unittest.TestCase):
    """Newer firmware: current as I_RPH plus Rated; Ttrk=xx.xx when not available."""

    def setUp(self) -> None:
        self.session = Session()
        self.session.feed(b"TRACK_TEMP : ntc=34.93 I_RPH=31.00 Rated=32.0 Ttrk=xx.xx Ttrk_f=84.03\r\n", T0)
        self.t = self.session.telemetry

    def test_fields(self) -> None:
        block = self.t.blocks["TRACK_TEMP"]
        self.assertTrue(block.complete)
        self.assertEqual(self.t.field("TRACK_TEMP", "I_RPH").number, 31.0)
        self.assertEqual(self.t.field("TRACK_TEMP", "Rated").number, 32.0)
        self.assertEqual(self.t.field("TRACK_TEMP", "Ttrk_f").number, 84.03)

    def test_placeholder_is_unavailable_not_malformed(self) -> None:
        ttrk = self.t.field("TRACK_TEMP", "Ttrk")
        self.assertTrue(ttrk.unavailable)
        self.assertIsNone(ttrk.number)
        self.assertEqual(len(self.t.series("TRACK_TEMP", "Ttrk")), 0)  # no bogus trend point
        self.assertEqual(self.session.decoder.stats.malformed, 0)

    def test_dashboard_current_reads_i_rph(self) -> None:
        from serial_dbg import params
        from serial_dbg.ui.dashboard import format_value, resolve

        f, source, _ = resolve(self.t, params.CURRENT.sources)
        self.assertEqual((source.key, f.number), ("I_RPH", 31.0))
        [ttrk_param] = [p for p in params.TEMPERATURES if p.label == "Ttrk"]
        ttrk, _, _ = resolve(self.t, ttrk_param.sources)
        self.assertEqual(format_value(ttrk, 2), "n/a")


class TrackDerateTest(unittest.TestCase):
    """TRACK_DERATE events (lines from the firmware, also at the end of the sample log)."""

    def setUp(self) -> None:
        self.session = replay_sample()
        self.t = self.session.telemetry

    def test_both_events_are_kept(self) -> None:
        self.assertEqual([e.fields["event"].raw for e in self.t.events], ["DERATE", "RECOVERY"])
        self.assertEqual(self.t.event_total, 2)

    def test_event_step_and_values(self) -> None:
        derate, recovery = self.t.events
        self.assertEqual((derate.number("from"), derate.number("to"), derate.fields["step_unit"].raw), (30, 29, "A"))
        self.assertEqual(derate.number("I_allowed"), 29.9)
        self.assertEqual((recovery.number("from"), recovery.number("to")), (29, 30))
        self.assertEqual(recovery.number("I_allowed"), 30.6)
        self.assertEqual(recovery.number("track"), 94.0)
        self.assertTrue(derate.complete and recovery.complete)

    def test_band_range(self) -> None:
        band = self.t.field("TRACK_DERATE", "band")
        self.assertEqual(band.raw, "95.0..100.0")
        self.assertEqual(self.t.field("TRACK_DERATE", "band_min").number, 95.0)
        self.assertEqual(self.t.field("TRACK_DERATE", "band_max").number, 100.0)

    def test_trend_history_per_event(self) -> None:
        self.assertEqual([p.value for p in self.t.series("TRACK_DERATE", "I_allowed")], [29.9, 30.6])


class IAllowedTest(unittest.TestCase):
    """I_allowed is shown as the firmware sends it, nothing is calculated."""

    def test_sources(self) -> None:
        self.assertEqual(params.I_ALLOWED.sources,
                         (Source("TRACK_TEMP", "I_allowed"), Source("TRACK_DERATE", "I_allowed")))
        self.assertIn(params.I_ALLOWED, params.ELECTRICAL)

    def test_track_temp_value_is_kept_as_sent(self) -> None:
        session = Session()
        session.feed(b"TRACK_TEMP : ntc=34.93 I_RPH=31.00 Rated=32.0 I_allowed=30.4\r\n", T0)
        t = session.telemetry
        self.assertEqual(t.field("TRACK_TEMP", "I_allowed").raw, "30.4")
        self.assertEqual([p.value for p in t.series("TRACK_TEMP", "I_allowed")], [30.4])
        self.assertEqual(set(t.blocks), {"TRACK_TEMP"})  # no calculated block alongside it

    def test_derate_line_alone_gives_ntc_and_i_allowed(self) -> None:  # no TRACK_TEMP received yet
        session = Session()
        session.feed(b"TRACK_DERATE :  DERATE 32->30 A ntc=46.08 I_RPH=0.00 Rated=32.0 track=52.6 pred=97.9 "
                     b"band=90.0..95.0 I_allowed=31.0\r\n", T0)
        t = session.telemetry
        self.assertEqual([p.value for p in t.series("TRACK_DERATE", "ntc")], [46.08])
        self.assertIn(Source("TRACK_DERATE", "ntc"), params.NTC.sources)
        self.assertEqual(t.field("TRACK_DERATE", "I_allowed").raw, "31.0")


class NtcSlopeTest(unittest.TestCase):
    LINE = b"NTC_SLOPE : ntc=45.20 d30=0.400 s5=0.320 s20=0.150 n=40 lead5=1.60 lead20=0.75 Ttrk=78.40\r\n"

    def setUp(self) -> None:
        self.session = Session()
        self.session.feed(self.LINE, T0)
        self.t = self.session.telemetry

    def test_every_field_is_decoded(self) -> None:
        block = self.t.blocks["NTC_SLOPE"]
        self.assertTrue(block.complete)
        expected = {"ntc": 45.2, "d30": 0.4, "s5": 0.32, "s20": 0.15, "n": 40, "lead5": 1.6, "lead20": 0.75,
                    "Ttrk": 78.4}
        self.assertEqual({k: block.number(k) for k in expected}, expected)

    def test_every_dashboard_field_has_a_trend(self) -> None:
        for param, _meaning in params.SLOPE_FIELDS:
            self.assertEqual(len(self.t.series(param.primary.block, param.primary.key)), 1, param.label)

    def test_slope_units_match_the_lead(self) -> None:  # lead (°C) = trial TAU_N (5 min) * slope (°C/min)
        block = self.t.blocks["NTC_SLOPE"]
        self.assertAlmostEqual(block.number("lead5"), 5 * block.number("s5"))
        self.assertAlmostEqual(block.number("lead20"), 5 * block.number("s20"))

    def test_ntc_and_ttrk_fall_back_to_it(self) -> None:
        self.assertIn(Source("NTC_SLOPE", "ntc"), params.NTC.sources)
        self.assertIn(Source("NTC_SLOPE", "Ttrk"), params.TEMPERATURES[1].sources)


class RobustnessTest(unittest.TestCase):
    def test_chunks_split_anywhere(self) -> None:
        data = b"TRACK_TEMP :  ntc=35.4 Tavg=35.4\r\nAMBIENT_EST :  Tamb=25.00 valid=0\n"
        for size in (1, 3, 7):
            framer = LineFramer(4096)
            lines: list[Line] = []
            for i in range(0, len(data), size):
                lines += framer.feed(data[i:i + size], T0)
            self.assertEqual([line.text for line in lines],
                             ["TRACK_TEMP :  ntc=35.4 Tavg=35.4", "AMBIENT_EST :  Tamb=25.00 valid=0"])

    def test_malformed_values_are_flagged_not_fatal(self) -> None:
        fields, issues = parse_pairs("ntc=35.4 Tavg= slp=abc garbage")
        self.assertEqual(fields["ntc"].number, 35.4)
        self.assertIsNone(fields["slp"].number)
        self.assertEqual(fields["slp"].raw, "abc")
        self.assertTrue(any("Tavg" in issue for issue in issues))
        self.assertTrue(any("garbage" in issue for issue in issues))

    def test_cut_line_without_continuation_stays_partial(self) -> None:
        decoder = BlockDecoder(2.0)
        [block] = decoder.feed(Line("TRACK_TEMP :  ntc=35.4 heat", T0))
        self.assertFalse(block.complete)
        late = Line("=4.5 Ttrk=46.5", T0 + timedelta(seconds=5))  # outside the window
        self.assertEqual(decoder.feed(late), [])
        self.assertEqual(decoder.stats.unknown, 1)

    def test_heap_cut_short_by_another_block(self) -> None:
        decoder = BlockDecoder(2.0)
        decoder.feed(Line("[RTOS HEAP]", T0))
        [heap] = decoder.feed(Line("  Total Heap : 268288 bytes (262 KB)", T0))
        decoder.feed(Line("AMBIENT_EST :  Tamb=25.00", T0))
        self.assertIn("incomplete", heap.issues[0])

    def test_garbage_bytes_and_overlong_lines(self) -> None:
        framer = LineFramer(16)
        lines = framer.feed(b"\x00\xffAB\n" + b"x" * 20 + b"\n", T0)
        self.assertEqual(lines[0].text, "<00><FF>AB")
        self.assertFalse(lines[1].complete)

    def test_unterminated_rest_on_disconnect(self) -> None:
        framer = LineFramer(4096)
        framer.feed(b"TRACK_TEMP :  ntc=3", T0)
        rest = framer.flush(T0)
        self.assertIsNotNone(rest)
        self.assertFalse(rest.complete)


class CaptureRoundTripTest(unittest.TestCase):
    def test_capture_replays_to_the_same_values(self) -> None:
        import tempfile
        from pathlib import Path

        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "session.log"
            session = Session()
            session.capture.start(path)
            for chunk in read_log(config.SAMPLE_LOG):
                session.feed(chunk.data, T0)
            session.capture.stop()
            self.assertTrue(path.with_suffix(".raw").read_bytes().startswith(b"TRACK_TEMP :"))

            again = Session()
            for chunk in read_log(path):
                again.feed(chunk.data, chunk.at or T0)
            self.assertEqual(again.telemetry.field("TRACK_TEMP", "Ttrk_f").number, 47.0)
            self.assertEqual(again.telemetry.field("RTOS_HEAP", "free").number, 113016)
            self.assertIsInstance(session.capture, CaptureLog)


if __name__ == "__main__":
    unittest.main()
