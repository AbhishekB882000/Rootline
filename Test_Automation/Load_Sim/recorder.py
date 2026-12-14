"""Free data recording: every live value the app can see, to CSV, at a fixed
interval -- with or without a test running. For measuring raw values by hand.

File: recording_NNN.csv in the Rootline session folder (parts of 500,000 rows; a second
recording in the same session is recording_2_NNN.csv).
Per row: wall-clock date + time, elapsed seconds; the module (link, DC V/A, port V, AC
lines, frequency, AC power, temperature, limit, cut-off, on/off, reported mode, alarms);
while the AC test runs, its loop / point / set-point; while the automatic load runs, the
charger's rated current (and which command it came from), AC voltages and measured AC currents, and the
DC current calculated, set and confirmed. A value the
app hasn't got yet is left empty.
"""
from __future__ import annotations

import logging
import datetime as _dt
import threading
import time
from pathlib import Path
from typing import Any, Dict, List, Optional

from rootline_common import timeutil

from datafiles import RotatingCsv, unique_stem

log = logging.getLogger(__name__)

SMR_FIELDS = ["connected", "answering", "no_ack", "dc_v", "dc_a", "dc_w", "port_v", "ac_ab_v", "ac_bc_v",
              "ac_ca_v", "ac_hz", "ac_w", "temp_c", "limit_set", "sys_limit_sent", "cutoff_v", "vout_set", "reg1108",
              "on", "mode", "alarms"]
TEST_FIELDS = ["state", "loop", "point", "set_v", "set_a"]
AUTO_FIELDS = ["state", "rated_a", "ac_v_r", "ac_v_y", "ac_v_b", "ac_i_r", "ac_i_y", "ac_i_b", "rated_cmd",
               "ac_power_w", "dc_current_a", "setpoint_a", "confirmed_a"]


class DataRecorder:
    def __init__(self, sim: Any, interval_s: float, folder: Path,
                 started: Optional[_dt.datetime] = None) -> None:
        """``folder``: the session folder. ``started``: the session's start time when the recording
        started the session [A3-004]; otherwise the clock is read once, here."""
        self.sim, self.interval_s = sim, interval_s
        self.t0 = time.monotonic()
        self.started = timeutil.iso(started or timeutil.now())
        self.samples = 0
        self.error = ""
        self.pdf_path = self.pdf_error = ""
        self._stop = threading.Event()
        header = (["date", "time", "elapsed_s"] + [f"load_sim_{f}" for f in SMR_FIELDS]
                  + [f"test_{f}" for f in TEST_FIELDS] + [f"auto_{f}" for f in AUTO_FIELDS])
        self.csv = RotatingCsv(folder, unique_stem(folder, "recording"), header)
        self._thread = threading.Thread(target=self._run, name="recorder", daemon=True)
        self._thread.start()

    @property
    def active(self) -> bool:
        return self._thread.is_alive()

    def stop(self) -> None:
        self._stop.set()
        self._thread.join(timeout=5)
        self.csv.close()
        if self.pdf_path or self.pdf_error:
            return                            # already written (stop called twice)
        try:                                  # the session PDF next to the CSV; never raises
            import pdf_report
            self.pdf_path, self.pdf_error = pdf_report.recording_report(self)
        except Exception as exc:
            self.pdf_error = f"PDF summary failed: {exc}"
        try:
            self.sim.bus._note("Recording: " + (f"PDF summary: {self.pdf_path}" if self.pdf_path else self.pdf_error), "SYS")
        except Exception:
            log.debug("the note is only for the screen log; the PDF result is in snapshot()", exc_info=True)  # reviewed

    def _run(self) -> None:
        nxt = time.monotonic()
        while not self._stop.is_set():
            try:
                self.csv.write(self._row())
                self.samples += 1
                self.error = ""
            except Exception as exc:          # one bad sample must not end a 48 h recording
                self.error = f"sample failed: {exc}"
            nxt += self.interval_s
            if nxt < time.monotonic():        # fell behind (PC busy): skip, don't burst
                nxt = time.monotonic() + self.interval_s
            self._stop.wait(max(0.0, nxt - time.monotonic()))

    def _row(self) -> List[Any]:
        sim = self.sim
        now = timeutil.now()                  # one clock read per row: date and time always agree
        row: List[Any] = [now.strftime("%Y-%m-%d"), now.strftime("%H:%M:%S.%f")[:-3],
                          round(time.monotonic() - self.t0, 2)]
        snap = sim.bus.snapshot()
        v: Dict[str, Any] = snap["values"]
        row += [int(snap["connected"]), int(snap["answering"]), int(bool(snap.get("no_ack"))),
                v.get("dc_v", ""), v.get("dc_a", ""), v.get("dc_w", ""), v.get("port_v", ""),
                v.get("ac_ab_v", ""), v.get("ac_bc_v", ""), v.get("ac_ca_v", ""), v.get("ac_hz", ""),
                v.get("ac_w", ""), v.get("temp_c", ""), v.get("limit_set", ""), v.get("sys_limit_sent", ""),
                v.get("cutoff_v", ""), v.get("vout_set", ""), v.get("i_limit", ""),
                int(bool(snap["commanded_on"])), snap["mode_reported"],
                "; ".join(f["label"] for f in snap["flags"])]
        t = sim.test.snapshot() if sim.test is not None and sim.test.active else None
        row += [t[k] if t else "" for k in ("state", "loop", "point", "set_v", "set_a")]
        a = sim.auto.snapshot() if sim.auto is not None and sim.auto.active else None
        last = a["last"] if a else {}
        volts = list(last.get("volts") or []) + [""] * 3
        amps = list(last.get("ac_currents") or []) + [""] * 3
        row += [a["state"] if a else "", last.get("rated_a", ""), volts[0], volts[1], volts[2],
                amps[0], amps[1], amps[2], last.get("rated_cmd", ""),
                last.get("ac_power_w", ""), last.get("dc_current_a", ""), last.get("setpoint_a", ""),
                last.get("confirmed_a", "")]
        return row

    def snapshot(self) -> Dict[str, Any]:
        return {"active": self.active, "interval_s": self.interval_s, "started": self.started,
                "samples": self.samples, "rows": self.csv.total_rows, "skipped": self.csv.skipped_rows,
                "low_disk": self.csv.low_disk, "file": self.csv.path, "parts": len(self.csv.paths),
                "elapsed_s": round(time.monotonic() - self.t0), "error": self.error,
                "pdf": self.pdf_path, "pdf_error": self.pdf_error,
                "write_errors": self.csv.write_errors, "last_error": self.csv.last_error}
