"""Session report recorder tests (``python -m unittest`` from the Serial folder)."""
from __future__ import annotations

import unittest
from datetime import datetime, timedelta
from pathlib import Path

from serial_dbg import config, params
from serial_dbg.decode.replay import read_log
from serial_dbg.report.pdf import report_path_for
from serial_dbg.report.recorder import SessionRecorder, duration_text
from serial_dbg.session import Session

T0 = datetime(2026, 11, 3, 10, 0, 0)


def recorded_session() -> tuple[Session, SessionRecorder]:
    session = Session()
    session.recorder = SessionRecorder(Path("captures/run.log"), T0, "COM12 · 115200 8N1", session.decoder.stats)
    return session, session.recorder


def feed(session: Session, at: datetime, text: str) -> None:
    session.feed((text + "\r\n").encode(), at)


class SampleLogReportTest(unittest.TestCase):
    def setUp(self) -> None:
        session, recorder = recorded_session()
        for chunk in read_log(config.SAMPLE_LOG):
            session.feed(chunk.data, chunk.at or T0)
        session.end_of_stream(T0)
        self.report = recorder.finish(T0 + timedelta(minutes=1), session.decoder.stats, 853)

    def test_cut_track_temp_counts_once(self) -> None:
        counts = {b.name: b.count for b in self.report.blocks}
        self.assertEqual(counts["TRACK_TEMP"], 1)  # joined back across the heap block, not two blocks
        ntc = next(m for m in self.report.measures if m.param is params.NTC)
        self.assertEqual(ntc.count, 1)
        self.assertEqual(ntc.last[1], 35.4)

    def test_derate_events_are_listed(self) -> None:
        self.assertEqual([row.event for row in self.report.derates], ["DERATE", "RECOVERY"])
        self.assertEqual(self.report.derates[0].step, "30 → 29 A")
        self.assertEqual(self.report.derates[0].values["band"], "95.0..100.0")
        tones = [e.tone for e in self.report.events if "TRACK_DERATE DERATE" in e.text or "RECOVERY 29" in e.text]
        self.assertEqual(tones, ["warning", "success"])

    def test_clean_capture_is_complete(self) -> None:
        self.assertEqual(self.report.result, ("COMPLETE", "success"))
        self.assertEqual(self.report.issues, [])


class InterruptionTest(unittest.TestCase):
    def test_link_loss_gap_and_malformed_are_issues(self) -> None:
        session, recorder = recorded_session()
        feed(session, T0, "TRACK_TEMP : ntc=34.93 I_RPH=31.00 Rated=32.0 Ttrk=xx.xx Ttrk_f=84.03")
        recorder.note("Device lost: COM12 disappeared", T0 + timedelta(seconds=5), "danger")
        feed(session, T0 + timedelta(seconds=40), "TRACK_TEMP : ntc=35.10 I_RPH=31.00 Rated=32.0 Ttrk=xx.xx Ttrk_f=84.50")
        feed(session, T0 + timedelta(seconds=41), "TRACK_TEMP : ntc=35.2 I_RPH=")
        report = recorder.finish(T0 + timedelta(seconds=45), session.decoder.stats, 200)
        self.assertEqual((report.interruptions, report.gaps, report.stats.malformed), (1, 1, 1))
        self.assertEqual(report.result, ("COMPLETE WITH ISSUES", "warning"))
        self.assertTrue(any("resumed after 40 s" in e.text for e in report.events))
        ttrk = next(m for m in report.measures if m.param.label == "Ttrk")
        self.assertEqual(ttrk.count, 0)  # xx.xx is "not available", never a sample

    def test_no_data(self) -> None:
        session, recorder = recorded_session()
        report = recorder.finish(T0 + timedelta(seconds=5), session.decoder.stats, 0)
        self.assertEqual(report.result, ("NO DATA", "warning"))


class IAllowedReportTest(unittest.TestCase):
    def measure(self, *lines: str):
        session, recorder = recorded_session()
        for offset, line in enumerate(lines):
            feed(session, T0 + timedelta(seconds=offset), line)
        session.end_of_stream(T0 + timedelta(seconds=len(lines)))
        report = recorder.finish(T0 + timedelta(seconds=len(lines)), session.decoder.stats, 100)
        return next(m for m in report.measures if m.param is params.I_ALLOWED)

    def test_from_track_temp(self) -> None:
        measure = self.measure("TRACK_TEMP : ntc=34.93 I_RPH=31.00 I_allowed=30.4",
                               "TRACK_TEMP : ntc=35.10 I_RPH=31.00 I_allowed=30.1")
        self.assertEqual((measure.count, measure.last[1]), (2, 30.1))

    def test_falls_back_when_track_temp_does_not_send_it(self) -> None:
        measure = self.measure("TRACK_TEMP : ntc=34.93 I_RPH=31.00",
                               "TRACK_DERATE : DERATE 32->30 A ntc=46.08 I_RPH=0.00 Rated=32.0 I_allowed=31.0")
        self.assertEqual((measure.count, measure.last[1]), (1, 31.0))


class NtcSlopeReportTest(unittest.TestCase):
    def test_slopes_are_measured_and_ttrk_skips_the_no_value_source(self) -> None:
        session, recorder = recorded_session()
        feed(session, T0, "TRACK_TEMP : ntc=34.93 I_RPH=31.00 Rated=32.0 Ttrk=xx.xx Ttrk_f=84.03")
        feed(session, T0 + timedelta(seconds=1), "NTC_SLOPE : ntc=45.20 d30=0.400 s5=0.320 s20=0.150 n=40 "
                                                 "lead5=1.60 lead20=0.75 Ttrk=78.40")
        session.end_of_stream(T0 + timedelta(seconds=2))
        report = recorder.finish(T0 + timedelta(seconds=2), session.decoder.stats, 100)
        last = {m.param.label: m.last[1] for m in report.measures if m.last}
        self.assertEqual((last["s5"], last["s20"], last["d30"], last["n"]), (0.32, 0.15, 0.4, 40))
        self.assertEqual(last["Ttrk"], 78.4)  # TRACK_TEMP sent xx.xx, so NTC_SLOPE supplies it


class HelpersTest(unittest.TestCase):
    def test_duration_text(self) -> None:
        self.assertEqual(duration_text(22208), "6h 10m 8s")
        self.assertEqual(duration_text(65), "1m 5s")
        self.assertEqual(duration_text(42), "42 s")

    def test_report_path(self) -> None:
        self.assertEqual(report_path_for(Path("c/serial_1.log")).name, "serial_1_report.pdf")


if __name__ == "__main__":
    unittest.main()
