# Rootline

Validation Engineering Portal for EV chargers, plus the test tools that launch from it (listed below) and an OCPP protocol library.

```
 Cloudflare (hosted URL, behind the Access login)
 ┌──────────────────────────────────────────┐
 │ Worker `rootline`: the portal's pages,   │
 │ /api/v1 shared records (Durable Object)  │
 └───────────────────▲──────────────────────┘
                     │ HTTPS, signed in
 Browser (Chrome / Edge)                 This PC (only PCs that run tests)
 ┌──────────────────────────┐   HTTP    ┌──────────────────────────┐   starts   ┌──────────────────┐
 │ Portal                   │ ────────► │ Rootline agent           │ ─────────► │ Test tools       │
 │ hosted URL, or           │ 127.0.0.1 │ 127.0.0.1:47800          │            │ (Python, Node)   │
 │ http://localhost:5173    │  :47800   │ pairing, roles, launch,  │            └────────┬─────────┘
 └──────────────────────────┘           │ audit log                │                     │ results, logs
                                        └────────────┬─────────────┘                     ▼
                                                     │                ┌──────────────────────────────┐
                                                     └──────────────► │ Data folder ({dataRoot})     │
                                                                      │ <tool>\…, audit.log,         │
                                                                      │ portal\db.json (local portal)│
                                                                      └──────────────────────────────┘
```

**Records** (tasks, issues, test plans and so on): on the hosted portal they are shared online, the same for everyone who signs in; only the URL is needed. The local portal (`http://localhost:5173`, for working offline) keeps its own records on its PC.

**Tools** run on the PC with the bench hardware, through the agent: the portal's only local API. It only starts the tools listed in `Test_Automation\tools.json`. Results and logs stay on that PC, in its data folder.

## Requirements

Windows 10 or 11, with internet access for the first run.

- **Records only:** a browser and the hosted URL. Nothing to install.
- **Running tools on a PC:** `Rootline-Setup-<version>.exe` from the release installs the agent, the tools, Node.js and, if missing, Python 3.12, for the current Windows user without admin rights. A developer checkout needs [Node.js](https://nodejs.org) 22 LTS (22.12 or a later 22.x; newer major versions are not tested) and [Python](https://www.python.org/downloads/) 3.12.
- **Browser:** Chrome or Edge. Safari is not supported: it blocks a web page from calling the agent on `127.0.0.1`.

## Install

See [docs/INSTALL.md](docs/INSTALL.md): run the installer, connect the PC, launch a tool. Setting up the hosted portal's login once: [docs/RUNBOOK.md](docs/RUNBOOK.md#shared-records-the-login-do-this-once).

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

**Shared records (hosted portal):** everyone who can sign in (Cloudflare Access decides who) is a **tester**; Settings → **People and roles** lists the **admins** and **viewers**. The first person to sign in becomes admin.

**On each PC (data folder, local portal):** each Windows account has one role on each PC: **viewer** (read only), **tester** (run tools, edit records) or **admin** (also data folder, restore and roles). The first Windows user to pair with the agent on a PC becomes its admin. Roles are kept in `%APPDATA%\Rootline\roles.json`; an admin edits that file to add people. A damaged `roles.json` gives everyone viewer.

## Data folder

On the first run an admin sets the data folder (`dataRoot`), for example `D:\RootlineData`. Everything Rootline writes goes there:

- `portal\db.json`: the local portal's records, with backups `db.json.bak1`–`bak3` and a daily copy for 14 days (the hosted portal keeps its shared records online, with the same backups, in Settings → **Backups**);
- one folder per tool for its results and logs;
- `audit.log`: who paired, launched, stopped or restored what.

Settings live in `%APPDATA%\Rootline\config.json`. To move a PC's records into the shared records, open the hosted portal on that PC, connect it, and choose **Copy records from this PC…** in the user menu.

## Troubleshooting

| You see | Do this |
|---|---|
| "The Rootline Agent is not running on this PC" | Click **Start agent** (installed agent; allow "Open Rootline Agent?" the first time), or start `agent\Rootline-Agent.bat` (or `Rootline.bat`), then click **Retry**. |
| "Port 5173 is used by …" | Close the other Rootline window or the program named. Or move the local portal: set `ports.portal` in `%APPDATA%\Rootline\config.json`, close the "Rootline Agent" window, then start `Rootline.bat` again. The portal opens on the new port, and the agent allows it there only (`http://localhost:<port>` and `http://127.0.0.1:<port>`). The hosted portal is not affected. |
| A web tool says its port is used, or its **Open** link shows another program | Set the tool's port in `%APPDATA%\Rootline\config.json`: `ports.dlb` (default 5000), `ports.ocpp` (5100, the OCPP CSMS screen), `ports.rms` (5200) or `ports.evac` (5300). The tool and its **Open** link both use it; `--port` (`--ui-port` for OCPP) still overrides it for one start. `ports.ocppWs` and `ports.evacCsmsHttp` are not used. The OCPP test CSMS listens for chargers on **9091**: change that only in its Settings (or `--ws-port`), and only if the chargers are changed too. |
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
