# Safety & Error Handling

## 1. Electrical safety notice (show it in the UI on first use and in every report)

> ⚠ EV charging equipment has hazardous mains voltages and, for DC chargers, high-voltage
> DC. Only qualified personnel should take measurements.

- **Probe ratings:** use probes rated for the voltage and measurement category (CAT II/III)
  at the measurement point. The CP signal is ±12 V, but nearby conductors may be at mains
  or HV potential.
- **Probe attenuation:** set the probe attenuation in the software to match the probe
  (1×/10×/100×). Wrong attenuation gives wrong voltages and wrong CP states.
- **Scope input ratings:** never exceed the scope's maximum input voltage. Check the
  1 MΩ / 50 Ω input setting.
- **Grounding:** a bench scope's probe ground clip is usually tied to protective earth.
  Connect it **only** to PE/CP reference. Clipping it to a live or neutral conductor
  creates a short circuit through the scope.
- **Isolation and differential measurements:** use high-voltage differential probes or an
  isolated-channel scope for anything not referenced to PE. Never float the scope by
  defeating its earth.
- **HV environments:** de-energise before connecting probes where possible, and follow
  the lab's lock-out/tag-out procedures.
- This module **never** controls charging power hardware (contactors, power stages, EVSE
  setpoints). It only measures.

## 2. Error catalogue

| Condition | Detection | User message (example) | Session log | Test effect |
|---|---|---|---|---|
| No instrument found | empty scan | "No oscilloscopes detected. Check cable/power, or enter a VISA/IP address manually." | WARNING | — |
| USB driver missing | Windows lists a USB-TMC device, VISA does not | "DSOX1204A is plugged in, but Windows has no driver for it. Install NI-VISA…" | WARNING | — |
| Unsupported model | no adapter matched | "Model X not fully supported; generic SCPI mode with limited features." | WARNING | unsupported features → NOT_TESTED |
| VISA backend missing | `ValueError`/`OSError` on `ResourceManager()` | "No VISA backend. Install NI-VISA/Keysight IO or pyvisa-py." | ERROR | — |
| Vendor SDK missing (Pico plugged in) | import/DLL failure | "PicoSDK not installed; Pico devices unavailable." | WARNING | — |
| USB/LAN disconnection | `VisaIOError`, heartbeat fail | "Connection lost. Reconnecting (1/3)…" | COMM_ERROR | running test → ERROR |
| SCPI timeout | `VI_ERROR_TMO` | "Instrument did not respond to '<cmd>' within N ms." | COMM_ERROR | retry, then ERROR |
| Invalid response | parse failure | "Unexpected response to '<cmd>': '<resp>'." | COMM_ERROR | ERROR |
| Acquisition failure | no trigger in timeout | "No trigger within N s. Check trigger level/source." | WARNING | NOT_TESTED |
| Invalid waveform | quality gate | "Waveform failed quality check: <reason>." | WARNING | NOT_TESTED |
| Wrong channel config | channel off / scale clips | "CH1 is clipping at 5 V/div setting; adjust V/div." | WARNING | NOT_TESTED |
| Insufficient sample rate | samples per edge | "Sample rate too low for rise-time measurement." | WARNING | NOT_TESTED (timing) |
| Missing measurement | None value | "Measurement <x> unavailable." | WARNING | NOT_TESTED |
| App interruption | `session.lock` on startup | "Incomplete session found. Recover?" | RECOVERY | session RECOVERED |

Every exception goes through `utils/error_handler.py`, which: logs it with a traceback
(application log), records it as a session event, emits a UI notification, and returns a
typed error. Bare `except:` is not allowed, and neither is `except Exception: pass`.
After any SCPI error, drain the instrument error queue (`read_errors()`) and attach it to
the event.
