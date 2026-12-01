# Load_Sim: hardware guide

How to wire the one Infy BEG1K075G module (the "SMR") that Load_Sim drives as its load.

- Ratings below are **starting points to check against the datasheets** and your site's
  electrical rules. They are not a certified design.
- Anything marked **CHECK** could not be confirmed from the documents in this folder.

## 1. The system on one page

```
   DC source (e.g. an SMR group, or a lab supply)
          DC+            DC-
           |              |
       [F1 DC fuse]       |            floating: never to PE
           |              |
        +--v--------------v--+
        |   BEG1K075G        |  CAN bus 1, 125 kbit/s
        |   (Load_Sim)       |<--------------------------- PC (Load_Sim app) <-- BLE --> charger
        +---------+----------+                              CAN adapter, 1 channel
                  | AC: L1 L2 L3 + PE (NO neutral)
              [Q1 MCB] -> [KM1 AC contactor] -> AC bus (grid connected) -> charger under test
```

In load (grid-inverter) mode the module takes DC from its DC port and feeds it to the AC bus.
In the AC charger test and the automatic load, that AC bus feeds the charger's AC input.

## 2. Bill of materials

| # | Part | Rating to look for | Qty | Notes |
|---|---|---|---|---|
| 1 | Infy BEG1K075G bidirectional module | 22 kW, DC 150-1000 V (**CHECK** datasheet) | 1 | The app reads its real limits on connect ("Module range") |
| 2 | DC fuse F1 | 1000 V DC rated (gPV / aR), ~100 A | 1 | Size to your cable and the module limits |
| 3 | DC cable | 1000 V DC insulated (e.g. 1.5 kV DC solar cable), ~25 mm² | - | Check your installation standard |
| 4 | AC MCB Q1 | 3-pole, 40 A, C curve | 1 | ~22 kW at 400 V ≈ 32-35 A per phase |
| 5 | AC contactor KM1 | 3-pole, ≥ 40 A AC-3 | 1 | Lets the E-stop cut the AC side |
| 6 | RCD | Type B (inverters can leak DC), if your site needs one | 1 | **CHECK** with your electrician |
| 7 | CAN adapter | 1 channel (e.g. IXXAT USB-to-CAN V2) | 1 | Not shared with another device at a different speed |
| 8 | CAN cable + 120 Ω terminators | twisted, shielded pair | 1 bus | 120 Ω at **both** ends |
| 9 | E-stop | mushroom, 1 NC + 1 NO contacts | 1 | Section 4 |
| 10 | DC meter (independent) | shunt + meter, or a power analyser | 1 | To check the module's readings |
| 11 | Bluetooth on the PC | built-in or a USB dongle | 1 | For the automatic load (charger rated current over BLE) |

## 3. CAN wiring

**The module's 9-pin signal terminal** (BEG how-to guide, section 5). **Pin 1 is TOP-RIGHT:**

```
   7   4   1        1 = DC_CAN+    4 = AC_CAN-     7 = OffGridbus
   8   5   2        2 = DC_CAN-    5 = Estop       8 = N/A
   9   6   3        3 = AC_CAN+    6 = 50Hz_Sync   9 = Vcom_Gnd
```

- Start with **DC_CAN (pins 1-2)**, with CAN ground to pin 9. If nothing answers within a
  second, move to AC_CAN (pins 3-4) (**CHECK** which CAN the PC talks on: the guide's wiring
  diagram shows the controller on both).
- **IXXAT adapter (RJ45 = CAN, not Ethernet),** CiA 303-1:

  | RJ45 pin | Signal | Goes to (module 9-pin terminal) | T568B colour (**check with a meter**) |
  |---|---|---|---|
  | 1 | CAN_H | pin 1 DC_CAN+ | white-orange |
  | 2 | CAN_L | pin 2 DC_CAN- | orange |
  | 3 | CAN_GND | pin 9 Vcom_Gnd | white-green |
  | 6 | shield (optional) | cable shield, one end only | green |
  | 7 | CAN_GND (same as 3) | - | white-brown |
  | 4, 5, 8 | not used | - | - |

  - **Never plug this cable into a network switch or a PC's Ethernet port.**
  - Or use Ixxat's RJ45 → D-Sub 9 cable (1.04.0074.01000): pin 7 CAN_H, pin 2 CAN_L, pin 3 GND.
- **Termination:** 120 Ω at both ends, one at the adapter and one at the module. With power
  off, a meter across CAN_H-CAN_L should read about **60 Ω**. Without them, frames get lost and
  the module drops out after 10 s.
- **Cable:** twisted, shielded pair. Ground the shield at one end only. Run it away from the
  DC and AC power cables.
- **Module address:** alone on its bus, it is normally `00`. The app shows the address that answers.

## 4. Power wiring and safety

- **DC+ and DC- float.** Never connect DC- (or DC+) to PE anywhere.
- **No neutral in on-grid mode.** The BEG guide (1.1) says not to connect the module's neutral
  to the grid; wire L1, L2, L3 and PE only.
- **Keep the grid connected on the AC bus** (the AC charger test's own instruction): the module
  runs as a grid-connected inverter.
  - If the module ever pushes more than the bus draws, that is grid export. **CHECK** your
    site's rules. Islanding detection is OFF by default in the module (register `21 14`).
- **E-stop**, hardwired so it works even if the PC has crashed:

  | E-stop contact | Does |
  |---|---|
  | NC | Cuts the coil of KM1, so the module loses AC |
  | NO | Shorts **pin 5 to pin 9** on the module (module ESTOP), so it shuts down within 2 ms |

  - **The module ESTOP latches.** After it is used, the module stays stopped (yellow LED) until
    you switch its power off and on again (BEG guide, section 5).
- **Software safety in the app:** only load mode is ever sent; ON needs load mode and set-points
  first; the AC test and the automatic load switch the module OFF on any alarm, lost reply or
  invalid reading and wait for the OFF confirmation; closing the app sends OFF; the module
  switches itself off after 10 s without CAN.

## 5. Bring-up order

Do these in order. Don't skip a step because the previous one "looked fine".

1. **AC only, no DC.**
   - Power the module. In the app, Connect, press **Identify**, and check the module blinks.
   - Check "Module range", firmware and the alarm list.
2. **On a DC source.**
   - A DC *source*, e.g. 300 V with a 5 A limit, on the module's DC port.
   - In the app: sink 3 A, cut-off 250 V, Apply, Power ON.
   - Check the current flows: the source shows +3 A, the module about -3 A, and AC power goes back.
3. **E-stop test.** Press it with step 2 running. Check KM1 opens, the module stops and needs a
   power cycle afterwards, and the app shows it as not answering or in alarm.
4. **Automatic load, small.** Connect the charger over BLE, pick single- or three-phase, set a
   low current limit (a few amps) and the cut-off a little below the DC source, then
   **Start automatic load**. Compare the app's readings with your independent meter, then
   raise the limit step by step.
