"""Let the GUI thread pause a Continue worker between simulation steps.

Continue runs the stepped session on a Python thread. While it runs, every
Qt call the GUI thread makes gives up the interpreter lock and must wait up
to the switch interval to get it back, so rebuilding a level with a few
hundred items took seconds instead of milliseconds. Reading the session
mid-step would also see half-applied state.

`StepGate.hold()` asks the worker to park at its next step boundary
(`checkpoint`, called from `advance`'s ``on_step``) and waits until it has,
so the GUI then has the interpreter to itself and reads a consistent
session. The worker resumes when the last hold ends.
"""
from __future__ import annotations

import threading
from collections.abc import Iterator
from contextlib import contextmanager


class StepGate:
    """A pause request from the GUI thread, honoured between steps."""

    #: How long `hold` waits for the worker to park before going ahead
    #: anyway. One engine step is far shorter; this only guards against a
    #: worker stuck outside `advance`.
    PARK_TIMEOUT = 2.0

    def __init__(self) -> None:
        self._cond = threading.Condition()
        self._holds = 0
        self._parked = False
        self._active = True

    def checkpoint(self) -> None:
        """Worker thread, between steps: park while the GUI holds the gate."""
        if not self._holds:          # fast path: one int read per step
            return
        with self._cond:
            if not self._holds:
                return
            self._parked = True
            self._cond.notify_all()
            while self._holds:
                self._cond.wait()
            self._parked = False

    def finish(self) -> None:
        """Worker thread, on exit: nothing will park from now on."""
        with self._cond:
            self._active = False
            self._cond.notify_all()

    @property
    def parked(self) -> bool:
        return self._parked

    @contextmanager
    def hold(self, timeout: float | None = None) -> Iterator[None]:
        """GUI thread: keep the worker parked for the body of the block."""
        with self._cond:
            self._holds += 1
            self._cond.wait_for(lambda: self._parked or not self._active,
                                self.PARK_TIMEOUT if timeout is None
                                else timeout)
        try:
            yield
        finally:
            with self._cond:
                self._holds -= 1
                self._cond.notify_all()


#: Interpreter switch interval while a Continue worker runs (seconds).
#: Python's default (5 ms) is how long the GUI thread can wait to get the
#: interpreter back after *every* Qt call while the worker is busy, so a
#: level change or a repaint during Continue took seconds. 0.5 ms makes it
#: about the speed of a paused session; the worker only pays when the GUI
#: actually wants the interpreter.
FAST_SWITCH_INTERVAL = 0.0005

_fast_users = 0
_saved_interval: float | None = None
_fast_lock = threading.Lock()


def begin_fast_handoff() -> None:
    """A worker starts: hand the interpreter back to the GUI quickly."""
    import sys
    global _fast_users, _saved_interval
    with _fast_lock:
        if _fast_users == 0:
            _saved_interval = sys.getswitchinterval()
            sys.setswitchinterval(min(_saved_interval, FAST_SWITCH_INTERVAL))
        _fast_users += 1


def end_fast_handoff() -> None:
    """A worker finished: restore the interval when the last one ends."""
    import sys
    global _fast_users, _saved_interval
    with _fast_lock:
        if _fast_users == 0:
            return
        _fast_users -= 1
        if _fast_users == 0 and _saved_interval is not None:
            sys.setswitchinterval(_saved_interval)
            _saved_interval = None
