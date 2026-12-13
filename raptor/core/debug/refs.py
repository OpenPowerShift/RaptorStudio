"""Element references and state tokens for the stepping debugger.

Qt-free and model-only: the GUI builds these refs, the controller compares
them, and the `.rbds` debugger section stores them by id + path.
"""
from __future__ import annotations

from dataclasses import dataclass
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


@dataclass(frozen=True)
class ElementRef:
    """One stable model element reference.

    `id` is the identity for blocks/nodes/events/hierarchies. `path` and
    `name` are display metadata refreshed on load. Links need a structural
    identity; phase 1 resolves them by their current id plus endpoints.
    """

    kind: ElementKind
    id: int
    path: str = ""
    name: str = ""

    @property
    def key(self) -> tuple[str, int]:
        return self.kind.value, int(self.id)

    def label(self) -> str:
        return self.path or self.name or f"{self.kind.value} {self.id}"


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


def canonical_state(kind: ElementKind, text: str) -> str:
    """Validate a user/state token and return the canonical enum value."""
    token = str(text or "").strip()
    if not token:
        raise ValueError("choose a state")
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
        choices = ", ".join(sorted({str(v.value) for v in STATE_ENUMS[kind]}))
        raise ValueError(f"{token!r} is not a {kind.value} state ({choices})")
    return canonical


def state_choices(kind: ElementKind) -> list[str]:
    """User-facing state labels, canonical-first de-duplicated."""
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


def state_labels(kind: ElementKind) -> list[tuple[str, str]]:
    """(display label, canonical token) pairs for the editor."""
    labels = _DISPLAY_LABELS.get(kind, {})
    pairs = [(labels.get(str(v.value), str(v.value)), str(v.value))
             for v in STATE_ENUMS[kind]]
    if kind is ElementKind.BLOCK:
        pairs.append(("Failed (repairing or repair hold)", "Failed"))
    return pairs


def _state(obj: Any, attr: str) -> str:
    value = getattr(obj, attr, None)
    return str(getattr(value, "value", value) or "")


def state_of(session: Any, ref: ElementRef) -> str | None:
    """Current state of one referenced element, or None when it is gone."""
    model = getattr(session, "model", None)
    if model is None:
        return None
    if ref.kind is ElementKind.BLOCK:
        obj = model.blocks_by_id.get(ref.id)
        return _state(obj, "op_status") if obj is not None else None
    if ref.kind is ElementKind.NODE:
        obj = model.nodes_by_id.get(ref.id)
        return _state(obj, "status") if obj is not None else None
    if ref.kind is ElementKind.EVENT:
        obj = model.events_by_id.get(ref.id)
        return _state(obj, "op_status") if obj is not None else None
    if ref.kind is ElementKind.HIER:
        obj = model.hiers_by_id.get(ref.id)
        return _state(obj, "status") if obj is not None else None
    if ref.kind is ElementKind.LINK:
        obj = model.links_by_id.get(ref.id)
        return _state(obj, "status") if obj is not None else None
    return None


def snapshot_states(session: Any, refs: Any) -> dict[tuple[str, int], str | None]:
    """Current state for every referenced element (O(refs))."""
    return {ref.key: state_of(session, ref) for ref in refs}
