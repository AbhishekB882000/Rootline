# Rootline

Validation Engineering Portal for EV chargers, plus five test tools that launch from it (including an OCPP test CSMS and the RMS Logger) and an OCPP protocol library.

## Requirements

Windows 10 or 11, with internet access for the first run.

| Part | Needs |
|---|---|
| Portal | [Node.js](https://nodejs.org) 20.19+ or 22.12+ |
| Bluetooth ATE | [Python](https://www.python.org/downloads/) 3.11+ (tick "Add python.exe to PATH"), a BLE adapter |
| Serial Debug | Python 3.11+, a USB-serial adapter |
| DLB Monitor | Python 3.10+, a USB-serial adapter |
| OCPP Test CSMS and library | Python 3.11+, and a network shared with the charger |
| RMS Logger | Python 3.10+, Node.js, [MQTTX CLI](https://mqttx.app/cli) (`npm install -g mqttx`), and RMS certificates |
| EVAC Testing | Python 3.11+; for the bench: USB-serial (UART), BLE adapter, RS485 adapter, IXXAT CAN, Keysight scope (VISA), ST-Link + STM32CubeProgrammer, MQTTX CLI for RMS |

## Run it

The project can go in any folder on any drive. Double-click:

- `Rootline.bat` for the portal, which opens in your browser. Launch the tools from **Test Automation**.
- `Test_Automation\Bluetooth\Bluetooth.bat`, `Test_Automation\Serial\Serial.bat` or `Test_Automation\DLB\DLB_Testing_Launch.bat` to run a tool on its own.

The first run downloads what each part needs and takes a few minutes. If `node_modules` or `.venv` was copied from another PC and doesn't work here, it is rebuilt automatically.

On a new PC, set your name in the user menu (top right, **Change your name…**). It defaults to your Windows login.

## Give the project to someone

Double-click `Package.bat`. It creates `Rootline_<date>.zip` next to the project folder, leaving out:

- `node_modules` and `.venv`, which are rebuilt on the other PC
- your logs, Bluetooth reports, serial captures, and saved Serial, DLB and Firmware Brownout settings

Portal records (tasks, issues, test plans and so on) are saved in your browser, not in the project folder, so they aren't in the zip. To share them, use **Export backup** in the user menu; the other person uses **Import backup**.

Firmware files are a separate choice. Anything in `Test_Automation\Bluetooth\firmware` goes into the zip, so empty that folder first if it shouldn't be shared. Files elsewhere on your PC aren't included.

## Tools outside the project folder

The portal only launches tools inside the project folder. To allow others, set the `ROOTLINE_LAUNCH_ROOTS` environment variable to those folders, separated by `;`.

## More

- [Test_Automation/Bluetooth/README.md](Test_Automation/Bluetooth/README.md)
- [Test_Automation/Serial/README.md](Test_Automation/Serial/README.md)
- [Test_Automation/DLB/README.md](Test_Automation/DLB/README.md)
- [Test_Automation/OCPP/README.md](Test_Automation/OCPP/README.md)
- [Test_Automation/RMS/README.md](Test_Automation/RMS/README.md)
- [Test_Automation/Energy Meter/README.md](<Test_Automation/Energy Meter/README.md>)
- [Test_Automation/Calibration/README.md](Test_Automation/Calibration/README.md)
- [Test_Automation/Oscilloscope/README.md](Test_Automation/Oscilloscope/README.md)
- [Test_Automation/EVAC Testing/README.md](<Test_Automation/EVAC Testing/README.md>)
- [CLAUDE.md](CLAUDE.md) for the architecture and code conventions
