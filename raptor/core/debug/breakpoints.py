"""Breakpoint definitions, compiled plans and evaluation.

Phase 1a's structured modes remain as a legacy path for old files and tests;
new breakpoints carry a compiled expression plus an optional readable summary.
The plan is immutable and Qt-free; evaluation never mutates the model.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from enum import StrEnum
from functools import cached_property
from typing import Any
from uuid import uuid4

from raptor.core.debug.context import (
    DebugContext,
    parse_log_template,
    parse_log_template_spans,
    render_log_template,
)
from raptor.core.debug.expr import (
    CompiledExpression,
    ExpressionError,
    compile_expression,
    compile_value_expression,
    line_col,
    serialise_expression,
)
from raptor.core.debug.refs import (
    ElementKind,
    ElementRef,
    StateValue,
    canonical_state,
    snapshot_states,
    state_value_of,
)


class BreakpointMode(StrEnum):
    ENTERS = "enters"
    ANY_CHANGES = "any_changes"
    ANY_ENTERS = "any_enters"
    ANY_STATE = "any_state"
    ALL_STATE = "all_state"


MODE_LABELS: dict[BreakpointMode, str] = {
    BreakpointMode.ENTERS: "enters state",
    BreakpointMode.ANY_CHANGES: "any selected changes",
    BreakpointMode.ANY_ENTERS: "any selected enters state",
    BreakpointMode.ANY_STATE: "group first has a member in state",
    BreakpointMode.ALL_STATE: "all selected are in state",
}


@dataclass
class BreakpointSpec:
    id: str = field(default_factory=lambda: uuid4().hex)
    name: str = ""
    enabled: bool = True
    # Legacy structured condition fields (phase 1a files and simple tests).
    mode: BreakpointMode = BreakpointMode.ENTERS
    targets: tuple[ElementRef, ...] = ()
    state: str = ""
    states: tuple[str, ...] = ()
    ignore_first: int = 0
    # Expression-backed condition and debugger policy.
    expression: str = ""
    compiled: CompiledExpression | None = field(
        default=None, compare=False, repr=False)
    source_mode: str = "simple"        # simple | advanced
    action: str = "pause"              # pause | log
    message: str = ""
    fire_on: str = "rising_edge"       # rising_edge | level
    run_from: int | None = None
    run_to: int | None = None
    every_n: int = 1
    timing: str = "entry"              # entry | instant
    group_id: str = ""
    # Transient state, never saved.
    issue: str = ""
    missing_keys: set[tuple[str, int]] = field(
        default_factory=set, compare=False, repr=False)
    _log_parts: list[tuple[str, Any]] = field(
        default_factory=list, compare=False, repr=False)
    stored_ast: Any = field(default=None, compare=False, repr=False)
    stored_refs: Any = field(default=None, compare=False, repr=False)
    log_stored: Any = field(default=None, compare=False, repr=False)
    simple_state: dict = field(default_factory=dict, compare=False, repr=False)

    def __post_init__(self) -> None:
        if not isinstance(self.mode, BreakpointMode):
            self.mode = BreakpointMode(str(self.mode))
        if self.states:
            self.states = tuple(self.states)
            if not self.state or self.state not in self.states:
                self.state = self.states[0]
        elif self.state:
            self.states = (self.state,)

    @property
    def computed(self) -> bool:
        return self.compiled is not None or bool(self.expression)

    def effective_states(self) -> tuple[str, ...]:
        if self.states:
            return self.states
        return (self.state,) if self.state else ()

    def in_run(self, run: int) -> bool:
        if self.run_from is not None and run < self.run_from:
            return False
        return not (self.run_to is not None and run > self.run_to)

    def element_refs(self) -> tuple[ElementRef, ...]:
        """Element refs used by this condition and log message."""
        refs: dict[tuple[str, int], ElementRef] = {}
        if self.compiled is not None:
            for ref in self.compiled.targets():
                refs.setdefault(ref.key, ref)
        else:
            for ref in self.targets:
                refs.setdefault(ref.key, ref)
        for kind, payload in getattr(self, "_log_parts", ()) or ():
            if kind == "expr" and payload is not None:
                for ref in payload.targets():
                    refs.setdefault(ref.key, ref)
        return tuple(refs.values())

    def summary(self) -> str:
        if self.computed and self.expression.strip():
            return self.expression.strip()
        if not self.targets:
            return "no element"
        names = ", ".join(t.label() for t in self.targets[:3])
        if len(self.targets) > 3:
            names += f" +{len(self.targets) - 3}"
        state = " / ".join(self.effective_states())
        if self.mode is BreakpointMode.ENTERS:
            return f"{names} enters {state}"
        if self.mode is BreakpointMode.ANY_ENTERS:
            return f"any of {names} enters {state}"
        if self.mode is BreakpointMode.ANY_STATE:
            return f"any of {names} is {state}"
        if self.mode is BreakpointMode.ALL_STATE:
            return f"all of {names} are {state}"
        if self.mode is BreakpointMode.ANY_CHANGES:
            return f"{names} changes state"
        return f"{names} {MODE_LABELS[self.mode]}"

    def default_name(self) -> str:
        if self.name.strip():
            return self.name.strip()
        if self.computed and self.expression.strip():
            return self.expression.strip()
        if self.targets:
            base = self.targets[0].label()
            if len(self.targets) > 1:
                base = f"{base} +{len(self.targets) - 1}"
            state = " / ".join(self.effective_states())
            if state:
                if self.mode in (BreakpointMode.ENTERS,
                                 BreakpointMode.ANY_ENTERS):
                    return f"{base} enters {state}"
                if self.mode is BreakpointMode.ANY_STATE:
                    return f"{base} is {state}"
                if self.mode is BreakpointMode.ALL_STATE:
                    return f"{base} are {state}"
            return f"{base} changes"
        return "Breakpoint"


@dataclass
class BreakpointRuntime:
    matched: int = 0
    paused: int = 0
    logged: int = 0
    last_true: bool = False
    seeded: bool = False
    initial_checked: bool = False
    instant_prev: dict | None = None
    #: Last evaluation error ("" when the condition evaluates cleanly).
    error: str = ""


@dataclass(frozen=True)
class BreakpointMatch:
    ref: ElementRef
    previous: str | None = None
    current: str | None = None


@dataclass(frozen=True)
class BreakpointHit:
    id: str
    name: str
    matched: int
    paused: int
    summary: str
    matches: tuple[BreakpointMatch, ...] = ()


@dataclass(frozen=True)
class LogRecord:
    id: str
    name: str
    message: str
    time: float
    run: int
    matched: int
    line: str = ""


@dataclass(frozen=True)
class GroupSpec:
    """A named AND/OR combination of member conditions (Phase 3)."""

    id: str
    name: str = ""
    enabled: bool = True
    match: str = "all"          # all | any
    fire_on: str = "rising_edge"
    run_from: int | None = None
    run_to: int | None = None
    ignore_first: int = 0
    every_n: int = 1
    timing: str = "entry"
    members: tuple[BreakpointSpec, ...] = ()

    @property
    def title(self) -> str:
        return self.name.strip() or "Group"

    def in_run(self, run: int) -> bool:
        if self.run_from is not None and run < self.run_from:
            return False
        return not (self.run_to is not None and run > self.run_to)


def group_spec_from_dict(  # noqa: C901
        raw: dict, members: tuple[BreakpointSpec, ...]) -> GroupSpec:
    def _io(v):
        if v is None or v == "" or isinstance(v, bool):
            return None
        try:
            number = float(v)
            if not (number == number and abs(number) != float("inf")):
                return None
            return int(number)
        except (TypeError, ValueError, OverflowError):
            return None
    match = str(raw.get("match") or "all")
    if match not in ("all", "any"):
        match = "all"
    fire = str(raw.get("fire_on") or "rising_edge")
    if fire not in ("rising_edge", "level"):
        fire = "rising_edge"
    timing = str(raw.get("timing") or "entry")
    if timing not in ("entry", "instant"):
        timing = "entry"
    def _enabled(value: Any) -> bool:
        if isinstance(value, bool):
            return value
        if isinstance(value, (int, float)):
            return bool(value)
        if isinstance(value, str):
            return value.strip().lower() not in ("0", "false", "no", "off", "")
        return True
    return GroupSpec(
        id=str(raw.get("id") or ""), name=str(raw.get("name") or ""),
        enabled=_enabled(raw.get("enabled", True)), match=match,
        fire_on=fire, run_from=_io(raw.get("run_from")),
        run_to=_io(raw.get("run_to")),
        ignore_first=max(0, _io(raw.get("ignore_first")) or 0),
        every_n=max(1, _io(raw.get("every_n")) or 1),
        timing=timing, members=members)


def compile_spec_expression(spec: BreakpointSpec, index: Any, *,
                            capacity_analysis: bool | None = None
                            ) -> CompiledExpression:
    """Compile ``spec.expression`` against ``index``; raises ExpressionError."""
    compiled = compile_expression(
        spec.expression, index, capacity_analysis=capacity_analysis)
    spec.compiled = compiled
    spec.expression = compiled.source
    spec.issue = ""
    return compiled


def serialise_log_parts(parts: Any) -> list[dict]:
    out: list[dict] = []
    for kind, payload in parts or ():
        if kind == "text":
            out.append({"kind": "text", "text": str(payload)})
        elif kind == "expr":
            ast, refs = serialise_expression(payload)
            out.append({"kind": "expr", "ast": ast, "refs": refs})
    return out


def refreshed_log_message(message: str, parts: Any, index: Any, *,
                          capacity_analysis: bool | None = None) -> str:
    """Rewrite placeholders whose element names went stale (a rename).

    ``parts`` are the placeholders resolved by element id against the
    current model. A placeholder whose own text still compiles to the same
    elements keeps the user's spelling; any other takes the resolved
    expression's text. Returns ``message`` unchanged when nothing is stale.
    """
    try:
        spans = parse_log_template_spans(message or "")
    except ValueError:
        return message
    exprs = [payload for kind, payload in parts or () if kind == "expr"]
    spans_expr = [sp for sp in spans if sp[0] == "expr"]
    if len(exprs) != len(spans_expr):
        return message
    out = message
    # Replace from the end so earlier spans keep their offsets.
    for (_kind, text, start, end), compiled in reversed(
            list(zip(spans_expr, exprs, strict=True))):
        try:
            again = compile_value_expression(
                text, index, capacity_analysis=capacity_analysis)
            if tuple(r.key for r in again.targets()) == tuple(
                    r.key for r in compiled.targets()):
                continue
        except ExpressionError:
            pass
        out = out[:start] + compiled.source + out[end:]
    return out


#: What a matched rule does: pause, write a log message (a logpoint), or
#: write the message and then pause.
ACTIONS = ("pause", "log", "log_pause")


def logs(spec: Any) -> bool:
    """The rule writes a log message when it matches."""
    return getattr(spec, "action", "pause") in ("log", "log_pause")


def pauses(spec: Any) -> bool:
    """The rule pauses the run when it matches."""
    return getattr(spec, "action", "pause") in ("pause", "log_pause")


def compile_spec_log_parts(spec: BreakpointSpec, index: Any, *,
                           capacity_analysis: bool | None = None) -> None:
    """Validate and compile {...} placeholders in a logpoint message."""
    if not logs(spec):
        spec._log_parts = []
        spec.log_stored = None
        return
    text = spec.message or ""
    if not text.strip():
        raise ValueError("enter a log message")
    try:
        raw_parts = parse_log_template_spans(text)
    except ValueError as exc:
        raise ValueError(str(exc)) from None
    parts: list[tuple[str, Any]] = []
    for kind, payload, start, end in raw_parts:
        if kind == "text":
            parts.append((kind, payload))
        else:
            try:
                parts.append((kind, compile_value_expression(
                    payload, index, capacity_analysis=capacity_analysis)))
            except ExpressionError as exc:
                pos = start + max(0, min(exc.pos, max(0, end - start)))
                line, col = line_col(text, pos)
                raise ExpressionError(
                    f"Log message line {line}, column {col}: {exc.message}",
                    pos, min(len(text), start + max(0, exc.end))) from None
    spec._log_parts = parts
    spec.log_stored = serialise_log_parts(parts)


def logpoint_label(spec: Any) -> str:
    """What a logpoint row shows as its Element: the rule's name, else the
    element it watches (not the raw condition text)."""
    if spec.name.strip():
        return spec.name.strip()
    refs = list(spec.element_refs()) if hasattr(spec, "element_refs") \
        else list(spec.targets)
    if refs:
        label = refs[0].short_label()
        return f"{label} +{len(refs) - 1}" if len(refs) > 1 else label
    return spec.default_name()


def logpoint_spec_for(specs: Any, label: str) -> Any:
    """The logpoint a Live Log row came from, by the label it shows."""
    label = label.strip()
    for spec in specs:
        if logs(spec) and label in (
                logpoint_label(spec), spec.default_name()):
            return spec
    for spec in specs:
        if label in (spec.name.strip(), spec.default_name()):
            return spec
    return None


def entry_key(session: Any) -> tuple:
    """Identify the paused position: run, entry and time."""
    entry = getattr(session, "entry_count", None)
    if entry is None:
        entry = getattr(session, "steps_taken", 0)
    return (int(getattr(session, "run_index", 0)), int(entry or 0),
            float(getattr(session, "time", 0.0)))


def remember_entry(session: Any, previous: dict | None) -> None:
    """Keep the states from before this entry on the session, so a pause
    here can evaluate changed()/entered()/left() as the rules saw them."""
    try:
        session._debug_last_entry = (entry_key(session), dict(previous or {}))
    except (AttributeError, TypeError):  # a session that takes no attributes
        pass


def entry_previous(session: Any) -> dict | None:
    """The states before the paused entry, or None if not recorded here."""
    saved = getattr(session, "_debug_last_entry", None)
    if not saved or saved[0] != entry_key(session):
        return None
    return saved[1]


@dataclass(frozen=True)
class BreakpointPlan:
    specs: tuple[BreakpointSpec, ...] = ()
    #: IDs allowed to pause/log (dock-wide scope filter); None = all.
    allowed_ids: frozenset[str] | None = None
    groups: tuple[GroupSpec, ...] = ()
    #: Elements to record each entry although no rule uses them (the Watch
    #: list), so a pause can say whether they changed at that entry.
    extra_refs: tuple[ElementRef, ...] = ()

    @classmethod
    def from_specs(cls, specs: Any, *,
                   allowed_ids: frozenset[str] | None = None,
                   groups: list[dict] | None = None
                   ) -> BreakpointPlan:
        clean = [cleaned_spec(s) for s in specs]
        active = [s for s in clean
                  if s.enabled and validate_spec(s) is None
                  and (s.targets or s.computed)]
        group_specs: list[GroupSpec] = []
        seen_gids: set[str] = set()
        for raw in groups or []:
            if not isinstance(raw, dict):
                continue
            gid = str(raw.get("id") or "")
            if not gid or gid in seen_gids:
                continue
            seen_gids.add(gid)
            members = tuple(
                s for s in active
                if s.group_id == gid and s.compiled is not None)
            group_specs.append(group_spec_from_dict(raw, members))
        return cls(tuple(active), allowed_ids, tuple(group_specs))

    def scoped(self, allowed_ids: frozenset[str] | None) -> BreakpointPlan:
        return BreakpointPlan(self.specs, allowed_ids, self.groups,
                              self.extra_refs)

    def with_extra_refs(self, refs: Any) -> BreakpointPlan:
        return BreakpointPlan(self.specs, self.allowed_ids, self.groups,
                              tuple(refs))

    @cached_property
    def grouped_ids(self) -> frozenset[str]:
        gids = {g.id for g in self.groups}
        return frozenset(s.id for s in self.specs
                         if s.group_id and s.group_id in gids)

    def group_allowed(self, group: GroupSpec) -> bool:
        if self.allowed_ids is None:
            return True
        return bool(group.members) and all(
            m.id in self.allowed_ids for m in group.members)

    @cached_property
    def standalone_specs(self) -> tuple[BreakpointSpec, ...]:
        grouped = self.grouped_ids
        return tuple(s for s in self.specs if s.id not in grouped)

    def _standalone(self):
        return list(self.standalone_specs)

    def is_allowed(self, spec: BreakpointSpec) -> bool:
        return self.allowed_ids is None or spec.id in self.allowed_ids

    @cached_property
    def entry_specs(self) -> tuple[BreakpointSpec, ...]:
        return tuple(s for s in self.standalone_specs
                     if s.timing != "instant")

    @cached_property
    def instant_specs(self) -> tuple[BreakpointSpec, ...]:
        return tuple(s for s in self.standalone_specs
                     if s.timing == "instant")

    @cached_property
    def has_instant(self) -> bool:
        if any(s.timing == "instant" for s in self.standalone_specs
               if s.compiled is not None):
            return True
        return any(g.enabled and g.members and g.timing == "instant"
                   for g in self.groups)

    def _eval_group(self, group: GroupSpec, ctx: Any,
                    errors: list[str] | None = None,
                    true_out: list[str] | None = None):
        """Combine the members; *true_out* collects the true members'
        names, so a hit can say which member of an Any group fired."""
        from raptor.core.debug.expr import evaluate_expression
        vals = []
        for member in group.members:
            if member.compiled is None:
                continue
            try:
                value = bool(evaluate_expression(member.compiled, ctx))
            except Exception as exc:  # noqa: BLE001 - reported, not fatal
                if errors is not None:
                    errors.append(f"{member.default_name()}: "
                                  f"{_error_text(exc)}")
                value = False
            vals.append(value)
            if value and true_out is not None:
                true_out.append(member.default_name())
        if not vals:
            return None
        return all(vals) if group.match == "all" else any(vals)

    def _group_hit(self, group: GroupSpec, rt: BreakpointRuntime,
                   true_names: list[str] | None = None) -> BreakpointHit:
        if group.match != "all" and true_names:
            # An Any group: say which member(s) fired, not the first three.
            shown = ", ".join(true_names[:3])
            if len(true_names) > 3:
                shown += f" +{len(true_names) - 3}"
            return BreakpointHit(group.id, group.title, rt.matched,
                                 rt.paused, shown)
        names = ", ".join(m.default_name() for m in group.members[:3])
        summary = (("all" if group.match == "all" else "any") +
                   f" of {len(group.members)}: {names}")
        return BreakpointHit(group.id, group.title, rt.matched, rt.paused,
                             summary)

    def targets(self) -> tuple[ElementRef, ...]:
        seen: dict[tuple[str, int], ElementRef] = {}
        for spec in self.specs:
            for ref in spec.element_refs():
                seen.setdefault(ref.key, ref)
        for ref in self.extra_refs:
            seen.setdefault(ref.key, ref)
        return tuple(seen.values())

    # -- seeding / run boundaries --------------------------------------
    def seed(self, session: Any, runtime: dict[str, BreakpointRuntime]) -> None:  # noqa: C901, PLR0912
        """Seed conditions without firing (rising-edge semantics).

        Specs already seeded keep their counters/edge state."""
        refs = self.targets()
        current = snapshot_states(session, refs)
        pre_kickoff = getattr(session, "kickoff_previous_states", None) or {}
        # Legacy seed map: pre-kickoff events, current everything else.
        legacy_prev = {}
        for ref in refs:
            if ref.kind is ElementKind.EVENT and ref.key in pre_kickoff:
                legacy_prev[ref.key] = pre_kickoff[ref.key]
            else:
                value = current.get(ref.key)
                legacy_prev[ref.key] = None if value is None else str(value)
        # Seed context for expression specs: pre-kickoff event states are
        # "Armed" so an event that resolves during kickoff produces an edge.
        seed_current = dict(current)
        for ref in refs:
            if ref.kind is ElementKind.EVENT and ref.key in pre_kickoff:
                seed_current[ref.key] = (
                    StateValue(str(pre_kickoff[ref.key]), ref.kind)
                    if current.get(ref.key) is not None else None)
        seed_ctx = DebugContext(session, previous=seed_current,
                                current=seed_current)
        for spec in self._standalone():
            rt = runtime.setdefault(spec.id, BreakpointRuntime())
            if rt.seeded:
                continue
            if spec.compiled is not None:
                try:
                    from raptor.core.debug.expr import evaluate_expression
                    rt.last_true = bool(evaluate_expression(
                        spec.compiled, seed_ctx))
                except Exception:
                    rt.last_true = False
                if spec.timing == "instant":
                    rt.instant_prev = dict(seed_current)
                rt.seeded = True
                continue
            # Legacy structured specs: only state-condition modes seed.
            if spec.mode in (BreakpointMode.ANY_STATE,
                             BreakpointMode.ALL_STATE):
                rt.last_true = self._state_condition(
                    spec, legacy_prev, session)
            rt.seeded = True
        for group in self.groups:
            if not group.enabled or not group.members:
                continue
            rt = runtime.setdefault(group.id, BreakpointRuntime())
            if rt.seeded:
                continue
            value = self._eval_group(group, seed_ctx)
            rt.last_true = bool(value)
            if group.timing == "instant":
                rt.instant_prev = dict(seed_current)
            rt.seeded = True

    def begin_run(self, session: Any,
                  runtime: dict[str, BreakpointRuntime]) -> None:
        """Reset per-run evaluation state without losing rising edges.

        Expression specs keep last_true/counters across trials (so run == 2
        produces an edge); legacy structured specs keep their previous
        re-seed behaviour for kickoff events.
        """
        current = snapshot_states(session, self.targets())
        for spec in self.specs:
            rt = runtime.setdefault(spec.id, BreakpointRuntime())
            rt.initial_checked = False
            if spec.compiled is not None:
                if spec.timing == "instant":
                    rt.instant_prev = dict(current)
                # Expression edges are carried across run boundaries (only a
                # new session seeds); otherwise `run == 2` would be seeded
                # true at run 2 and never produce its false-to-true edge.
            else:
                rt.seeded = False
        for group in self.groups:
            rt = runtime.setdefault(group.id, BreakpointRuntime())
            rt.initial_checked = False
            if group.timing == "instant":
                rt.instant_prev = dict(current)
        self.seed(session, runtime)

    # -- kickoff -------------------------------------------------------
    def evaluate_kickoff(  # noqa: C901, PLR0912, PLR0915
            self, session: Any, runtime: dict[str, BreakpointRuntime],
            *, log_out: list[LogRecord] | None = None) -> list[BreakpointHit]:
        """Evaluate conditions changed by kickoff (events at t = 0)."""
        pre_kickoff = getattr(session, "kickoff_previous_states", None) or {}
        if not pre_kickoff:
            return []
        refs = self.targets()
        current = snapshot_states(session, refs)
        previous = dict(current)
        for ref in refs:
            if ref.kind is ElementKind.EVENT and ref.key in pre_kickoff:
                value = current.get(ref.key)
                if value is not None:
                    previous[ref.key] = StateValue(
                        str(pre_kickoff[ref.key]), ref.kind)
        ctx = DebugContext(session, previous=previous, current=current)
        before_ctx = DebugContext(session, previous=previous,
                                  current=previous)
        hits: list[BreakpointHit] = []
        run = getattr(session, "run_index", 0) + 1
        for spec in self.standalone_specs:
            rt = runtime.setdefault(spec.id, BreakpointRuntime())
            if rt.initial_checked:
                continue
            rt.initial_checked = True
            if spec.compiled is not None:
                if spec.timing == "instant":
                    rt.initial_checked = True
                    continue
                if not any(ref.kind is ElementKind.EVENT
                           for ref in spec.element_refs()):
                    continue
                from raptor.core.debug.expr import evaluate_expression
                try:
                    now = bool(evaluate_expression(spec.compiled, ctx))
                    before = bool(evaluate_expression(spec.compiled,
                                                      before_ctx))
                except Exception:
                    continue
                rt.last_true = now
                matched = now and (spec.fire_on == "level" or not before)
                if spec.timing == "instant":
                    rt.instant_prev = dict(current)
                if not matched:
                    continue
                if not self.is_allowed(spec) or not spec.in_run(run):
                    continue
                rt.matched += 1
                if not _should_emit(rt, spec):
                    continue
                if logs(spec):
                    _emit_log(session, spec, ctx, rt, run, log_out)
                if pauses(spec):
                    rt.paused += 1
                    hits.append(_build_expression_hit(
                        spec, rt, session, previous, current))
                continue
            # Legacy kickoff handling (events only).
            if spec.mode not in (BreakpointMode.ENTERS,
                                 BreakpointMode.ANY_CHANGES,
                                 BreakpointMode.ANY_ENTERS,
                                 BreakpointMode.ANY_STATE,
                                 BreakpointMode.ALL_STATE):
                continue
            if not spec.targets or any(
                    ref.kind is not ElementKind.EVENT for ref in spec.targets):
                continue
            legacy_prev = {
                ref.key: (previous.get(ref.key)
                          if previous.get(ref.key) is not None else None)
                for ref in spec.targets}
            legacy_cur = {
                ref.key: (None if current.get(ref.key) is None
                          else str(current.get(ref.key)))
                for ref in spec.targets}
            matches = self._matched(
                spec, rt, {k: None if v is None else str(v)
                           for k, v in legacy_prev.items()},
                legacy_cur, session)
            if not matches:
                continue
            if not self.is_allowed(spec) or not spec.in_run(run):
                continue
            rt.matched += 1
            if not _should_emit(rt, spec):
                continue
            if logs(spec):
                _emit_log(session, spec, ctx, rt, run, log_out)
            if not pauses(spec):
                continue
            rt.paused += 1
            hits.append(BreakpointHit(
                spec.id, spec.default_name(), rt.matched, rt.paused,
                spec.summary(), tuple(matches)))
        # Phase 3 AND/OR groups at kickoff.
        for group in self.groups:
            if not group.enabled or not group.members:
                continue
            rt = runtime.setdefault(group.id, BreakpointRuntime())
            if rt.initial_checked:
                continue
            rt.initial_checked = True
            if group.timing == "instant":
                continue
            if not any(ref.kind is ElementKind.EVENT
                       for m in group.members for ref in m.element_refs()):
                continue
            true_names: list[str] = []
            now = self._eval_group(group, ctx, true_out=true_names)
            before = self._eval_group(group, before_ctx)
            if now is None:
                continue
            rt.last_true = bool(now)
            if group.timing == "instant":
                rt.instant_prev = dict(current)
            matched = bool(now) and (group.fire_on == "level"
                                     or not bool(before))
            if not matched or not self.group_allowed(group) \
                    or not group.in_run(run):
                continue
            rt.matched += 1
            if not _should_emit_policy(rt, group.ignore_first, group.every_n):
                continue
            rt.paused += 1
            hits.append(self._group_hit(group, rt, true_names))
        return hits

    # -- regular evaluation --------------------------------------------
    def evaluate(  # noqa: C901, PLR0912, PLR0915
            self, session: Any, previous: dict, current: dict,
            runtime: dict[str, BreakpointRuntime], *,
            timing: str = "entry",
            log_out: list[LogRecord] | None = None,
            errors_out: list[str] | None = None) -> list[BreakpointHit]:
        hits: list[BreakpointHit] = []
        ctx: DebugContext | None = None
        run = getattr(session, "run_index", 0) + 1
        if timing == "entry":
            remember_entry(session, previous)
        for spec in self.standalone_specs:
            if spec.compiled is not None and spec.timing != timing:
                continue
            if spec.compiled is None and timing != "entry":
                continue
            rt = runtime.setdefault(spec.id, BreakpointRuntime())
            if spec.compiled is not None:
                if ctx is None:
                    ctx = DebugContext(session, previous=previous,
                                       current=current)
                prev_map = previous
                cur_map = current
                if timing == "instant":
                    if rt.instant_prev is None:
                        rt.instant_prev = dict(previous or {})
                    prev_map = rt.instant_prev
                eval_ctx = DebugContext(session, previous=prev_map,
                                        current=cur_map)
                from raptor.core.debug.expr import evaluate_expression
                try:
                    now = bool(evaluate_expression(spec.compiled, eval_ctx))
                except Exception as exc:  # noqa: BLE001 - reported once
                    _note_error(rt, spec.default_name(), _error_text(exc),
                                errors_out)
                    if timing == "instant":
                        rt.instant_prev = dict(current or {})
                    continue
                rt.error = ""
                edge = now and (spec.fire_on == "level" or not rt.last_true
                                or spec.compiled.transition_now(eval_ctx))
                rt.last_true = now
                if timing == "instant":
                    rt.instant_prev = dict(current or {})
                if not edge:
                    continue
                if not self.is_allowed(spec) or not spec.in_run(run):
                    continue
                rt.matched += 1
                if not _should_emit(rt, spec):
                    continue
                if logs(spec):
                    _emit_log(session, spec, eval_ctx, rt, run, log_out)
                if not pauses(spec):
                    continue
                rt.paused += 1
                hits.append(_build_expression_hit(
                    spec, rt, session, prev_map, cur_map))
                continue
            # Legacy structured evaluation.
            matches = self._matched(spec, rt, previous, current, session)
            if not matches:
                continue
            if not self.is_allowed(spec) or not spec.in_run(run):
                continue
            rt.matched += 1
            if not _should_emit(rt, spec):
                continue
            if logs(spec):
                if ctx is None:
                    ctx = DebugContext(session, previous=previous,
                                       current=current)
                _emit_log(session, spec, ctx, rt, run, log_out)
            if not pauses(spec):
                continue
            rt.paused += 1
            hits.append(BreakpointHit(
                spec.id, spec.default_name(), rt.matched, rt.paused,
                spec.summary(), tuple(matches)))
        # Phase 3 groups: all/any member conditions at this point.
        for group in self.groups:
            if not group.enabled or not group.members \
                    or group.timing != timing:
                continue
            rt = runtime.setdefault(group.id, BreakpointRuntime())
            prev_map = previous
            if timing == "instant":
                if rt.instant_prev is None:
                    rt.instant_prev = dict(previous or {})
                prev_map = rt.instant_prev
            eval_ctx = DebugContext(session, previous=prev_map,
                                    current=current)
            group_errors: list[str] = []
            true_names: list[str] = []
            now = self._eval_group(group, eval_ctx, group_errors, true_names)
            if group_errors:
                _note_error(rt, group.title, "; ".join(group_errors),
                            errors_out)
            else:
                rt.error = ""
            if timing == "instant":
                rt.instant_prev = dict(current or {})
            if now is None:
                continue
            edge = bool(now) and (group.fire_on == "level"
                                  or not rt.last_true
                                  or any(m.compiled is not None
                                         and m.compiled.transition_now(
                                             eval_ctx)
                                         for m in group.members))
            rt.last_true = bool(now)
            if not edge or not self.group_allowed(group) \
                    or not group.in_run(run):
                continue
            rt.matched += 1
            if not _should_emit_policy(rt, group.ignore_first, group.every_n):
                continue
            rt.paused += 1
            hits.append(self._group_hit(group, rt, true_names))
        return hits

    def _matched(self, spec: BreakpointSpec, rt: BreakpointRuntime,
                 previous: dict, current: dict,
                 session: Any = None) -> list[BreakpointMatch]:
        keys = [ref.key for ref in spec.targets]
        if not keys or any(key not in current for key in keys):
            return []
        if spec.mode is BreakpointMode.ENTERS:
            ref = spec.targets[0]
            key = ref.key
            if self._state_matches(spec, current.get(key), session, ref) \
                    and not self._state_matches(spec, previous.get(key),
                                                session, ref):
                return [BreakpointMatch(
                    ref, previous.get(key), current.get(key))]
            return []
        if spec.mode is BreakpointMode.ANY_CHANGES:
            return [BreakpointMatch(ref, previous.get(ref.key),
                                    current.get(ref.key))
                    for ref in spec.targets
                    if previous.get(ref.key) != current.get(ref.key)]
        if spec.mode is BreakpointMode.ANY_ENTERS:
            return [BreakpointMatch(ref, previous.get(ref.key),
                                    current.get(ref.key))
                    for ref in spec.targets
                    if not self._state_matches(
                        spec, previous.get(ref.key), session, ref)
                    and self._state_matches(
                        spec, current.get(ref.key), session, ref)]
        now = self._state_condition(spec, current, session)
        edge = now and not rt.last_true
        rt.last_true = now
        if not edge:
            return []
        return [BreakpointMatch(ref, previous.get(ref.key),
                                current.get(ref.key))
                for ref in spec.targets
                if self._state_matches(spec, current.get(ref.key),
                                       session, ref)]

    @staticmethod
    def _state_matches(spec: BreakpointSpec, value: str | None,
                       session: Any = None, ref: Any = None) -> bool:
        if value is None:
            return False
        for state in spec.effective_states():
            if state == "Failed" and ref is not None \
                    and ref.kind is ElementKind.BLOCK:
                if value in ("Repairing", "RepHold"):
                    return True
                if value == "Done":
                    comments = getattr(session, "transition_comments", {}) \
                        if session is not None else {}
                    return comments.get(ref.id) in ("No_repair",
                                                    "No_spares")
            elif value == state:
                return True
        return False

    @classmethod
    def _state_condition(cls, spec: BreakpointSpec, states: dict,
                         session: Any = None) -> bool:
        values = [(ref, states.get(ref.key)) for ref in spec.targets]
        if spec.mode is BreakpointMode.ANY_STATE:
            return any(cls._state_matches(spec, value, session, ref)
                       for ref, value in values)
        if spec.mode is BreakpointMode.ALL_STATE:
            return bool(values) and all(
                cls._state_matches(spec, value, session, ref)
                for ref, value in values)
        return False


def _error_text(exc: Exception) -> str:
    return str(getattr(exc, "message", "") or exc) or type(exc).__name__


def _note_error(rt: BreakpointRuntime, name: str, message: str,
                errors_out: list[str] | None) -> None:
    """Record an evaluation error; report it once until it changes."""
    if rt.error != message and errors_out is not None:
        errors_out.append(f"{name}: {message}")
    rt.error = message


def _should_emit_policy(rt: BreakpointRuntime, ignore_first: int,
                        every_n: int) -> bool:
    if rt.matched <= max(0, int(ignore_first)):
        return False
    every = max(1, int(every_n))
    return not (every > 1
                and (rt.matched - int(ignore_first)) % every != 0)


def _should_emit(rt: BreakpointRuntime, spec: BreakpointSpec) -> bool:
    return _should_emit_policy(rt, spec.ignore_first, spec.every_n)


def _state_str(value: Any) -> str | None:
    if value is None:
        return None
    return str(value)


def _build_expression_hit(spec: BreakpointSpec, rt: BreakpointRuntime,
                          session: Any, previous: dict,
                          current: dict) -> BreakpointHit:
    matches: list[BreakpointMatch] = []
    for ref in spec.element_refs():
        prev = previous.get(ref.key) if previous else None
        cur = current.get(ref.key) if current else None
        prev_s = _state_str(prev)
        cur_s = _state_str(cur)
        if prev_s != cur_s:
            matches.append(BreakpointMatch(ref, prev_s, cur_s))
    return BreakpointHit(spec.id, spec.default_name(), rt.matched,
                         rt.paused, spec.summary(), tuple(matches))


def _emit_log(session: Any, spec: BreakpointSpec, ctx: DebugContext,
              rt: BreakpointRuntime, run: int,
              log_out: list[LogRecord] | None) -> LogRecord | None:
    try:
        if getattr(spec, "_log_parts", None):
            text = render_log_template(spec._log_parts, ctx)
        else:
            text = spec.message or spec.default_name()
    except Exception:
        text = spec.message or spec.default_name()
    rt.logged += 1
    name = logpoint_label(spec)
    line = ""
    logs = getattr(session, "logs", None)
    if logs is not None:
        try:
            clean_name = " ".join(str(name).split())
            clean_text = " ".join(str(text).split())
            line = f"{float(getattr(session, 'time', 0.0)):.6f}\tLogpoint" \
                   f"\t{clean_name}\tLogpoint\t{clean_text}"
            logs.append(line)
        except Exception:
            line = ""
    record = LogRecord(spec.id, name, text,
                       float(getattr(session, "time", 0.0)), run,
                       rt.matched, line)
    if log_out is not None:
        log_out.append(record)
    return record


def _state(session: Any, ref: ElementRef) -> str | None:
    value = state_value_of(session, ref)
    return None if value is None else str(value)


def runtime_for(plan: BreakpointPlan) -> dict[str, BreakpointRuntime]:
    out = {spec.id: BreakpointRuntime() for spec in plan.specs}
    for group in plan.groups:
        out.setdefault(group.id, BreakpointRuntime())
    return out


def validate_spec(spec: BreakpointSpec) -> str | None:  # noqa: C901, PLR0912
    """Return a human-readable validation error, or None."""
    if spec.issue:
        return spec.issue
    if spec.computed:
        if spec.compiled is None:
            return "condition is not compiled"
        if spec.action not in ACTIONS:
            return "unknown breakpoint action"
        if logs(spec):
            if not str(spec.message or "").strip():
                return "enter a log message"
            try:
                parse_log_template(spec.message)
            except ValueError as exc:
                return str(exc)
        if spec.fire_on not in ("rising_edge", "level"):
            return "unknown firing mode"
        if spec.timing not in ("entry", "instant"):
            return "unknown check timing"
        if spec.ignore_first < 0:
            return "ignore-first cannot be negative"
        if int(spec.every_n) < 1:
            return "every-N must be at least 1"
        if spec.run_from is not None and int(spec.run_from) < 1:
            return "run scope must start at run 1 or later"
        if spec.run_to is not None and int(spec.run_to) < 1:
            return "run scope must end at run 1 or later"
        if spec.run_from is not None and spec.run_to is not None \
                and int(spec.run_from) > int(spec.run_to):
            return "run scope start cannot be after its end"
        return None
    if not spec.targets:
        return "choose at least one element"
    if spec.mode is BreakpointMode.ENTERS and len(spec.targets) != 1:
        return "“enters state” applies to one element"
    if spec.mode in (BreakpointMode.ENTERS, BreakpointMode.ANY_ENTERS,
                     BreakpointMode.ANY_STATE, BreakpointMode.ALL_STATE):
        states = spec.effective_states()
        if not states:
            return "choose a state"
        try:
            for state in states:
                canonical_state(spec.targets[0].kind, state)
        except ValueError as exc:
            return str(exc)
    if spec.mode in (BreakpointMode.ANY_ENTERS, BreakpointMode.ANY_STATE,
                     BreakpointMode.ALL_STATE):
        kinds = {t.kind for t in spec.targets}
        if len(kinds) != 1:
            return "a state condition needs one element kind"
    if spec.ignore_first < 0:
        return "ignore-first cannot be negative"
    if int(spec.every_n) < 1:
        return "every-N must be at least 1"
    if spec.fire_on not in ("rising_edge", "level"):
        return "unknown firing mode"
    if spec.timing not in ("entry", "instant"):
        return "unknown check timing"
    if spec.action not in ACTIONS:
        return "unknown breakpoint action"
    if logs(spec) and not str(spec.message or "").strip():
        return "enter a log message"
    if spec.run_from is not None and int(spec.run_from) < 1:
        return "run scope must start at run 1 or later"
    if spec.run_to is not None and int(spec.run_to) < 1:
        return "run scope must end at run 1 or later"
    if spec.run_from is not None and spec.run_to is not None \
            and int(spec.run_from) > int(spec.run_to):
        return "run scope start cannot be after its end"
    return None


def cleaned_spec(spec: BreakpointSpec) -> BreakpointSpec:
    """Canonicalise state tokens and drop empty targets before saving."""
    targets = tuple(spec.targets)
    states: list[str] = []
    for state in spec.effective_states():
        if state and targets:
            try:
                state = canonical_state(targets[0].kind, state)
            except ValueError:
                pass
        if state and state not in states:
            states.append(state)
    state = states[0] if states else ""
    return BreakpointSpec(
        id=spec.id, name=spec.name.strip(), enabled=spec.enabled,
        mode=spec.mode, targets=targets, state=state,
        states=tuple(states),
        ignore_first=max(0, int(spec.ignore_first)), issue=spec.issue,
        expression=str(spec.expression or ""),
        compiled=spec.compiled, source_mode=spec.source_mode,
        action=spec.action, message=str(spec.message or ""),
        fire_on=spec.fire_on,
        run_from=spec.run_from, run_to=spec.run_to,
        every_n=max(1, int(spec.every_n)), timing=spec.timing,
        group_id=spec.group_id,
        missing_keys=set(spec.missing_keys),
        _log_parts=list(getattr(spec, "_log_parts", []) or []),
        stored_ast=getattr(spec, "stored_ast", None),
        stored_refs=getattr(spec, "stored_refs", None),
        log_stored=getattr(spec, "log_stored", None),
        simple_state=dict(getattr(spec, "simple_state", {}) or {}))
