# Troubleshooting

| Symptom | Likely cause | Fix |
|---|---|---|
| `ValueError: Could not locate a VISA implementation` | No VISA backend | Install NI-VISA or Keysight IO Libraries, or `pip install pyvisa-py` |
| Scan finds nothing over USB (Windows) | USB-TMC driver missing | Install the vendor/NI-VISA driver. With pyvisa-py, install libusb/WinUSB via Zadig |
| Scope visible in vendor tool but not here | Vendor tool holds the connection | Close the vendor software (only one client at a time) |
| LAN scope not discovered | mDNS/VXI-11 broadcast blocked, different subnet | Use manual `TCPIP0::<ip>::inst0::INSTR` or `::5025::SOCKET`. Check the firewall (ports 111, 5025, 4880 for HiSLIP) |
| `VI_ERROR_TMO` on waveform read | Large record, slow link | Increase timeout or chunk size, reduce record length, use BYTE format |
| Socket reads hang | Missing termination | Set `read_termination='\n'` in the instrument profile |
| Garbage or scaled-wrong waveform | Wrong preamble parsing, byte order or signedness | Check against the 1 kHz probe-comp signal. Review the adapter's scaling |
| Voltages ×10 off | Probe attenuation mismatch | Match the software and scope probe settings |
| Rise time "NOT_TESTED" | Sample rate too low | Reduce t/div or raise the sample rate (≥ 50 MS/s recommended) |
| CP state "INDETERMINATE" | Level between windows, noise, wrong reference | Check the probe ground on PE, attenuation, and EV simulator resistors |
| UI freezes during acquisition | Work done on the UI thread | Bug: acquisition must run in the worker. Report it with the log |
| "Incomplete session found" at startup | Previous crash | Choose Recover to keep the data, or Close as Aborted |
| Report says "UNVERIFIED LIMIT" | `verified: false` in `test_limits.yaml` | Check the limit against the standard, then set `verified: true` |

Collect for a support ticket: app log, session ID, `*IDN?` string, VISA resource string,
VISA backend/version (`pyvisa-info`), and OS.
