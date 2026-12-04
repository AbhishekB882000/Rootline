import type { ActivityEvent, AutomationScript, FieldCase, Issue, KnowledgeEntry, ProductionCase, Task, TestCase, TestExecution, TestPlan, TestSuite, Tool } from '@/types'
import { at } from './time'

/**
 * Starting contents of the in-memory store. Empty on purpose: everything is entered through the UI.
 * Add records here only if a pre-filled demo is needed (use `at()` from ./time for relative dates).
 */
export const tasks: Task[] = []
export const issues: Issue[] = []
export const testPlans: TestPlan[] = []
export const testSuites: TestSuite[] = []
export const testCases: TestCase[] = []
export const testExecutions: TestExecution[] = []
export const fieldCases: FieldCase[] = []
export const productionCases: ProductionCase[] = []
export const knowledgeEntries: KnowledgeEntry[] = []
export const tools: Tool[] = []
export const automationScripts: AutomationScript[] = []
export const activityEvents: ActivityEvent[] = []

/**
 * Tools that ship inside this project folder. They are added to the store whenever missing
 * (fresh browser, erase, or a restored backup without them); edits made in the UI are kept.
 * Location is relative to the project folder, so they launch wherever the project is copied.
 */
/** Built-in tools whose folder was removed from the project: a saved copy is dropped from the store. */
export const retiredBuiltInToolIds: string[] = ['tool-load-tester']

