# Driver Development & Instrument Support

## 1. Abstract interface

```python
class BaseOscilloscopeDriver(ABC):
    # lifecycle
    @classmethod
    @abstractmethod
    def matches(cls, idn: str) -> bool: ...          # adapter selection by *IDN?
    @abstractmethod
    def connect(self, resource: str, timeout_ms: int) -> None: ...
    @abstractmethod
    def disconnect(self) -> None: ...
    def reconnect(self) -> None: ...                 # default: disconnect + connect + re-identify
    @abstractmethod
    def identify(self) -> InstrumentInfo: ...
    @abstractmethod
    def detect_capabilities(self) -> Capabilities: ...

    # configuration
    @abstractmethod
    def configure_channel(self, ch: str, enabled: bool, volts_per_div: float,
                          offset: float, coupling: str, probe_atten: float,
                          bw_limit: bool = False) -> None: ...
    @abstractmethod
    def configure_timebase(self, sec_per_div: float, position: float) -> None: ...
    @abstractmethod
    def configure_trigger(self, source: str, level: float,
                          slope: Literal["RISE","FALL"],
                          mode: Literal["AUTO","NORMAL","SINGLE"]) -> None: ...
    def configure_acquisition(self, mode: str, record_length: int | None,
                              sample_rate: float | None) -> None: ...

    # acquisition
    @abstractmethod
    def run(self) -> None: ...
    @abstractmethod
    def stop(self) -> None: ...
    @abstractmethod
    def single(self, timeout_s: float) -> bool: ...  # True when triggered
    def autoscale(self) -> None: raise UnsupportedFeature("autoscale")
    @abstractmethod
    def acquire_waveform(self, ch: str) -> Waveform: ...

    # extras
    def read_measurement(self, ch: str, name: str) -> MeasurementResult: ...
    def screenshot(self) -> bytes: raise UnsupportedFeature("screenshot")
    @abstractmethod
    def read_errors(self) -> list[str]: ...          # drain SYST:ERR? queue
    def get_settings(self) -> dict: ...              # for "Save instrument settings"
```

Unsupported features raise `UnsupportedFeature(name, reason)`. They must never fail
silently. The UI greys out the matching control and shows the reason as a tooltip.

## 2. Driver selection flow

1. Discovery → `*IDN?` → `"MANUFACTURER,MODEL,SERIAL,FIRMWARE"`.
2. The registry tries each adapter's `matches(idn)` in priority order (most specific first).
3. If nothing matches: use `GenericScpiDriver`, which works with IEEE-488.2 common commands
   only, and set the capabilities to "limited". The UI shows **Unsupported model:
   generic mode**.
4. `detect_capabilities()` confirms features by probing safe queries (with the error queue
   checked after each one), not just by trusting the model table.

## 3. Vendor command differences (starting points; verify against each programmer manual)

| Vendor / family | Waveform source | Format | Preamble / scaling | Data |
|---|---|---|---|---|
| Keysight InfiniiVision | `:WAV:SOUR CHAN1` | `:WAV:FORM BYTE\|WORD` | `:WAV:PRE?` | `:WAV:DATA?` (IEEE block) |
| Tektronix (TBS/MSO) | `DATA:SOU CH1` | `DATA:ENC RIB; WFMO:BYT_N 1` | `WFMO?` / `WFMOutpre?` | `CURVE?` |
| Rohde & Schwarz RTB/RTM/RTA | `CHAN1:DATA?` | `FORM REAL` / `FORM UINT,8` | `CHAN1:DATA:HEAD?` | `CHAN1:DATA?` |
| Rigol DS1000Z/MSO5000 | `:WAV:SOUR CHAN1` | `:WAV:MODE NORM\|RAW; :WAV:FORM BYTE` | `:WAV:PRE?` | `:WAV:DATA?` (paged for RAW) |
| Siglent SDS (older) | — | — | `C1:VDIV?`, `C1:OFST?`, `SARA?` | `C1:WF? DAT2` |
| Siglent SDS (X-Plus/HD) | `:WAV:SOUR C1` | `:WAV:WIDT BYTE` | `:WAV:PRE?` | `:WAV:DATA?` |
| GW Instek GDS | `:ACQ1:MEM?` style | vendor-specific header | in header | block |
| Pico Technology | — (no SCPI) | `picosdk` ps2000/3000/… APIs | via SDK | via SDK |
| Hantek / Owon / UNI-T | partial / model-dependent SCPI, some USB-only proprietary | verify per model | | |

Common pitfalls:

- IEEE 488.2 definite-length blocks (`#9000012000…`). Use `query_binary_values` /
  `read_raw` and handle a trailing `\n`.
- Byte order and signedness differ by vendor. Always read the preamble.
- Rigol/Siglent RAW memory reads need the scope **stopped** and paged reads (`:WAV:STAR/STOP`).
- Some scopes need `*OPC?` or a delay after `:SING` before data is valid.
- `SYST:ERR?` is not universal. Fall back to `*ESR?`.
- Socket (`::SOCKET`) resources need `read_termination='\n'`.
- Screenshot commands vary (`:DISP:DATA?`, `HCOP:DATA?`, `SAVE:IMAG`, `SCDP`).

