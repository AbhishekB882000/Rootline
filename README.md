# Rootline

Validation Engineering Portal for EV chargers, plus the test tools that launch from it (listed below) and an OCPP protocol library.

## Requirements

Windows 10 or 11, with internet access for the first run.

- **Portal:** [Node.js](https://nodejs.org) 22 LTS, 22.12 or newer.
- **Test tools:** [Python](https://www.python.org/downloads/) 3.12 (tick "Add python.exe to PATH").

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

The project can go in any folder on any drive. Double-click:

- `Rootline.bat` for the portal, which opens in your browser. Launch the tools from **Test Automation**.
- `Test_Automation\Bluetooth\Bluetooth.bat`, `Test_Automation\Serial\Serial.bat` or `Test_Automation\DLB\DLB_Testing_Launch.bat` to run a tool on its own.

The first run downloads what each part needs and takes a few minutes. If `node_modules` or `.venv` was copied from another PC and doesn't work here, it is rebuilt automatically.

On a new PC, set your name in the user menu (top right, **Change your name…**). It defaults to your Windows login.

## Give the project to someone

Commit your changes, then double-click `Package.bat`. It creates `dist-release\Rootline_<version>_<date>.zip` with exactly what git tracks, so keys, certificates, per-PC settings, logs and results are never in it. `node_modules` and `.venv` are rebuilt on the other PC.

Portal records (tasks, issues, test plans and so on) are saved on each PC in the Rootline data folder (`{dataRoot}\portal\db.json`), not in the project folder. To share them, use **Export backup** in the user menu; the other person uses **Import backup**.

The portal launches only the tools listed in `Test_Automation	ools.json`.

## More

- Each tool's README is linked from the table above.
- [CLAUDE.md](CLAUDE.md) for the architecture and code conventions
