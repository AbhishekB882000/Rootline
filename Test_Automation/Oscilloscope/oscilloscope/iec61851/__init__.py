"""IEC 61851-1 Control Pilot characterisation. Oscilloscope measurements alone never establish
compliance with IEC 61851-1 (CLAUDE.md rule 9)."""
from oscilloscope.iec61851.cp_analysis import CpAnalysis, Interruption, Quality, analyse
from oscilloscope.iec61851.current_advertisement import Advertisement, advertised_current
from oscilloscope.iec61851.limits import Limit, LimitsError, LimitSet, load_limits, parse_limits
from oscilloscope.iec61851.state_detection import STATES, StateResult, detect_state

DISCLAIMER = ("Oscilloscope-based CP characterisation; not a statement of full IEC 61851-1 compliance.")

__all__ = ["DISCLAIMER", "STATES", "Advertisement", "CpAnalysis", "Interruption", "Limit", "LimitSet", "LimitsError",
           "Quality", "StateResult", "advertised_current", "analyse", "detect_state", "load_limits", "parse_limits"]
