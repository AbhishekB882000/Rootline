"""What the dashboard shows and where each value comes from.

Each parameter names its decoded block and field (``TRACK_TEMP.ntc``) plus optional
fallbacks used when the primary block hasn't arrived yet. The card always shows which
source the value came from. Add a firmware parameter by adding a line here.

Units: temperatures in °C and I in A, as agreed for this dashboard. No thresholds are
defined, so values are never coloured good/bad.
"""
from __future__ import annotations

from dataclasses import dataclass

from .decode.blocks import CALENDAR, HEAP


@dataclass(frozen=True)
class Source:
    block: str
    key: str

    @property
    def label(self) -> str:
        return f"{self.block}.{self.key}"


@dataclass(frozen=True)
class Param:
    label: str
    sources: tuple[Source, ...]  # first available wins
    unit: str = ""
    decimals: int = 2

    @property
    def primary(self) -> Source:
        return self.sources[0]


def _p(label: str, *sources: tuple[str, str], unit: str = "", decimals: int = 2) -> Param:
    return Param(label, tuple(Source(b, k) for b, k in sources), unit, decimals)


DERATE = "TRACK_DERATE"
SLOPE = "NTC_SLOPE"

NTC = _p("NTC", ("TRACK_TEMP", "ntc"), ("AMBIENT_EST", "ntc"), ("LOCAL_TRACK_EST", "ntc"), (SLOPE, "ntc"),
         (DERATE, "ntc"), unit="°C")
TEMPERATURES: tuple[Param, ...] = (
    NTC,
    _p("Ttrk", ("TRACK_TEMP", "Ttrk"), (SLOPE, "Ttrk"), unit="°C"),
    _p("Ttrk_f", ("TRACK_TEMP", "Ttrk_f"), unit="°C"),
)
# Tavg, Ttrk_est and Tamb are not on the dashboard; they are still decoded (Decoded Blocks).

# Newer firmware sends the current as I_RPH (with Rated) instead of I.
CURRENT = _p("Current", ("TRACK_TEMP", "I_RPH"), ("TRACK_TEMP", "I"), ("AMBIENT_EST", "I"), (DERATE, "I_RPH"),
             unit="A")
RATED = _p("Rated", ("TRACK_TEMP", "Rated"), (DERATE, "Rated"), unit="A", decimals=1)

# TRACK_DERATE: sent when the firmware derates or recovers the current limit, e.g.
#   TRACK_DERATE : DERATE 30->29 A ntc=51.80 I_RPH=30.02 Rated=30.0 track=97.4 pred=98.2 band=95.0..100.0 I_allowed=29.9
# track / pred / band have no documented unit, so none is shown.
I_ALLOWED = _p("I_allowed", ("TRACK_TEMP", "I_allowed"), (DERATE, "I_allowed"), unit="A", decimals=1)
ELECTRICAL: tuple[Param, ...] = (CURRENT, RATED, I_ALLOWED)
TRACK = _p("track", (DERATE, "track"), decimals=1)
PRED = _p("pred", (DERATE, "pred"), decimals=1)
DERATE_KPIS: tuple[Param, ...] = (TRACK, PRED)
DERATE_TRACKING: tuple[Param, ...] = (
    TRACK,
    PRED,
    _p("band min", (DERATE, "band_min"), decimals=1),
    _p("band max", (DERATE, "band_max"), decimals=1),
)
# NTC_SLOPE : ntc=45.20 d30=0.400 s5=0.320 s20=0.150 n=40 lead5=1.60 lead20=0.75 Ttrk=78.40
# Slopes in °C/min: lead (°C) = TAU_N (min) * slope, here with a trial TAU_N of 5 min.
D30 = _p("d30", (SLOPE, "d30"), unit="°C/min", decimals=3)
S5 = _p("s5", (SLOPE, "s5"), unit="°C/min", decimals=3)
S20 = _p("s20", (SLOPE, "s20"), unit="°C/min", decimals=3)
N = _p("n", (SLOPE, "n"), decimals=0)
LEAD5 = _p("lead5", (SLOPE, "lead5"), unit="°C")
LEAD20 = _p("lead20", (SLOPE, "lead20"), unit="°C")
# (param, what it tells you), as documented by the firmware developer.
SLOPE_FIELDS: tuple[tuple[Param, str], ...] = (
    (D30, "NTC change over the last 30 s. Raw variation: shows peaks and ADC noise directly."),
    (S5, "Slope fitted over the last 2.5 min. Fast-reacting, with some smoothing."),
    (S20, "Slope fitted over up to 20 min, what the lead feature would use. Very smooth, reacts slowly."),
    (N, "Readings in the slope buffer (0–40). Restarts at each session start/stop; s5 and s20 are 0 "
        "until there are 5 readings."),
    (LEAD5, "Correction the model would add from s5 with a trial TAU_N of 5 min (slope clamped to −0.05…1, "
            "lead ≤ 30 °C)."),
    (LEAD20, "The same correction from s20. Shows how large it would get during a peak."),
    (_p("Ttrk", (SLOPE, "Ttrk"), unit="°C"), "Current track estimate, correction not applied. Compare Ttrk + lead "
                                             "with the thermocouple."),
)

# Columns of the derate event table: (header, field, unit).
DERATE_COLUMNS: tuple[tuple[str, str, str], ...] = (
    ("ntc", "ntc", "°C"), ("I_RPH", "I_RPH", "A"), ("Rated", "Rated", "A"), ("I_allowed", "I_allowed", "A"),
    ("track", "track", ""), ("pred", "pred", ""), ("band", "band", ""),
)

HEAP_TOTAL = Source(HEAP, "total")
HEAP_USED = Source(HEAP, "used")
HEAP_FREE = Source(HEAP, "free")
HEAP_MIN_FREE = Source(HEAP, "min_ever_free")


@dataclass(frozen=True)
class Flag:
    label: str
    source: Source


# Labels are the firmware's own field names; their meaning isn't documented yet.
ESTIMATION_FLAGS: tuple[Flag, ...] = (
    Flag("AMBIENT valid", Source("AMBIENT_EST", "valid")),
    Flag("AMBIENT dflt", Source("AMBIENT_EST", "dflt")),
    Flag("AMBIENT clamp", Source("AMBIENT_EST", "clamp")),
    Flag("TRACK valid", Source("LOCAL_TRACK_EST", "valid")),
    Flag("TRACK warmup", Source("LOCAL_TRACK_EST", "warmup")),
)

CALIBRATION_FLAGS: tuple[Flag, ...] = (
    Flag("ambcal", Source("LOCAL_TRACK_EST", "ambcal")),
    Flag("risecal", Source("LOCAL_TRACK_EST", "risecal")),
    Flag("ambsus", Source("LOCAL_TRACK_EST", "ambsus")),
)

DEVICE_TIME = Source(CALENDAR, "time")
