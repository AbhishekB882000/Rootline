# Load_Sim

Runs on **Windows 10/11 only** (Python 3.12). On another OS it stops with a message saying so.

The load-test jig. It drives **one Infy BEG1K075G bidirectional 22 kW module** (the "SMR") on
**CAN bus 1**, always in load (grid-inverter) mode, in three ways:

| | What it does |
|---|---|
| **Manual control** | Cut-off and sink current, Apply, Power ON / OFF, Identify |
| **Automatic load** | Connects to the charger over **BLE**, reads its **rated current** every **500 ms** (editable) and sets the module's **DC current** to the equivalent of that **AC** load |
| **EV Simulator** | Draws current the way a real EV does over a whole charge (soft start, bulk, ramp-down or taper), for a vehicle from `EV_Sim.xlsx`, with a CSV and a PASS / FAIL verdict |
| **AC charger test** | Step / random (cut-off, current) sequences, held and looped, logged to CSV |

Plus free recording of every live value, and bus logs, all in one Rootline session folder: see
[Where are my files?](#where-are-my-files). A run goes on unattended until **Stop**: see
[Unattended running](#unattended-running).

## Run

- From the **Rootline dashboard**: Test Automation → **Load_Sim** → Launch (runs `Load_Sim.bat`).
- Or `Load_Sim.bat` in this folder: the first run creates `.venv` from `requirements.txt`
  (python-can, pywebview, pyserial, bleak). Needs Python 3.11+ and internet once.
- Or `py load_sim.py` with those packages installed.

One window, no web server and no port. Only one Load_Sim can be open at a time.

Self-tests, no hardware needed: `py load_sim_test.py`, `py ev_sim_test.py` (`--quick` = unit
tests only), `py recovery_test.py` (faults, crashes, restarts; `--soak 30` adds 30 minutes of
random faults) and `py usbcan_analyzer.py`.

## Files

| File | What it is |
|---|---|
| `load_sim.py` | The window app, plus the checks between the operator and the module |
| `smr_can.py` | CAN driver: frame building, decoding, keep-alive polling, confirmations, bus log |
| `auto_load.py` | The automatic load: the 500 ms cycle, the AC → DC calculation, its safety stops |
| `ble_link.py` | BLE link to the charger, reusing the Bluetooth ATE's protocol code (`..\Bluetooth\ble_ate`) |
| `ev_sim.py` | The EV Simulator run (built on the automatic load), its CSV / summary, and the dry run |
| `ev_profile.py` | EV Simulator maths, no hardware: current target, charge profile, SOC, verdict |
| `ev_data.py` | Reads `EV_Sim.xlsx` (never writes it) |
| `EV_Sim.xlsx` | Vehicle data: one row per vehicle + onboard-charger option, plus Settings |
| `test_sequencer.py` | The AC charger test and its CSV |
| `recorder.py`, `datafiles.py`, `logfile.py` | Free recording, CSV parts, log files |
| `pdf_report.py` | The PDF summary at the end of each logged run |
| `recovery.py` | The fail-safe: fault categories, hold → repair → resume, the latch, the event log |
| `session_store.py` | The saved state of a run (`%APPDATA%\Rootline\LOAD-SIM\load_sim_session.json` + `.bak`), safe against a power cut |
| `can_hold.py` | Is the module reachable and may a run drive it? |
| `can_health.py` | Turns a dead CAN link ("no ACK", error floods) into one clear log line |
| `usbcan_analyzer.py` | Driver for the CH340 USB-CAN Analyzer stick |
| `simple_discharge.py` | Standalone: one module ON in load mode from the command line (no app) |
| `ui/index.html` | The screen |
| `load_sim_settings.defaults.json` | The starting settings (read only); what you change is saved in Rootline's `config.json` |
| `load_sim_test.py`, `ev_sim_test.py`, `recovery_test.py`, `rootline_session_test.py` | Hardware-free tests |
| `sim_fakes.py` | The fake module and fake charger used by the tests and the dry run |
| `CAN_CONNECTIVITY.md`, `HARDWARE_GUIDE.md` | Wiring, adapters, logs, troubleshooting, bring-up |

## Connect the module

1. Pick the interface, the channel and the module address (hex, usually `00`), then **Connect**.
   - Within about 1 s the badge should say **Connected · off**.
   - If it says **No reply** or **No ACK**, see `CAN_CONNECTIVITY.md` (socket/channel, H/L,
     120 Ω, pins: pin 1 is top-right).
   - **Identify** blinks the module's green LED for 5 s.
2. **NPI options** (on by default, from the NPI grid-on script): also send the current to
   system register `10 02` (as broadcast; the module answers from `3F`), and send `11 26 = A2`
   (automatic switching) after load mode.

## Alarms, set parameters & readings

This panel only displays; it changes nothing on the module.

- **Alarm history:** every warning / critical alarm the module reported since Load_Sim started, with
  the lowest DC voltage and highest DC current of the 5 s before it, and when it cleared. A low
  voltage with a high current points to a DC source that cannot supply the load. Older alarms that
  stopped a run are in the event log.
- **Module:** what was set, what the module confirmed, and what it reports.
- **Run settings:** the values the current or last run was started with (not the form's).
- **All module readings:** every register that is read, and how old the value is.

## Automatic load (charger rated current over BLE)

1. **Connect the module** (above). Keep it **OFF**: the automatic load switches it on itself.
2. **Scan**, pick the charger, **Connect BLE**. Close the Bluetooth ATE first: the charger takes
   one BLE connection at a time.
3. Choose **Single-phase** or **Three-phase** (never assumed), and set:

   | Field | Default | Meaning |
   |---|---|---|
   | Polling interval | 500 ms | One cycle per interval (200-10000 ms) |
   | Power factor | 0.99 | In P = V × I × PF |
   | Efficiency | 100 % | AC → DC; 100 % for an AC pass-through charger |
   | Auxiliary power | 0 W | Subtracted from the DC power |
   | Current limit | 73 A | The set-point never exceeds this, nor the module's own maximum |
   | Cut-off voltage | 200 V | Set a little **below** the DC source voltage, or the module sinks nothing |

4. **Start automatic load.** Every interval:
   1. BLE: the **rated current**, from the command chosen in "Rated current from": by default
      `10 AC 86 00`, the charger's **dynamic** rated current, which falls as it heats up (or
      the fixed `10AC4F`). Big-endian float: `42 00 00 00` = 32.0 A,
      `41 D0 00 00` = 26.0 A.
   2. BLE: `10 AC 0A 00` → e.g. `43 72 50 21` → **242.313 V** (R phase); three-phase also
      `10 AC 0B 00` (Y) and `10 AC 0C 00` (B).
   3. BLE: `10 AC 14 00` → the **measured** AC current (R phase); three-phase also
      `10 AC A7 00` (Y) and `10 AC A9 00` (B).
   4. CAN: the module's own DC voltage and current (`11 01`, `11 02`), which must be fresh
      (≤ 2 s, or 2 × interval).
   5. Calculate the DC current (below) and send it (`11 02`, plus `10 02` with the NPI option),
      in the module's **10 mA steps** (rounded down).
   6. **Wait for the module to confirm the value** (its reply to `11 02`, within ±20 mA: on the
      bench the module answered 25.335 A as 25.330 A).

   The module switches **ON** after the first confirmed current. The current is sent when it
   changes, and at least every 5 s.

**The load follows the rated current only: nothing cuts it back.** The measured currents are safety checks that can only switch the module OFF (while ON), and it stays OFF until you acknowledge it:

| Check | What happens |
|---|---|
| **AC trip** | Measured AC current above rated by more than the **over-current trip** margin (default 10 %) for 3 cycles: module OFF, latched |
| **DC trip** | The module's measured DC current above its confirmed set-point by more than the margin (at least 0.5 A) for 3 cycles: module OFF, latched |

The AC current is judged only 1.5 s after the set-point or the rated current last changed, so
the charger has time to follow (a rated drop from 32 to 16 A is not an over-current). These
times and margins are first values, to tune on the bench.

**Calculation** (`auto_load.py`):

| | |
|---|---|
| Single-phase | P_AC = V_R × I × PF |
| Three-phase | P_AC = PF × I × (V_R + V_Y + V_B): phase by phase, since the charger reports phase voltages only (no line-to-line). Equals √3 × V_LL × I × PF when balanced; stays correct when unbalanced. |
| DC | P_DC = P_AC × efficiency − auxiliary power; I_DC = P_DC / V_DC, rounded down to 10 mA, capped at the limit |

Example: 242.313 V × 32 A × 0.99 = 7676.5 W; at 300 V DC → 25.588 A → **25.58 A** sent.

**It switches the module OFF** (and waits for the module to confirm OFF) on: Stop or Power OFF; a
BLE timeout, error reply or disconnect; a missing, stale, non-numeric or out-of-range value (rated
current 1-80 A, phase voltage 80-300 V, DC voltage within the module's range); the module not
answering, a critical alarm, or a current it does not confirm within 1.5 s; a cut-off not below the
DC voltage. Only Stop and Power OFF **end** the run; after anything else it is held and goes on
(see [Unattended running](#unattended-running)). While it runs, manual Apply / ON and the AC test
are locked; Power OFF always works.

## EV Simulator

The load behaves like a real EV over a whole charge, so you can check the charger with a
realistic load. It **is** the automatic load with another target: the same BLE readings,
AC → DC calculation, module confirmations, trips and safety stops, and it uses the automatic
load's settings (charger BLE, single/three-phase, rated-current command, interval, PF,
efficiency, limits, cut-off, trip).

**Use:** connect the module and the charger (as for the automatic load), pick the charger
configuration (or **Read from charger** = `10AC56`), pick the vehicle, **Start EV simulator**.

**Vehicle data:** `EV_Sim.xlsx` next to Load_Sim (or another path + **Reload**).
- Sheet `EV_Sim`: columns found by name; rows with Include ≠ Y are hidden.
- A row with a missing / non-numeric required value is skipped and listed in one warning.
- Formula columns with no cached value are computed with the sheet's own formulas.
- Sheet `Settings` is read by name. The profile values can be changed on screen for a run.

**Current target (A per phase):** `I_target = min(charger rated current, vehicle limit, load
hardware maximum)`. No command ever exceeds it.

| | |
|---|---|
| Vehicle limit | `Max_A_per_phase` on a three-phase charger, `Max_A_on_1ph_Charger` on a single-phase one |
| Load hardware maximum | The DC limit (the smaller of "Current limit" and the module's maximum) turned into AC amps |
| Phases the EV draws on | 3 only for a 3-ph OBC on a 3-ph charger; otherwise 1 (R) |
| Limiting factor | Shown live: "Limited by vehicle OBC", "Limited by charger" or "Limited by load hardware" |

**Profile** (`ev_profile.target_current`):

| Phase | Current |
|---|---|
| Ramp-up | 0 A → I_target over `Rampup_Time_s` **real** seconds (default), or from the start SOC to `Rampup_End_SOC` (first step 6 A, the IEC 61851 minimum, or it would never start) |
| Bulk | I_target |
| Ramp-down | Linear from I_target at 99 % to 0 A at 100 % |
| Realistic taper (option) | Linear from I_target at 95 % to `Taper_End_Fraction` × I_target at 100 %, in place of the ramp-down |
| Complete | From 99.95 % SOC: ramp to 0 A, module OFF, verdict |

**Battery:** every tick, ΔSOC % = Σ(V × I) × efficiency × Δt_sim / (usable kWh × 3.6e6) × 100.
- V and I are the charger's measured phase values. With **SOC from current = Commanded**, the
  commanded current is used instead.
- The **time factor** (1×, 10×, 60×, 600×) speeds up the SOC only. The current still changes
  at the real tick rate, and the time-based ramp-up stays in real seconds. At 600× that ramp
  covers about 1.7 simulated hours.

**Following the charger:**
- The rated-current command (`10AC86`, dynamic) is read every tick.
- A lower offer applies at once. A higher one is reached within 3 s plus one tick.
- An offer below 6 A pauses the EV: ramp to 0 A and hold, module ON. It soft-starts again when
  6 A or more is offered.
- **Charger state** `10AC67` is read every tick, and every change is logged. Load_Sim uses this
  firmware's numbering (operator, 2026-11-14), not the Bluetooth ATE library's labels.
  **Follow charger state** (on by default) pauses the EV in the states marked "pause".
  Value 8 and any other unknown value are logged and do not pause.

  | Value | State | EV |
  |---|---|---|
  | 1 | AVAILABLE | pause |
  | 2 | GUN_CONNECTED | charge |
  | 3 | PREPARING | charge |
  | 4 | CHARGING | charge |
  | 5 | FAULT | pause |
  | 6 | FINISHING | pause |
  | 7 | EVSE_SUSPENDED | pause |
  | 9 | EV_SUSPENDED | charge (it is the EV's own 0 A) |
  | 10 | BOOTING | pause |
  | 11 | CHARGER_UNAVAILABLE | pause |
  | 12 | RESERVE | pause |
- **Not implemented:** the pilot-advertised current (`10AC1D`) and the CP duty (`10AC1C`). Their
  reply format is not confirmed in the library. The hook is `read_pilot_offer()` in `ev_sim.py`.

**Stopping:**
- **Pause** and **Stop** ramp to 0 A over 2 s. Pause then holds; Stop then switches OFF.
- Closing the window and Disconnect also ramp first.
- **Power OFF**, and any fault (BLE, CAN, alarm, stale or invalid value, unconfirmed current),
  switch the module OFF at once, as in the automatic load. After a fault the session goes on from
  the same SOC, with a soft start.
- **Repeat until stopped** (on by default): when the battery is full, the next session starts from
  the start SOC, each with its own CSV, summary and PDF. Off: the run ends at 100 %.

**Output** (in the session folder):
- `EVSim_<Vehicle_ID>_<RatedA>A.csv` (`..._2.csv` for the next one in the same session), one row per tick: time, real and
  simulated elapsed, SOC, phase, commanded A, measured A (R/Y/B), V, kW, kWh, limiting factor,
  I_target, charger offer and state, DC set-point / confirmed / measured.
- `..._summary.txt`: the vehicle, the settings, the result and the verdict.
- `..._summary.pdf`: the same, plus charts (current against SOC, SOC and power over simulated
  time, current / I_target / offer over real time) and the events.

**Verdict** (also on screen). Tolerances are editable:
- **Bulk accuracy:** measured within ±5 % or ±0.5 A of commanded, whichever is larger. Judged
  1.5 s after each change.
- **Ramp-up:** 95 % of I_target reached no later than expected + 5 s. Expected is
  0.95 × ramp time, or, in SOC mode, when the command reached it.
- **Energy:** delivered vs expected, `usable × (100 − start SOC) / 100 / efficiency`. For
  information only.
- **Duration** (1× only): compared with `Est_Full_Charge_h`. For information only.
- **Events:** offer changes, pauses and the end, with times.
- **Overall:** PASS (complete, no FAIL), FAIL, or INCOMPLETE (stopped early).

**Dry run** (no hardware: a fake module and a fake charger on a virtual CAN bus, through the
same code). It uses its own Rootline config in a temporary folder; the session goes to `--out`
(a data folder, default a temporary folder, printed at the start):

```
py ev_sim.py --dry-run --vehicle TATA_TIAGO_EV_MR_3P3KW --charger single --rated 32 --factor 600
py ev_sim.py --dry-run --vehicle HYUNDAI_CRETA_ELECTRIC_STANDARD_11KW --charger three --rated 32
```

Options: `--start-soc`, `--taper`, `--ramp soc`, `--xlsx`, `--out`.

**Hardware limit:** the module has **one** DC current set-point. It cannot draw on L1 only.
Which phases carry the charger's current depends on the wiring. A single-phase OBC is simulated
with the R-phase voltage and current.

## AC charger test

A sequence of (cut-off V, sink A) points, each held for a while, repeated in loops, logged to CSV.

- **Power path:** a DC source feeds the module's DC side; the module (load mode) feeds the AC
  bus (grid connected) that feeds the charger's AC input.
- **Before starting:** connect the module and keep it **OFF**. Set the cut-off a little
  **below** the DC source's voltage.
- **Start:** load mode → first point → ON. After an alarm or a lost reply the same point is held
  again for its full time. **Repeat until stopped** ignores the number of loops. **After it ends:** OFF; manual Power ON needs a fresh Apply.

| Field | Meaning |
|---|---|
| Voltage min / max / step | The cut-off range. **Step 0** holds it at min. |
| Current min / max / step | The sink-current range. **Step 0** holds it at min. |
| Values: **In steps** | V and I walk from min to max together; max is always reached |
| Values: **Random** | Each point picks V and I at random inside the ranges (0.1 resolution), new picks every loop |
| Random points per loop / Loops | |
| Hold each point (s) | At least 1 s |
| Log every (s) | 0.2 s up to the hold time |

**Data:** `ac_test_NNN.csv` in the session folder: time, elapsed, loop, point, set V / A,
measured DC V / A, AC power, on, alarms. In the AC test the current is the **smaller** of the
sink current and what the DC source can give.

## BLE blocked by Windows

Symptom: `BLE scan failed: DLL load failed while importing _winrt: An Application Control policy has
blocked this file.` CAN and the rest of Load_Sim work; only BLE fails, and only on some laptops.

Cause: bleak talks to Windows Bluetooth through the `winrt` package, and its native module
`.venv\Lib\site-packages\winrt\_winrt.cp312-win_amd64.pyd` is published **unsigned** (on PyPI).
A laptop with **Smart App Control** on, or with an enforced **App Control (WDAC)** user-mode policy,
refuses unsigned files it has no trust or reputation for. Laptops without those policies load it, so
the same code works there. It is not a code fault, and reinstalling Python or the packages does not help.

Find out which one it is: on the affected laptop, right-click `ble_policy_check.bat` > Run as
administrator. It changes nothing. It writes `ble_policy_report_<PC>_<time>.txt` in
`%LOCALAPPDATA%\Rootline\Logs` with:
- the Python version and the winrt package versions;
- every native file in the `.venv`, with its signature and the SHA256 of `_winrt`;
- the Smart App Control state and the App Control (WDAC) / AppLocker state;
- the Code Integrity events that name the blocked file and the policy (ID and name).

Fix, depending on the conclusion in the report. Each case needs the laptop's administrator or IT.
Never turn off Windows security on the whole laptop to get round this.

- **A. Smart App Control is On.** It has no allow list for single files.
  - On a company laptop, ask IT to manage the laptop with an App Control for Business policy (case B)
    instead of Smart App Control. IT decides this: once Smart App Control is turned off, it cannot be
    turned back on without reinstalling Windows.
  - Otherwise, use a laptop without Smart App Control for BLE.
- **B. An App Control (WDAC) policy blocks it** (events 3033 / 3077 name the policy). IT adds a
  supplemental policy that allows the file. The files are unsigned, so the rule is by hash: the
  SHA256 in the report, or `New-CIPolicy -Level Hash -ScanPath <the .venv>`. IT checks the file
  first: it is the one from the PyPI wheel `winrt-runtime` (same hash as on a working laptop with the
  same version). A hash rule only fits that exact file, so keep the package versions fixed on that
  laptop: copy `pip freeze` from a working laptop and install with `pip install -r`. If IT has a
  code-signing certificate, signing the `.venv` files and allowing that publisher survives
  upgrades better.
- **C. AppLocker DLL rules.** IT adds an allow rule for the file hash or for the Load_Sim `.venv` folder.

Check after the fix: run `ble_policy_check.bat` again. The import test must say `OK: winrt imports`
and no new Code Integrity block may appear. Then BLE scan and connect in Load_Sim.

## Unattended running

A run (AC test, automatic load, EV Simulator) goes on until **Stop**, **End** or **Power OFF**. A
fault switches the module **OFF** and **holds** the run; SOC, simulated time and the AC test point
stop. Load_Sim repairs the cause, checks that the module confirmed OFF, has no alarm and answers,
and that the charger answers with a plausible rated current. Then it re-arms the run exactly like a
start: load mode, cut-off, current, ON.

| Category | What | What happens |
|---|---|---|
| **Communication** | CAN cable / adapter lost, module silent, BLE lost or not answering, stale or invalid readings | Resumes by itself, no limit. Reopens the CAN adapter; reconnects BLE, and rebuilds the BLE link after 5 failures in a row |
| **Recoverable** | Mains under-voltage, phase lost, grid fail, PLL fault; DC source off; a current or ON not confirmed; the module off although it should be ON (10 s); a software exception | Resumes by itself once it is gone, no limit |
| **Hardware** | Module fault / protection, fan, over-temperature, discharge abnormal, AC over-voltage, islanding | Resumes after the alarm stayed away for 60 s, at most 3 times an hour. Then latched |
| **Critical** | AC or DC over-current trip, DC short circuit, DC over-voltage, emergency stop, module ID repeated, off-grid faults, OFF not confirmed, any unknown alarm | **Latched:** OFF until the alarm is gone **and** you press **Acknowledge and resume**. Restarting the app or the PC does not clear it |

- **Retries are paced:** the first after 5 s (CAN: as soon as the module answered for 2 s), then
  twice as long each time, up to 60 s. Five minutes without a fault starts again at 5 s.
- The yellow (critical: red) box offers **Resume now** / **Acknowledge and resume**, **Start again**
  (ends this run, keeps its files, starts a new one) and **End**. **Disconnect** does not end a held
  run; after it, Load_Sim waits for you to **Connect**.
- **Recovery settings** (top card) change the times and limits.

**Crash, power cut, Windows restart.** Every 5 s, and at every change, the run's settings and
progress go to `load_sim_session.json` in `%APPDATA%\Rootline\LOAD-SIM` (written to disk, then
swapped in; the previous one is kept).

1. When Load_Sim starts and finds a run that was cut off, it counts down 15 s (**Don't resume**
   cancels), then starts the run **held**: it opens CAN, connects the charger, and switches ON only
   when both are ready. A run cut off more than 72 h ago waits for you.
2. The run goes on in its own session folder: the session is reopened (`session.json` lists
   each restart in `reopened`), so its bus log, events and CSV stay together. The EV Simulator
   goes on from the saved SOC in the same CSV. The AC test goes on with the first
   point that was not completed (random points keep their values), in the next CSV part. A data
   recording that was running starts again in a new file.
3. Closing the window counts as an interruption, not as Stop. A **stopped** run can also be resumed
   later: **Resume this run**.
4. `Load_Sim.bat` starts the app again 10 s after a crash if a run was active.

For power cuts the PC itself must come back: set **restore on AC power loss** in the BIOS, let
Windows sign in by itself, and switch on **Start Load_Sim when Windows starts** (top card). Load_Sim
keeps Windows from sleeping while a run is active; updates can still restart it.

**Event log:** `events.log` in the session folder: starts, stops and why, every alarm and
exception (with traceback), recovery attempts and resumes, each with the time (ISO, with the UTC
offset) and the step. It is never deleted. What happens while no session is open (the app starts, a
run is about to resume) is written at the top of the next session's `events.log`, and always to the
app log. Native crashes go to `LOAD-SIM_crash.log` next to the app log.

## Data & logs

- **PDF summaries:** every logged run ends with a PDF next to its CSV, however it ends: done,
  Stop, a fault, or closing the window.

  | Run | PDF | Contents |
  |---|---|---|
  | EV Simulator | `EVSim_..._summary.pdf` | See EV Simulator above |
  | AC charger test | `ac_test_summary.pdf` | Result, the sequence, min / mean / max, current, voltage and AC power charts, alarms |
  | Data recording | `recording_summary.pdf` | Duration, rows, min / mean / max, DC current / voltage, power and automatic-load charts, alarms |

  - The automatic load has no CSV of its own: record while it runs to get its PDF.
  - Needs `reportlab`, which `Load_Sim.bat` installs. Without it the CSV is still written, and
    the log says why there is no PDF.

- **Record every (s)** + **Start recording**: every live value to `recording_NNN.csv` in the
  session folder (the module, the AC test point, and the automatic load: rated current, AC
  voltages, AC power, DC current calculated / set / confirmed). Empty = not known yet. Recording
  without a connection is a session of its own.
- **Choose data folder** sets the Rootline data folder (the same setting as the portal's), only
  while no session is open. **Open session folder** / **Open data folder** open them.
- **LOGGING FAILED** (red, in this card and the header): a bus log, event log or CSV write failed
  (full or unplugged drive). The count, the reason and since when are shown; the file is retried
  every minute; the session ends **failed**.
- **Long runs:** bus logs split into 100 MB parts, and past 3 GB the oldest parts **of this
  session** are deleted, each listed in `session.json` (`notes.rotatedOut`); CSVs and other
  sessions are never touched. Writing pauses under 1 GB free disk; CSVs split every 500,000 rows;
  an IXXAT that drops off USB is reopened automatically.

## Where are my files?

In your Rootline data folder: `{dataRoot}\LOAD-SIM\<YYYY-MM>\<session>\`. Set or change it in the
portal under Settings.

| What | Where |
|---|---|
| Everything recorded while Load_Sim is in use | `{dataRoot}\LOAD-SIM\<YYYY-MM>\LOAD-SIM_SMR<addr>-<adapter><channel>_<date>_<time>_UTC+HHMM\` |
| ... in that folder | `session.json`, `bus_NNN.log`, `raw_<port>_NNN.log` (USB-CAN Analyzer), `events.log`, `ac_test_NNN.csv` + `ac_test_summary.pdf`, `EVSim_<vehicle>_<rated>A.csv` + `_summary.txt/.pdf`, `recording_NNN.csv` + `recording_summary.pdf` |
| Settings | `%APPDATA%\Rootline\config.json`, `tools.LOAD-SIM` |
| Resume checkpoint | `%APPDATA%\Rootline\LOAD-SIM\load_sim_session.json` (+ `.bak`) |
| App log, native crashes | `%LOCALAPPDATA%\Rootline\Logs\LOAD-SIM.log`, `LOAD-SIM_crash.log` |

A session starts at **Connect**, **Start recording** or a resumed run (not when the window
opens), and ends **completed** when Load_Sim is idle again: disconnected, nothing running,
recording or about to resume. Closing the window ends it **aborted** (a run that was active
resumes in the same session next time). `{dataRoot}` is the Rootline data folder; without it
nothing starts and nothing is written. Nothing is written in the program folder: on the first
start the old `load_sim_settings.json` moves into `config.json` (renamed `*.migrated`; its log
folder setting is dropped) and `load_sim_session.json` moves to `%APPDATA%\Rootline\LOAD-SIM`.
Old files in `logs\` stay where they are.

## Protocol facts the code relies on

- **Bus:** CAN 2.0B extended frames, **125 kbit/s**, always 8 data bytes.
- **ID layout:** `error(3) | device(4) | command(6) | destination(8) | source(8)`. Device `0x0A` =
  one module; command `0x23` = read, `0x24` = write; the controller is `0xF0`; destination
  `0x3F` = broadcast. "Write module 0" = `02A400F0`, its reply = `02A4F000`.
- **Data:** bytes 0-1 = register, bytes 4-7 = value, big-endian, in **mV / mA / mW**.
- **Load mode only:** `21 10` is only ever set to `A1`. The driver refuses rectifier mode.
- **Keep-alive:** the module switches itself OFF after **10 s with no frame**; the app reads
  every 100 ms.
- **Error codes:** `0x02` command invalid, `0x03` data invalid, `0x07` address allocation still
  running (~10 s after power-up). The log shows **REFUSED** / "starting up".
- **Limits:** set-points are checked against what the module reports (`11 30`-`11 33`); until
  then the app allows up to 1000 V and 90 A.

## Not verified yet

- Tested on a python-can **virtual** bus against a fake module and a fake charger
  (`load_sim_test.py`).
  **The recovery (`recovery_test.py`) has not yet run on a real BEG module and charger:** before a
  long run, pull the CAN cable, switch the charger off and on, and kill the app once each.
- Register `11 08` read 0.902 A on the bench while a 10 A limit was confirmed: its meaning is
  unclear. The real limit is the one the module confirms.
- The status-bit table in the PDF did not extract cleanly; the alarm names in `smr_can.py`
  follow the PDF's order. Check them the first time a real alarm shows up: the category of an alarm
  (`ALARM_CATEGORY` in `recovery.py`) depends on its name being right.
- In inverter mode the module may report DC current as negative; the page shows the magnitude
  where it compares currents.
- `10AC86` (library: "Dynamic Charging Current Setpoint (Volatile)", float) is the **dynamic**
  rated current; `10AC4F` is the **fixed** one. A saved `10AC85` choice (the LED debug value)
  falls back to `10AC86`. `10 AC 14`
  / `A7` / `A9` are the **measured** phase currents (only the AC trip uses them).
- The module confirms set-points in 10 mA steps and sometimes 1 count low (bench, 2026-11-13);
  the ±20 mA confirmation window is based on that one session.
- EV Simulator:
  - It sends **0 A** while ramping, paused or finishing. The real module has not been asked
    for 0 A yet. If it refuses 0 A, the run stops with "did not confirm" and the module OFF.
  - The 3 s increase ramp and the 2 s stop ramp are first values.
