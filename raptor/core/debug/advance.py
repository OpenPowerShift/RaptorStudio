"""Qt-free advance controller for conditional breakpoints and logpoints."""
from __future__ import annotations

import time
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
    #: Called between two entries of a run, before the stop check: the
    #: animation delay (`StepGate.pace`).
    pace: Callable[[], None] | None = None
    #: A stop waits for the last step of the instant in hand, so that the
    #: model is not left half-way through a change.
    finish_instant: bool = False
    wall_clock_seconds: float | None = None
    stop_on_time_change: bool = False
    stop_on_visible_change: bool = False
    cross_run: bool = False
    start_next_run: bool = True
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


def _visible_event_count(logs: Any) -> int:
    """Count event-log rows without synthetic Logpoint rows."""
    return sum(1 for line in logs if "\tLogpoint\t" not in str(line))


def _result(reason: str, session: Any, runtime: dict, entries: int,
            log_from: int, off: bool, *, hits=None, logs=None,
            last_change=None, errors=None) -> AdvanceResult:
    return AdvanceResult(
        reason, hits=list(hits or ()), runtime=runtime,
        time=float(getattr(session, "time", 0.0)),
        run=int(getattr(session, "run_index", 0)) + 1,
        entries=entries, log_from=log_from, breakpoints_off=off,
        logs=list(logs or ()), last_change=last_change,
        errors=list(errors or ()))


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
    start_wall = time.monotonic()
    log_from = len(session.logs)
    logs: list[LogRecord] = []
    errors: list[str] = []
    last_change: Any = None
    breakpoints_off = plan is None or not plan.specs
    # A call left at a run end starts the next run when start_next_run is
    # set (issue #589: Continue stops at run end, Continue again resumes).
    if (getattr(session, "_advance_at_run_end", False)
            and policy.start_next_run and getattr(session, "has_next_run", False)):
        session.jump_to_next_run_start()
        session._advance_at_run_end = False
        if plan is not None and hasattr(plan, "begin_run"):
            plan.begin_run(session, runtime)
        start_time = float(getattr(session, "time", 0.0))
        log_from = len(session.logs)
    if plan is not None:
        initial = plan.evaluate_kickoff(session, runtime, log_out=logs)
        if initial:
            return _result("breakpoint", session, runtime, 0, log_from,
                           breakpoints_off, hits=initial, logs=logs, errors=errors)
    if policy.max_time is not None and session.time >= policy.max_time:
        return _result("time_limit", session, runtime, 0, log_from,
                       breakpoints_off, logs=logs, errors=errors)
    crossed = 0
    while True:
        if policy.pace is not None and entries:
            policy.pace()
        if policy.stop_event is not None and policy.stop_event.is_set() \
                and (not policy.finish_instant or at_instant_end(session)):
            return _result("cancelled", session, runtime, entries, log_from,
                           breakpoints_off, logs=logs, last_change=last_change,
                           errors=errors)
        if policy.wall_clock_seconds is not None \
                and time.monotonic() - start_wall >= policy.wall_clock_seconds:
            return _result("wall_clock_limit", session, runtime, entries,
                           log_from, breakpoints_off, logs=logs,
                           last_change=last_change, errors=errors)
        previous = snapshot_states(session, refs)
        advanced = session.step()
        if on_step is not None:
            on_step(session)
        if not advanced:
            # End of the current run. Cross one boundary when the policy
            # asks for it; otherwise report EndOfRun and remember that the
            # next call may start the next run.
            if policy.cross_run and not crossed \
                    and getattr(session, "has_next_run", False):
                session.jump_to_next_run_start()
                session._advance_at_run_end = False
                crossed += 1
                if plan is not None and hasattr(plan, "begin_run"):
                    plan.begin_run(session, runtime)
                start_time = float(getattr(session, "time", 0.0))
                log_from = len(session.logs)
                if plan is not None:
                    kick = plan.evaluate_kickoff(session, runtime,
                                                 log_out=logs)
                    if kick:
                        return _result("breakpoint", session, runtime,
                                       entries, log_from, breakpoints_off,
                                       hits=kick, logs=logs,
                                       last_change=last_change, errors=errors)
                continue
            session._advance_at_run_end = bool(
                getattr(session, "has_next_run", False))
            return _result("end", session, runtime, entries, log_from,
                           breakpoints_off, logs=logs, last_change=last_change,
                           errors=errors)
        session._advance_at_run_end = False
        entries += 1
        current = snapshot_states(session, refs)
        last_change = {k: (previous.get(k), current.get(k))
                       for k in current if previous.get(k) != current.get(k)}
        hits: list[BreakpointHit] = []
        if plan is not None:
            hits = plan.evaluate(session, previous, current, runtime,
                                 timing="entry", log_out=logs,
                                 errors_out=errors)
            if plan.has_instant and at_instant_end(session):
                hits += plan.evaluate(session, previous, current, runtime,
                                      timing="instant", log_out=logs,
                                      errors_out=errors)
            if hits:
                return _result("breakpoint", session, runtime, entries,
                               log_from, breakpoints_off, hits=hits, logs=logs,
                               last_change=last_change, errors=errors)
        if policy.max_entries is not None \
                and entries >= policy.max_entries:
            return _result("entry_limit", session, runtime, entries, log_from,
                           breakpoints_off, logs=logs,
                           last_change=last_change, errors=errors)
        if policy.max_time is not None \
                and session.time >= policy.max_time:
            return _result("time_limit", session, runtime, entries, log_from,
                           breakpoints_off, logs=logs,
                           last_change=last_change, errors=errors)
        if policy.stop_on_visible_change and any(
                "\tLogpoint\t" not in str(line)
                for line in session.logs[log_from:]):
            return _result("visible_change", session, runtime, entries,
                           log_from, breakpoints_off, logs=logs,
                           last_change=last_change, errors=errors)
        if policy.stop_on_time_change and entries > 0 and \
                float(getattr(session, "time", 0.0)) > start_time:
            return _result("time_change", session, runtime, entries,
                           log_from, breakpoints_off, logs=logs,
                           last_change=last_change, errors=errors)
