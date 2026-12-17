# Bluetooth ATE Dashboard

Runs on **Windows 10/11 only** (Python 3.12). On another OS it stops with a message saying so.

Desktop tool for BLE validation of EV charger units: scan for nearby devices, select the
unit under test, connect / disconnect, and verify the configured GATT characteristics.

**Header:** Software Update, Software No Ack, Firmware Brownout, Brownout No Ack, BLE_APP and
Info.

**Current scope:** discovery, connection, GATT verification, a TX/RX terminal, and a
configurable command library with response parsing, BLE software update, and the Firmware
Brownout automation (repeated update + version verification with a PDF report).

## Requirements

- Python 3.12
- A Bluetooth Low Energy adapter, turned on
- Windows 10/11 (Rootline supports only Windows; Bleak itself is cross-platform)

## Setup and run

```powershell
cd Test_Automation\Bluetooth
python -m venv .venv
.venv\Scripts\python.exe -m pip install -r requirements.txt
.venv\Scripts\python.exe main.py
```

Or double-click `Bluetooth.bat`, which creates the environment on first launch.

## Usage

1. Click **Scan**. Devices appear live with name, address and RSSI. Set the scan length with **Duration**, or stop early with **Stop**.
2. Narrow the list with the filter box or **Named devices only**. Click a column header to sort (e.g. by RSSI).
3. Select a device and click **Connect**, or double-click the row. Any running scan stops first.
   You can **Cancel** while the connection is in progress.
4. The header pill shows **Connected** only once the link is established. The app then
   verifies the configured characteristics and subscribes to RX notifications:

   | Role | UUID | Must support |
   |------|------|--------------|
   | TX (host → device) | `49535343-8841-43F4-A8D4-ECBE34729BB3` | write or write-without-response |
   | RX (device → host) | `49535343-1E4D-4BD9-BA61-23C647249616` | notify or indicate |

5. The **Terminal** opens on the right. The chips show **TX ready** and **RX listening**.
   - Commands are entered as **Hex** by default, e.g. `10 AC 52 00`, with no line ending.
     Press **Enter** (or **Send**) to write them to TX. Use **Up/Down** to recall earlier commands.
   - Switch **Hex → Text** to send ASCII commands. A line ending (None, CR+LF, CR, LF) is
     added only in Text mode.
   - Change the defaults with `DEFAULT_INPUT_FORMAT` and `DEFAULT_LINE_ENDING` in `ble_ate/config.py`.
   - Data from the device on RX appears as `RX ←` lines. Notifications that arrive close
     together are merged into one line. Binary data is always shown as hex. Tick
     **Hex view** to show everything as hex.
6. Click **Disconnect** to end the session.

**Auto-reconnect:** if the link drops without a manual Disconnect, the app keeps
reconnecting to the same device. It backs off 1 → 2 → 3 → 5 s and then retries every 5 s,
until the device is back or you press **Stop reconnecting**. While it waits, sending is
disabled and the terminal history is kept. A command that was waiting ends as
"Disconnected". When the link is restored, the characteristics are verified again and RX
is re-subscribed. Configure it with `AUTO_RECONNECT` and `RECONNECT_DELAYS_S` in
`ble_ate/config.py`.

## Commands

Frames are `[header: 3 bytes][function: 1 byte][payload]`. The function byte is `00` = Get
or `01` = Set. Responses echo the header and function, and only the bytes after those four
are parsed.

