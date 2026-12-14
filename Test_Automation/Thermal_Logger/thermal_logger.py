"""
Live logger for a Yokogawa MW100 data acquisition unit (Lite Monitor).

Polls the same endpoint the Lite Monitor page uses (/gene.cgi FF11 command),
decodes the values and appends them to the session CSV in real time, one flushed
line per sample. The Excel workbook is built once from the CSV when logging stops.

Usage:
    python thermal_logger.py                       # asks for IP / group / interval (Enter keeps the last values)
    python thermal_logger.py --interval 5          # sample every 5 s, no questions
    python thermal_logger.py --ip 192.168.1.100 --group 1

Stop with Ctrl+C. Files go to the Rootline data folder:
    {dataRoot}\\THERMAL\\{YYYY-MM}\\THERMAL_MW100-<ip>_<start>_UTC+HHMM\\<same>.csv / .xlsx
"""

import argparse
import csv
import os
import re
import sys
import time
from datetime import datetime
from decimal import Decimal
from pathlib import Path

import requests
from openpyxl import Workbook
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter

from rootline_common import applog, config, lifecycle, migrate, runinfo, timeutil, ui
from rootline_common.datafile import SessionFile
from rootline_common.errors import ConfigError, DataRootNotSet, DataRootUnavailable
from rootline_common.session import Session

CODE = "THERMAL"
APP_DIR = Path(__file__).resolve().parent
OLD_SETTINGS_FILE = APP_DIR / "thermal_logger_settings.json"   # before Rootline 1.0; migrated once
DEFAULTS = {"ip": "192.168.1.100", "group": 1, "interval": 1.0}

ALARM_TYPES =["", "H", "L", "dH", "dL", "rH", "rL", "tH", "tL"]
_4BIT = "0123456789+-   E"


# ---------------------------------------------------------------- decoding
def recompress_str(s: str) -> str:
    """Port of recompressStr() from the MW100 lt_util.js."""
    if len(s) % 2:
        return ""
    codes = [ord(c) - 33 for c in s]
    out = []
    for j in range(0, len(codes), 2):
        a, b = codes[j], codes[j + 1]
        for n in (a >> 2, ((a & 0x03) << 2) | ((b & 0x30) >> 4), b & 0x0F):
            out.append(_4BIT[n] if 0 <= n <= 15 else "0")
    return "".join(out)


def recompress_alarm(s: str) -> list:
    """Returns the active alarm types (e.g. ['H']) for alarm levels 1-4."""
    active = []
    if len(s) != 4:
        return active
    for level, c in enumerate(s, start=1):
        bits = ord(c) - 33
        status = bits >> 4
        info = bits & 0x0F
        if status & 0x01 and 0 < info < 9:
            active.append(f"{ALARM_TYPES[info]}{level}")
    return active


def decode_value(raw12: str):
    digits, dp = raw12[:9], raw12[9:12]
    if digits == "+" * 9:
        return "+Over"
    if digits == "-" * 9:
        return "-Over"
    if digits == "E" * 9:
        return "Error"
    try:
        return float(Decimal(int(digits)).scaleb(int(dp)))
    except ValueError:
        return None


def parse_ff11(text: str):
    """Returns (status, {channel: (value, [alarms])})."""
    if not text or text[:2] in ("E1", "EA"):
        return None, {}
    parts = text.strip().split(" ;")
    status = parts[1] if len(parts) > 1 else ""
    data = {}
    for p in parts[2:]:
        if len(p) < 14:
            continue
        ch = recompress_str(p[0:2])
        data[ch] = (decode_value(recompress_str(p[6:14])), recompress_alarm(p[2:6]))
    return status, data


