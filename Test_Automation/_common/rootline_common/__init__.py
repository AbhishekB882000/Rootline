"""Shared infrastructure for the Rootline test tools (docs/implementation/P1_Shared_Foundation.md).

Paths, config, naming, clocks and sessions come from here; no tool keeps its own copy."""
from __future__ import annotations

from .errors import ConfigError, DataRootNotSet, DataRootUnavailable, RootlineError

__all__ = ["RootlineError", "DataRootNotSet", "DataRootUnavailable", "ConfigError"]
