# Oscilloscope Module — Universal DSO & IEC 61851-1 CP Test Automation

Runs on **Windows 10/11 only** (Python 3.12). On another OS it stops with a message saying so.

Part of the **Test Automation** application. Location: `Test_Automation/Oscilloscope`.
Navigation: **Test Automation → Oscilloscope**.

## What it does

- Discovers and connects to Digital Storage Oscilloscopes from multiple vendors over
  USB-TMC, VISA, LAN (VXI-11 / HiSLIP / raw socket SCPI), serial, and vendor SDKs.
- Shows a live waveform viewer built from real acquired samples (CH1–CH4, depending on
  the instrument).
- Configures channels, timebase, trigger and acquisition settings.
- Runs measurements in software and through the instrument's built-in measurements,
  and keeps both results side by side, each labelled with its source.
- Analyses IEC 61851-1 Control Pilot signals: voltages, PWM, duty cycle → advertised
  current, CP state detection, and transitions.
- Runs automated test sequences and logs each session with a unique ID.
- Generates PDF and CSV session reports and keeps a browsable session history.
- Works without hardware through a fully labelled **SIMULATED** instrument.

## Folder structure

```
Oscilloscope/
├── CLAUDE.md                  # Agent instructions (read first)
├── README.md
├── docs/                      # Architecture, drivers, IEC spec, algorithms, safety…
├── drivers/                   # base_driver, visa/scpi drivers, simulated driver
│   └── manufacturer_adapters/ # tektronix, keysight, rs, rigol, siglent, gwinstek, …
├── communication/             # discovery, connection manager, comms lock/queue
├── acquisition/               # background acquisition worker & manager
├── waveform/                  # processing, storage (HDF5/NPZ), viewer widget
├── measurements/              # voltage, frequency, pwm, timing
├── iec61851/                  # cp_analysis, state detection, current advert, limits
├── test_cases/                # base_test, cp_tests, test_runner (or adapter to app's runner)
├── session_logger/            # session manager, event logger, storage
├── reports/                   # PDF & CSV generators
├── models/                    # dataclasses shared across layers
├── ui/                        # oscilloscope page + panels
├── utils/                     # validators, error handler, constants
├── config/                    # defaults.yaml, instrument profiles, test_limits.yaml
└── tests/                     # pytest suite (runs fully on the simulator)
```

Adapt the names to fit the host application's conventions. See `CLAUDE.md`.

## Installation

Double-click `Oscilloscope.bat`, or press **Launch** on the card in Rootline. On first run it creates `.venv` and
installs `requirements.txt`: PySide6, numpy, pyqtgraph, pyvisa, pyvisa-py, pyusb, pyserial, psutil, zeroconf and
reportlab. Python 3.11+ is needed.

The shared look comes from the `Bluetooth` folder next to this one; without it the default Qt look is used.

Not used, although the original proposal listed them:
- **scipy:** NumPy covers the FFT cross-check.
- **h5py:** waveforms are stored as NPZ with a SHA-256.
- **pyyaml:** limits are JSON, like the rest of the app.

Pico Technology devices: the PicoSDK adapter is **not implemented yet**. When one is plugged in, the scan says so.

**USB scopes need a driver once per PC:** run `Install_USB_Driver.bat` (installs NI-VISA, administrator rights). Windows
has no driver for USB test instruments and no Python package can replace it. Until then the scan lists the scope as
UNAVAILABLE, "plugged in, but Windows has no driver for it". A scope on the network needs no driver.
When the Windows driver is there but the VISA library does not start (company policies can break its installation),
USB scopes are used through the driver directly, without VISA.

VISA backend. Pick one:

- **NI-VISA** or **Keysight IO Libraries Suite**: recommended on Windows, and needed for
  most USB-TMC devices there.
- **pyvisa-py**: pure Python, works for LAN/socket. For USB it needs `pyusb` plus libusb,
  and on Windows a WinUSB/libusb driver (Zadig).

Check the install:

```bash
python -c "import pyvisa; rm=pyvisa.ResourceManager(); print(rm, rm.list_resources())"
```

Some plotting and PDF libraries above are proposals. If the host app already uses
matplotlib, a different Qt binding, or another report engine, use that instead.

## Quick start: connecting a scope

1. Connect the DSO by USB or LAN and power it on.
2. Open the Test Automation app and go to **Test Automation → Oscilloscope**.
3. Click **Scan Instruments**. The list shows manufacturer, model, serial, firmware and interface.
4. Select the instrument and click **Connect**. The capability table shows what is supported.
5. If discovery finds nothing, enter a manual address, for example:
   - `USB0::0x1AB1::0x04CE::DS1ZA000000000::INSTR`
   - `TCPIP0::192.168.1.50::inst0::INSTR` (VXI-11)
   - `TCPIP0::192.168.1.50::hislip0::INSTR` (HiSLIP)
   - `TCPIP0::192.168.1.50::5025::SOCKET` (raw SCPI socket)

