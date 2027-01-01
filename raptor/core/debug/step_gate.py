"""Let the GUI thread pause and pace a simulation worker between its steps.

Continue and an animated run both step the engine on a Python thread. While
it runs, every Qt call the GUI thread makes gives up the interpreter lock
and must wait up to the switch interval to get it back, so rebuilding a
level with a few hundred items took seconds instead of milliseconds.
Reading the engine mid-step would also see half-applied state.

`StepGate.hold()` asks the worker to park at its next step boundary
(`checkpoint` or `pace`) and waits until it has, so the GUI then has the
interpreter to itself and reads one consistent moment. The worker resumes
when the last hold ends.

The animation speed is a delay between steps (`pace`), waited out on the
worker. The worker counts as parked for all of it, so a hold never waits
for the delay, and a stop or a new speed ends or changes it at once.

One instant of the simulation can take several steps: a repair ends, then
the nodes after it follow, one by one. A hold may come between them, but a
pause waits for the last one (`settled`), without the delay. Otherwise a
paused model could show a hierarchy still degraded with nothing wrong in it.
"""
from __future__ import annotations

import threading
import time
from collections.abc import Iterator
from contextlib import contextmanager


class _StopEvent(threading.Event):
    """The worker's stop request. Setting it also ends a delay in progress."""

    def __init__(self, gate: StepGate) -> None:
        super().__init__()
        self._gate = gate

    def set(self) -> None:
        super().set()
        self._gate._wake()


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
        self._paused = False
        self._settled = True
        self._active = True
        self._delay = 0.0
        #: Ask the worker to stop. The worker reads it between steps.
        self.stop_event: threading.Event = _StopEvent(self)

    def _wake(self) -> None:
        with self._cond:
            self._cond.notify_all()

    @property
    def delay(self) -> float:
        return self._delay

    def set_delay(self, seconds: float) -> None:
        """GUI thread: the delay between steps from now on, 0 for none. A
        delay in progress is measured against the new value."""
        if seconds == self._delay:
            return
        with self._cond:
            self._delay = seconds
            self._cond.notify_all()

    def pause(self) -> None:
        """Park the worker at the end of the instant in hand until `resume`,
        or until it is asked to stop. Either thread may call it."""
        with self._cond:
            self._paused = True
            self._cond.notify_all()

    def resume(self) -> None:
        with self._cond:
            self._paused = False
            self._cond.notify_all()

    def _kept_waiting(self) -> bool:
        return bool(self._holds) or (self._paused and self._settled
                                     and not self.stop_event.is_set())

    def wait_paused(self, timeout: float) -> bool:
        """Wait until the worker has paused or ended; False after `timeout`
        seconds."""
        with self._cond:
            return self._cond.wait_for(
                lambda: (self._paused and self._parked and self._settled)
                or not self._active,
                timeout)

    def pace(self, settled: bool = True) -> None:
        """Worker thread, between steps: wait out the delay, parked. Also
        parks while the GUI holds the gate, as `checkpoint` does; that
        does not lengthen the delay. A pause ends the delay of a step that
        is not the last of its instant (`settled` False)."""
        self._settled = settled
        if not self._delay and not self._kept_waiting():
            return
        started = time.monotonic()
        with self._cond:
            self._parked = True
            self._cond.notify_all()
            while True:
                if self._kept_waiting():
                    self._cond.wait()
                    continue
                left = started + self._delay - time.monotonic()
                if left <= 0 or self.stop_event.is_set() \
                        or (self._paused and not settled):
                    break
                self._cond.wait(left)
            self._parked = False

    def checkpoint(self, settled: bool = True) -> None:
        """Worker thread, between steps: park while the GUI holds the gate
        or, at the end of an instant (`settled`), the run is paused."""
        self._settled = settled
        if not self._holds and not self._paused:    # fast path, every step
            return
        with self._cond:
            if not self._kept_waiting():
                return
            self._parked = True
            self._cond.notify_all()
            while self._kept_waiting():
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

    def begin_hold(self, timeout: float | None = None) -> bool:
        """GUI thread: park the worker until the matching `end_hold`.
        Returns whether it is parked (or has ended): False when it did not
        reach a step boundary within `timeout` seconds. It then parks at
        the next one."""
        with self._cond:
            self._holds += 1
            return self._cond.wait_for(
                lambda: self._parked or not self._active,
                self.PARK_TIMEOUT if timeout is None else timeout)

    def end_hold(self) -> None:
        """GUI thread: give up one `begin_hold`."""
        with self._cond:
            self._holds -= 1
            self._cond.notify_all()

    @contextmanager
    def hold(self, timeout: float | None = None) -> Iterator[bool]:
        """GUI thread: keep the worker parked for the body of the block.
        Yields what `begin_hold` returns."""
        parked = self.begin_hold(timeout)
        try:
            yield parked
        finally:
            self.end_hold()


#: Interpreter switch interval while a simulation worker runs (seconds).
#: Python's default (5 ms) is how long the GUI thread can wait to get the
#: interpreter back after *every* Qt call while the worker is busy, so a
#: level change or a repaint during a run took seconds. 0.5 ms makes it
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
