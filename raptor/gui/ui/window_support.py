"""Small helpers shared by the main window and its mixins."""
from __future__ import annotations

import gc
import tempfile
import threading
import time
from collections.abc import Callable
from typing import Any

from PySide6.QtCore import QObject, QRunnable, QThread
from PySide6.QtWidgets import QWidget


#: Cyclic-GC suppression shared by every worker thread of the GUI (see
#: `WorkerThread`). A worker thread must not collect Qt wrappers owned by
#: the GUI thread. Disable/enable is reference-counted so one worker's
#: exit cannot re-enable collection while another is still running.
_GC_SUPPRESS_LOCK = threading.Lock()
_GC_SUPPRESS_USERS = 0
_GC_SUPPRESS_RESTORE = False


def _suppress_cyclic_gc() -> None:
    """Disable cyclic GC for a worker; safe when workers overlap."""
    global _GC_SUPPRESS_USERS, _GC_SUPPRESS_RESTORE
    with _GC_SUPPRESS_LOCK:
        if _GC_SUPPRESS_USERS == 0:
            _GC_SUPPRESS_RESTORE = gc.isenabled()
            if _GC_SUPPRESS_RESTORE:
                gc.disable()
        _GC_SUPPRESS_USERS += 1


def _resume_cyclic_gc() -> None:
    """Release one worker's suppression; the last one restores GC."""
    global _GC_SUPPRESS_USERS
    with _GC_SUPPRESS_LOCK:
        if _GC_SUPPRESS_USERS == 0:
            return
        _GC_SUPPRESS_USERS -= 1
        if _GC_SUPPRESS_USERS == 0 and _GC_SUPPRESS_RESTORE:
            gc.enable()


#: New container objects that make a GUI-thread collection worth its pause
#: (about 60 MB of a finished study's runs).
_GC_COLLECT_AFTER = 200_000


def collect_for_workers() -> bool:
    """Collect cyclic garbage on the GUI thread while workers hold GC off;
    True if it did.

    A study run inside the program leaves cycles behind every run, and with
    GC off nothing else would free them until it ends. The GUI thread owns
    the Qt wrappers, so a collection here is safe. `gui.app` calls this from
    a timer."""
    if _GC_SUPPRESS_USERS == 0 or gc.get_count()[0] < _GC_COLLECT_AFTER:
        return False
    gc.collect()
    return True


def _run_guarded(work: Callable[[], object]) -> None:
    """Run a worker thread's whole body with cyclic GC off.

    A collection walks every Python object in the process, the GUI thread's
    PySide wrappers included; clearing a Qt cycle on a worker while the GUI
    thread uses its C++ object is a use-after-free (#652, #726). A worker's
    own objects are reference-counted. Turning GC back on is the last thing
    the thread does, so the pass that is then due runs on the GUI thread."""
    _suppress_cyclic_gc()
    try:
        work()
    finally:
        _resume_cyclic_gc()


class WorkerThread(threading.Thread):
    """`threading.Thread` for the GUI: the only kind `raptor.gui` may start
    (its test forbids the bare one). Runs with cyclic GC off."""

    def run(self) -> None:
        _run_guarded(super().run)


class FolderJob:
    """One long job of an analysis window: a worker thread with a private
    temporary folder. A subclass puts its body in `_work` and hands its
    result over with `_publish`.

    `cleanup` never waits. Closing the window only asks the worker to stop;
    whichever of the two finishes last removes the folder, so it never goes
    from under a worker that is still writing to it."""

    _released = False

    def __init__(self, prefix: str) -> None:
        self.done = False
        self.abort = threading.Event()
        self._ended = True          # no worker yet, so nothing uses the folder
        self._lock = threading.Lock()
        self._tmp = tempfile.TemporaryDirectory(prefix=prefix)
        self._thread = WorkerThread(target=self._run, daemon=True)

    def _work(self) -> None:
        raise NotImplementedError

    def start(self) -> None:
        """Start the worker."""
        self._ended = False
        _JOBS.add(self)
        self._thread.start()

    def stop(self) -> None:
        """Ask the worker to stop at its next check."""
        self.abort.set()

    def is_running(self) -> bool:
        """Whether the thread is alive: for a moment after `done`, and
        after a `cleanup` until the worker has seen the abort."""
        return self._thread.is_alive()

    def wait(self, timeout: float | None = None) -> None:
        """Block until the worker has ended (tests, scripts and quitting)."""
        self._thread.join(timeout)

    def _run(self) -> None:
        try:
            self._work()
        finally:
            with self._lock:
                self.done = self._ended = True
                released = self._released
            if released:
                self._remove_folder()
            _JOBS.discard(self)

    def _publish(self, **values: Any) -> None:
        """Set the job's results, unless its window has let go of it: that
        window already shows the job as stopped."""
        with self._lock:
            if not self._released:
                for name, value in values.items():
                    setattr(self, name, value)

    def cleanup(self) -> None:
        """Let go of the job at once: stop it if it runs, and have its
        folder removed as soon as nothing uses it."""
        with self._lock:
            if not self.done:
                self.abort.set()
                self.done = True
            self._released = True
            ended = self._ended
        if ended:
            self._remove_folder()

    def _remove_folder(self) -> None:
        try:
            self._tmp.cleanup()
        except OSError:
            pass


