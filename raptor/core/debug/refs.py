"""Element references, state values and state registries for the debugger.

Qt-free and model-only: the GUI builds references from :class:`ModelIndex`,
the expression compiler resolves them, and the controller compares them.
"""
from __future__ import annotations

import difflib
from collections.abc import Iterable
from dataclasses import dataclass, field
from enum import Enum, StrEnum
from typing import Any

from raptor.core.model import (
    BlockStatus,
    EventStatus,
    LinkStatus,
    NodeStatus,
)


class ElementKind(StrEnum):
    BLOCK = "block"
    NODE = "node"
    EVENT = "event"
    HIER = "hier"
    LINK = "link"
    # Named, non-state targets usable in expressions and the picker.
    RESOURCE = "resource"
    SPARE_POOL = "spare_pool"
    PHASE = "phase"


#: Kinds that live on the canvas and take part in hierarchy scope filtering.
ELEMENT_KINDS: frozenset[ElementKind] = frozenset({
    ElementKind.BLOCK, ElementKind.NODE, ElementKind.EVENT,
    ElementKind.HIER, ElementKind.LINK,
})

#: Kinds whose live value is an element state/status.
STATE_KINDS: frozenset[ElementKind] = frozenset({
    ElementKind.BLOCK, ElementKind.NODE, ElementKind.EVENT,
    ElementKind.HIER, ElementKind.LINK,
})

#: Kinds resolved by name/id in the model (not state machines).
NAMED_KINDS: frozenset[ElementKind] = frozenset({
    ElementKind.RESOURCE, ElementKind.SPARE_POOL, ElementKind.PHASE,
})


@dataclass(frozen=True)
class ElementRef:
    """One stable model element reference.

    ``id`` is the identity for blocks/nodes/events/hierarchies.  A link also
    carries its structural identity: endpoint refs, a fingerprint of the
    static link attributes, and the ordinal/size of its parallel group.
    Those fields are excluded from equality/hash so ``ref.key`` keeps meaning
    ``(kind, id)`` for runtime snapshots.
    """

    kind: ElementKind
    id: int
    path: str = ""
    name: str = ""
    # Link-only structural identity (excluded from eq/hash/repr).
    from_ref: ElementRef | None = field(
        default=None, compare=False, hash=False, repr=False)
    to_ref: ElementRef | None = field(
        default=None, compare=False, hash=False, repr=False)
    ordinal: int = field(default=0, compare=False, hash=False, repr=False)
    fingerprint: str = field(default="", compare=False, hash=False, repr=False)
    group_size: int = field(default=0, compare=False, hash=False, repr=False)

    @property
    def key(self) -> tuple[str, int]:
        return self.kind.value, int(self.id)

    def label(self) -> str:
        if self.kind is ElementKind.LINK and self.from_ref is not None \
                and self.to_ref is not None:
            return (f"{self.from_ref.label()} → {self.to_ref.label()} "
                    f"(#{int(self.ordinal) + 1})")
        return self.path or self.name or f"{self.kind.value} {self.id}"

    def short_label(self) -> str:
        if self.kind is ElementKind.LINK and self.from_ref is not None \
                and self.to_ref is not None:
            return self.label()
        return self.name or self.path or f"{self.kind.value} {self.id}"


# ---- state registries ----------------------------------------------------

#: Kind -> the state enum used by that kind. Hierarchies use their Out node's
#: NodeStatus; links use LinkStatus.
STATE_ENUMS: dict[ElementKind, type[Enum]] = {
    ElementKind.BLOCK: BlockStatus,
    ElementKind.NODE: NodeStatus,
    ElementKind.EVENT: EventStatus,
    ElementKind.HIER: NodeStatus,
    ElementKind.LINK: LinkStatus,
}

