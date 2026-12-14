# Architecture

## 1. Layers

```
┌─────────────────────────────────────────────────────────────────┐
│ UI (ui/)  OscilloscopePage → Instrument | Waveform | Measurement │
│           | IEC61851 | Session panels   (UI thread only)         │
└───────────────▲───────────────────────────────┬─────────────────┘
                │ signals / thread-safe queues    │ commands
┌───────────────┴───────────────────────────────▼─────────────────┐
│ Services: AcquisitionManager · TestRunner · SessionManager       │
│           ReportGenerator · ConfigManager                        │
└───────────────▲───────────────────────────────┬─────────────────┘
                │                               │
┌───────────────┴─────────┐   ┌─────────────────▼─────────────────┐
│ Analysis (pure, no I/O) │   │ ConnectionManager / CommsManager  │
│ measurements/ iec61851/ │   │  per-instrument lock + cmd queue  │
│ waveform_processor      │   └─────────────────┬─────────────────┘
└─────────────────────────┘                     │
                              ┌─────────────────▼─────────────────┐
                              │ BaseOscilloscopeDriver             │
                              │  ├─ ScpiOscilloscopeDriver (VISA)  │
                              │  │   └─ vendor adapters            │
                              │  ├─ SdkDriver (PicoSDK …)          │
                              │  └─ SimulatedOscilloscopeDriver    │
                              └────────────────────────────────────┘
```

**Rule:** analysis code must be pure functions on `Waveform` objects, with no instrument
or UI access. That keeps it fully unit-testable.

## 2. Core models (`models/`)

```python
@dataclass(frozen=True)
class InstrumentInfo:
    manufacturer: str; model: str; serial: str; firmware: str
    interface: Literal["USB","USBTMC","LAN","SERIAL","SDK","SIM"]
    resource: str                     # VISA address / IP / SDK handle id
    channels: int
    capabilities: "Capabilities"
    simulated: bool = False

@dataclass
class Capabilities:
    live_waveform: bool; multi_channel: bool; auto_measurements: bool
    trigger_config: bool; screenshot: bool; waveform_export: bool
    single_trigger: bool; autoscale: bool; max_record_length: int | None
    supported_measurements: set[str]
    notes: dict[str, str]             # reason when unsupported

@dataclass
class Waveform:
    channel: str
    t0: float; dt: float              # seconds
    samples: np.ndarray               # float64 volts (after probe attenuation)
    raw: np.ndarray | None            # raw ADC codes, if available
    preamble: dict                    # vendor preamble kept verbatim
    acquired_at: datetime
    instrument: InstrumentInfo
    settings: "ChannelSettings"
    origin: Literal["HARDWARE","SIMULATED","FILE"]
    waveform_id: str                  # uuid, used by logs/reports

@dataclass
class MeasurementResult:
    name: str; value: float | None; unit: str; channel: str
    source: Literal["INSTRUMENT","SOFTWARE"]
    status: Literal["VALID","INVALID","UNSUPPORTED","ERROR"]
    message: str = ""

class TestStatus(Enum): PASS, FAIL, NOT_TESTED, ERROR
```

## 3. Threading and concurrency

| Thread | Responsibility |
|---|---|
| UI thread | Rendering and user input only. Receives frames through signals or queues. |
| Acquisition worker | Loop: arm → wait for trigger → fetch → push `Waveform` to a bounded queue (maxsize ≈ 2–4, drop oldest). |
| Test runner worker | Runs test sequences. Takes exclusive control of the instrument (pauses live view). |
| Session writer | Optional. Async writes of waveforms and events to storage. |

- `CommunicationManager` owns a `threading.RLock` per instrument. Every SCPI exchange
  (`write`, `query`, `read_raw`) goes through `with comms.lock:`. A multi-command
  transaction (for example "set source → read preamble → read data") holds the lock for
  the whole transaction.
- Live view and test runner are mutually exclusive owners. The runner asks the
  `AcquisitionManager` to pause and waits for confirmation before it takes the lock.
- Stop and disconnect: signal the worker → join with timeout → `driver.disconnect()` →
  `resource.close()` → `ResourceManager.close()` when the last instrument is released.
  This also runs on app exit (`atexit` plus the window close event).

## 4. Connection monitoring and reconnection

- Heartbeat every N seconds (configurable) while idle: `*OPC?` or `*IDN?`.
- On `VisaIOError` / timeout: log a `COMM_ERROR` event, mark the state `DEGRADED`, retry
  with backoff (for example 0.5 s, 1 s, 2 s; configurable), then `reconnect()`.
- After 3 failed attempts: state `DISCONNECTED`, stop acquisition, any test still running
  becomes `ERROR`, and the user is notified.
- After a reconnect, re-check `*IDN?`. If the serial number differs, refuse to continue
  the session.

## 5. Data flow for a test

```
TestRunner → apply settings → driver.single() → driver.acquire_waveform(ch)
  → waveform_processor.validate_quality() ── fail → NOT_TESTED / ERROR
  → measurements / iec61851 analysis → compare against limits (test_limits)
  → TestResult(measured, expected, tolerance, status, waveform_id)
  → SessionManager.record_result() + WaveformStorage.save()
```

## 6. Storage layout

```
{dataRoot}\SCOPE\<YYYY-MM>\SCOPE_<model>-<serial>_<start>_UTC+HHMM\   (a Rootline session; SIM when simulated)
    session.json           # Rootline: start, end, status; notes.sessionId = the OSC-… ID below
    session.db             # SQLite: session, instrument, config, tests, results, events
    waveforms/<waveform_id>.h5    # samples + raw + preamble + metadata (or .npz)
    screenshots/<id>.png
    reports/<SESSION_ID>.pdf | .csv
    session.lock           # present while the session is open (crash detection)
```

If the host app already has a database or storage layer, use it instead and keep this
logical schema.

## 7. Configuration

- `config/defaults.yaml`: global defaults (timeouts, intervals, thresholds, report path, log level).
- `config/instruments/<manufacturer>_<model>.yaml`: per-instrument overrides kept separate.
- `config/test_limits.yaml`: IEC limits with provenance (see `IEC61851_TEST_SPEC.md`).
- User changes are stored in the app's user config location. **Restore defaults** deletes
  the overrides.
