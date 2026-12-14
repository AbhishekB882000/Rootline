"""Driver base class, the implementation registry and ``DriverSet``.

Selection: in a dry run (``mode: sim``) every instrument uses its ``sim`` implementation. In a
real run the profile's ``instruments.<name>.impl`` is opened; if that fails (not connected,
package missing, board not built yet) the ``manual`` implementation is used when the catalogue
lists one, and an alert says so. If there is no manual implementation the instrument is
unavailable and the tests that need it are NOT RUN."""
from __future__ import annotations

import logging
import threading
from typing import Any

from ..core.errors import InstrumentUnavailable

log = logging.getLogger(__name__)

#: instrument -> impl name -> class
IMPLS: dict[str, dict[str, type["Driver"]]] = {}


def register(instrument: str, impl: str):
    def deco(cls: type["Driver"]) -> type["Driver"]:
        IMPLS.setdefault(instrument, {})[impl] = cls
        cls.instrument = instrument
        cls.impl = impl
        return cls
    return deco


class Driver:
    instrument = ""
    impl = ""
    simulated = False
    manual = False

    def __init__(self, run: Any, settings: dict[str, Any]) -> None:
        self.run = run
        self.settings = dict(settings or {})
        self.lock = threading.RLock()

    # lifecycle ------------------------------------------------------------
    def open(self) -> None:
        """Connect. Raise on failure (the DriverSet falls back)."""

    def close(self) -> None:
        """Disconnect; must never raise."""

    def connected(self) -> bool:
        return True

    def reconnect(self) -> None:
        try:
            self.close()
        finally:
            self.open()

    def describe(self) -> str:
        return f"{self.instrument}: {self.impl}" + (" (SIMULATED)" if self.simulated else "")

    def test_connection(self) -> tuple[bool, str]:
        try:
            self.open()
            return True, self.describe()
        except Exception as exc:
            return False, f"{type(exc).__name__}: {exc}"

    # helpers ------------------------------------------------------------
    def ask(self, kind: str, text: str, **kw: Any) -> dict[str, Any]:
        ctx = getattr(self.run, "current", None)
        if ctx is not None:
            return ctx.ask(kind, text, **kw)
        kw.setdefault("timeout_s", self.run.param("prompt_timeout_s", 600))
        return self.run.prompts.ask(kind, text, **kw)

    def publish(self, channel: str, data: Any) -> None:
        self.run.publish(channel, data)

    def sleep(self, seconds: float) -> None:
        ctx = getattr(self.run, "current", None)
        if ctx is not None:
            ctx.sleep(seconds)
        else:
            self.run.clock.sleep(seconds)


class NotBuilt(Driver):
    """A planned in-house board (EV emulator, IO board) that doesn't exist yet."""

    def open(self) -> None:
        raise InstrumentUnavailable(f"{self.instrument}: the {self.impl} driver is planned but not built yet")


class DriverSet:
    def __init__(self, run: Any, profile: dict[str, Any]) -> None:
        self.run = run
        self.profile = profile
        self.mode = profile.get("mode", "real")
        self._drivers: dict[str, Driver] = {}
        self._failed: dict[str, tuple[float, str]] = {}
        self.lock = threading.RLock()
        self.notes: list[str] = []
        from . import load_impls
        load_impls()

    def settings(self, name: str) -> dict[str, Any]:
        return dict((self.profile.get("instruments") or {}).get(name) or {})

    def _chain(self, name: str) -> list[str]:
        impls = IMPLS.get(name, {})
        if self.mode == "sim":
            return ["sim"] if "sim" in impls else []
        wanted = self.settings(name).get("impl") or ""
        chain = [wanted] if wanted in impls else []
        if wanted and wanted not in impls:
            self.notes.append(f"{name}: unknown driver '{wanted}'")
        if "manual" in impls and "manual" not in chain:
            chain.append("manual")
        if name == "manual" and "ui" in impls and "ui" not in chain:
            chain.append("ui")
        return chain

    def get(self, name: str) -> Driver:
        with self.lock:
            drv = self._drivers.get(name)
            if drv is not None:
                return drv
            failed = self._failed.get(name)
            if failed is not None and self.run.clock.now() - failed[0] < 30.0:
                raise InstrumentUnavailable(failed[1])
            reasons: list[str] = []
            for impl in self._chain(name):
                cls = IMPLS[name][impl]
                drv = cls(self.run, self.settings(name))
                try:
                    drv.open()
                except Exception as exc:
                    reasons.append(f"{impl}: {exc}")
                    log.warning("instrument %s (%s) not available: %s", name, impl, exc)
                    try:
                        drv.close()
                    except Exception:
                        log.debug("closing is best effort: the device or handle may already be gone", exc_info=True)  # reviewed
                    continue
                if reasons:
                    self.run.alert(f"{name}: using the {impl} driver ({'; '.join(reasons)})")
                self._drivers[name] = drv
                self._failed.pop(name, None)
                self.run.publish("run", {"event": "instrument", "name": name, "impl": impl,
                                         "simulated": drv.simulated, "manual": drv.manual})
                return drv
            reason = f"instrument '{name}' unavailable" + (f" ({'; '.join(reasons)})" if reasons else
                                                          " (no driver implementation)")
            self._failed[name] = (self.run.clock.now(), reason)
            raise InstrumentUnavailable(reason)

    def available(self, name: str) -> bool:
        try:
            self.get(name)
            return True
        except InstrumentUnavailable:
            return False

    def loaded(self) -> dict[str, Driver]:
        with self.lock:
            return dict(self._drivers)

    def reconnect(self, names: list[str] | None = None) -> list[str]:
        """Reconnect the named (or all loaded) drivers; returns the ones that came back."""
        ok = []
        for name, drv in self.loaded().items():
            if names is not None and name not in names:
                continue
            try:
                drv.reconnect()
                ok.append(name)
            except Exception as exc:
                log.warning("reconnect %s failed: %s", name, exc)
        return ok

    def close_all(self) -> None:
        for drv in self.loaded().values():
            try:
                drv.close()
            except Exception:
                log.exception("closing %s", getattr(drv, "instrument", drv))
        with self.lock:
            self._drivers.clear()

    def status(self) -> dict[str, Any]:
        out = {}
        for name, drv in self.loaded().items():
            try:
                conn = drv.connected()
            except Exception:
                conn = False
            out[name] = {"impl": drv.impl, "simulated": drv.simulated, "manual": drv.manual, "connected": conn}
        for name, (t, reason) in self._failed.items():
            out.setdefault(name, {"impl": "", "connected": False, "error": reason})
        return out


def test_instrument(run: Any, name: str, settings: dict[str, Any]) -> tuple[bool, str]:
    """The config window's 'test connection' button: open the configured driver, then close it."""
    from . import load_impls
    load_impls()
    impl = settings.get("impl") or ""
    cls = IMPLS.get(name, {}).get(impl)
    if cls is None:
        return False, f"no driver '{impl}' for {name}"
    drv = cls(run, settings)
    ok, msg = drv.test_connection()
    try:
        drv.close()
    except Exception:
        log.debug("closing is best effort: the device or handle may already be gone", exc_info=True)  # reviewed
    return ok, msg