#: Accept the label a user sees on the canvas as well as the canonical enum
#: token. Values are canonical enum values.
STATE_ALIASES: dict[ElementKind, dict[str, str]] = {
    ElementKind.BLOCK: {
        "running": "Running", "repairing": "Repairing", "done": "Done",
        "idle": "Idle", "standby": "Standby", "workspace": "Workspace",
        "pm": "PM", "pmhold": "PMhold", "rephold": "RepHold",
        "pm hold": "PMhold", "repair hold": "RepHold",
        "maintenance": "PM", "maintenance hold": "PMhold",
        # Composite failure state: Done (no repair), Repairing or RepHold.
        "failed": "Failed",
    },
    ElementKind.NODE: {
        "good": "AllUp", "allup": "AllUp", "all up": "AllUp",
        "bad": "Down", "down": "Down", "degraded": "Degraded",
        "idle": "NodeIdle", "nodeidle": "NodeIdle",
        "pm": "NodePM", "nodepm": "NodePM", "standby": "NodeStandby",
        "nodestandby": "NodeStandby",
    },
    ElementKind.EVENT: {
        "armed": "Armed", "success": "Success", "failure": "Failure",
        # The event log writes a failed event as "Failed".
        "failed": "Failure",
    },
    ElementKind.HIER: {
        "good": "AllUp", "allup": "AllUp", "all up": "AllUp",
        "bad": "Down", "down": "Down", "degraded": "Degraded",
        "idle": "NodeIdle", "nodeidle": "NodeIdle",
        "pm": "NodePM", "nodepm": "NodePM", "standby": "NodeStandby",
        "nodestandby": "NodeStandby",
    },
    ElementKind.LINK: {
        "up": "LinkUp", "linkup": "LinkUp",
        "down": "LinkDown", "linkdown": "LinkDown",
        "idle": "LinkIdle", "linkidle": "LinkIdle",
        "standby": "LinkStandby", "linkstandby": "LinkStandby",
        "pm": "LinkPM", "linkpm": "LinkPM",
        "done": "LinkDone", "linkdone": "LinkDone",
    },
}

ACTIVE_STATES: tuple[str, ...] = ("Active", "Cut", "Linked")
SYSTEM_COLOURS: tuple[str, ...] = ("Green", "Yellow", "Red", "Done")
MISSION_STATES: tuple[str, ...] = ("Mission", "NonMission")

_ACTIVE_ALIASES = {"active": "Active", "cut": "Cut", "linked": "Linked"}
_COLOUR_ALIASES = {"green": "Green", "yellow": "Yellow", "red": "Red",
                   "done": "Done"}
_MISSION_ALIASES = {"mission": "Mission", "nonmission": "NonMission",
                    "non mission": "NonMission", "non-mission": "NonMission"}


def did_you_mean(word: str, names: Iterable[str]) -> str:
    """'; did you mean "Running"?' for a misspelt `word`, or ""."""
    by_fold = {str(name).casefold(): str(name) for name in names}
    near = difflib.get_close_matches(str(word).casefold(), by_fold, n=1,
                                     cutoff=0.7)
    return f'; did you mean "{by_fold[near[0]]}"?' if near else ""


def canonical_state(kind: ElementKind, text: str) -> str:
    """Validate a user/state token and return the canonical enum value."""
    token = str(text or "").strip()
    if not token:
        raise ValueError("choose a state")
    if kind not in STATE_ENUMS:
        raise ValueError(f"{kind.value} has no state values")
    aliases = STATE_ALIASES[kind]
    folded = token.casefold().replace("_", " ")
    canonical = aliases.get(folded)
    if canonical is None:
        canonical = aliases.get(token.casefold())
    if canonical is None:
        enum = STATE_ENUMS[kind]
        by_value = {str(v.value).casefold(): str(v.value) for v in enum}
        canonical = by_value.get(token.casefold())
    if canonical is None:
        pairs = state_labels(kind)
        choices = ", ".join(sorted({label for label, _token in pairs}))
        article = "an" if kind.value[:1] in "aeiou" else "a"
        hint = ""
        if token.casefold() in _ACTIVE_ALIASES:
            hint = (f"; {_ACTIVE_ALIASES[token.casefold()]} is an active "
                    f"state: compare .active, for example "
                    f'block("Pump_A").active == '
                    f'"{_ACTIVE_ALIASES[token.casefold()]}"')
        elif token.casefold() in ("mission", "nonmission"):
            hint = (f"; {token} is a mission state: compare "
                    "system.mission or phase.mission")
        else:
            hint = did_you_mean(token, [label for label, _token in pairs])
        raise ValueError(
            f"{token!r} is not {article} {kind.value} state ({choices})"
            f"{hint}")
    return canonical