# ---------------------------------------------------------------- device I/O
class MW100:
    def __init__(self, ip: str, group: int, timeout: float = 5.0):
        self.base = f"http://{ip}"
        self.group = group
        self.timeout = timeout
        self.session = requests.Session()
        self.channels, self.meas_groups = self._read_group_config()
        self.info = self._read_channel_info()

    def _cmd(self, msg: str, opt: str) -> str:
        # Built by hand: the device expects literal commas in the query string.
        url = f"{self.base}/gene.cgi?msg={msg}&opt={opt}"
        r = self.session.post(url, data=b"", timeout=self.timeout)
        r.raise_for_status()
        return r.content.decode("latin-1")

    def _read_group_config(self):
        html = self.session.get(f"{self.base}/web/mon_lite.shtm", timeout=self.timeout).content.decode("latin-1")
        rows = re.findall(r'"(Group\d\d[^"]*)"', html)
        if self.group < 1 or self.group > len(rows):
            raise SystemExit(f"Group {self.group} not found (device has {len(rows)} groups).")
        row = rows[self.group - 1]
        meas = [int(c) for c in row[16:21] if c in "123"]
        chans = [c for c in row[21:-1].strip().split(".") if c]
        if not chans or not meas:
            raise SystemExit(f"Group {self.group} has no channels configured on the device.")
        return chans, meas

    def _read_channel_info(self):
        """Tag name and unit per channel via the FE11 command."""
        def to_dev(ch):  # 101+ are math channels A001...
            n = int(ch)
            return f"A{n - 100}" if n > 100 else str(n)

        nums = [int(c) for c in self.channels]
        lo, hi = min(nums), max(nums)
        info = {}
        try:
            text = self._cmd(f"FE11,{to_dev(str(lo))},{to_dev(str(hi))}", "no-ea,tr-lf")
        except requests.RequestException:
            return info
        for p in text.split(" ;"):
            p = p.strip("\r\n")
            if len(p) < 10:
                continue
            if p[0] == "A":
                key = str(int(p[1:4]) + 100)
            else:
                key = p[0:3]
            unit = p[4:10].strip().replace("^C", "°C")
            tag = p[19:].strip() if len(p) > 19 else ""
            info[key] = (tag, unit)
        return info

    def read(self):
        """Returns (status, {channel: (value, alarms)}) merged over all measurement groups."""
        merged, status = {}, ""
        for mg in self.meas_groups:
            text = self._cmd(f"FF11,{mg},001,A300,-1,-1,1,{self.group}", "no-ea,no-lf,tr-lf")
            st, data = parse_ff11(text)
            status = st or status
            merged.update(data)
        return status, merged

    def header(self, ch):
        tag, unit = self.info.get(ch, ("", ""))
        label = f"CH{ch}"
        if tag:
            label += f" {tag}"
        if unit:
            label += f" ({unit})"
        return label


# ---------------------------------------------------------------- session output
def _cell(value) -> str:
    """CSV text for a decoded value: numbers as they are, +Over/-Over/Error as text, None empty."""
    return "" if value is None else str(value)


class SessionLog:
    """The session's CSV: one line per sample, flushed at once (a crash loses nothing written)."""

    def __init__(self, session: Session, headers: list):
        self.session = session
        self.headers = headers
        self.rows = 0
        self.file = SessionFile(session, f"{session.stem}.csv", header=headers)
        self.reported_failure = False

    def append(self, now: datetime, values: list, alarms: str) -> bool:
        if self.file.closed:          # the console is closing (on_exit ran on another thread)
            return False
        ok = self.file.write_row([timeutil.iso(now)] + [_cell(v) for v in values] + [alarms])
        if ok:
            self.rows += 1
            if self.reported_failure:
                print("  Writing again: rows are being saved.")
                self.reported_failure = False
        elif not self.reported_failure:
            st = self.file.status()
            print(f"  LOGGING FAILED: {st['last_error']} - rows are NOT being saved "
                  f"({st['write_errors']} lost so far). Retrying once a minute.")
            self.reported_failure = True
        return ok

    def close(self):
        self.file.close()


# ---------------------------------------------------------------- Excel, built once at stop
HEADER_FILL = PatternFill("solid", fgColor="1F3864")
ALARM_FILL = PatternFill("solid", fgColor="F8CBAD")


def _excel_value(text: str):
    if text == "":
        return None
    try:
        return float(text)
    except ValueError:
        return text            # +Over / -Over / Error


