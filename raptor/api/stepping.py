"""Step a model one state change (or one calendar entry) at a time and report what changed.

The command-line twin of the window's Step button: `StepSession.step_to_change` stops where Raptor 7's Step
stops; `granularity="entry"` is the finer one-calendar-entry advance. `run=N` jumps
over runs 1 to N-1 first (Raptor 7's Jump, `StepSession.jump_to_next_run_start`), so run N starts from the
random-stream positions a batch would give it.
"""
from __future__ import annotations

from collections.abc import Iterator
from typing import Any

from raptor.core.engine.step_session import StepSession
from raptor.core.engine.system_status import analyze_system
from raptor.core.fileio.rbd import RbdFile
from raptor.core.fileio.typed import system_config_from_row
from raptor.core.debug.breakpoints import (
    BreakpointPlan, BreakpointSpec, runtime_for,
)
from raptor.core.debug.context import at_instant_end
from raptor.core.debug.expr import (
    ExpressionError, compile_expression, format_error,
)
from raptor.core.debug.model_index import ModelIndex
from raptor.core.debug.refs import snapshot_states


class StepError(ValueError):
    pass


def _status(block) -> str:
    s: Any = getattr(block, "op_status", None)
    return str(s.value) if hasattr(s, "value") else str(s)


def _name(block) -> str:
    return getattr(block, "name", "") or f"Block {block.id}"


def _find(blocks, selector: str):
    sel = selector.strip()
    if sel.lstrip("-").isdigit():
        hits = [b for b in blocks if b.id == int(sel)]
    else:
        hits = [b for b in blocks if _name(b) == sel]
    if not hits:
        raise StepError(f"{selector!r} is not a block of this model")
    if len(hits) > 1:
        raise StepError(f"{selector!r} names {len(hits)} blocks; use the block number")
    return hits[0]


def _configured_runs(rbd: RbdFile) -> int:
    try:
        row = rbd.sections["SYSTEM_DATA"].rows[0]
        return max(1, int(system_config_from_row(row).num_runs))
    except Exception:
        return 1


def _seed(rbd: RbdFile, seed: int | None) -> int:
    """The seed given, else the one saved with the model, as a run uses it.
    "New each run" is not drawn here: a trace is there to be repeated."""
    if seed is not None:
        return int(seed)
    from raptor.core import run_experiment
    saved = run_experiment.normalise(getattr(rbd, "experiment", None) or {})
    return int(saved["seed"] or 0) if saved["seed_mode"] == "number" else 0


def _open_session(rbd: RbdFile, granularity: str, run: int, *,
                  jump: bool = True, seed: int | None = None) -> StepSession:
    if granularity not in ("change", "entry"):
        raise StepError("granularity is 'change' or 'entry'")
    if run < 1:
        raise StepError("the run number starts at 1")
    configured = _configured_runs(rbd)
    if run > configured:
        raise StepError(
            f"run {run} does not exist: the model has {configured} run(s)")
    session = StepSession(rbd, num_runs=configured, seed=_seed(rbd, seed))
    if jump:
        for _ in range(run - 1):
            session.jump_to_next_run_start()
    return session


class _Recorder:
    """Builds one record per stop: what moved since the previous one."""

    def __init__(self, session: StepSession, run: int) -> None:
        self.session, self.run = session, run
        self.blocks = session.blocks
        self.prev = {b.id: _status(b) for b in self.blocks}
        self.seen_log = 0

    def record(self, step: int, done: bool) -> dict:
        changes = []
        for b in self.blocks:
            now = _status(b)
            if now != self.prev[b.id]:
                changes.append({"id": b.id, "name": _name(b), "from": self.prev[b.id], "to": now})
                self.prev[b.id] = now
        logs = self.session.logs
        new, self.seen_log = list(logs[self.seen_log:]), len(logs)
        st = self.session.cascade.system_state
        # The engine sets the colour in the calendar entry after the one that
        # brings the system up or down: work it out for the state shown.
        color = analyze_system(st)
        out = {"run": self.run, "step": step, "time": self.session.time, "system": "up" if st.system_up else "down",
               "color": color.value, "failed": st.num_currently_failed, "log": new, "changes": changes}
        if done:
            out["done"] = True
        return out


