# Rootline integration

Sections 1–3 were **applied on 2026-11-29** (`src/data/seed.ts`, `Package.bat`, `README.md`);
`npm run build`, `npm run lint` and `npm run check:data` passed afterwards. They are kept here as
the record of what changed. Section 5 is still not done.

## 1. Portal card – `src/data/seed.ts`

Add to the `builtInTools` array, after the `tool-oscilloscope` entry:

```ts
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
```

The folder name contains a space; `location` is passed to the launcher as one path, as for
`Test_Automation\\Energy Meter`.

## 2. Packaging – `Package.bat`

Leave this PC's run data, certificates and the generated sim images out of the zip. In the
`/XD` list (the robocopy line that already lists the Oscilloscope folders) add:

```
      "%ROOT%\Test_Automation\EVAC Testing\logs" "%ROOT%\Test_Automation\EVAC Testing\Results" ^
      "%ROOT%\Test_Automation\EVAC Testing\certs" "%ROOT%\Test_Automation\EVAC Testing\sim_assets" ^
```

Keep `profiles\default.json` and `profiles\sim_dryrun.json` in the zip; saved bench profiles
(`profiles\*.json`) contain COM ports and passwords – remove them before packaging if needed.

## 3. Root README – `README.md`

In the "Requirements" table:

```
| EVAC Testing | Python 3.11+; for the bench: USB-serial (UART), BLE adapter, RS485 adapter, IXXAT CAN, Keysight scope (VISA), ST-Link + STM32CubeProgrammer, MQTTX CLI for RMS |
```

In "More":

```
- [Test_Automation/EVAC Testing/README.md](<Test_Automation/EVAC Testing/README.md>)
```

## 4. Ports in use

| Tool | Port |
|---|---|
| DLB | 5000 |
| OCPP CSMS | 5100 |
| RMS | 5200 |
| **EVAC Testing UI** | **5300** (`--port` to change) |
| EVAC mock CSMS (charger connects here) | 9000 WebSocket, 9080 HTTP files/uploads (profile `instruments.csms`) |

The mock CSMS listens on all interfaces (`0.0.0.0`) so the charger can reach it over Wi-Fi /
Ethernet; Windows Firewall will ask once. It only runs while an OCPP test (or
`run.ocpp_during_run`) needs it.

## 5. Optional later: results into the portal

The portal's Validation module imports test results from Excel (`services/testWorkbook.ts`,
matched by Case ID). `Results\...\results.csv` has `id`, `name`, `verdict`; a mapping to
`CASE_COLUMNS` (PASS→pass, FAIL→fail, ERROR/NOT RUN→not_executed, SKIPPED→blocked) would let a
run be imported into a test plan. Not done.
