"""Qt-free advance controller for structured phase-1 breakpoints."""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any
from collections.abc import Callable

from raptor.core.debug.breakpoints import (
    BreakpointHit,
    BreakpointPlan,
    BreakpointRuntime,
    runtime_for,
)
from raptor.core.debug.refs import ElementRef, state_of


@dataclass
class AdvancePolicy:
    plan: BreakpointPlan | None = None
    runtime: dict[str, BreakpointRuntime] = field(default_factory=dict)
    max_entries: int | None = None
    max_time: float | None = None
    stop_event: Any = None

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


def snapshot(session: Any, refs: tuple[ElementRef, ...]) -> dict:
    return {ref.key: state_of(session, ref) for ref in refs}


def advance(session: Any, policy: AdvancePolicy,  # noqa: C901
            on_step: Callable[[Any], None] | None = None) -> AdvanceResult:
    """Advance a StepSession until a breakpoint, limit, run end or stop.

    The caller owns the session; this function never touches Qt. `runtime`
    is session-scoped and is updated in place, then returned in the result.
    """
    runtime = policy.runtime_map()
    plan = policy.plan
    if plan is not None:
        plan.seed(session, runtime)
    refs = plan.targets() if plan is not None else ()
    entries = 0
    log_from = len(session.logs)
    breakpoints_off = plan is None or not plan.specs
    if plan is not None:
        initial = plan.evaluate_kickoff(session, runtime)
        if initial:
            return AdvanceResult("breakpoint", hits=initial, runtime=runtime,
                                 time=session.time,
                                 run=session.run_index + 1, entries=0,
                                 log_from=log_from,
                                 breakpoints_off=breakpoints_off)
    if policy.max_time is not None and session.time >= policy.max_time:
        return AdvanceResult("time_limit", runtime=runtime,
                             time=session.time,
                             run=session.run_index + 1, entries=0,
                             log_from=log_from,
                             breakpoints_off=breakpoints_off)
    while True:
        if policy.stop_event is not None and policy.stop_event.is_set():
            return AdvanceResult("cancelled", runtime=runtime,
                                 time=session.time,
                                 run=session.run_index + 1,
                                 entries=entries, log_from=log_from,
                                 breakpoints_off=breakpoints_off)
        previous = snapshot(session, refs)
        advanced = session.step()
        if on_step is not None:
            on_step(session)
        if not advanced:
            return AdvanceResult("end", runtime=runtime, time=session.time,
                                 run=session.run_index + 1,
                                 entries=entries, log_from=log_from,
                                 breakpoints_off=breakpoints_off)
        entries += 1
        current = snapshot(session, refs)
        if plan is not None:
            hits = plan.evaluate(session, previous, current, runtime)
            if hits:
                return AdvanceResult("breakpoint", hits=hits, runtime=runtime,
                                     time=session.time,
                                     run=session.run_index + 1,
                                     entries=entries, log_from=log_from,
                                     breakpoints_off=breakpoints_off)
        if policy.max_entries is not None \
                and entries >= policy.max_entries:
            return AdvanceResult("entry_limit", runtime=runtime,
                                 time=session.time,
                                 run=session.run_index + 1,
                                 entries=entries, log_from=log_from,
                                 breakpoints_off=breakpoints_off)
        if policy.max_time is not None \
                and session.time >= policy.max_time:
            return AdvanceResult("time_limit", runtime=runtime,
                                 time=session.time,
                                 run=session.run_index + 1,
                                 entries=entries, log_from=log_from,
                                 breakpoints_off=breakpoints_off)