## Quick start: CP PWM test

1. Read `docs/SAFETY_AND_ERROR_HANDLING.md`. Use a suitably rated probe on the CP line,
   referenced to PE, with the correct attenuation.
2. Connect the probe to CH1. In the IEC panel, set **CP channel = CH1** and **probe = 10×**.
3. Suggested acquisition: 5 V/div, **1 ms/div** (10 PWM periods at 1 kHz on a 10-division screen; 200 µs/div
   shows only 2), edge trigger on CH1 rising at 0 V in AUTO, and ≥ 10 MS/s (≥ 50 MS/s recommended) so rise and
   fall times can be resolved. The **Apply the recommended CP setup** option in the IEC tab sets this for you
   (5 V/div, 1 ms/div, AUTO trigger, 100 k points).
4. Click **New Test Session**, select the CP tests (for example `CP-003` frequency, `CP-004`
   duty, `CP-014` current advertisement), and set the expected advertised current.
5. Click **Run Complete Test Sequence**. Results, waveforms and events are logged live.
6. At the end, the PDF and CSV reports are written to the session's `reports\` folder.

## Where are my files?

In your Rootline data folder: `{dataRoot}\SCOPE\<YYYY-MM>\<session>\`. Set or change it in the
portal under Settings. **New Test Session** starts a session (the first time, the app asks you to
choose the data folder); **Finish** ends it:

```
SCOPE\2026-12\SCOPE_DSOX1204G-CN64016121_2026-12-14_09-30-05_UTC+0530\
    session.json     start, end, status (completed / aborted), the OSC-… session ID
    session.db       events, results, measurements, configuration (SQLite)
    waveforms\       raw samples + metadata
    screenshots\     instrument screenshots taken during the session
    reports\         PDF and CSV reports
```

- A simulated instrument gives `SCOPE_SIM_…`. The **Sessions** tab lists them by their `OSC-…` ID.
- Finish → `completed`. Closing the window during a session → `aborted` ("stopped before the end",
  reports still written). A crash → found at the next start; *Recover* or *close as aborted* also
  updates `session.json`.
- Exports (CSV, PNG, screenshots, settings) are offered in the open (or last) session's folder.
- Your settings overrides are in `%APPDATA%\Rootline\SCOPE\oscilloscope_settings.json` (an old
  `oscilloscope_settings.json` next to the program is moved there once); the app log is
  `%LOCALAPPDATA%\Rootline\Logs\SCOPE.log`. Nothing is written in the program folder.
- Sessions saved before this change stay in the old `sessions\` folder next to the program.

## Running tests without hardware

```powershell
cd Test_Automation\Oscilloscope
.venv\Scripts\python.exe -m unittest discover -s tests
```

The suite runs on the simulator with offscreen Qt: 175 tests (pytest can run them too).

Select **Simulated Oscilloscope** in the instrument list to use the UI with no hardware. Everything it produces is
watermarked **SIMULATED**. The **Simulator signal** box changes the CP state, duty, frequency and noise, and can
"unplug the cable" to try the error handling.

## Status (2026-11-26)

| | |
|---|---|
| **Completed** | Driver interface, discovery and VISA transport; the simulator; per-instrument locking; connection monitoring and reconnect; background acquisition; the viewer and controls; software measurements; CP analysis, states and current advertisement; the CP-001…CP-022 tests and runner; sessions with crash recovery; PDF and CSV reports; history and comparison; the portal card |
| **Partially implemented** | Siglent, GW Instek and Hantek/Owon/UNI-T are identify-only (adapters pending). Tektronix MSO/DPO 4/5/6 run in generic mode. Pico reports SDK status only. **No IEC limit is verified** (all TBV) |
| **Awaiting hardware validation** | **Keysight DSOX1204A (2026-12-03, USB, without VISA):** connect, front panel, live view, single capture, CH1 waveform, measurements and screenshot work; levels, frequency and duty agree with the scope on a live 1 kHz CP signal. Not yet tried on it: Apply channels, autoscale, the CP test sequence and reports. The Rigol, Tektronix TBS and R&S RTB/RTM/RTA adapters are built from programmer manuals and tested only against synthetic transcripts |

See `docs/IMPLEMENTATION_PLAN.md` for the tracker and `docs/DRIVER_DEVELOPMENT.md` §4 for the capability matrix.