def _canonical_named(token: str, choices: tuple[str, ...],
                     aliases: dict[str, str], family: str) -> str:
    raw = str(token or "").strip()
    if not raw:
        raise ValueError(f"choose a {family}")
    folded = raw.casefold().replace("_", " ")
    value = aliases.get(folded) or aliases.get(raw.casefold())
    if value is None:
        by_value = {c.casefold(): c for c in choices}
        value = by_value.get(raw.casefold())
    if value is None:
        raise ValueError(
            f"{raw!r} is not a {family} ({', '.join(choices)})"
            f"{did_you_mean(raw, choices)}")
    return value


def canonical_active(text: str) -> str:
    return _canonical_named(text, ACTIVE_STATES, _ACTIVE_ALIASES,
                            "active state")


def canonical_colour(text: str) -> str:
    return _canonical_named(text, SYSTEM_COLOURS, _COLOUR_ALIASES,
                            "system colour")


def canonical_mission(text: str) -> str:
    return _canonical_named(text, MISSION_STATES, _MISSION_ALIASES,
                            "mission state")


def state_choices(kind: ElementKind) -> list[str]:
    """User-facing state labels, canonical-first de-duplicated."""
    if kind not in STATE_ENUMS:
        return []
    seen: set[str] = set()
    out: list[str] = []
    for value in (str(v.value) for v in STATE_ENUMS[kind]):
        if value not in seen:
            seen.add(value)
            out.append(value)
    return out


_DISPLAY_LABELS: dict[ElementKind, dict[str, str]] = {
    ElementKind.NODE: {
        "AllUp": "Good", "Down": "Bad", "Degraded": "Degraded",
        "NodeIdle": "Idle", "NodePM": "PM", "NodeStandby": "Standby",
    },
    ElementKind.HIER: {
        "AllUp": "Good", "Down": "Bad", "Degraded": "Degraded",
        "NodeIdle": "Idle", "NodePM": "PM", "NodeStandby": "Standby",
    },
    ElementKind.LINK: {
        "LinkUp": "Up", "LinkDown": "Down", "LinkIdle": "Idle",
        "LinkStandby": "Standby", "LinkPM": "PM", "LinkDone": "Done",
    },
}


#: What each state means, for completions and pickers (the canvas hover
#: help's wording): the label says which state, this says what it is.
STATE_HELP: dict[str, dict[str, str]] = {
    "block": {
        "Running": "Up: working normally",
        "Standby": "Up: held in reserve until needed",
        "Idle": "Down: stopped by an upstream dependency, not failed",
        "Repairing": "Down: failed, repair under way",
        "RepHold": "Down: failed, waiting for a repair crew or spares",
        "PM": "Down: preventive maintenance under way",
        "PMhold": "Down: waiting to start preventive maintenance",
        "Done": "Down for the rest of the run: no repair, or life used up",
        "Failed": "Any failure: Repairing, RepHold, or Done after failing",
    },
    "node": {
        "AllUp": "Up: every inbound link working",
        "Degraded": "Up: some inbound links down, but k are still up",
        "NodeStandby": "Up: enough standby links to switch over",
        "NodeIdle": "Down: stopped by an upstream dependency",
        "NodePM": "Down: below k because of preventive maintenance",
        "Down": "Down: below k because of failed or cut links",
    },
    "event": {
        "Armed": "Waiting: phased, not yet fired",
        "Success": "Fired and succeeded (draw within its probability)",
        "Failure": "Fired and failed (draw outside its probability)",
    },
    "link": {
        "LinkUp": "Working",
        "LinkDown": "Failed or cut",
        "LinkIdle": "Stopped by an upstream dependency",
        "LinkStandby": "Held in reserve",
        "LinkPM": "An end is in preventive maintenance",
        "LinkDone": "An end is down for the rest of the run",
    },
    "colour": {
        "Green": "System up, no loss of redundancy",
        "Yellow": "System up, but something inside has failed",
        "Red": "System down",
        "Done": "The run has ended",
    },
    "active": {
        "Active": "Takes part normally in this phase",
        "Cut": "Cut by this phase: its path is broken",
        "Linked": "Linked by this phase: its path is as good as a wire",
    },
    "mission": {
        "Mission": "A mission phase: downtime counts against the mission",
        "NonMission": "Not a mission phase",
    },
}
STATE_HELP["hier"] = STATE_HELP["node"]


