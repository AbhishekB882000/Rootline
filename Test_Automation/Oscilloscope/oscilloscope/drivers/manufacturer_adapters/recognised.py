"""Instruments that are recognised but don't have a waveform adapter yet.

Their waveform transfer differs too much from the families above to share code safely (see
docs/DRIVER_DEVELOPMENT.md §3): Siglent (``WAVEDESC`` binary preamble), GW Instek (vendor header),
Hantek / Owon / UNI-T (model-dependent, partly proprietary). They connect in identify-only mode, and
the UI says which vendor was recognised and why features are unavailable, instead of guessing
commands. Each needs an adapter written and validated against its programmer manual and hardware.
"""
from __future__ import annotations

import re
from typing import ClassVar

from oscilloscope.drivers.scpi_driver import GenericScpiDriver
from oscilloscope.models.instrument import Capabilities, parse_idn


class _RecognisedLimited(GenericScpiDriver):
    priority = 1
    reason: ClassVar[str] = ""

    @classmethod
    def matches(cls, idn: str) -> bool:
        manufacturer, model, _, _ = parse_idn(idn)
        return bool(re.search(cls.manufacturer_re, manufacturer, re.I) and re.search(cls.model_re, model, re.I))

    def detect_capabilities(self) -> Capabilities:
        return Capabilities(notes={f: self.reason for f in Capabilities.FEATURES})


class SiglentLimitedDriver(_RecognisedLimited):
    display_name = "Siglent SDS (recognised, adapter pending)"
    manufacturer_re = r"SIGLENT"
    model_re = r"^SDS"
    reason = "Siglent recognised; its WAVEDESC waveform format needs a dedicated adapter (pending)"


class GwInstekLimitedDriver(_RecognisedLimited):
    display_name = "GW Instek GDS (recognised, adapter pending)"
    manufacturer_re = r"GW\s?INSTEK|GOOD\s?WILL"
    model_re = r"^(GDS|MDO|MSO)"
    reason = "GW Instek recognised; its waveform header needs a dedicated adapter (pending)"


class LowCostLimitedDriver(_RecognisedLimited):
    display_name = "Hantek / Owon / UNI-T (recognised, adapter pending)"
    manufacturer_re = r"HANTEK|OWON|UNI-?T|UNIT"
    model_re = r".*"
    reason = "Recognised; SCPI support is model-dependent and needs a validated adapter"