def build_xlsx(csv_path: Path, xlsx_path: Path) -> int:
    """Workbook from the session CSV. Written to <name>.tmp, then renamed: a half-written workbook
    never has the final name. Returns the number of rows."""
    with open(csv_path, encoding="utf-8", newline="") as f:
        rows = list(csv.reader(f))
    if not rows:
        raise ValueError(f"{csv_path.name} is empty")
    headers, data = rows[0], rows[1:]
    first = datetime.fromisoformat(data[0][0]) if data else timeutil.now()
    headers = [f"Timestamp ({timeutil.utc_offset_tag(first)})"] + headers[1:]

    wb = Workbook()
    ws = wb.active
    ws.title = "Log"
    ws.append(headers)
    for i, cell in enumerate(ws[1], start=1):
        cell.font = Font(bold=True, color="FFFFFF")
        cell.fill = HEADER_FILL
        cell.alignment = Alignment(horizontal="center", wrap_text=True)
        ws.column_dimensions[get_column_letter(i)].width = 22 if i == 1 else 18
    ws.freeze_panes = "B2"
    alarm_col = len(headers)
    for r in data:
        when = datetime.fromisoformat(r[0]).replace(tzinfo=None, microsecond=0)   # Excel has no time zones
        ws.append([when] + [_excel_value(v) for v in r[1:-1]] + [r[-1] if len(r) > 1 else ""])
        row = ws.max_row
        ws.cell(row, 1).number_format = "yyyy-mm-dd hh:mm:ss"
        if len(r) > 1 and r[-1]:
            ws.cell(row, alarm_col).fill = ALARM_FILL
    tmp = xlsx_path.with_name(xlsx_path.name + ".tmp")
    wb.save(tmp)
    os.replace(tmp, xlsx_path)
    return len(data)


# ---------------------------------------------------------------- settings
def load_settings() -> dict:
    """config.json tools.THERMAL (the old thermal_logger_settings.json is moved there once)."""
    s = dict(DEFAULTS)
    saved = migrate.migrate_settings(CODE, OLD_SETTINGS_FILE, keys=DEFAULTS)
    s.update({k: saved[k] for k in DEFAULTS if k in saved})
    return s


def save_settings(s: dict, log):
    try:
        config.save_tool_settings(CODE, {k: s[k] for k in DEFAULTS})
    except (OSError, ConfigError) as exc:
        log.warning("settings not saved: %s", exc)
        print(f"  (Your answers were not saved for next time: {exc})")


def ask(label, current, cast):
    while True:
        raw = input(f"{label} [{current}]: ").strip()
        if not raw:
            return current
        try:
            return cast(raw)
        except ValueError:
            print("  Not a valid value, try again.")


