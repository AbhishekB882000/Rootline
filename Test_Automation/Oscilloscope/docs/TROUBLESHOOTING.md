# Troubleshooting

| Symptom | Likely cause | Fix |
|---|---|---|
| `ValueError: Could not locate a VISA implementation` | No VISA backend | Install NI-VISA or Keysight IO Libraries, or `pip install pyvisa-py` |
| Scope listed as UNAVAILABLE, "plugged in, but Windows has no driver for it" | USB-TMC driver missing | Run `Install_USB_Driver.bat` (NI-VISA), replug the cable, scan again. With pyvisa-py, install libusb/WinUSB via Zadig |
| NI-VISA installation fails with error -125083 (log: "reg.exe" returned 1) | A company policy (`DisableRegistryTools`) blocks registry tools for this account | IT must install NI-VISA with an account without that policy. Or connect the scope by LAN |
| Log: "The installed VISA library does not start" (`VI_ERROR_LIBRARY_NFOUND`); Keysight Connection Expert crashes | A company policy blocked the registry part of the Keysight / NI installation | Nothing to do for this tool: it uses the scope through the Windows driver (`communication/usbtmc_windows.py`). For Connection Expert, IT must reinstall the package |
| Scope not listed at all over USB | Windows does not see it: cable, power, or the cable is in the scope's host port | Use the square (type B) USB port on the back of the scope and a data cable |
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