#: The jobs whose worker has not ended, for `end_jobs`.
_JOBS: set[FolderJob] = set()


def end_jobs(timeout: float = 5.0) -> None:
    """Stop every job and give the workers a moment to end and remove their
    folders; called when the program quits. A worker that takes longer dies
    with the process, and its folder goes with the interpreter's own exit."""
    jobs = list(_JOBS)
    for job in jobs:
        job.cleanup()
    deadline = time.monotonic() + timeout
    for job in jobs:
        job.wait(max(0.0, deadline - time.monotonic()))


class WorkerQThread(QThread):
    """`QThread` for the GUI; override `work`, not `run`."""

    def run(self) -> None:
        _run_guarded(self.work)

    def work(self) -> None:
        """The thread's body, run with cyclic GC off."""
        raise NotImplementedError


class WorkerRunnable(QRunnable):
    """`QRunnable` for the GUI; override `work`, not `run`."""

    def run(self) -> None:
        _run_guarded(self.work)

    def work(self) -> None:
        """The job's body, run with cyclic GC off."""
        raise NotImplementedError


class _NoMinimumWidth(QWidget):
    """A container that asks for its natural width but sets no minimum, so
    what it holds does not stop the window getting narrower."""

    def minimumSizeHint(self):                            # noqa: N802
        hint = super().minimumSizeHint()
        hint.setWidth(0)
        return hint


class _OverlayKeeper(QObject):
    """Keeps the File view on top while it is open. Docks raise themselves
    in many places (a run finishing raises Results), and a raised dock sat
    over the File view; this puts the view back above any dock or the
    canvas that comes forward or appears."""

    def __init__(self, window):
        super().__init__(window)
        self._win = window

    def eventFilter(self, obj, event):
        from PySide6.QtCore import QEvent
        if event.type() in (QEvent.Type.ZOrderChange, QEvent.Type.Show):
            bs = getattr(self._win, "_backstage", None)
            if bs is not None and bs.isVisible() and obj is not bs:
                bs.raise_()
        return False


def _live_state_signature(blocks, cap_data, model, system_state=None) -> tuple:
    """Fingerprint of everything the live canvas paints.

    The animated run must repaint when something actually changed, but a
    3,470-block model spends its first ~6,900 scheduler steps at t=0
    (block kickoff) with an identical picture. Repainting those frames
    looked like a frozen run and cost a full frame each. Compare this
    first; skip only the canvas repaint (status text and event-loop
    pumping still run every tick).

    Only painted state goes in: block op/active status and phasing,
    node/hierarchy/event status, and the live flow/capacity dicts.
    Link states are derived from block/node changes in the same event,
    so they do not need their own 5,184-entry scan.
    """
    if isinstance(blocks, dict):
        blocks = blocks.values()
    sig: list = [getattr(system_state, "color", None),
                 getattr(system_state, "current_phase", None)]
    for b in blocks:
        run_state = getattr(b, "run_state", None)
        sig.append((getattr(b, "op_status", None),
                    getattr(b, "active_status", None),
                    getattr(run_state, "fev_induced_by_dependency", False),
                    (getattr(run_state, "phase_stress", None)
                     if getattr(b, "uses_phasing", False) else None)))
    if model is not None:
        if isinstance(model, dict):
            # Plain per-status maps from the background worker.
            for key in ("nodes", "hiers", "events"):
                sig.append(tuple(sorted((model.get(key) or {}).items())))
        else:
            sig.append(tuple(n.status for n in model.nodes_by_id.values()))
            sig.append(tuple(
                (h.status, h.dsi_state, h.num_currently_failed,
                 h.dsi_yellows)
                for h in model.hiers_by_id.values()))
            sig.append(tuple((e.op_status, e.active_status)
                             for e in model.events_by_id.values()))
    if cap_data is not None:
        sig.append(tuple(cap_data[0].items()))
        sig.append(tuple(cap_data[1].items()))
    return tuple(sig)
