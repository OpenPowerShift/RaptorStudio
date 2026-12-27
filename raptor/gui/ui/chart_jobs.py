"""Background chart building for the Results Charts tab.

Chart builders return plain `ChartSpec` data, so the expensive part (big
ribbons, treemaps, rankings) can run off the GUI thread. Painting stays on
the GUI thread; this service only runs the build callable and hands the
result back with the token it was requested under.
"""
from __future__ import annotations

from collections.abc import Callable
from typing import Any

from PySide6.QtCore import QObject, QThreadPool, Signal, SignalInstance

from raptor.gui.ui.window_support import WorkerRunnable


class _Job(WorkerRunnable):
    def __init__(self, key: str, token: int,
                 build: Callable[[], Any], currency: str | None,
                 signal: SignalInstance) -> None:
        super().__init__()
        self._key = key
        self._token = token
        self._build = build
        self._currency = currency
        self._signal = signal

    def work(self) -> None:
        from raptor.api.insight.axes import currency
        spec = None
        error = ""
        try:
            with currency(self._currency):
                spec = self._build()
        except ValueError as exc:
            # A builder saying "this chart cannot be drawn": not a crash.
            error = str(exc)
        except Exception as exc:      # noqa: BLE001 - shown on the page
            error = str(exc)
        try:
            self._signal.emit(self._key, self._token, spec, error)
        except RuntimeError:
            pass            # the page closed meanwhile: nobody is waiting


class ChartJobs(QObject):
    """A small worker pool; requests are cheap and stale results ignored."""

    ready = Signal(str, int, object, str)

    def __init__(self, parent: QObject | None = None) -> None:
        super().__init__(parent)
        self._pool = QThreadPool(self)
        # Two workers: a build the user has already left cannot be
        # cancelled, so a second lets the new chart start without waiting
        # for it. More would multiply a large model's temporary lists; the
        # token discards the stale result.
        self._pool.setMaxThreadCount(2)

    def request(self, key: str, token: int, build: Callable[[], Any],
                currency: str | None = None) -> None:
        # A queued build for a chart the user already left is useless.
        self._pool.clear()
        self._pool.start(_Job(key, token, build, currency, self.ready))

    def wait(self, msec: int = 10_000) -> bool:
        """Test/teardown helper: wait for the current build to finish."""
        return self._pool.waitForDone(msec)
