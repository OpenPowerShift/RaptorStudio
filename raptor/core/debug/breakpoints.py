"""Structured breakpoints for the first debugger phase.

Phase 1a deliberately uses a small structured model rather than arbitrary
expressions. The GUI simple builder edits these specs; phase 1b adds the
expression writer and link/hierarchy attributes.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from enum import StrEnum
from typing import Any
from uuid import uuid4

from raptor.core.debug.refs import ElementKind, ElementRef, canonical_state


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
    mode: BreakpointMode = BreakpointMode.ENTERS
    targets: tuple[ElementRef, ...] = ()
    state: str = ""
    states: tuple[str, ...] = ()
    ignore_first: int = 0
    issue: str = ""                 # transient: missing/replaced ref, not saved
    missing_keys: set[tuple[str, int]] = field(
        default_factory=set, compare=False, repr=False)

    def __post_init__(self) -> None:
        if not isinstance(self.mode, BreakpointMode):
            self.mode = BreakpointMode(str(self.mode))
        if self.states:
            self.states = tuple(self.states)
            if not self.state or self.state not in self.states:
                self.state = self.states[0]
        elif self.state:
            self.states = (self.state,)

    def effective_states(self) -> tuple[str, ...]:
        """All states this condition accepts; `state` is the first."""
        if self.states:
            return self.states
        return (self.state,) if self.state else ()

    def summary(self) -> str:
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
    last_true: bool = False
    seeded: bool = False
    initial_checked: bool = False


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
class BreakpointPlan:
    specs: tuple[BreakpointSpec, ...] = ()

    @classmethod
    def from_specs(cls, specs: Any) -> BreakpointPlan:
        clean = [cleaned_spec(s) for s in specs]
        return cls(tuple(
            s for s in clean
            if s.enabled and s.targets and validate_spec(s) is None))

    def targets(self) -> tuple[ElementRef, ...]:
        seen: dict[tuple[str, int], ElementRef] = {}
        for spec in self.specs:
            for ref in spec.targets:
                seen.setdefault(ref.key, ref)
        return tuple(seen.values())

    def seed(self, session: Any, runtime: dict[str, BreakpointRuntime]) -> None:
        """Seed level conditions without firing (rising-edge semantics).

        Specs already in `runtime` keep their counters and edge state, so
        calling this after the user adds a breakpoint mid-session seeds
        only the new one and does not reset ignore-first."""
        pre_kickoff = getattr(session, "kickoff_previous_states", None) or {}
        prev = {
            ref.key: (pre_kickoff.get(ref.key)
                      if ref.kind is ElementKind.EVENT
                      and ref.key in pre_kickoff
                      else _state(session, ref))
            for ref in self.targets()
        }
        for spec in self.specs:
            rt = runtime.setdefault(spec.id, BreakpointRuntime())
            if rt.seeded:
                continue
            if spec.mode in (BreakpointMode.ANY_STATE,
                             BreakpointMode.ALL_STATE):
                rt.last_true = self._state_condition(spec, prev, session)
            rt.seeded = True

    def evaluate_kickoff(self, session: Any,
                         runtime: dict[str, BreakpointRuntime]
                         ) -> list[BreakpointHit]:
        """Fire on an event that resolved at t = 0 during kickoff.

        The first advance happens after kickoff, so an event can already be
        Success or Failure before a step is visible. Compare against the
        event states captured immediately before kickoff, once per run."""
        previous = getattr(session, "kickoff_previous_states", None) or {}
        if not previous:
            return []
        current = {ref.key: _state(session, ref) for ref in self.targets()}
        hits: list[BreakpointHit] = []
        for spec in self.specs:
            rt = runtime.setdefault(spec.id, BreakpointRuntime())
            if rt.initial_checked:
                continue
            rt.initial_checked = True
            if not spec.targets or any(
                    ref.kind is not ElementKind.EVENT
                    for ref in spec.targets):
                continue
            keys = [ref.key for ref in spec.targets]
            if any(key not in current for key in keys):
                continue
            prior = {key: previous.get(key) for key in keys}
            matches = self._matched(spec, rt, prior, current, session)
            if not matches:
                continue
            rt.matched += 1
            if rt.matched > spec.ignore_first:
                rt.paused += 1
                hits.append(BreakpointHit(
                    spec.id, spec.default_name(), rt.matched, rt.paused,
                    spec.summary(), tuple(matches)))
        return hits

    def evaluate(self, session: Any, previous: dict, current: dict,
                 runtime: dict[str, BreakpointRuntime]) -> list[BreakpointHit]:
        hits: list[BreakpointHit] = []
        for spec in self.specs:
            rt = runtime.setdefault(spec.id, BreakpointRuntime())
            matches = self._matched(spec, rt, previous, current, session)
            if not matches:
                continue
            rt.matched += 1
            if rt.matched > spec.ignore_first:
                rt.paused += 1
                hits.append(BreakpointHit(
                    spec.id, spec.default_name(), rt.matched, rt.paused,
                    spec.summary(), tuple(matches)))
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
                    # Done is a failure only when the block stopped working
                    # without repair or spare; the End_sim closing flush is
                    # not a failure (and may leave an older comment behind).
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


def _state(session: Any, ref: ElementRef) -> str | None:
    # Local import avoids a cycle at module import time.
    from raptor.core.debug.refs import state_of
    return state_of(session, ref)


def runtime_for(plan: BreakpointPlan) -> dict[str, BreakpointRuntime]:
    return {spec.id: BreakpointRuntime() for spec in plan.specs}


def validate_spec(spec: BreakpointSpec) -> str | None:  # noqa: C901
    """Return a human-readable validation error, or None."""
    if spec.issue:
        return spec.issue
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
        ignore_first=max(0, int(spec.ignore_first)), issue=spec.issue)