- **Commands** opens the command library. This button is no longer in the header (removed
  2026-12-11), so edit your command list (see [Where are my files?](#where-are-my-files)) directly;
  the terminal's command list still uses it. Use it to add, edit and delete commands,
  then **Save**. Each command has a name, description, header, default function,
  cardinality and data type, plus the parsing options its type uses:

  | Data type | Options | Example |
  |-----------|---------|---------|
  | String | format: dot-joined decimals, ASCII/UTF-8, or hex | `23 27 04 04` → `35.39.4.4` |
  | Float | byte order, decimals, unit; 4 bytes (IEEE 754 32-bit) or 8 bytes | `43 63 72 F2` → `227.449 V` |
  | Decimal | byte order, signed, scale, decimals, unit; 1–8 bytes | `FF 9C`, signed, ×0.1 → `-10.0` |
  | Boolean | any non-zero byte = True | `01` → `True` |

  **Payload length** (0 = any) rejects responses of the wrong size. The **Test** box parses
  a pasted sample response before you save.
- The library is stored in `%APPDATA%\Rootline\BLE-ATE\commands.json`, which is versioned JSON
  written atomically. Until you save one, the shipped `data/commands.json` is read (never written).
  It is seeded with Software Version and R Phase Voltage. Fields the app doesn't recognise
  are kept, and an unreadable file is moved aside and reported rather than lost.
- **Run a saved command:** pick it in the terminal's **Command** bar and click **Get**.
  **Set…** is enabled only for Read & Write commands. It takes a value and encodes it with
  the command's data-type rules, or takes a **raw hex payload**.
- **Run a manual frame:** type it in Hex mode, e.g. `10AC5200`. If the header belongs to a
  saved command, the reply is parsed with that command's settings. Otherwise the raw payload
  is shown.
- Every run shows `TX →`, the raw `RX ←` and a result line: `✓ Software Version: 35.39.4.4`,
  or `✕` with the reason. Possible failures are timeout (3 s, `COMMAND_TIMEOUT_MS`),
  mismatched header/function, incomplete response, parse error, send failure and
  disconnect. A reply with the wrong header is noted but doesn't end the wait, so the right
  reply can still arrive. One command runs at a time.
- Set replies are shown raw ("Acknowledged; payload …"), because the protocol doesn't define
  a format for them. A reply of `FF FF FF FF` is reported as **Device error**.
- **Two reply forms:** chargers answer either in raw bytes (`10 AC 52 00 23 27 04 05`, seen on
  35.39.x) or as the same value in hex text (`10AC52002320093D`, 16 bytes, seen on 35.32.x).
  Commands and firmware updates accept both. The terminal and the packet trace show what
  actually arrived, so on a text charger an ACK appears as `30 30 43 43 (4 B)`, not `00 CC`.

### Charger Technical Sheet import

**Commands → Import sheet…** reads `Charger_Technical_Sheet.xlsx` (it needs `openpyxl`, which
is listed in `requirements.txt`). It adds commands whose header + function are new.
Commands already in the list are never overwritten. Then click **Save**.

- **Functions:** sub byte `00` Get, `01` Set, `10` Get Low, `02` Set Low. **Get** sends the
  command's read function and **Set…** its write function.
- **Access:** RO → Read Only, RW → Read & Write, WO → Write Only (Get disabled). A missing
  GET or SET example in the sheet overrides the Access column, and the description says so.
- **Types** come only from the Worked Examples, Data Types, State Codes, Alarm Bit Map and
  CAN sheets, or from replies confirmed on the DUT. The Value Type column is filled down and
  is ignored. Every other command imports as **raw hex** with a note saying so. Change the
  type in the editor once it's confirmed.
- **New types and formats:** Enum (Charger State 0x67, phases, LED…), Bitmask (Alarms 0x39:
  first 32 bits via Get, last 32 via Get Low), RTC time/date, and dotted IP addresses.
- `GET_DATA_PADDING` in `config.py` (default 0) appends `00` bytes to Get frames. Set it to 4
  to send the sheet's 8-byte form `10 AC CMD 00 00 00 00 00`. The DUT answers the 4-byte form.

## Software update

**Software Update** (top right) opens the update window. It shows the charger's connection
state. Click **Browse…** to choose a firmware image (`.bin`, `.hex`, `.srec`/`.s19`, or
any file). The browser opens in `firmware/` first, then wherever you last picked a file.
The window then shows the file name, type, size, modification time, CRC32 and SHA-256, so
you can confirm it's the right image. The selection is also written to the activity log.
Empty, unreadable or oversized files (over `FIRMWARE_MAX_BYTES`, 16 MB) are rejected,
and the previous selection is kept.

**Start update** sends a `.bin` image to the connected charger after you confirm. The
procedure follows `BLE_OTA_Protocol.md`, the firmware developer's description of the
charger's update logic. That flow is **BLE OTA mode 1** (acked) of
`New_No_Ack/App_Team_BLE_OTA_Spec.md` §7. Firmware 35.32.10.1 and later defaults to mode 0, so
Software Update and Firmware Brownout select mode 1 first:

| Step | TX | Expected RX |
|------|----|-------------|
| MODE (select mode 1) | `10 AC E7 01 00 00 00 01` | `10 AC E7 01 .. .. .. 01` (byte 7 = mode in force) |
| ARM | `10 AC 41 01 00 00 00 00` | the same frame (echo) |
| INIT (delete any old image) | `03 20 20` | `00 CC` |
| FILE INFO | `0B 00 21 00 00 00 00 <size BE 4> 00 <CRC-32 BE 4>` (16 bytes) | `00 CC` |
| SYNC | `03 23 23` | `00 CC 03 40 40` |
| START data phase | `CC 00 00 00 00` | none: the app waits 200 ms |
| DATA, 248-byte blocks | `FB 00 24` + 248 bytes | `00 CC` |
| DATA, then 4-byte pieces | `07 00 24` + 4 bytes | `00 CC` |
| VERIFY + reboot | `03 25 25` | `24 24 24` then the link drops, or just the link drop (success); `EE EE` (CRC mismatch) |

- **Mode reply:** byte 7 = `01` carries on. `00` means an earlier update is still armed; the
  app waits 12 s and asks again, for up to 72 s, then fails before ARM. No reply after
  `OTA_ARM_RETRIES` attempts (3 s each) means firmware older than 35.32.10.1, which has no
  modes. The app logs a warning and carries on with ARM.
- **START** uses the new documents' 5-byte form `CC 00 00 00 00`, which gets no reply. The app
  waits 200 ms after it. `BLE_OTA_Protocol.md` had an 8-byte form answered by
  `00 00 00 00 00`; if older firmware still sends that reply, the app discards it.
- **After the last data packet** the app sends `03 25 25` straight away, as in the mode 1
  sequence. `BLE_OTA_Protocol.md` sent SYNC + START again first. Byte 1 of data packets is
  `00` (it was a checksum, which the charger never reads), and FILE INFO uses the new documents'
  `0B 00 21 00 00 00 00 …` (the old `DB` and `28` bytes are not read either).

- The charger silently drops any packet that doesn't start with `03`, `0B`, `FB`, `CC` or
  `07`. That's why the tail goes in 4-byte pieces, and why the image is padded with `FF`
  to a multiple of 4 bytes. Each packet must arrive in one write, so the link must allow
  251-byte writes (MTU ≥ 254). The app checks this before starting.
- The CRC is standard CRC-32 (zlib) of the bytes sent, the same value the window shows
  for the file.
- **Stop-and-wait:** each packet waits for `00 CC`. Mode 1 has no packet numbers, so if
  `00 CC` doesn't arrive within 2 s (`OTA_PACKET_TIMEOUT_S`, from the specification) the
  update restarts from `03 20 20`. The packet is **never resent**, because if only the ACK
  was lost the charger would store it twice and reject the image with `EE EE`. Mode and ARM
  are not repeated. Software Update restarts up to `OTA_PACKET_RETRIES` (3) times. Firmware
  Brownout restarts 0 times (`BROWNOUT_PACKET_RETRIES`); it sends the whole firmware again
  as a retry instead.
- **End:** after `03 25 25` the charger checks the CRC. If it matches, new firmware replies
  `24 24 24` and resets 0.5 s later; older firmware resets without replying. Either way the
  BLE link drops, which means success. The app waits for the drop before reporting. The
  charger then installs the image (about 20–40 s). The app reconnects automatically and reads **Software Version** (`10 AC 52`) to
  confirm. `EE EE` means the image was rejected. No drop and no error within 15 s is
  reported as unconfirmed.
- `EE EE`, `EE AA` (charger timeout), a lost link before VERIFY, Disconnect and **Cancel
  update** all stop the update. The charger discards a partial file (on its own after 10 s
  without data; 60 s on firmware before 35.32.10.1) and keeps its current firmware.
- **Speed:** one packet per connection interval. The DUT uses 60 ms, about 4 KB/s, so about
  3 min for 700 KB. The app asks Windows for 15 ms (`OTA_FAST_LINK`), but the DUT has kept
  60 ms so far.
- During the update, RX goes only to the update, and terminal and command sends are paused.
  Stages go to the activity log.
- **Packet trace:** the window's **Packet trace (TX / RX)** panel shows every packet live.
  Each line has the step, the data packet number, the image address it carries and the
  attempt:

  ```
  15:25:29.412  TX     DATA #42/2950 @0x0028A8      FB 3C 24 01 02 … (251 B)
  15:25:29.471  RX     DATA #42/2950 @0x0028A8      00 CC (2 B)
  15:25:31.475  RETRY  DATA #43/2950 @0x0028A0      Data packet #43 …: no ACK (00 CC) within 2 s - … restarting the update from 03 20 20 (1/3) …
  15:28:10.002  FAIL   VERIFY                       CRC verification failed: EE EE … - cause: the CRC of the stored image does not match …
  ```

  RETRY and FAIL lines say *why*. Possible causes:

  - a packet or its ACK was lost (the update restarts; the packet is not resent)
  - more bytes than declared, or a storage error (EE EE during data)
  - a CRC mismatch (EE EE at VERIFY)
  - the charger stored nothing for too long (EE AA)
  - an earlier update still armed (the mode stays 0)
  - an out-of-sequence reply
  - the link dropped
  - the charger never armed
  - Windows write errors
  - cancellation

  Filters show retries and failures only, or full packet bytes. Every line, with full
  bytes, also goes to the app log `BLE-ATE.log` (`ble_ate.ota.trace`; turn it off with
  `OTA_TRACE_LOG`).
- **Gap between data packets** is the minimum time from one packet to the next (default
  50 ms). Each packet still waits for its ACK, so the gap only adds a wait when the ACK comes
  back sooner than that. 0 ms adds no wait.
- All timeouts and retry counts are `OTA_*` values in `ble_ate/config.py`.

## Firmware Brownout

**Firmware Brownout** (top right) runs the software update in a loop. It checks that the
charger accepts, installs and reports the expected firmware version, for every
firmware in a sequence, for N cycles.

1. Under **Firmware sequence**, add one row per firmware. Each row needs a `.bin` file
   (**Browse…**) and the **Expected version** the charger must then report, e.g. `35.39.4.4`.
   A leading `V` is ignored. Use **+ Add another firmware** for more rows.
2. Set the **Brownout cycle count**. The estimate assumes about 4 KB/s, plus about 45 s per
   update for the reboot, reconnect and version read.
3. Connect to the charger, then click **Start automation**.

**Gap between data packets** works as in Software Update. It is listed in the report's event
timeline. The sequence, cycle count and gap are remembered in Rootline's `config.json`
(`tools.BLE-ATE.brownout`).

Each run is a Rootline session: **Start automation** needs the Rootline data folder (it asks for
it if it isn't set, and nothing starts without it). A stopped run ends **aborted**, an error that
ends the run **failed**, otherwise **completed** (a FAIL verdict is a result, not a failure).

**How it runs:**

1. **Read the current version.** The app reads **Software Version** (`10 AC 52`). If the
   charger already runs one of the sequence's versions, the sequence starts at the *next*
   firmware, so the same version isn't flashed twice in a row.
2. **Send each firmware.** Each firmware goes through the same BLE OTA procedure as
   Software Update.
3. **Verify it.** After the charger reboots and the app reconnects, the app reads Software
   Version and compares it with the expected version. PASS moves on to the next firmware.
   After the last firmware, the next cycle starts.
4. **Retry on failure.** A failed transfer, a version mismatch, no reconnect within 5 min,
   or no version within 3 min resends the same firmware. Each resend counts as a retry.
5. **Record a FAIL.** After `BROWNOUT_MAX_RETRIES` (3) retries, the firmware is recorded as
   FAIL and the run continues with the next firmware. Set `BROWNOUT_STOP_ON_FAIL` to stop
   instead.
6. **Recover the link.** If auto-reconnect gives up, the automation reconnects to the
   charger itself every 5 s.

**Stop automation** cancels a transfer in progress. The overall result is:

- **PASS** if every verification passed.
- **FAIL** if any firmware failed.
- **STOPPED** if you stopped the run.

**While it runs:**

- The event log on the right lists every step: info, success, warning and error.
- Every **packet retry** and **transfer failure** appears in the event log as it happens,
  with its location (`DATA #43/2950 @0x0028A0`) and cause.
- The **Packet trace (TX / RX)** tab shows every packet, as in Software Update.
- Every TX and RX, with full bytes and a header line per transfer, is also written live to
  `<session>_trace.log` in the run's session folder.
- The progress panel and the report count **packet retries** separately from firmware
  retries. A packet retry is a mode-locked wait, an ARM resend, or a restart from `03 20 20`
  (0 restarts by default).
- Terminal commands still work between transfers.
- Software Update's **Start** is disabled.

**Report:** at the end, a PDF is saved to `<session>_report.pdf` in the session folder.
**Generate report…** saves another one there at any time (never overwriting); **Open session
folder** shows it. The PDF contains:

- A summary and statistics: verifications, passed, failed, retries and success rate.
- The firmware sequence, with each file's path, size and CRC32.
- The verification history.
- The full event timeline.
- The final result.

Closing the app during a run asks first, then stops the run and saves the report.
All timings are `BROWNOUT_*` values in `ble_ate/config.py`.

## Software No Ack and Brownout No Ack

**Software No Ack** and **Brownout No Ack** (top right) update the charger with **BLE OTA mode 0**
(firmware SD 35.32.10.2 / NAND 35.39.5.2 and later). The specification is in `New_No_Ack/`:
`App_Team_BLE_OTA_Spec.md` (the contract), `BLE_OTA_MODE.pdf` (the firmware team's definition)
and `4_Validation_Python_BLE_OTA_Guide.md` (Python reference and test cases). **Software Update**
and **Firmware Brownout** use mode 1, the acked 248-byte frames (see Software update).

Mode 0, in short:

1. `10 AC E7 01 00 00 00 00` selects mode 0; byte 7 of the reply must be `00`. Otherwise an earlier
   update is still armed: the app waits 12 s and asks again (for up to 72 s).
2. `10 AC 41 01 …` arms the update. `FF FF FF FF` means busy (charging, or ~10 s after a reboot):
   retried every 3 s for up to 60 s.
3. Handshake `03 20 20` → `00 CC`, `0B 00 21 …` (real size and CRC-32, big-endian) → `00 CC`,
   `03 23 23` → `00 CC 03 40 40`, each within 2 s, else the handshake restarts from `03 20 20`
   (3 attempts). Then `CC 00 00 00 00` and 200 ms.
4. Data packets `LL LL 24 NN NN <payload> CC CC` back to back, one write with response at a time.
   Each carries a packet number and a CRC-16; payload = min(502, MTU − 10), one size per transfer.
   A good packet gets no reply. The charger NACKs a lost or damaged one (`00 EE NN NN`) and the app
   resends **from that packet on** (go-back-N). A NACK for the packet just resent is ignored for
   500 ms (stale).
5. `03 25 25`: `24 24 24` = file CRC-32 passed, the charger reboots and installs (about 1 minute);
   `EE EE` = refused; `00 EE NN NN` = resend from NN, then `03 25 25` again. No reply in 6 s: sent
   again, up to 4 times. A disconnect right after it most likely means it passed: the version
   read after the reconnect confirms it.

The image is sent as it is: it is not padded. Only the CRC-32 covers the file padded with `FF` to a
multiple of 4, as the charger computes it. There is no gap setting: the write responses pace the
transfer (about 51 s for 712 KB at a 15 ms connection interval, about 3 min at Windows' 60 ms).
All timeouts and retry counts are the documented values, in `ble_ate/ota/protocol_no_ack.py`.

- The packet trace shows every frame with its packet number as sent (from 0, as in the charger's
  NACKs and serial log). Each go-back-N is a RETRY line; Brownout No Ack counts them as packet retries.
- `EE EE` at `03 25 25` (the charger received the file and refused it) is a FAIL at once in Brownout
  No Ack, as a CRC rejection is in Firmware Brownout. Other failures are retried.
- Brownout No Ack keeps its sequence and cycle count in `config.json`
  (`tools.BLE-ATE.brownout_no_ack`; the shipped defaults are `data/brownout_no_ack.defaults.json`).

### Validating mode 0 on a charger

`validation/` runs the 27 cases of the validation guide (section 7) with the same sender:

```
.venv\Scripts\python.exe -m validation.ble_ota_mode0 --address AA:BB:CC:DD:EE:FF --file app.bin
```

Keep the charger's serial log (Docklight) running. By default the cases that should complete use the
guide's wrong-CRC trick (section 6): the charger receives the whole file, replies `EE EE` and installs
nothing; its log's "calculated" CRC must equal the file's CRC-32, which the report prints. `--install`
installs for real instead. Case 25 installs, and case 27 (arm right after boot) needs to run right after it.
Case 26 needs a charging session started by hand (`--cases 26 --charging`). After a failed or aborted
case the run waits 65 s for the charger's watchdog (`--settle`). The report (`.md`) and log go to `logs/`.
`--simulate` runs the same cases against a simulated charger (`validation/mode0_sim.py`, a model of the
documents, not of the firmware); `tests/test_no_ack_validation.py` does that on every test run.

Only one update or brownout can run at a time; the others have **Start** disabled.

## BLE Command Function

> **Not in the header since 2026-12-11.** BLE_APP replaces it. The package stays in the code
> because BLE_APP reuses its request engine (service, bridge, codec, registry, settings).

**BLE Command Function** shows every command of the UART/BLE command sheet as a
button, grouped into 20 categories. It follows `BLE_Command_Function_Implementation_Spec.md`.
The buttons come from `ble_ate/command_function/registry/ble_commands.json`, which is the spec's
Appendix B copied verbatim (231 commands); none are hard-coded.

- **Opening it sends nothing.** Without a connected charger the window is offline: you can browse
  every command, and all sending is disabled.
- **Buttons** read `<code> <name>`, with the access badge (RO / RW / WO / ACTION / UNDEFINED), an
  amber **ECHO** badge for commands that are only echoed on SpinAir LC, and ⚠ when the command
  asks for confirmation. Colours: RO neutral, RW teal, WO and ACTION orange outline, UNDEFINED grey
  dashed.
- **Search** filters by code, name or category. **Show other-model commands** shows the 30
  commands that SpinAir LC firmware doesn't have, disabled. **Advanced** allows SET on commands
  whose access the sheet doesn't define, and Send raw on other-model commands.
- **Click a command** to open its panel with the sheet's fields (blank ones read "Not specified
  in the command sheet") and its controls:

  | Control | What it does |
  |---|---|
  | GET | Sends the GET and decodes the reply by data type (Section 6.4 decoders: alarm bits, gun states, CP state, versions, time, date, duty, kWh). Unknown encodings show raw hex plus "encoding not confirmed" |
  | SET / SET + Verify | Encodes the value per `set_input`. Verify reads it back and compares (PASS / FAIL). 0x94, 0x95, 0xE3 and 0xE4 are always read back, as the charger may clamp them |
  | SET (text) | Splits the text into frames as the sheet describes and shows them before sending |
  | Send | Action commands; selector values come from the sheet text |
  | Raw frame | 8 hex bytes, pre-filled from the last control used. **Send raw** sends exactly those |

- **Read all** in a category header reads every active, GET-capable command in it. 0x5C, 0x68,
  0x70 and 0xE2 are skipped, as reading them changes something or needs input.
- **Session (0x3C BLE_START)** sends start or stop with the D5 byte you type. How the 7-digit
  password maps to D5 is not documented, so the byte is sent as typed. Other commands are not
  blocked.
- **Sequences** tab: serial number + BLE name (0x4B), BLE name (0x5B), appointment charging,
  Wi-Fi scan and join, and save / restore factory defaults.
- **All Command Test** tab: sends every command one by one, then shows a verdict for each, to
  check that the charger implements the command set. Connect (and start the 0x3C session if the
  charger needs one), then **Start test**.

  | Test | What is sent | Verdict |
  |---|---|---|
  | GET | Every GET sub-index the sheet lists (212 tests on 183 commands); text identities read all their sub-indices as one test | **PASS** = a reply for that request that decodes (an exact echo for Echo-only rows). **FAIL** = no reply, a reply for another request, or an error. **REJECTED** = `FF FF FF FF` |
  | SET write-back (option, off by default) | GET the value, SET those same 4 bytes, GET again (69 tests). The configuration doesn't change | **PASS** when the charger accepts it and reads back the same bytes |
  | Not sent | Actions, reboots, commands the sheet asks to confirm, text written over several frames, Echo-only SETs, GETs that change state (0x5C, 0x68, 0x70, 0xE2), other-model commands | **NOT RUN**, with the reason |

  A rejection of a command whose access the sheet doesn't define (or of an other-model command,
  when included) is **NOT SUPPORTED**, not a failure. The overall verdict is **PASS** when nothing
  failed or was rejected. **Stop** ends the run; tests not reached are **STOPPED**. The run also
  stops when 10 tests in a row get no reply (**Stop after**), or when the link drops. **Problems
  only** shows the FAIL, REJECTED and NOT SUPPORTED rows. Each run is a Rootline session: when it
  ends, a CSV of every row (`<session>_all_command_test.csv`) and a JSON with the summary (per test
  and per command) next to it are saved in the session folder; **Open report folder** shows it. Every frame
  is also in the log below.
- **Safety:** the commands the sheet flags ask for confirmation first, also when sent as a raw
  frame. After a frame that reboots the charger or its BLE module (0x3B, 0x53, 0x5B sub 0x31, the
  0x4B sequence), nothing else is sent until the link drops and comes back. The window retries the
  connection if auto-reconnect has stopped. If the link hasn't dropped after 15 s, the window
  carries on.
- **Log:** every frame, with time, command, operation, TX, RX, decoded value and result (OK, ECHO,
  REJECTED (FF), TIMEOUT, VERIFY PASS, VERIFY FAIL, ERROR). **Export CSV** saves it (no Save-As
  dialog: see [Where are my files?](#where-are-my-files)).
  **Export configuration snapshot** reads every active read/write command and saves the values as
  JSON.
- **One request at a time:** the window doesn't send while a terminal command is waiting for its
  reply, or while an update or brownout runs. The terminal also waits while the window is busy or
  waiting for a reconnect: its **Send**, **Get** and **Set…** are disabled and the tooltip says why.
  A frame typed meanwhile is not sent, and the terminal says why.
- **Settings the sheet doesn't define** are in `data/ble_command_function.json`:

  | Setting | Default |
  |---|---|
  | Reply timeout | 2000 ms |
  | Gap between frames | 100 ms |
  | Retries | 0 |
  | Wait for the rest of a long reply | 300 ms |
  | BLE_START password encoding | `raw_d5_hex` (the only mode) |
  | Reboot wait | 15 s |

  The characteristic IDs there are informational: frames use the app's existing link
  (`ble_ate/config.py`), and the window warns if the two differ.
- **GET frames** are always the sheet's 8-byte form `10 AC <code> <sub> 00 00 00 00`. The terminal
  keeps its own setting (`GET_DATA_PADDING`).

**Info** (top right) opens connection details, GATT verification results, the full
service list and the activity log. Errors (adapter off, out of range, timeouts, missing
characteristics, failed writes) appear as an inline banner or in the terminal. A rotating
log file is written to `%LOCALAPPDATA%\Rootline\Logs\BLE-ATE.log`.

## BLE_APP (Engineer app commands)

**BLE_APP** (top right) puts the Engineer mobile app's BLE commands on the PC, screen by screen,
as listed in `App_Implementation/ENGINEER_BLE_COMMANDS.md`. The commands come from a copy of
`App_Implementation/engineer_ble_commands.csv` (`ble_ate/ble_app/data/`, 160 rows, 162 fields).
Edit the CSV and re-copy it to change the commands; a test checks the two copies match.

- **Screens (left):** Live Parameters, System Settings, Other Settings, LAN, Temperature, Wi-Fi
  Config, Wi-Fi Scan, OCPP Server, OCPP Auth, RMS, Alarm Settings, Alarm Logs, RFID, Appointment,
  Home Control, Identity, Session Logs, FOTA / OTA and Advanced Parameters.
- **Each screen** is a table of its fields: GET frame, decoded value, raw reply and result.
  - Use **Read selected** (or double-click a row), **Read all** or **Set…**.
  - **Set…** shows the exact frames before anything is sent. You can always send a raw D4..D7 payload instead.
  - Public mode (0x5D), Engineer reset (0x3B) and OTA ARM (0x41) ask again before sending.
- **Decoding** follows the UART/BLE command sheet and EVAC's bench-verified items. Where the md
  disagrees with the firmware, the firmware wins:
  - Floats are IEEE-754 **big-endian** (D4 = MSB; 230 V = `43 66 00 00`). The md says little-endian.
  - Energy 0x35 / 0x65 / 0x4E is uint32 × 10 Wh. Temperatures 0x47 / 0x97 are whole °C in D7.
    Calibration gains 0x04 / 0x06 / 0x08 / 0x12 are signed int32. PWM duty 0x3E is uint32 ÷ 10 %.
  - The OCPP port 0x5E is a uint32, not ASCII, and it is written as one.
  - 0x73 is 0 none, 1 Wi-Fi, 2 GSM/Ethernet. 0x5D is 0 default, 1 private, 2 public.
    0x59 / 0x6A are seconds.
  - ASCII strings have non-printable characters removed, and multi-packet strings are joined.
    IPv4 comes from D4..D7, and alarm bits are shown by name.
  - Every numeric value's details also list the same 4 bytes as uint32, int32, float BE and
    float LE, so any remaining mismatch is easy to spot.
- **SET encodings** come from the CSV `set_command_pattern`:
  - `{le_float8}` and float `{payload}`: a big-endian float (despite the "le" in the CSV).
  - Temperature `{payload}`: a big-endian float, or a uint32 for 0x94.
  - Calibration gains: an int32. PWM duty: a percentage sent ×10.
  - `{seq}{chunk}` (OCPP, Wi-Fi, auth): 4 ASCII bytes per frame, seq 00..10 (at most 68 characters).
  - Serial and part numbers (`4A`, `4B`, `4C`, `4D`, `E5`, `E6`) appear as **one row each**. The CSV lists
    them as four bank rows. Read sends the 4 bank GETs (00, 10, 20, 30) and shows the joined string;
    the details box lists each bank. SET writes the whole string, 4 characters per bank at SET sub
    bank | 01 (01, 11, 21, 31: the same rule as `5001`/`5011`), then reads it back.
  - `{octets}`: IPv4.
  - Literal frames (`56`, `3D`, `C3` and others): presets.
  - RMS strings: the UART/BLE command sheet's segmented encoding.
- **One command = one row** (136 rows). Rows are merged only when one command's value is read over
  several sub-indices:
  - the serial / part numbers (4 banks, see below)
  - alarms `39/00+10`, shown as one list of active alarm names
  - the alarm mask `50/00+10`

  Different commands are never combined (`GROUPS` in `catalog.py`). The **Value** column gets the
  width; the GET frame and raw reply columns are compact (drag to widen). Hovering shows the full
  value or reply, and the details box below the table shows everything.
- **Read all screens** (window header) reads every readable row of all 19 screens in one run:
  122 rows, 148 GETs, around half a minute. It leaves out the Wi-Fi scan and the log streams.
  The tables fill in as replies arrive. Cancel stops the run and keeps the values read so far.
- **Live Parameters:** Read all, or tick **Poll continuously** to repeat it every N seconds (the md's
  `Command_List` burst). Any manual request pre-empts the poll. Closing the window stops it.
- **Wi-Fi Scan:** E2 00 starts the scan, E2 FF is polled until the state is 2 or 3, then the window
  reads AP 1..count (SSID from `[16:80]`). This needs firmware 35.24.9.47 or later.
- **Alarm Settings:** the mask editor ticks the 64 bits by name and writes `50/00` and `50/10`.
- **Alarm / Session Logs:** sends the stream GET (70, 70/10, 68) with D4..D7 as typed and lists
  every frame received.
- **Home Control:**
  - Engineer reset: the window waits for the reboot and reconnect.
  - Start / stop charge (`3C 01` / `3C 10`): the password goes into D4..D7. Digits are sent as a
    uint32 (1234567 → `00 12 D6 87`); type `0x` first to send hex as-is.
- **FOTA / OTA:** opens Software Update / Software No Ack for the binary, and can send the ARM frame.
- **One request at a time:** the terminal, BLE Command Function and BLE_APP wait for each other.
  Timeouts and gaps come from `data/ble_command_function.json`.
- **Export values** (log pane) saves every value read as CSV. **Export CSV** saves the frame log.

## Where are my files?

In your Rootline data folder: `{dataRoot}\BLE-ATE\<YYYY-MM>\<session>\`. Set or change it in the
portal under Settings.

| What | Where |
|------|-------|
| Test runs: Firmware Brownout, Brownout No Ack, All Command Test | `{dataRoot}\BLE-ATE\<YYYY-MM>\BLE-ATE_<charger>_<date>_<time>_UTC+HHMM\`: one session folder per run, with `session.json`, the trace, the PDF or CSV/JSON report |
| Exports: command log (**Export CSV**), configuration snapshot, BLE_APP values | A short session of its own in the same place, holding just that file (`…_command_log.csv`, `…_config_snapshot.json`, `…_ble_app_values.csv`). Names never collide; nothing is overwritten |
| Brownout and Brownout No Ack settings | `%APPDATA%\Rootline\config.json`, `tools.BLE-ATE` |
| Your command list | `%APPDATA%\Rootline\BLE-ATE\commands.json` (the shipped `data/commands.json` is the default) |
| App log | `%LOCALAPPDATA%\Rootline\Logs\BLE-ATE.log` (Rootline: **Open logs**) |

`{dataRoot}` is the Rootline data folder set in Rootline. Without it no run starts and nothing is
exported (the app asks for it). Nothing is written in the program folder:
`data/ble_command_function.json` and the shipped `data/*.json` are read only, and `firmware/` is
an input. On the first start the old per-PC `data/brownout.json` and `data/brownout_no_ack.json`
move into `config.json` (renamed `*.migrated`). Old `reports/` and `logs/` folders are left as
they are.

## Tests

```powershell
.venv\Scripts\python.exe -m unittest discover -s tests
```

The window tests run Qt offscreen; no charger or Bluetooth adapter is needed.

## Project layout

```
main.py                    entry point
ble_ate/
  config.py                GATT UUIDs, expected properties, timeouts
  models.py                immutable data types (DeviceInfo, ServiceInfo, CharacteristicCheck…)
  ble_controller.py        Bleak on a dedicated asyncio thread, Qt signals out
  gatt.py                  service snapshot + characteristic verification (pure)
  codec.py                 text/hex conversion for the terminal (pure)
  firmware.py              firmware image load + fingerprint (size, CRC32, SHA-256) (pure)
  ota/
    protocol.py            mode 1 update packets, CRC-32, chunking, reply stream (pure; BLE_OTA_Protocol.md)
    session.py             mode 1 update: mode → arm → init → file info → data → verify (restart on a lost ACK)
    protocol_no_ack.py     BLE OTA mode 0 frames, CRC-16 / CRC-32, replies, documented timings (pure)
    session_no_ack.py      mode 0 procedure: mode → arm → handshake → go-back-N data → 03 25 25
    trace.py               packet events (TX/RX/RETRY/FAIL with address) + failure causes (pure)
  brownout/
    model.py               sequence steps, history/events, report snapshot, version matching (pure)
    runner.py              Firmware Brownout state machine (flash → reconnect → verify → retry)
    runner_no_ack.py       Firmware Brownout No Ack: the same, sending with BLE OTA mode 0
    report.py              PDF report (ReportLab)
  commands/
    model.py               CommandDefinition + option tables (functions, types, formats)
    parser.py              response matching, data-type decode/encode registry (pure)
    store.py               JSON persistence (data/commands.json)
    runner.py              one-at-a-time execution, response matching, timeouts
    sheet_import.py        Charger Technical Sheet (.xlsx) importer + merge
  command_function/        BLE Command Function (BLE_Command_Function_Implementation_Spec.md);
                           all_test.py = the All Command Test (plan, verdicts, report)
    registry/ble_commands.json  the spec's Appendix B, verbatim (231 commands)
    registry.py            load + validate, categories, D3 sub-index choices (pure)
    codec.py               frames, encode/decode per data type, FF rejection, alarm bits (pure)
    operations.py          ASCII chunking, action selectors, read-back sub-index, reboots (pure)
    service.py             one request at a time over the existing link; log entries; reboot wait (no UI)
    sequences.py           BLE session, appointment, Wi-Fi scan/join, factory defaults
    settings.py            data/ble_command_function.json (timeouts, gap, retries, password encoding)
    log.py                 CSV export, configuration snapshot
    bridge.py              connects the service to BleController (Qt timers and signals)
    ui/                    window, detail panel, sequences tab, log pane, command buttons
  ble_app/                 BLE_APP: the Engineer app's commands (App_Implementation/ENGINEER_BLE_COMMANDS.md)
    data/engineer_ble_commands.csv  copy of App_Implementation/engineer_ble_commands.csv
    catalog.py             CSV -> screens of fields: GET frame, decoder, SET plan (pure)
    decode.py              Engineer decoders: floats LE/BE, ASCII, IPv4, state, alarms, Wi-Fi scan (pure)
    encode.py              SET frames per plan: floats, seq strings, banks, IPv4, presets, raw (pure)
    jobs.py                read / write / Wi-Fi scan / log stream jobs on the shared CommandService
    ui/                    BLE_APP window (screens, live poll, tools) and the SET / alarm mask dialogs
  errors.py                exception → operator-friendly message
  app.py                   logging, Qt bootstrap
  ui/
    main_window.py         main window: devices + terminal
    terminal.py            TX/RX terminal panel
    info_dialog.py         Info window: details, GATT verification, services, log
    commands_dialog.py     command editor + Set value prompt
    update_dialog.py       Software Update window: file selection, start/cancel, progress
    brownout_dialog.py     Firmware Brownout window: sequence, cycles, progress, event log, report
    no_ack_dialogs.py      Software No Ack and Brownout No Ack windows, built on the two above
    packet_trace.py        live TX/RX packet trace panel (Software Update + Firmware Brownout)
    device_model.py        device table model + filter/sort proxy
    widgets.py             Card, Banner, status pill/chip, buttons
    theme.py               colour tokens, palette, stylesheet
validation/                BLE OTA mode 0 validation (4_Validation_Python_BLE_OTA_Guide.md section 7)
  ble_ota_mode0.py         command line: run the cases on a charger (bleak) or --simulate; .md report
  mode0_cases.py           the 27 cases, fault injection, the guide's 5.2 primitives
  mode0_sim.py             simulated charger (the documents' charger rules), time-scaled
```

### Threading model

Bleak runs on its own thread with its own asyncio loop (`BleController`). The UI calls
`start_scan`, `stop_scan`, `connect_device` and `disconnect_device`, which return
immediately. Results come back as queued Qt signals. This keeps the window responsive
during scans and connection attempts. It also avoids the Windows COM apartment conflict
between Qt (STA) and Bleak's WinRT backend (MTA).

Change the UUIDs or timeouts in `ble_ate/config.py`.
