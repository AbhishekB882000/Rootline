# Exicom RMS Logger

Runs on **Windows 10/11 only** (Python 3.12). On another OS it stops with a message saying so.

A browser dashboard for testing AC chargers over RMS. It connects to the RMS MQTT broker through the MQTTX CLI, streams and decodes live packets, sends commands and configuration changes, and runs two automations with PDF reports. The specification is in [md_files/](md_files/00-README.md).

## Run it

1. Install [Node.js](https://nodejs.org), then MQTTX: `npm install -g mqttx`.
2. Double-click `RMS_Launch.bat`, or use **Launch** in the portal. The first run creates `.venv`, which needs Python 3.12 and internet. The screen opens at `http://127.0.0.1:5200`.
3. Fill in the host, port, MAC, serial and the three certificates, then click **Start RMS Logging Session**.

## Where are my files?

In your Rootline data folder: `{dataRoot}\RMS\<YYYY-MM>\<session>\`. Set or change it in the
portal under Settings. **Start RMS Logging Session** starts a session (without a data folder it
doesn't start, and the page offers **Choose data folder**); the log path can't be typed any more:

```
RMS\2026-12\RMS_DSPIN001_2026-12-14_09-30-05_UTC+0530\
    mqtt.log        what MQTTX receives (payloads), appended by MQTTX
    session.json    start, end, status, client ID, broker, packets, MQTTX restarts
```

**Stop** = completed, MQTTX that can't be restarted = failed, the console window closed or Stop
from Rootline = aborted. If MQTTX exits for another reason, it is restarted after 8 s. The exception
is the broker refusing the login with `Quota exceeded`: the broker allows one connection per client
certificate, and another client (usually the charger itself) holds it. In that case the session
ends as failed straight away, with no retry, and the page explains why. MQTTX writes `mqtt.log` itself, so the tool checks the file grows every 20
packets; if it doesn't, the page shows **LOGGING FAILED** and the session is marked failed.
**Open folder** opens the session folder. Brownout reports saved automatically go there too
(`report.pdf`, `report_2.pdf`, ...); the save dialogs start there.

Profiles, parameter overrides and automation settings are in `config.json` (`tools.RMS`). On the
first start, the old `profiles.json`, `settings_config.json` and `automation_config.json` next to
the program are moved there (renamed `*.migrated`). Certificates found in
`example_certs\RMS_Certs\<env>\` are **copied** to `%APPDATA%\Rootline\certs\<env>\` and saved
profiles point at the copies; the originals are not deleted: delete them yourself, certificates must
not stay in the program folder.

## Before you trust a result

**It has been tested against a simulated charger, not a real one.** That simulator sends the shapes of real captured packets and expects the command formats the original RMS tool sends, so a wrong format fails the test. It can't show how a real charger behaves over a full boot or a firmware install.

The protocol data comes from three sources, because [md_files/](md_files/00-README.md) leaves it out and gets the commands wrong: the original tool's code, its packet captures, and `Exicom_AC_Charger_MQTT_Parameter_Master.xlsx`. These are the places they disagree or fall short:

| Item | What this build does | Why |
|---|---|---|
| Connector status | `4` is Fault and `5` is Finishing | The docs and the original's check say `5` is a fault. The workbook and the original's own status table say `4`, and treating `5` as a fault would raise one at the end of every session |
| Factory Reset, `52.1.1.1` | Sends `2`, and asks you to type the serial number first. The key can't be edited in the Settings tab | The workbook gives `0` Threshold Reset, `1` Hardware Config Reset, `2` Factory Config Restore. The docs' `1` would be a hardware config reset. The original has no such button, so this has never been sent to a charger |
| Active and apparent power (`51.1.8`–`10`, `51.1.13`) | Shows kW and kVA, as the workbook and captures do | Probably wrong: the capture has 3643.62 "kW" at 225 V and 15.76 A, which is about 3.6 kW |
| Modem signal, `51.2.5` | Shows CSQ, 0 to 31 | The workbook says dBm, but the capture's `28` can't be dBm |
| Status interval, `52.3.4.4` and `.5` | Shows ms | The workbook says seconds, but the capture's `60000` can't be seconds |
| Fields with a `~` mark | Named, but marked inferred | Neither a capture nor the workbook shows them |
| Dev and UAT broker addresses | No defaults | Enter them, and save a profile |

**Be careful on a live broker.** Commands go to a real charger, and **generated PDFs print the charger's passwords** (`52.1.4.1` to `52.1.4.3`), so check a report before sharing it.

## What it changes on this PC

During a session it stops Windows sleeping and sets the power plan's **sleep after** and **lid close** actions to "never" and "do nothing", so overnight runs keep going with the lid closed. It restores them when the session stops. What it replaced is saved in `rms_powerplan.json` in the Rootline `run` folder (`{dataRoot}\run\`, or `%APPDATA%\Rootline\run\` without a data folder), so if the tool crashes or is killed, the next start puts it back and says "Restored your Windows power plan from the last run that did not close cleanly". An old `power_restore.json` next to the program is restored the same way. A setting it can't read is left alone.

To turn this off, start it with `.venv\Scripts\python.exe app.py --keep-power-settings`. Nothing then keeps the PC awake, so a long run can stop if it sleeps or the lid closes.

## Automations

**Connection Verification** reboots the charger with a Hard Reset and checks that it comes back: `ctrl.conf`, `auth.req`, `sysinfo.conf`, `cfg.conf`, then the status packet count and interval. Set timeouts and the run count in **Automation Config**. The defaults are what the original tool was set to for a charger reporting every 60 s, so change them if yours reports at another interval.

**Firmware Brownout** sends each firmware's URL in turn over N cycles (`ctrl.req` type 5), waits for the charger to reboot, and compares the version in `sysinfo.conf` (key `53.1.2`). A leading `V` doesn't count, so `35.43.0.16` matches `V35.43.0.16`. It starts after the version already installed, and it retries before recording a failure. No `ctrl.conf` within 30 s isn't a failure, because the charger may be downloading. It waits up to 30 minutes for the charger to return (`fw_online_timeout_sec` in `automation_config.json`).

Both run in the server, so they survive a closed or reloaded page, and browser timer throttling can't slow them down. Reopen the page to see where they are. Results are held in memory until the tool closes, so generate the PDF before closing it.

## Differences from md_files

| Topic | md_files | This build | Why |
|---|---|---|---|
| Running MQTTX (CR-01) | List form with `mqttx.cmd` | Node runs MQTTX's script directly, skipping the wrapper | Windows runs a `.cmd` through `cmd.exe` anyway, which reads the `\|` in `SERIAL\|MAC` as a pipe and tries to run the MAC address. Confirmed on MQTTX 1.10.1 |
| Command formats | `{"cmd":"reset","type":"hard"}` and similar, marked inferred | `{"sender_id":"…","type":2}`, `{"sender_id":"…","param_vals":[…]}` and `{"cfgs":[]}`, as the original tool sends and the captures show | The docs' formats aren't what chargers receive |
| Command list | Remote Start, Remote Stop, Unlock Connector, Availability Change | Removed. Added the original's Soft and Hard Reset, FTP Software Update, FTP Certificate Upgrade, FTP Log Upload, Enable and Disable System and Connector, and the Clear actions | The original has no message for the removed ones, and a made-up one shouldn't go to a charger |
| Connector fault | Status `5` | Status `4` | See above |
| Automation Config defaults | 10 s interval, 60 s timeouts, 5 packets | 60 s interval, 180 s boot timeouts, 3 packets | A real charger reports every 60 s, so the docs' values would fail every run |
| Publish failure | `mqttx pub failed` on a failed exit | Success only if MQTTX prints `Message published` | MQTTX exits 0 even when the connection is refused |
| Publish topic | Any topic | Only `rms/ser/ac/<this charger>/<type>` | A slip can't command another charger on a shared broker |
| Network binding | `0.0.0.0`, no auth | `127.0.0.1`, own pages only | The API commands real chargers and opens file dialogs |
| Port | 5000 | 5200 (`--port` to change) | The DLB Monitor uses 5000, and both may run together |
| Where automations run | In the page | In the server, with added routes `/api/automation/start`, `/cancel`, `/respond`, `/state`, `/report/<n>` and `/api/firmware-brownout/start`, `/stop`, `/state` | Browsers throttle background tabs, which would break overnight runs |
| Where decoding runs | Python and JavaScript | Python only, with an added `/api/decode` route, and decoded packets sent over the WebSocket | One decoder can't disagree with itself |
| "Wait for Online" | `auth.req` or `boot.req` | Any device packet | A running charger sends neither until it's rebooted, and the reboot comes after this step |
| After a failed step | Not specified | The rest of the run still executes | The report then shows everything that did and didn't arrive. Answering **Abort** ends the whole sequence |
| Power plan fallback | Restore 30 min AC, 5 min DC if unknown | Only what it read is changed and restored | Never writes values that weren't yours |
| Keeping awake | `SetThreadExecutionState` | The same, held by its own thread | The request ends with the thread that made it, and web request threads are short-lived |
| Frontend | One 4000-line file | Separate CSS and JS files | The docs allow this |
| Settings file additions | Not specified | `fw_*` in `automation_config` | The firmware wait and retry limits aren't in the docs' schema |

MQTTX writes only payloads to the log file, not topics. **Save Log** exports the screen's log, which has both.

## Test

```powershell
.venv\Scripts\python.exe -m pip install -r requirements-dev.txt
.venv\Scripts\python.exe -m pytest
.venv\Scripts\python.exe -m ruff check .   # rules in the repo's root ruff.toml
```

The tests use `tests/fake_mqttx.py`, which prints what real MQTTX 1.10.1 was seen to print, and they never run the real `powercfg`. `tests/fixtures/` holds real packet shapes with passwords, RFID tags, SIM numbers and serials replaced.