def state_help(family: str, token: str) -> str:
    """One line on what a state means ("" when unknown)."""
    return STATE_HELP.get(str(family), {}).get(str(token), "")


#: Enum values no element ever takes.
_NEVER_SET = frozenset({"Workspace"})


def state_labels(kind: ElementKind) -> list[tuple[str, str]]:
    """(display label, canonical token) pairs for the editor."""
    if kind not in STATE_ENUMS:
        return []
    labels = _DISPLAY_LABELS.get(kind, {})
    # Workspace is in Raptor 7's block state list but nothing ever sets
    # it (there or here): offering it would invite a rule that can never
    # fire. A saved rule that names it still loads (canonical_state).
    pairs = [(labels.get(str(v.value), str(v.value)), str(v.value))
             for v in STATE_ENUMS[kind] if str(v.value) not in _NEVER_SET]
    if kind is ElementKind.BLOCK:
        pairs.append(("Failed (any failure)", "Failed"))
    return pairs


class StateValue(str):
    """A canonical element state that remembers whether Done means Failed.

    Subclassing ``str`` keeps the legacy structured breakpoint code (which
    compares and hashes state tokens as strings) working while the expression
    evaluator can inspect ``failed`` for the composite ``Failed`` state.
    """

    token: str
    kind: ElementKind | None
    failed: bool

    def __new__(cls, token: str, kind: ElementKind | None = None,
                failed: bool = False) -> StateValue:
        obj = super().__new__(cls, str(token))
        obj.token = str(token)
        obj.kind = kind
        obj.failed = bool(failed)
        return obj

    def __repr__(self) -> str:
        return f"StateValue({str(self)!r}, failed={self.failed})"


def _state(obj: Any, attr: str) -> str:
    value = getattr(obj, attr, None)
    return str(getattr(value, "value", value) or "")


def state_value_of(session: Any, ref: ElementRef) -> StateValue | None:  # noqa: C901, PLR0912
    """Current state of one referenced element, with Failed bookkeeping."""
    model = getattr(session, "model", None)
    if model is None:
        return None
    if ref.kind is ElementKind.BLOCK:
        obj = model.blocks_by_id.get(ref.id)
        if obj is None:
            return None
        token = _state(obj, "op_status")
        failed = False
        if token == "Done":
            comments = getattr(session, "transition_comments", None) or {}
            failed = comments.get(int(ref.id)) in ("No_repair", "No_spares")
        return StateValue(token, ElementKind.BLOCK, failed)
    if ref.kind is ElementKind.NODE:
        obj = model.nodes_by_id.get(ref.id)
        if obj is None:
            return None
        return StateValue(_state(obj, "status"), ElementKind.NODE)
    if ref.kind is ElementKind.EVENT:
        obj = model.events_by_id.get(ref.id)
        if obj is None:
            return None
        return StateValue(_state(obj, "op_status"), ElementKind.EVENT)
    if ref.kind is ElementKind.HIER:
        obj = model.hiers_by_id.get(ref.id)
        if obj is None:
            return None
        token = _state(obj, "status")
        # Hierarchies mirror their Out node. Prefer the live Out node when
        # present so the expression sees the same value the canvas draws.
        out_id = getattr(obj, "out_id", 0) or 0
        out = model.nodes_by_id.get(out_id) if out_id else None
        if out is not None:
            out_token = _state(out, "status")
            if out_token:
                token = out_token
        return StateValue(token, ElementKind.HIER)
    if ref.kind is ElementKind.LINK:
        obj = model.links_by_id.get(ref.id)
        if obj is None:
            return None
        return StateValue(_state(obj, "status"), ElementKind.LINK)
    return None


