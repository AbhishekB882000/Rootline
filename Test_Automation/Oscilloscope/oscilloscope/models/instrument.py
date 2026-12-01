"""Instrument identity and capabilities."""
from __future__ import annotations

from dataclasses import asdict, dataclass, field
from typing import Any, Literal, get_args

InterfaceType = Literal["USB", "USBTMC", "LAN", "SERIAL", "GPIB", "SDK", "SIM"]
INTERFACE_TYPES: tuple[str, ...] = get_args(InterfaceType)


@dataclass(frozen=True)
class Capabilities:
    """What a connected instrument can do. ``notes`` holds the reason for anything unsupported,
    shown as a tooltip on the disabled control."""

    live_waveform: bool = False
    multi_channel: bool = False
    auto_measurements: bool = False
    trigger_config: bool = False
    screenshot: bool = False
    waveform_export: bool = False
    single_trigger: bool = False
    autoscale: bool = False
    max_record_length: int | None = None
    supported_measurements: frozenset[str] = frozenset()
    notes: dict[str, str] = field(default_factory=dict, hash=False, compare=True)

    FEATURES = ("live_waveform", "multi_channel", "auto_measurements", "trigger_config", "screenshot",
                "waveform_export", "single_trigger", "autoscale")

    def supports(self, feature: str) -> bool:
        """True when ``feature`` (one of :attr:`FEATURES`) is available."""
        if feature not in self.FEATURES:
            raise KeyError(f"Unknown capability: {feature}")
        return bool(getattr(self, feature))

    def reason(self, feature: str) -> str:
        """Why ``feature`` is unavailable ('' when it is available or no reason was recorded)."""
        return "" if self.supports(feature) else self.notes.get(feature, "Not supported by this instrument")

    def to_dict(self) -> dict[str, Any]:
        data = asdict(self)
        data["supported_measurements"] = sorted(self.supported_measurements)
        return data

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> Capabilities:
        values = {k: data[k] for k in cls.FEATURES if k in data}
        return cls(**values, max_record_length=data.get("max_record_length"),
                   supported_measurements=frozenset(data.get("supported_measurements", ())),
                   notes=dict(data.get("notes", {})))


def parse_idn(idn: str) -> tuple[str, str, str, str]:
    """Splits an IEEE 488.2 ``*IDN?`` reply into (manufacturer, model, serial, firmware).

    Missing fields come back as '' so a short or odd reply never raises; the caller decides
    whether the identity is usable.
    """
    parts = [p.strip() for p in idn.strip().split(",")]
    parts += [""] * (4 - len(parts))
    return parts[0], parts[1], parts[2], ",".join(parts[3:]).strip(",")


@dataclass(frozen=True)
class InstrumentInfo:
    """Identity of one connected (or simulated) instrument."""

    manufacturer: str
    model: str
    serial: str
    firmware: str
    interface: InterfaceType
    resource: str                       # VISA address, IP, SDK handle id or "SIM"
    channels: int
    capabilities: Capabilities = field(default_factory=Capabilities)
    simulated: bool = False

    def __post_init__(self) -> None:
        if self.interface not in INTERFACE_TYPES:
            raise ValueError(f"interface must be one of {INTERFACE_TYPES}, not {self.interface!r}")
        if not 1 <= self.channels <= 16:
            raise ValueError(f"channels must be 1..16, not {self.channels}")
        if self.simulated != (self.interface == "SIM"):
            raise ValueError("an instrument is simulated exactly when its interface is SIM")

    @property
    def label(self) -> str:
        """Short display name, marked SIMULATED for the simulator."""
        text = f"{self.manufacturer} {self.model} ({self.serial or 'no serial'})"
        return f"{text} [SIMULATED]" if self.simulated else text

    @property
    def channel_names(self) -> tuple[str, ...]:
        return tuple(f"CH{i}" for i in range(1, self.channels + 1))

    def to_dict(self) -> dict[str, Any]:
        data = asdict(self)
        data["capabilities"] = self.capabilities.to_dict()
        return data

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> InstrumentInfo:
        values = dict(data)
        values["capabilities"] = Capabilities.from_dict(values.get("capabilities", {}))
        return cls(**values)
