"""Debugging a batch that is paused part-way, without leaving the batch.

An animated batch runs on a worker thread, which waits between two calendar
entries while the batch is paused (`StepGate`). `BatchSession` gives the
debugger the run in hand as the `StepSession` it knows: each step takes the
next entry from that run's own calendar, as the batch would have done. So the
batch goes on from wherever the debugger left it, and ends with the results
it would have had.
"""
from __future__ import annotations

from collections.abc import Callable, Iterator, Sequence
from typing import Any

from raptor.core.engine.step_session import StepSession, _TransitionObserver


class SoFar(Sequence[Any]):
    """The first `count` items of a list that only grows, without a copy. The
    window keeps reading it while the worker adds to the list."""

    def __init__(self, source: Any, count: int | None = None) -> None:
        self._source = source
        self._count = len(source) if count is None else count

    def __len__(self) -> int:
        return self._count

    def __getitem__(self, i: Any) -> Any:
        if isinstance(i, slice):
            start, stop, step = i.indices(self._count)
            return self._source[start:stop:step]
        if i < 0:
            i += self._count
        if not 0 <= i < self._count:
            raise IndexError("index out of range")
        return self._source[i]

    def __iter__(self) -> Iterator[Any]:
        return (self._source[i] for i in range(self._count))


class BatchSession(StepSession):
    """The run in hand of a batch. Step it only while the worker is parked."""

    def __init__(self, rbd_file: Any, *, num_runs: int, finished_logs: Any,
                 go_to_next_run: Callable[[], None]) -> None:
        # Not `StepSession.__init__`: the batch builds and starts its runs.
        self._observer = _TransitionObserver()
        #: the worker installs it (`observing`) before the batch starts
        self.observer = self._observer
        self.transition_comments = self._observer.comments
        self.rbd_file = rbd_file
        self.num_runs = num_runs
        self.run_index = 0
        self.steps_taken = self.entry_count = 0
        self.kickoff_previous_states = {}
        self.completed = []
        self._cap_done = []
        self.stopped = False
        self._advance_at_run_end = False
        #: a step is being taken here, so the engine's hooks must not wait
        self.stepping = False
        #: the batch has ended: no run is left to go to
        self.over = False
        self._finished = finished_logs
        self._go_to_next_run = go_to_next_run

    # -- the batch's worker ---------------------------------------------------
    def begin_run(self, driver: Any) -> None:
        """The batch has started a run (kicked off, clock not moved yet)."""
        self._driver = driver
        self.ctx = driver.ctx
        self.model = driver.ctx.model
        self.run_index = driver.run_index
        self.steps_taken = 0
        self._advance_at_run_end = False
        self._capture_kickoff_states(armed=True)

    def count_entry(self) -> None:
        self.steps_taken += 1
        self.entry_count += 1

    @property
    def run_was_ended(self) -> bool:
        """The last step met the run's termination condition."""
        return self._driver.stop_requested

    # -- the debugger ---------------------------------------------------------
    @property
    def finished_logs(self) -> Sequence[Sequence[str]]:
        if self._finished is None:              # the event log is not recorded
            return [[]] * self.run_index
        return SoFar(self._finished, min(len(self._finished), self.run_index))

    @property
    def has_next_run(self) -> bool:
        return not self.over and self.run_index + 1 < self.num_runs

    def step(self) -> bool:
        self.stepping = True
        try:
            return super().step()
        finally:
            self.stepping = False

    def jump_to_next_run_start(self) -> bool:
        """Let the batch finish this run and start the next. False when it
        ended instead (stopped, or precise enough)."""
        if not self.has_next_run:
            return False
        before = self.run_index
        self._go_to_next_run()
        return self.run_index != before

    def _owned_by_the_batch(self, *_a: Any, **_k: Any) -> Any:
        raise RuntimeError("the batch finishes its own runs")

    finish_run = finish_all = early_terminate = _owned_by_the_batch
