"""Exceptions whose text tells the user what happened and what to do."""
from __future__ import annotations


class RootlineError(Exception):
    """``str()`` is "<what happened>. <fix>"."""

    def __init__(self, message: str, fix: str = "") -> None:
        super().__init__(message)
        self.message = message
        self.fix = fix

    def __str__(self) -> str:
        what = self.message.rstrip(". ")
        return f"{what}. {self.fix}" if self.fix else f"{what}."


class DataRootNotSet(RootlineError):
    def __init__(self, message: str = "The Rootline data folder is not set",
                 fix: str = "Set it in the Rootline portal under Settings, or choose it when the tool asks.") -> None:
        super().__init__(message, fix)


class DataRootUnavailable(RootlineError):
    def __init__(self, path: object, reason: str, fix: str = "") -> None:
        self.path = str(path)
        self.reason = reason
        super().__init__(f"The Rootline data folder {self.path} can't be used: {reason}",
                         fix or "Reconnect the drive or fix the folder, then try again, or choose another "
                                "folder in the Rootline portal under Settings.")


class ConfigError(RootlineError):
    def __init__(self, field: str, reason: str, fix: str = "") -> None:
        self.field = field
        self.reason = reason
        super().__init__(f"Rootline config field '{field}' is invalid: {reason}",
                         fix or "Correct it in %APPDATA%\\Rootline\\config.json, or delete the file to start again.")