# ---------------------------------------------------------------- main loop
def main(argv=None):
    ap = argparse.ArgumentParser(description="Log MW100 Lite Monitor values to the Rootline data folder.")
    ap.add_argument("--ip")
    ap.add_argument("--group", type=int, help="Display group number (1-18)")
    ap.add_argument("--interval", type=float, help="Sampling interval in seconds")
    args = ap.parse_args(argv)
    log = applog.setup(CODE)
    from rootline_common import ui as rl_ui
    from rootline_common import platform as rl_platform
    rl_platform.require_windows("MW100 Thermal Logger")  # Windows 10/11 only: a clear message elsewhere [B1-003]
    rl_ui.check_config()  # invalid config.json: message, exit 4 [B6-001]

    try:
        ui.require_data_root_console()        # before any question: no data folder -> exit 3 with the fix
        s = load_settings()
    except ConfigError as exc:
        print(f"\n{exc}")
        return 3
    if args.ip is None and args.group is None and args.interval is None and sys.stdin.isatty():
        print("MW100 Thermal Logger - press Enter to keep the value in brackets.")
        s["ip"] = ask("Logger IP address", s["ip"], str)
        s["group"] = ask("Display group (1-18)", s["group"], int)
        s["interval"] = ask("Sampling interval, seconds", s["interval"], float)
        save_settings(s, log)
        print()
    args.ip = args.ip or s["ip"]
    args.group = args.group or s["group"]
    args.interval = max(0.5, args.interval or s["interval"])

    print(f"Connecting to MW100 at {args.ip} ...")
    try:
        dev = MW100(args.ip, args.group)
    except requests.RequestException as e:
        print(f"Could not reach the logger at {args.ip} ({e.__class__.__name__}).")
        print("Check the network cable / IP and that http://<ip>/web/mon_lite.shtm opens in a browser.")
        return 1
    headers = ["Timestamp"] + [dev.header(c) for c in dev.channels] + ["Alarms"]
    print("Channels: " + ", ".join(headers[1:-1]))

    # The session starts here, when logging starts (D6).
    try:
        session = Session.start(CODE, f"MW100-{args.ip}",
                                meta={"ip": args.ip, "group": args.group, "interval_s": args.interval,
                                      "channels": headers[1:-1]})
    except (DataRootNotSet, DataRootUnavailable) as exc:
        print(f"\n{exc}\nSet the data folder: open the Rootline portal -> Settings, or run this tool "
              "from the portal once.")
        return 3
    try:
        out = SessionLog(session, headers)
    except OSError as exc:
        session.finish("failed", {"reason": f"could not create the CSV: {exc.strerror or exc}"})
        print(f"Could not create the log file in {session.dir}: {exc.strerror or exc}")
        return 1
    print(f"Logging to {out.file.path}")

    def on_exit():
        """Console window closed, logoff or shutdown (4.5 s): keep the CSV, record 'aborted'."""
        out.close()
        if not session.finished:
            session.add_note("rows", out.rows)
            session.abort("closed (console window, logoff or shutdown)")
        runinfo.unregister(CODE)

    lifecycle.install_shutdown(on_exit)
    runinfo.register(CODE)

    reason = "stopped with Ctrl+C"
    errors = 0
    next_t = time.monotonic()
    try:
        while True:
            now = timeutil.now()
            try:
                _, data = dev.read()
                errors = 0
                values, alarm_txt = [], []
                for ch in dev.channels:
                    val, alm = data.get(ch, (None, []))
                    values.append(val)
                    if alm:
                        alarm_txt.append(f"CH{ch}:{'/'.join(alm)}")
                alarms = " ".join(alarm_txt)
                out.append(now, values, alarms)
                shown = "  ".join(f"CH{c}={v}" for c, v in zip(dev.channels, values))
                print(f"{now:%H:%M:%S}  {shown}" + (f"  [ALARM {alarms}]" if alarms else ""))
            except requests.RequestException as e:
                errors += 1
                print(f"{now:%H:%M:%S}  read failed ({errors}): {e.__class__.__name__}")

            next_t += args.interval
            delay = next_t - time.monotonic()
            if delay > 0:
                time.sleep(delay)
            else:
                next_t = time.monotonic()  # fell behind; don't burst
    except KeyboardInterrupt:
        print("\nStopping...")
    except Exception as exc:
        reason = f"error: {exc!r}"
        log.exception("logging stopped by an error")
        raise
    finally:
        out.close()
        finish(session, out, reason, log)
        runinfo.unregister(CODE)
    return 0


def finish(session: Session, out: SessionLog, reason: str, log):
    """Build the workbook from the CSV and close the session."""
    if session.finished:
        return
    xlsx = session.path(f"{session.stem}.xlsx")
    try:
        build_xlsx(out.file.path, xlsx)
        session.add_note("xlsx", xlsx.name)
        print(f"Saved: {xlsx}")
    except (OSError, ValueError) as exc:
        log.error("workbook not built: %s", exc)
        print(f"WARNING: the Excel workbook was not built ({exc}). The CSV has every row: {out.file.path}")
    st = out.file.status()
    try:
        session.add_note("rows", out.rows)
        if st["write_errors"]:
            session.add_note("write_errors", st["write_errors"])
        session.abort(reason)
    except OSError as exc:
        print(f"WARNING: session.json could not be updated ({exc.strerror or exc}).")
    if st["write_errors"]:
        print(f"WARNING: {st['write_errors']} rows could not be written ({st['last_error']}).")
    print(f"Session folder: {session.dir}")


if __name__ == "__main__":
    sys.exit(main())