## 4. Capability matrix (fill in as models are validated)

Status on 2026-11-26 (Phase 3). "✔ (manual)" means the feature is implemented from the vendor's programmer
manual and covered by a synthetic-transcript unit test. It has **not** been run on hardware.

| Manufacturer | Model / family | Adapter | Interface | Live | Multi-ch | Auto-meas | Trigger | Screenshot | Export | HW-validated |
|---|---|---|---|---|---|---|---|---|---|---|
| Simulated | SIM-4CH | `simulated_driver.py` | SIM | ✔ | ✔ | ✔ | ✔ | ✔ (PNG) | ✔ | n/a |
| Keysight / Agilent | InfiniiVision DSO-X, MSO-X, EDUX | `keysight.py` | USB-TMC, LAN | ✔ (manual) | ✔ (manual) | ✔ (manual) | ✔ (manual) | ✔ (manual) | ✔ (manual) | ☐ |
| Rigol | DS1000Z, DS2000, MSO5000, DHO | `rigol.py` | USB-TMC, LAN | ✔ (manual) | ✔ (manual) | ✔ (manual) | ✔ (manual) | ✔ (manual, BMP) | ✔ (manual) | ☐ |
| Tektronix | TBS1000, TBS2000 | `tektronix.py` | USB-TMC | ✔ (manual) | ✔ (manual) | ✔ (manual) | ✔ (manual) | ✖ (varies by model) | ✔ (manual) | ☐ |
| Rohde & Schwarz | RTB2000, RTM3000, RTA4000 | `rohde_schwarz.py` | USB-TMC, LAN | ✔ (manual) | ✔ (manual) | ✔ (manual) | ✔ (manual) | ✔ (manual) | ✔ (manual, REAL32, no raw codes) | ☐ |
| Siglent | SDS (all) | `recognised.py` | any | ✖ | ✖ | ✖ | ✖ | ✖ | ✖ | ☐ (identify only; WAVEDESC adapter pending) |
| GW Instek | GDS / MDO / MSO | `recognised.py` | any | ✖ | ✖ | ✖ | ✖ | ✖ | ✖ | ☐ (identify only) |
| Hantek / Owon / UNI-T | any | `recognised.py` | any | ✖ | ✖ | ✖ | ✖ | ✖ | ✖ | ☐ (identify only) |
| Tektronix | MSO/DPO 4/5/6 series | `scpi_driver.py` (generic) | any | ✖ | ✖ | ✖ | ✖ | ✖ | ✖ | ☐ (generic mode; needs a `WFMOutpre` adapter) |
| Pico Technology | PicoScope (SDK) | `sdk/pico.py` | SDK | ✖ | ✖ | ✖ | ✖ | ✖ | ✖ | ☐ (SDK availability only) |
| Any other SCPI instrument | — | `GenericScpiDriver` | any | ✖ | ✖ | ✖ | ✖ | ✖ | ✖ | identify and ping only |

Only tick **HW-validated** after you have run the driver test checklist below on real hardware.

## 5. Adding a new oscilloscope model

1. Create `drivers/manufacturer_adapters/<vendor>_<family>.py` and subclass
   `ScpiOscilloscopeDriver` (or `BaseOscilloscopeDriver` for SDK devices).
2. Implement `matches(idn)` with a precise regex on manufacturer plus model family.
3. Override only the methods whose commands differ. Inherit the rest.
4. Implement `acquire_waveform`. Parse the preamble, convert codes to volts, and attach the
   raw codes and the verbatim preamble.
5. Implement `detect_capabilities()`. Document any unsupported feature in `notes`.
6. Register the adapter in `drivers/registry.py`.
7. Add `config/instruments/<vendor>_<model>.yaml` for timeouts, chunk size, quirks.
8. Add unit tests that use recorded SCPI transcripts (`tests/fixtures/<vendor>/*.txt`)
   through a mock VISA resource.
9. Hardware checklist: identify, per-channel config, timebase, each trigger mode, single
   capture, waveform scaling checked against a known calibrator signal (most scopes have a
   1 kHz probe-comp output), built-in vs software measurement agreement, screenshot,
   USB unplug and LAN cable pull recovery.
10. Update the capability matrix above.

## 6. Discovery

- `pyvisa.ResourceManager().list_resources("?*::INSTR")` covers USB-TMC, GPIB and VXI-11.
- LAN: VXI-11 broadcast (`pyvisa-py` supports `TCPIP::?*`), mDNS/LXI (`_lxi._tcp`, `_vxi-11._tcp`, `_hislip._tcp` through `zeroconf`).
- Serial: `ASRL?*::INSTR`. Only probe these if the user enables it, because probing
  unknown serial devices can have side effects.
- Each candidate is queried with `*IDN?` and a short timeout (for example 500 ms). Failures
  are listed as "unresponsive" and never auto-connected.
- USB-TMC devices that Windows sees but VISA does not list (no driver) are shown as UNAVAILABLE with what to install
  (`communication/usb_presence.py`).
- Pico: the SDK status is shown only when a Pico device (USB vendor 0CE9) is plugged in.