def state_of(session: Any, ref: ElementRef) -> str | None:
    """Current state token of one referenced element (legacy API)."""
    value = state_value_of(session, ref)
    return None if value is None else str(value)


def state_matches(kind: ElementKind, value: StateValue | str | None,
                  wanted: str) -> bool:
    """True when ``value`` counts as the canonical state ``wanted``.

    *wanted* may be a list joined with "|" (``Repairing|RepHold``): true
    for any of them. So entered() / left() on a list mean entering or
    leaving the set, and a move inside it (RepHold to Repairing) is
    neither."""
    if value is None:
        return False
    if "|" in wanted:
        return any(state_matches(kind, value, one)
                   for one in wanted.split("|") if one)
    token = str(value)
    failed = getattr(value, "failed", False)
    if wanted == "Failed" and kind is ElementKind.BLOCK:
        if token in ("Repairing", "RepHold"):
            return True
        if token == "Done":
            return bool(failed)
        return False
    return token == wanted


def snapshot_states(session: Any, refs: Any) -> dict[tuple[str, int], StateValue | None]:
    """Current state value for every referenced element (O(refs))."""
    return {ref.key: state_value_of(session, ref) for ref in refs}

# Backwards-compatible alias used by older callers.
snapshot_values = snapshot_states


def _as_state_value(ref: ElementRef, value: Any) -> StateValue | None:
    if value is None:
        return None
    if isinstance(value, StateValue):
        if value.kind is None:
            return StateValue(str(value), ref.kind, value.failed)
        return value
    return StateValue(str(value), ref.kind, False)


def coerce_state_values(refs: Any, values: dict) -> dict:
    """Turn plain-string snapshots into StateValue maps for expression use."""
    by_key = {ref.key: ref for ref in refs}
    out = {}
    for key, value in values.items():
        ref = by_key.get(key)
        out[key] = _as_state_value(ref, value) if ref is not None else value
    return out


def ref_to_dict(ref: ElementRef) -> dict:
    """Serialise a ref, including a link's structural identity."""
    out: dict[str, Any] = {
        "kind": ref.kind.value, "id": int(ref.id),
        "path": ref.path, "name": ref.name,
    }
    if ref.kind is ElementKind.LINK:
        if ref.from_ref is not None:
            out["from"] = ref_to_dict(ref.from_ref)
        if ref.to_ref is not None:
            out["to"] = ref_to_dict(ref.to_ref)
        out["ordinal"] = int(ref.ordinal)
        out["fingerprint"] = ref.fingerprint
        out["group_size"] = int(ref.group_size)
    return out


def ref_from_dict(raw: Any) -> ElementRef | None:
    if not isinstance(raw, dict):
        return None
    try:
        kind = ElementKind(str(raw.get("kind", "")))
        ref = ElementRef(kind, int(raw["id"]),
                         str(raw.get("path") or ""),
                         str(raw.get("name") or ""))
    except (KeyError, TypeError, ValueError, OverflowError):
        return None
    if kind is ElementKind.LINK:
        from_ref = ref_from_dict(raw.get("from"))
        to_ref = ref_from_dict(raw.get("to"))
        try:
            ref = ElementRef(
                kind, ref.id, ref.path, ref.name,
                from_ref=from_ref, to_ref=to_ref,
                ordinal=int(raw.get("ordinal", 0) or 0),
                fingerprint=str(raw.get("fingerprint") or ""),
                group_size=int(raw.get("group_size", 0) or 0))
        except (TypeError, ValueError, OverflowError):
            return None
    return ref