def trace(rbd: RbdFile, *, until: float | None = None, events: int | None = None,  # noqa: C901, PLR0912, PLR0915
          break_on: str | None = None, granularity: str = "change", run: int = 1,
          seed: int | None = None) -> Iterator[dict]:
    """Yield one record per stop: `{"run", "step", "time", "system", "failed", "log", "changes"}`.

    `changes` lists `{"id", "name", "from", "to"}` for every block whose status moved since the previous stop;
    `log` holds the event-log lines written since then. Stops after `events` records, at the first stop at or past
    `until`, when the block `break_on` changes status (or the breakpoint expression fires), or when the run has
    nothing left (then one final record with `"done": true` follows the closing passes)."""
    # `--break` accepts a block name/number (Raptor 7's original selector) or
    # a debugger condition expression compiled by the same compiler as the
    # GUI. Expressions are evaluated after every scheduler entry; the
    # presentation still follows --fine/granularity.
    probe = _open_session(rbd, granularity, run, jump=False, seed=seed)
    expr_plan = (_expression_plan(rbd, break_on, probe.blocks)
                 if break_on else None)
    if expr_plan is not None:
        # Seed in run 1 before jumping so cross-run edges such as
        # `run == 2` carry their false -> true transition into the target
        # run, exactly as the GUI's Jump does.
        expr_runtime = runtime_for(expr_plan)
        expr_plan.seed(probe, expr_runtime)
        for _ in range(run - 1):
            probe.jump_to_next_run_start()
            expr_plan.begin_run(probe, expr_runtime)
        session = probe
        recorder = _Recorder(session, run)
        initial = expr_plan.evaluate_kickoff(session, expr_runtime)
        if initial:
            # The condition already fired during kickoff (an event resolved
            # at t = 0): stop there, as the GUI does, rather than running
            # the replication to its end.
            record = recorder.record(1, False)
            record["breakpoint"] = initial[0].name
            yield record
            return
        errors: list[str] = []
        refs = expr_plan.targets()
        n = 0

        def step_evaluated():
            prev = snapshot_states(session, refs)
            more = session.step()
            if not more:
                return False, []
            cur = snapshot_states(session, refs)
            found = expr_plan.evaluate(session, prev, cur, expr_runtime,
                                       timing="entry", errors_out=errors)
            if expr_plan.has_instant and at_instant_end(session):
                found += expr_plan.evaluate(session, prev, cur, expr_runtime,
                                            timing="instant",
                                            errors_out=errors)
            return True, found

        while events is None or n < events:
            hits = []
            if granularity == "entry":
                more, hits = step_evaluated()
            else:
                cascade = session.cascade
                scheduler = session._driver.scheduler
                checks = (cascade.status_checks
                          if session.time > 0.0 or cascade.status_checks
                          else -1)
                more = False
                while True:
                    changed = (cascade._system_state_changed
                               or cascade.status_checks != checks)
                    nxt = scheduler.next_time()
                    if changed and (nxt is None or nxt > scheduler.time):
                        more = True
                        break
                    more, hits = step_evaluated()
                    if not more or hits:
                        break
            n += 1
            if not more:
                session.finish_run()
                record = recorder.record(n, True)
                if errors:
                    record["errors"] = list(errors)
                    errors.clear()
                yield record
                return
            record = recorder.record(n, False)
            if errors:
                # The condition could not be evaluated (division by zero,
                # say): say so rather than silently never stopping.
                record["errors"] = list(errors)
                errors.clear()
            if hits:
                record["breakpoint"] = hits[0].name
            yield record
            if hits:
                return
            if until is not None and record["time"] >= until:
                return
        return
    for _ in range(run - 1):
        probe.jump_to_next_run_start()
    session = probe
    recorder = _Recorder(session, run)
    watched = _find(recorder.blocks, break_on) if break_on else None
    advance = session.step_to_change if granularity == "change" else session.step
    n = 0
    while events is None or n < events:
        more = advance()
        n += 1
        if not more:
            session.finish_run()
            yield recorder.record(n, True)
            return
        record = recorder.record(n, False)
        yield record
        if until is not None and record["time"] >= until:
            return
        if watched is not None and any(c["id"] == watched.id for c in record["changes"]):
            return


def safety_bound() -> float:
    """The engine's simulation safety horizon (honours RAPTOR_SAFETY_BOUND)."""
    from raptor.core.engine import driver
    return float(driver.SAFETY_BOUND)


def _expression_plan(rbd: RbdFile, break_on: str,
                     blocks: Any = None) -> BreakpointPlan | None:
    """Compile a --break expression; None when it is a block selector.

    An existing block name or number wins even when it contains punctuation
    (a block called ``Pump(A)``). Otherwise a syntax/type/name error in an
    expression raises StepError with the compiler's line/column message;
    an unknown bare identifier falls back to the block selector path so the
    error still names the missing block."""
    text = break_on.strip()
    if not text:
        return None
    if text.lstrip("-").isdigit():
        return None
    if blocks is not None and any(_name(b) == text for b in blocks):
        return None
    index = ModelIndex.from_rbd(rbd)
    try:
        compiled = compile_expression(
            text, index, capacity_analysis=index.capacity_analysis)
    except ExpressionError as exc:
        if text.isidentifier() and exc.message.startswith("unknown name"):
            return None
        raise StepError(format_error(text, exc)) from None
    spec = BreakpointSpec(expression=compiled.source, compiled=compiled,
                          targets=compiled.targets())
    return BreakpointPlan.from_specs([spec])
