# Load_Sim: CAN connectivity guide

Everything about getting the PC talking to the module over CAN: which adapter, which cable,
which pins, what to type in the app, where the logs are, and what to do when nothing answers.

- **Short version:**
  - One bus: **CAN bus 1, 125 kbit/s**, one adapter channel ↔ the BEG1K075G module.
  - 120 Ω at both ends of the bus.
  - The app always opens the channel at 125 kbit/s, whatever adapter you use.
- **CHECK** marks something not yet confirmed on real hardware.

## 1. The bus

```
   PC --- adapter channel, 125 kbit/s ---> BEG1K075G module (Load_Sim)
```

| Bus | Speed | Device | IDs you'll see |
|---|---|---|---|
| CAN bus 1 | 125 kbit/s | BEG1K075G | `02A300F0` / `02A400F0` out, `02A3F000` / `02A4F000` in |

Don't put the module on a channel or wire that another device uses at a different speed
(e.g. a charger rig's EVCC at 500 kbit/s): nothing would work.

## 2. The adapters

### 2a. IXXAT USB-to-CAN V2 (RJ45 sockets)

- **The RJ45 sockets carry CAN, not Ethernet.** Each socket is one CAN channel:
  **"CAN 1" = channel 0, "CAN 2" = channel 1.**
- **Never plug these cables into a network switch or a PC's Ethernet port.**
- **Driver:** the Ixxat VCI 4 driver must be installed. Device Manager then lists the adapter
  under **VCI4** (e.g. "VCI4 USB-to-CAN V2 compact"). Without it python-can reports
  "The IXXAT VCI library has not been initialized".
- Pinout (CiA 303-1, from HMS/Ixxat's pinout reference):

| RJ45 pin | Signal | T568B colour (**ring it out with a meter**) |
|---|---|---|
| 1 | CAN_H | white-orange |
| 2 | CAN_L | orange |
| 3 | CAN_GND | white-green |
| 6 | shield (optional) | green |
| 7 | CAN_GND (same as 3) | white-brown |
| 4, 5, 8 | not used | - |

- **Making the cable:** cut one end off a Cat5e/Cat6 patch lead (shielded if you have one).
  - Use pins 1 / 2 / 3. Pins 1 and 2 are one twisted pair in T568B, which is what CAN wants.
  - Colours differ between T568A and T568B leads, so always check with a meter.
- **Ready-made alternative:** Ixxat's RJ45 → D-Sub 9 cable (order no. 1.04.0074.01000).
  On the D-Sub: pin 7 CAN_H, pin 2 CAN_L, pin 3 GND.
- **In the app:** Interface `ixxat`, Channel = the channel number on the adapter (`0`, `1`, ...).

### 2b. "USB-CAN Analyzer" stick (CH340)

- **What it is:** a cheap stick with a USB-serial chip (CH340).
  - It shows in Device Manager as **"USB-SERIAL CH340 (COMxx)"** under "Ports (COM & LPT)".
  - It speaks its own binary protocol at 2 Mbaud (not slcan).
- **Driver:** `usbcan_analyzer.py` in this folder.
- **Terminals:** usually marked H, L (and sometimes G): H → CAN_H, L → CAN_L, G → CAN ground.
- **Termination:** many sticks have a 120 Ω jumper or switch. **CHECK** yours, and switch it on
  if the stick is at one end of the bus.
- **In the app:** Interface **`usbcan`**, Channel = the COM port **exactly as Windows shows it**,
  e.g. `COM17`.
- **The COM number changes** when you plug the stick into another USB socket. Use the same
  socket every time; if Connect fails, check Device Manager for the current number.

### 2c. Other adapters

- `pcan`, `kvaser`, `vector` work through python-can as they are. Pick them from the Interface list.
- `virtual` is for tests without hardware.

## 3. Wiring to the module

### BEG1K075G, 9-pin signal terminal on the DC side

**Mind the numbering: pin 1 is TOP-RIGHT** (BEG how-to guide, section 5, drawing):

```
   7   4   1        1 = DC_CAN+    4 = AC_CAN-     7 = OffGridbus
   8   5   2        2 = DC_CAN-    5 = Estop       8 = N/A
   9   6   3        3 = AC_CAN+    6 = 50Hz_Sync   9 = Vcom_Gnd
```

- If you count 1-2-3 across the top row from the left, you land on **pins 7 and 4**
  (OffGridbus, AC_CAN-).
- Pin 6 is a 50 Hz sync signal.
- Any of these on the CAN pair gives a flood of stuff/form errors at every speed (section 7).

| Module pin | Signal | Connect to |
|---|---|---|
| 1 | DC_CAN+ | CAN_H |
| 2 | DC_CAN- | CAN_L |
| 9 | Vcom_Gnd | CAN ground |
| 3 / 4 | AC_CAN+ / AC_CAN- | not used, unless DC_CAN gets no answer (**CHECK**) |
| 5 + 9 | Estop | E-stop, not CAN (HARDWARE_GUIDE.md section 4) |

- **The module needs its three-phase AC (R, Y, B + PE, no neutral) powered** before it can
  work. It may not answer on CAN without it (**CHECK**).
- **The module address** is normally `00` when it's alone on its bus.

### Termination and the 60 Ω check

- **The bus needs exactly two 120 Ω resistors**, one at each end, across CAN_H and CAN_L.
- **Check with power off:** measure across CAN_H-CAN_L.

| Meter reads | Meaning |
|---|---|
| ~60 Ω | Correct (two 120 Ω in parallel) |
| ~120 Ω | One terminator missing |
| ~40 Ω | Three terminators (one too many) |
| open / very high | No terminators, or a broken wire |
| ~0 Ω | CAN_H shorted to CAN_L |

- **Cable:** twisted pair, shielded if possible. Shield to earth at **one** end only.
  Keep it away from the DC and AC power cables.

## 4. Connecting in the app

1. Start Load_Sim from the Rootline dashboard (Test Automation → Load_Sim → Launch), or run
   `Load_Sim.bat`, or `py load_sim.py`. Only one Load_Sim can run at a time.
2. In **Connection**, set:

| Adapter | Interface | Channel |
|---|---|---|
| IXXAT | `ixxat` | `0`, `1` … (the adapter's channel) |
| USB-CAN Analyzer | `usbcan` | `COM17` (whatever Device Manager shows) |
| PEAK / Kvaser / Vector | `pcan` / `kvaser` / `vector` | the vendor's channel name |

3. Module address `00`. Press **Connect**.
   - Within about 1 s: badge **Connected · off**, and "Modules answering on this bus: **00**".
   - **Identify** blinks the module's green LED for 5 s.
4. The app remembers interface / channel / address after a successful Connect, in
   `load_sim_settings.json`.

A port another program holds fails with "Access is denied": only one program can open a COM
port (or an adapter channel) at a time. Close `simple_discharge.py` or any
vendor tool that has it.

## 5. Logs: where to see what's on the wire

### In the app (the log at the bottom)

| Switch | Shows |
|---|---|
| (default) | Decoded frames: time, TX/RX, CAN ID, 8 data bytes, plain-English reading (e.g. *"mdl 00: DC voltage = 401.2 V"*). Commands, replies, AC test and automatic-load steps. |
| **Polling** | Also the keep-alive reads (10 a second) |
| **Raw serial** | **USB-CAN Analyzer only:** the exact bytes on the USB cable, both ways, before decoding. The Connection header shows counters: TX / RX frames and bytes, and **dropped** bytes. |
| Follow | Keep the newest line in view |
| Clear | Empty the log |

### On disk: the session folder (`{dataRoot}\LOAD-SIM\<YYYY-MM>\<session>\`, **Open session folder**)

A session starts at **Connect** (or **Start recording**) and ends when you disconnect and
nothing runs; see the README, *Where are my files?*

| File | Contents |
|---|---|
| `bus_NNN.log` (100 MB parts) | Every line of the log, **including** the polls; ISO time with the UTC offset |
| `raw_COMxx_NNN.log` | The USB-CAN Analyzer's raw serial bytes, both ways, in hex. Capped at 50 MB a day. |
| `events.log` | Starts, stops, alarms, recoveries |
| `recording_NNN.csv` | **Data & logs → Start recording**: every live value at a set interval, no test needed |
| `ac_test_NNN.csv` | One CSV per AC test sequence |

- Long runs: bus logs past 3 GB lose the oldest parts of this session (listed in
  `session.json`; CSVs and other sessions never); writing pauses under 1 GB free disk; CSVs
  split every 500,000 rows.
- **Written as it happens:** each line is flushed immediately, so you can read the files while
  the app runs and after a crash. A write error shows **LOGGING FAILED** and fails the session.

## 6. Reading the raw bytes

### USB-CAN Analyzer serial framing

- **Setup** (sent once on Connect): `AA 55 12 07 02 … <checksum>`: speed `07` = 125k,
  `02` = 29-bit IDs.
- **A CAN frame:** `AA <info> <ID, 4 bytes, low byte first> <data> 55`.
  - `info` = `E0` + number of data bytes, so `E8` = a 29-bit frame with 8 bytes.
  - Example: `aa e8 f0 00 a3 02 11 01 00 00 00 00 00 00 55` = ID `02A300F0`, data
    `11 01 00 00 00 00 00 00`, which reads "read DC voltage from module 00".

### Module CAN messages (decoded)

| ID | Meaning |
|---|---|
| `02A3 00F0` | PC → module 00: **read** |
| `02A4 00F0` | PC → module 00: **write** (set) |
| `02A3 F000` / `02A4 F000` | module 00 → PC: the reply |
| `02A4 3FF0` / `02A4 F03F` | the `10 02` system current, sent as broadcast, and the module's answer (NPI grid-on script) |

- **Data bytes 1-2** = which setting: `11 01` DC voltage, `11 02` current limit, `11 32`
  cut-off, `11 10` on/off (or status, when read), `21 10` mode (always `A1` = load),
  `11 26` automatic switching (`A2`).
- **Data bytes 5-8** = the value, in mV / mA.
- **The module's reply to a write is its confirmation.** The app shows it ("Current limit
  (confirmed)", "ON / OFF (confirmed)"), and the automatic load waits for it before going on.
- **"REFUSED" in the log** = the module rejected it: data invalid (out of range), or still
  starting up (it allocates its address in the first ~10 s after power-on).
- **The module switches itself off after 10 s without a frame.** The app's 100 ms polling is
  what keeps it alive.

## 7. Troubleshooting

| Symptom | Likely cause | Fix |
|---|---|---|
| Connect: "could not open … cannot find the file" | The COM port number changed, or the stick is unplugged | Device Manager → Ports → use the current COMxx |
| Connect: "Access is denied" | Another program has the port: a second app, the vendor tool, or a test script | Close it. Only one program per COM port. |
| Connect fails on `ixxat`: "VCI library has not been initialized" | The Ixxat VCI driver is not installed | Install the Ixxat VCI 4 driver; Device Manager should then list the adapter under VCI4 |
| Badge **"No ACK on the bus"**; log: "Send failed (canChannelSendMessage timed out) -- adapter state PASSIVE" (IXXAT, 2026-11-13: 920 reads queued, 0 replies, then only timeouts) | **No node on the wire acknowledges.** Most likely the cable is in the other IXXAT socket: **"CAN 1" = channel 0, "CAN 2" = channel 1**. | Move the cable or change the Channel. Then check H/L, the 60 Ω, the module's AC power, and the pins (DC_CAN 1-2). The badge clears by itself once the bus acknowledges. |
| Console floods with "CAN bit stuff error" / "CAN form error" / "CAN error: data overrun"; 0 frames received (bench, 2026-11-13: 0 clean frames and continuous stuff/form errors at every speed from 20k to 1M, with 60 Ω correct) | **The signal on the pair is not valid CAN**, so it's not a speed setting. Usually the wrong module pins (pin 1 is top-right, section 3), or a non-CAN signal (50 Hz sync, OffGridbus) on the pair. | With the cable off the IXXAT and the module's AC on, measure each wire to Vcom_Gnd (pin 9): **CAN_H ≈ 2.5-3.5 V, CAN_L ≈ 1.5-2.5 V**, both steady. Anything else (0 V, 5 V, AC on the meter) means a wrong pin. Then rewire to pins 1 / 2 / 9 and try H/L swapped. The app summarises these errors once every 10 s in the log. |
| "No reply from module 00", Raw serial shows TX only (RX 0) | No AC on the module, H/L swapped, no termination, or wrong CAN pins | Power the module's AC, check the 60 Ω, swap H/L, then try AC_CAN pins 3-4 |
| Raw serial: RX bytes rising but "dropped" rising too, few RX frames | The stick isn't the CH340 Analyzer firmware, or the serial speed is wrong | Note the exact stick model; the driver may need adjusting |
| Answers come from another address (e.g. `01`) | The module took another address | Type that address in "Module addr" and reconnect |
| Log shows "starting up (address allocation)" | The module is still allocating its address after power-up | Wait 10 s |
| "REFUSED (data invalid)" | Set-point outside the module's range | Check "Module range" on the Live card |
| Automatic load stops: "did not confirm the current" | The module never answered the 11 02 write (or answered another value) | Check the log for the 11 02 frames and their replies; check the module's range and alarms |
| Module switches off by itself after ~10 s | No CAN frames reaching it: the app was closed, the bus dropped, or the adapter unplugged | Reconnect. This is the module's own safety. |

## 8. Self-tests (no hardware needed)

```bash
py load_sim_test.py
py usbcan_analyzer.py
```

- **`load_sim_test.py`:** a fake module on virtual CAN and a fake charger over BLE: the BLE
  decoding, the AC → DC calculation, the AC test, the automatic load and its safety stops.
  It writes to `%TEMP%` (its own Rootline config and data folder), never to the program folder.
- **`usbcan_analyzer.py`:** checks the USB-CAN Analyzer framing over a serial loopback.

## 9. Status (2026-11-13)

| Item | Status |
|---|---|
| IXXAT through python-can | On the bench PC: Ixxat VCI 4 installed, channel 0 opens at 125 kbit/s |
| USB-CAN Analyzer driver | Framing proven on a loopback. **Not yet seen answering a real module.** |
| Module protocol | From the Infy V1.05 PDF, tested against fake modules. Alarm-bit names **CHECK**. |
| Automatic load (BLE) | Tested against a fake module and a fake charger. **Not yet run on real hardware.** |

Sources:
- [HMS/Ixxat CAN connector pin assignments](https://www.hms-networks.com/de/support/tech-support/kb-articles/26602569633426-CAN-Steckerbelegung)
- Infy "BEC/BEG CAN Communication Protocol V1.05" and "BEG1K075G How-to Guide A00"