export const builtInTools: Tool[] = [
  {
    id: 'tool-ble-automation',
    name: 'Bluetooth ATE Dashboard',
    category: 'test_automation',
    purpose:
      'BLE validation of EV charger units: scan, connect and verify GATT characteristics, TX/RX terminal, command library, the BLE Command Function window with an All Command Test of the whole command set (PASS / FAIL per command, CSV + JSON report), BLE software update and the Firmware Brownout automation (repeated update + version check with a PDF report).',
    usage:
      'Launch, click Scan, select the unit under test and Connect. Use Software Update for BLE OTA, or Firmware Brownout for the repeated-update run. Reports go to Test_Automation\\Bluetooth\\reports, logs to logs\\ble_ate.log. Needs Python 3.11+ and a BLE adapter; the first launch creates the virtual environment.',
    integration: 'integrated',
    location: 'Test_Automation\\Bluetooth',
    quickAccess: true,
    launcher: 'Bluetooth.bat',
    createdAt: at(0, 9),
    updatedAt: at(0, 9),
    links: [],
  },
  {
    id: 'tool-serial-debug',
    name: 'Serial Debug Dashboard',
    category: 'test_automation',
    purpose:
      'USB serial debugging for charger firmware: COM port capture with timestamped logs (.log + exact bytes in .raw), live decoding of TRACK_TEMP, TRACK_DERATE, NTC_SLOPE, AMBIENT_EST, LOCAL_TRACK_EST, RTOS heap and calendar blocks, and a temperature monitoring dashboard (NTC, Ttrk, Ttrk_f, current, rated, I_allowed, derating events, heap, estimator and calibration flags).',
    usage:
      'Launch, pick the COM port and port settings (default 115200 8N1), Connect, then choose where to save the log. Watch the Temperature Dashboard or Decoded Blocks. Replay a saved or Docklight log with Open log…. Captures default to Test_Automation\\Serial\\captures. The first launch creates the virtual environment.',
    integration: 'integrated',
    location: 'Test_Automation\\Serial',
    quickAccess: true,
    launcher: 'Serial.bat',
    createdAt: at(0, 9),
    updatedAt: at(0, 9),
    links: [],
  },
  {
    id: 'tool-dlb-monitor',
    name: 'DLB Intercharger Monitor',
    category: 'test_automation',
    purpose:
      'Monitor and command Exicom Dynamic Load Balancing networks: decodes the 25-byte status packets from a COM port or Docklight logs into live per-charger cards, with a raw hex monitor, command scheduler and TXT/CSV logging.',
    usage:
      'Launch to open the dashboard in your browser at http://127.0.0.1:5000. Open Settings, pick the COM port (default 115200 8N1) and click Connect. It starts listen-only; switch the mode to Send/Receive to transmit commands. Logs go to Test_Automation\\DLB\\Logs. The first launch creates the virtual environment.',
    integration: 'integrated',
    location: 'Test_Automation\\DLB',
    quickAccess: true,
    launcher: 'DLB_Testing_Launch.bat',
    createdAt: at(0, 9),
    updatedAt: at(0, 9),
    links: [],
  },
  {
    id: 'tool-ocpp-csms',
    name: 'OCPP Test CSMS',
    category: 'test_automation',
    purpose:
      'Test central system for validating charge points over OCPP 1.6 and 2.0.1: answers everything the charger sends, sends any command from a form or JSON, reads and writes configuration, tracks connectors, meter values and transactions, and flags protocol problems in a full message log.',
    usage:
      'Launch to open the screen at http://127.0.0.1:5100. Set the charger\'s central system URL to the ws:// address shown at the top, ending in the charger\'s ID, and allow Python through Windows Firewall when asked. Settings choose the boot and tag answers. Message logs go to Test_Automation\\OCPP\\logs. ws:// only, for test networks. The first launch creates the virtual environment.',
    integration: 'integrated',
    location: 'Test_Automation\\OCPP',
    quickAccess: true,
    launcher: 'OCPP_CSMS.bat',
    createdAt: at(0, 9),
    updatedAt: at(0, 9),
    links: [],
  },
  {
    id: 'tool-rms-logger',
    name: 'Exicom RMS Logger',
    category: 'test_automation',
    purpose:
      'Connects to the RMS MQTT broker through the MQTTX CLI, streams and decodes live charger packets, sends remote commands and configuration changes, and runs the Connection Verification and Firmware Brownout automations with PDF reports.',
    usage:
      'Launch to open the screen at http://127.0.0.1:5200. Fill in the host, port, MAC, serial, the three certificates and a log file, then start the session. Needs MQTTX (npm install -g mqttx). During a session it keeps the PC awake and changes the Windows power plan, then restores it. The first launch creates the virtual environment.',
    integration: 'integrated',
    location: 'Test_Automation\\RMS',
    quickAccess: true,
    launcher: 'RMS_Launch.bat',
    createdAt: at(0, 9),
    updatedAt: at(0, 9),
    links: [],
  },
  {
    id: 'tool-load-sim',
    name: 'Load_Sim (load-test jig)',
    category: 'test_automation',
    purpose:
      'Load-test jig: one Infy BEG1K075G bidirectional 22 kW module on CAN bus 1, always in load mode. Manual sink current and cut-off; an automatic load that reads the charger\'s dynamic rated current over BLE every 500 ms (10 AC 86 00) and sets the equivalent DC current, waiting for the module to confirm each value; an EV Simulator that draws current like a real EV over a full charge (vehicles from EV_Sim.xlsx, soft start, bulk, ramp-down or taper, SOC, CSV and PASS/FAIL verdict); an AC charger test with step / random sequences and CSV logs; free recording of every live value.',
    usage:
      'Launch, choose the CAN interface and channel (IXXAT channel 0, or usbcan + COM port), module address 00, Connect. For the automatic load: Scan and Connect BLE to the charger (close Bluetooth ATE first), pick single- or three-phase, set the interval (500 ms), power factor, limit and a cut-off a little below the DC source, then Start automatic load: the module switches on after the first confirmed current, and any invalid reading switches it off. Logs and CSVs go to Test_Automation\\Load_Sim\\logs. Needs the CAN adapter driver and Bluetooth; the first launch creates the virtual environment.',
    integration: 'integrated',
    location: 'Test_Automation\\Load_Sim',
    quickAccess: true,
    launcher: 'Load_Sim.bat',
    createdAt: at(0, 9),
    updatedAt: at(0, 9),
    links: [],
  },
  {
    id: 'tool-energy-meter',
    name: 'Energy Meter (Modbus RTU)',
    category: 'test_automation',
    purpose:
      'Reference energy meter over RS485 / Modbus RTU through a USB-RS485 converter: live per-phase voltage, current, power, power factor, frequency and energy with validity (valid / stale / invalid / unsupported), Live Data show / hide, communication diagnostics and a raw request / response monitor. Register maps are JSON files checked against the manufacturer documents: Carlo Gavazzi EM112, EM340, EM530, EM540 and Selec EM2M-1P-C-100A, MFM384-C-CU-MID; Selec EM4M-3P-C-100A and MFM384-C-CU can be connected only for a hardware check (Allow unverified map) until their maps are confirmed. Prepared as the measurement source for the EVAC charger calibration jig.',
    usage:
      'Launch, choose the manufacturer and model (its documented defaults load: 9600 8N1, slave 1), pick the COM port of the USB-RS485 converter and Connect. Use Live Data to choose which readings are shown; every parameter keeps being read. The SIM port is a simulated meter for trying the tool without hardware. Logs and exports go to Test_Automation\\Energy Meter\\logs. Add a meter model with a JSON file (see ADDING_A_METER.md). The first launch creates the virtual environment.',
    integration: 'integrated',
    location: 'Test_Automation\\Energy Meter',
    quickAccess: true,
    launcher: 'Energy_Meter.bat',
    createdAt: at(0, 9),
    updatedAt: at(0, 9),
    links: [],
  },
  {
    id: 'tool-calibration',
    name: 'Calibration',
    category: 'test_automation',
    purpose:
      'Calibrates the charger\'s voltage, current and active power (R, Y, B) against a reference energy meter: reads the original gains over BLE, compares the charger\'s readings with the meter on RS485 / Modbus RTU, writes corrected gains (new = old x meter / charger, each read back) and repeats until every parameter is within the chosen accuracy (0.5 / 1 / 1.5 / 2 % or custom), then verifies with an independent final measurement. Single- and three-phase, live table, history, CSV / PDF reports, restore of the original gains, and a simulation mode.',
    usage:
      'Launch, Scan and Connect the charger over BLE (close Bluetooth ATE first), choose the energy meter model and its COM port and Connect, set the accuracy and click Start calibration. Apply mains voltage and a load (current above the minimum) so current and power can be calibrated. Sessions (with the original gains) go to Test_Automation\\Calibration\\sessions and reports to Test_Automation\\Calibration\\reports. Needs the Bluetooth and Energy Meter folders next to it; the first launch creates the virtual environment.',
    integration: 'integrated',
    location: 'Test_Automation\\Calibration',
    quickAccess: true,
    launcher: 'Calibration.bat',
    createdAt: at(0, 9),
    updatedAt: at(0, 9),
    links: [],
  },
  {
    id: 'tool-oscilloscope',
    name: 'Oscilloscope',
    category: 'test_automation',
    purpose:
      'Universal digital storage oscilloscope interface with IEC 61851-1 Control Pilot characterisation: discovers scopes over USB-TMC, LAN (VXI-11 / HiSLIP / socket), serial (opt-in) and VISA, picks a vendor adapter by *IDN? (Keysight InfiniiVision, Rigol, Tektronix TBS, R&S RTB/RTM/RTA; others in identify-only mode), shows live multi-channel waveforms, measures in software from the raw samples next to the instrument\'s own values, and runs the CP-001 to CP-022 tests (levels, PWM frequency and duty, current advertisement, states A to F, edges, stability). Every session is logged with its raw waveforms and ends in PDF and CSV reports. A simulated scope, marked SIMULATED everywhere, works without hardware. Limits come from test_limits.json and stay marked UNVERIFIED until checked against the standard; results are a CP characterisation, not an IEC 61851-1 compliance statement.',
    usage:
      'Launch, click Scan Instruments, pick the scope (or the Simulated Oscilloscope, or type its VISA / IP address) and Connect. Run, Single and Autoscale control acquisition; the Measurements tab compares software and instrument values. For CP tests: probe on CP referenced to PE, set the CP channel and probe in the IEC 61851 tab, click New Test Session, tick the tests and Run. Sessions, waveforms and reports go to Test_Automation\\Oscilloscope\\sessions. Needs Python 3.11+; NI-VISA or Keysight IO Libraries is recommended for USB scopes. The first launch creates the virtual environment.',
    integration: 'integrated',
    location: 'Test_Automation\\Oscilloscope',
    quickAccess: true,
    launcher: 'Oscilloscope.bat',
    createdAt: at(0, 9),
    updatedAt: at(0, 9),
    links: [],
  },
  {
    id: 'tool-ev-simulator',
    name: 'EV Simulator',
    category: 'test_automation',
    purpose:
      'Sets the EV simulator\'s CP to 12 V (state A), 9 V (state B) or 6 V (state C) through the custom I/O relay card over Modbus RTU (USB-RS485, slave 0x70, 9600 baud, as the console tool main.py). Switches only the simulator\'s relays and keeps the card\'s others, one switch at a time, and reports success only when the relays read back as expected. Also switches single relays (register FC 06 or coil FC 05), reads the status register, and logs every operation with a timestamp. Which relays give which voltage is set once in Voltage map; the buttons stay disabled until then. A read-back confirms the relays, not the CP voltage: measure it with the Oscilloscope.',
    usage:
      'Launch, choose the relay card\'s COM port (slave ID 0x70 and 9600 baud are the defaults) and Connect; nothing is switched on start or connect. First time: switch relays one by one under Relays while measuring the CP, then save them in Voltage map (Use current relays) and tick Verified. Then press 12 V, 9 V or 6 V. Disconnect leaves the relays as they are. Close main.py first: only one program can use the COM port. Needs the Bluetooth folder next to it (for the look); the first launch creates the virtual environment.',
    integration: 'integrated',
    location: 'Test_Automation\\EV_Simulator',
    quickAccess: true,
    launcher: 'EV_Simulator.bat',
    createdAt: at(0, 9),
    updatedAt: at(0, 9),
    links: [],
  },
  {
    id: 'tool-evac-testing',
    name: 'EVAC Testing',
    category: 'test_automation',
    purpose:
      'Data-driven R&D validation of the EVAC AC chargers: 120 catalogue tests (power, programming, CP, gun, protection, metering, charging, BLE, OCPP, network, HMI, HV, PCB) with a built-in mock OCPP 1.6J CSMS, safety watchdog, retest and HTML/PDF reports.',
    usage:
      'Launch, then open http://127.0.0.1:5300. Configure: pick a profile and variant, tick tests, set limits, charger values and instrument ports (Test connection). Live run: watch UART/BLE/OCPP/CAN, answer prompts. Results: retest failed/all/ticked, open the report. Dry run: profile sim_dryrun.',
    integration: 'integrated',
    location: 'Test_Automation\\EVAC Testing',
    quickAccess: true,
    launcher: 'EVAC_Testing.bat',
    createdAt: at(0, 9),
    updatedAt: at(0, 9),
    links: [],
  },
  {
    id: 'tool-thermal-logger',
    name: 'MW100 Thermal Logger',
    category: 'test_automation',
    purpose:
      'Logs the live temperatures of the Yokogawa MW100 thermal logger (the values on its Lite Monitor page) into an Excel workbook while a test runs: one row per sample with the channel tags and units from the MW100 (e.g. phase in, phase out, neutral in, Rack Bottom), plus an Alarms column for active channel alarms.',
    usage:
      'Launch, then enter the logger IP (default 192.168.1.100), the display group (1) and the sampling interval in seconds (1); Enter keeps the last values. Values are printed in the console and saved every 5 s to Test_Automation\\Thermal_Logger\\logs\\thermal_log_YYYY-MM-DD.xlsx (a new workbook each day). Stop with Ctrl+C. While the workbook is open in Excel new rows wait in memory, so open a copy to watch mid-run. Read-only: it never starts or stops recording on the MW100. The first launch creates the virtual environment.',
    integration: 'integrated',
    location: 'Test_Automation\\Thermal_Logger',
    quickAccess: true,
    launcher: 'Thermal_Logger.bat',
    createdAt: at(0, 9),
    updatedAt: at(0, 9),
    links: [],
  },
]
