# Rootline

Validation Engineering Portal for EV chargers, plus the test tools that launch from it (listed below) and an OCPP protocol library.

```
 Browser (Chrome / Edge)                 This PC
 ┌──────────────────────────┐   HTTP    ┌──────────────────────────┐   starts   ┌──────────────────┐
 │ Portal                   │ ────────► │ Rootline agent           │ ─────────► │ Test tools       │
 │ hosted URL, or           │ 127.0.0.1 │ 127.0.0.1:47800          │            │ (Python, Node)   │
 │ http://localhost:5173    │  :47800   │ pairing, roles, launch,  │            └────────┬─────────┘
 └──────────────────────────┘           │ records, audit log       │                     │ results, logs
                                        └────────────┬─────────────┘                     ▼
                                                     │ db.json        ┌──────────────────────────────┐
                                                     └──────────────► │ Data folder ({dataRoot})     │
                                                                      │ portal\db.json, <tool>\…,   │
                                                                      │ audit.log                    │
                                                                      └──────────────────────────────┘
```

The agent is the portal's only local API. It runs on the PC with the bench hardware and only starts the tools listed in `Test_Automation\tools.json`. Records, results and logs stay on that PC, in its data folder.

## Requirements

Windows 10 or 11, with internet access for the first run.

- **Portal and agent:** nothing to install. The release zip includes Node.js (`runtime\node\node.exe`). A developer checkout needs [Node.js](https://nodejs.org) 22 LTS, 22.12 or newer.
- **Test tools:** [Python](https://www.python.org/downloads/) 3.12 (tick "Add python.exe to PATH").
- **Browser:** Chrome or Edge. Safari is not supported: it blocks a web page from calling the agent on `127.0.0.1`.

## Install

See [docs/INSTALL.md](docs/INSTALL.md): seven steps, from the zip to a launched tool.

<!-- tools:start -->
<!-- Generated from Test_Automation/tools.json by scripts/gen-readme-tools.mjs. Do not edit by hand. -->

12 test tools launch from the portal (**Test Automation**). Each needs Python 3.12; the first launch sets it up.

| Tool | Opens as | Also needs |
|---|---|---|
| [Bluetooth ATE Dashboard](Test_Automation/Bluetooth/README.md) | Window | A Bluetooth Low Energy adapter |
| [Serial Debug Dashboard](Test_Automation/Serial/README.md) | Window | A USB-serial adapter |
| [DLB Intercharger Monitor](Test_Automation/DLB/README.md) | Browser page | A USB-serial adapter |
| [OCPP Test CSMS](Test_Automation/OCPP/README.md) | Browser page | A network shared with the charger (the bench adapter) |
| [Exicom RMS Logger](Test_Automation/RMS/README.md) | Browser page | Node.js, the [MQTTX CLI](https://mqttx.app/cli) (`npm install -g mqttx`) and RMS certificates |
| [Load_Sim (load-test jig)](Test_Automation/Load_Sim/README.md) | Window | An IXXAT (or usbcan) CAN adapter; a BLE adapter for the automatic load |
| [Energy Meter (Modbus RTU)](<Test_Automation/Energy Meter/README.md>) | Window | A USB-RS485 converter |
| [Calibration](Test_Automation/Calibration/README.md) | Window | A BLE adapter, a USB-RS485 converter and a reference energy meter |
| [Oscilloscope](Test_Automation/Oscilloscope/README.md) | Window | A scope on USB or LAN; NI-VISA or Keysight IO Libraries for USB scopes |
| [EV Simulator](Test_Automation/EV_Simulator/README.md) | Window | A USB-RS485 converter and the custom I/O relay card |
| [EVAC Testing](<Test_Automation/EVAC Testing/README.md>) | Browser page | On the bench: USB-serial (UART), BLE, RS485, IXXAT CAN, a Keysight scope (VISA), ST-Link + STM32CubeProgrammer, the MQTTX CLI; cloudflared for SIM runs |
| [MW100 Thermal Logger](Test_Automation/Thermal_Logger/README.md) | Console | A Yokogawa MW100 on the network |
<!-- tools:end -->

## Run it

The folder can go anywhere, on any drive. Double-click:

- `Rootline.bat` to start the agent and the portal, which opens in your browser. Launch the tools from **Test Automation**.
- `agent\Rootline-Agent.bat` to start only the agent (when you use the hosted portal).
- `Test_Automation\Bluetooth\Bluetooth.bat`, `Test_Automation\Serial\Serial.bat` or `Test_Automation\DLB\DLB_Testing_Launch.bat` to run a tool on its own.

The first launch of each tool sets up its Python environment and takes a few minutes. If a `.venv` was copied from another PC and doesn't work here, it is rebuilt automatically.

To use the hosted portal, open its URL, click **Connect this PC**, and type the 6-digit code shown in the agent window. Allow the browser's local-network prompt when it appears.

## Roles

Each Windows account has one role on each PC: **viewer** (read only), **tester** (run tools, edit records) or **admin** (also data folder, restore and roles). The first Windows user to pair with the agent on a PC becomes its admin. Roles are kept in `%APPDATA%\Rootline\roles.json`; an admin edits that file to add people. A damaged `roles.json` gives everyone viewer.

## Data folder

On the first run an admin sets the data folder (`dataRoot`), for example `D:\RootlineData`. Everything Rootline writes goes there:

- `portal\db.json`: portal records (tasks, issues, test plans and so on), with backups `db.json.bak1`–`bak3` and a daily copy for 14 days;
- one folder per tool for its results and logs;
- `audit.log`: who paired, launched, stopped or restored what.

Settings live in `%APPDATA%\Rootline\config.json`. To share records with another PC, use **Export backup** in the user menu; the other person uses **Import backup** (it merges by default).

## Troubleshooting

| You see | Do this |
|---|---|
| "Rootline agent not running on this PC" | Start `agent\Rootline-Agent.bat` (or `Rootline.bat`), then click **Retry**. |
| "Port 5173 is used by …" | Close the other Rootline window or the program named, or set `ports.portal` in `%APPDATA%\Rootline\config.json`. |
| The agent window says port 47800 is in use | Another agent is already running (look for its window), or another program has the port: close the program named. Keep the agent on 47800: the portal looks for it there. |
| The hosted portal can't reach the agent, or "blocked by the browser" | Allow the local-network access prompt (site settings → Local network access), then **Retry**. Use Chrome or Edge, not Safari. |
| "The data folder … can’t be used" | The drive or share is missing. Plug it in and click **Retry**, or ask an admin to choose another data folder in Settings. Nothing is saved until then. |
| "Update needed" | The agent is older than the portal needs. Download the latest release zip and start it in place of the old one. |
| The agent update file (`agent/latest.json`) asks for a login | The hosted site is behind Cloudflare Access; sign in with your company account. |

## Releases

Official releases are built by GitHub Actions from a `v*` tag: the zip (`Rootline_vX.Y.Z.zip`, with `SHA256SUMS.txt`) goes to GitHub Releases and the hosted portal is deployed from the same commit. See [CONTRIBUTING.md](CONTRIBUTING.md) and [CHANGELOG.md](CHANGELOG.md). `Package.bat` makes a developer zip of what git tracks; it is not an official release.

## More

- Each tool's README is linked from the table above.
- [docs/RUNBOOK.md](docs/RUNBOOK.md) for rollback and the weekly audit-log review.
- [CLAUDE.md](CLAUDE.md) for the architecture and code conventions.
