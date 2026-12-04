"""
Live logger for a Yokogawa MW100 data acquisition unit (Lite Monitor).

Polls the same endpoint the Lite Monitor page uses (/gene.cgi FF11 command),
decodes the values and appends them to an Excel workbook in real time.

Usage:
    python thermal_logger.py                       # asks for IP / group / interval (Enter keeps the last values)
    python thermal_logger.py --interval 5          # sample every 5 s, no questions
    python thermal_logger.py --ip 192.168.1.100 --group 1 --outdir D:\\Logs

Stop with Ctrl+C (pending rows are saved before exit).
A new workbook is started each day: logs\\thermal_log_YYYY-MM-DD.xlsx
"""

import argparse
import json
import os
import re
import sys
import time
from datetime import datetime
from decimal import Decimal

import requests
from openpyxl import Workbook, load_workbook
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter

APP_DIR = os.path.dirname(os.path.abspath(__file__))
SETTINGS_FILE = os.path.join(APP_DIR, "thermal_logger_settings.json")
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


# ---------------------------------------------------------------- Excel output
class ExcelLog:
    HEADER_FILL = PatternFill("solid", fgColor="1F3864")
    ALARM_FILL = PatternFill("solid", fgColor="F8CBAD")

    def __init__(self, outdir, headers, save_every):
        self.outdir = outdir
        self.headers = headers
        self.save_every = save_every
        self.day = None
        self.path = None
        self.wb = None
        self.ws = None
        self.unsaved = 0
        self.last_save = time.monotonic()
        self.locked_warned = False
        os.makedirs(outdir, exist_ok=True)

    def _open_for(self, now: datetime):
        if self.wb is not None:
            self.flush(force=True)
        self.day = now.date()
        self.path = os.path.join(self.outdir, f"thermal_log_{self.day:%Y-%m-%d}.xlsx")
        if os.path.exists(self.path):
            self.wb = load_workbook(self.path)
            self.ws = self.wb.active
            existing = [c.value for c in self.ws[1]]
            if existing != self.headers:
                # Channel set changed: continue in a new sheet.
                self.ws = self.wb.create_sheet(f"Log {now:%H%M%S}")
                self._write_header()
        else:
            self.wb = Workbook()
            self.ws = self.wb.active
            self.ws.title = "Log"
            self._write_header()
        print(f"Logging to {self.path}")

    def _write_header(self):
        self.ws.append(self.headers)
        for i, cell in enumerate(self.ws[1], start=1):
            cell.font = Font(bold=True, color="FFFFFF")
            cell.fill = self.HEADER_FILL
            cell.alignment = Alignment(horizontal="center", wrap_text=True)
            self.ws.column_dimensions[get_column_letter(i)].width = 22 if i == 1 else 18
        self.ws.freeze_panes = "B2"

    def append(self, now: datetime, values: list, alarms: str):
        if now.date() != self.day:
            self._open_for(now)
        self.ws.append([now.replace(microsecond=0)] + values + [alarms])
        row = self.ws.max_row
        self.ws.cell(row, 1).number_format = "yyyy-mm-dd hh:mm:ss"
        if alarms:
            self.ws.cell(row, len(values) + 2).fill = self.ALARM_FILL
        self.unsaved += 1
        self.flush()

    def flush(self, force=False):
        if not self.unsaved:
            return
        if not force and time.monotonic() - self.last_save < self.save_every:
            return
        try:
            self.wb.save(self.path)
            self.unsaved = 0
            self.last_save = time.monotonic()
            if self.locked_warned:
                print("  Excel file writable again - buffered rows saved.")
                self.locked_warned = False
        except PermissionError:
            self.last_save = time.monotonic()  # retry after next interval
            if not self.locked_warned:
                print(f"  ! {self.path} is open in Excel - rows are buffered in memory "
                      f"and will be saved once it is closed.")
                self.locked_warned = True


# ---------------------------------------------------------------- settings
def load_settings() -> dict:
    s = dict(DEFAULTS)
    try:
        with open(SETTINGS_FILE, encoding="utf-8") as f:
            saved = json.load(f)
        s.update({k: saved[k] for k in DEFAULTS if k in saved})
    except (OSError, ValueError):
        pass  # missing or unreadable: use defaults
    return s


def save_settings(s: dict):
    try:
        with open(SETTINGS_FILE, "w", encoding="utf-8") as f:
            json.dump({k: s[k] for k in DEFAULTS}, f, indent=2)
    except OSError:
        pass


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
def main():
    ap = argparse.ArgumentParser(description="Log MW100 Lite Monitor values to Excel.")
    ap.add_argument("--ip")
    ap.add_argument("--group", type=int, help="Display group number (1-18)")
    ap.add_argument("--interval", type=float, help="Sampling interval in seconds")
    ap.add_argument("--save-every", type=float, default=5.0, help="Write to disk at most every N seconds")
    ap.add_argument("--outdir", default=os.path.join(APP_DIR, "logs"))
    args = ap.parse_args()

    s = load_settings()
    if args.ip is None and args.group is None and args.interval is None and sys.stdin.isatty():
        print("MW100 Thermal Logger - press Enter to keep the value in brackets.")
        s["ip"] = ask("Logger IP address", s["ip"], str)
        s["group"] = ask("Display group (1-18)", s["group"], int)
        s["interval"] = ask("Sampling interval, seconds", s["interval"], float)
        save_settings(s)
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

    log = ExcelLog(args.outdir, headers, args.save_every)
    errors = 0
    next_t = time.monotonic()
    try:
        while True:
            now = datetime.now()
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
                log.append(now, values, alarms)
                shown = "  ".join(f"CH{c}={v}" for c, v in zip(dev.channels, values))
                print(f"{now:%H:%M:%S}  {shown}" + (f"  [ALARM {alarms}]" if alarms else ""))
            except requests.RequestException as e:
                errors += 1
                print(f"{now:%H:%M:%S}  read failed ({errors}): {e.__class__.__name__}")
                log.flush()

            next_t += args.interval
            delay = next_t - time.monotonic()
            if delay > 0:
                time.sleep(delay)
            else:
                next_t = time.monotonic()  # fell behind; don't burst
    except KeyboardInterrupt:
        print("\nStopping...")
    finally:
        log.flush(force=True)
        if log.unsaved:
            print(f"WARNING: {log.unsaved} rows could not be saved (file still open in Excel?).")
        else:
            print(f"Saved: {log.path}")


if __name__ == "__main__":
    sys.exit(main())
