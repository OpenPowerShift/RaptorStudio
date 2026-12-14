"""Qt-free advance controller for conditional breakpoints and logpoints."""
from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

from raptor.core.debug.breakpoints import (
    BreakpointHit,
    BreakpointPlan,
    BreakpointRuntime,
    LogRecord,
    runtime_for,
)
from raptor.core.debug.context import at_instant_end
from raptor.core.debug.refs import ElementRef, snapshot_states, state_of


@dataclass
class AdvancePolicy:
    plan: BreakpointPlan | None = None
    runtime: dict[str, BreakpointRuntime] = field(default_factory=dict)
    max_entries: int | None = None
    max_time: float | None = None
    stop_event: Any = None
    wall_clock_seconds: float | None = None
    stop_on_time_change: bool = False
    stop_on_visible_change: bool = False
    report_stop: bool = False

    def runtime_map(self) -> dict[str, BreakpointRuntime]:
        if not self.runtime and self.plan is not None:
            self.runtime = runtime_for(self.plan)
        return self.runtime


@dataclass
class AdvanceResult:
    reason: str
    hits: list[BreakpointHit] = field(default_factory=list)
    runtime: dict[str, BreakpointRuntime] = field(default_factory=dict)
    time: float = 0.0
    run: int = 1
    entries: int = 0
    log_from: int = 0
    breakpoints_off: bool = False
    logs: list[LogRecord] = field(default_factory=list)
    last_change: Any = None
    errors: list[str] = field(default_factory=list)


def snapshot(session: Any, refs: tuple[ElementRef, ...]) -> dict:
    """Legacy string snapshot kept for callers and tests."""
    return {ref.key: state_of(session, ref) for ref in refs}


def _result(reason: str, session: Any, runtime: dict, entries: int,
            log_from: int, off: bool, *, hits=None, logs=None) -> AdvanceResult:
    return AdvanceResult(
        reason, hits=list(hits or ()), runtime=runtime,
        time=float(getattr(session, "time", 0.0)),
        run=int(getattr(session, "run_index", 0)) + 1,
        entries=entries, log_from=log_from, breakpoints_off=off,
        logs=list(logs or ()))


def advance(session: Any, policy: AdvancePolicy,  # noqa: C901, PLR0912, PLR0915
            on_step: Callable[[Any], None] | None = None) -> AdvanceResult:
    """Advance a StepSession until a breakpoint, limit, run end or stop.

    The caller owns the session; this function never touches Qt.  ``runtime``
    is session-scoped and updated in place, then returned in the result.
    Logpoint lines are queued in ``AdvanceResult.logs`` and also appended to
    the session event log as Type=Logpoint (kept in chronological order).
    """
    runtime = policy.runtime_map()
    plan = policy.plan
    if plan is not None:
        plan.seed(session, runtime)
    refs = plan.targets() if plan is not None else ()
    entries = 0
    start_time = float(getattr(session, "time", 0.0))
    log_from = len(session.logs)
    logs: list[LogRecord] = []
    breakpoints_off = plan is None or not plan.specs
    if plan is not None:
        initial = plan.evaluate_kickoff(session, runtime, log_out=logs)
        if initial:
            return _result("breakpoint", session, runtime, 0, log_from,
                           breakpoints_off, hits=initial, logs=logs)
    if policy.max_time is not None and session.time >= policy.max_time:
        return _result("time_limit", session, runtime, 0, log_from,
                       breakpoints_off, logs=logs)
    while True:
        if policy.stop_event is not None and policy.stop_event.is_set():
            return _result("cancelled", session, runtime, entries, log_from,
                           breakpoints_off, logs=logs)
        previous = snapshot_states(session, refs)
        advanced = session.step()
        if on_step is not None:
            on_step(session)
        if not advanced:
            return _result("end", session, runtime, entries, log_from,
                           breakpoints_off, logs=logs)
        entries += 1
        current = snapshot_states(session, refs)
        hits: list[BreakpointHit] = []
        if plan is not None:
            hits = plan.evaluate(session, previous, current, runtime,
                                 timing="entry", log_out=logs)
            if plan.has_instant and at_instant_end(session):
                hits += plan.evaluate(session, previous, current, runtime,
                                      timing="instant", log_out=logs)
            if hits:
                return _result("breakpoint", session, runtime, entries,
                               log_from, breakpoints_off, hits=hits, logs=logs)
        if policy.max_entries is not None \
                and entries >= policy.max_entries:
            return _result("entry_limit", session, runtime, entries, log_from,
                           breakpoints_off, logs=logs)
        if policy.max_time is not None \
                and session.time >= policy.max_time:
            return _result("time_limit", session, runtime, entries, log_from,
                           breakpoints_off, logs=logs)
        if policy.stop_on_visible_change and len(session.logs) > log_from:
            return _result("visible_change", session, runtime, entries,
                           log_from, breakpoints_off, logs=logs)
        if policy.stop_on_time_change and entries > 0 and \
                float(getattr(session, "time", 0.0)) > start_time:
            return _result("time_change", session, runtime, entries,
                           log_from, breakpoints_off, logs=logs)
