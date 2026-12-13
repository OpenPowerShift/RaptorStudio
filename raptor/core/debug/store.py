"""Save/load structured breakpoints in the `.rbds` `debug` section."""
from __future__ import annotations

import logging
from typing import Any
from uuid import uuid4

from raptor.core.debug.breakpoints import BreakpointMode, BreakpointSpec, cleaned_spec
from raptor.core.debug.refs import ElementKind, ElementRef

_LOG = logging.getLogger(__name__)


def _ref_dict(ref: ElementRef) -> dict:
    return {"kind": ref.kind.value, "id": int(ref.id),
            "path": ref.path, "name": ref.name}


def _ref_from_dict(raw: dict) -> ElementRef | None:
    if not isinstance(raw, dict):
        return None
    try:
        kind = ElementKind(str(raw.get("kind", "")))
        return ElementRef(kind, int(raw["id"]),
                          str(raw.get("path") or ""),
                          str(raw.get("name") or ""))
    except (KeyError, TypeError, ValueError):
        return None


def to_dict(specs: Any, *, active: bool = True) -> dict:
    out = []
    for spec in specs:
        clean = cleaned_spec(spec)
        out.append({
            "id": clean.id,
            "name": clean.name,
            "enabled": bool(clean.enabled),
            "mode": clean.mode.value,
            "state": clean.state,
            "states": list(clean.effective_states()),
            "ignore_first": int(clean.ignore_first),
            "targets": [_ref_dict(r) for r in clean.targets],
        })
    return {"version": 1, "active": bool(active), "breakpoints": out}


def from_dict(raw: Any) -> tuple[list[BreakpointSpec], bool]:
    if not isinstance(raw, dict):
        return [], True
    active = bool(raw.get("active", True))
    try:
        version = int(raw.get("version", 1) or 1)
    except (TypeError, ValueError):
        version = 1
    if version > 1:
        _LOG.warning("debug section version %s is newer than this build; "
                     "unsupported breakpoints are skipped", version)
    specs: list[BreakpointSpec] = []
    seen_ids: set[str] = set()
    for item in raw.get("breakpoints") or []:
        if not isinstance(item, dict):
            continue
        try:
            mode = BreakpointMode(str(item.get("mode", "enters")))
        except ValueError:
            _LOG.warning("ignoring a breakpoint with unknown mode %r",
                         item.get("mode"))
            continue
        targets = tuple(
            ref for ref in (_ref_from_dict(r) for r in item.get("targets") or [])
            if ref is not None)
        try:
            ignore_first = max(0, int(item.get("ignore_first", 0)))
        except (TypeError, ValueError):
            ignore_first = 0
        bid = str(item.get("id") or "")
        if not bid or bid in seen_ids:
            bid = uuid4().hex
        seen_ids.add(bid)
        states = tuple(str(s) for s in item.get("states") or () if str(s))
        if not states and item.get("state"):
            states = (str(item["state"]),)
        specs.append(BreakpointSpec(
            id=bid,
            name=str(item.get("name") or ""),
            enabled=bool(item.get("enabled", True)),
            mode=mode, targets=targets,
            state=states[0] if states else "",
            states=states,
            ignore_first=ignore_first))
    return specs, active


def load(rbd: Any) -> tuple[list[BreakpointSpec], bool]:
    return from_dict(getattr(rbd, "debug", None))


def save(rbd: Any, specs: Any, *, active: bool) -> None:
    specs = list(specs)
    # No definitions means no debug state to store; keep ordinary saves
    # byte-identical to a build without the debugger.
    rbd.debug = to_dict(specs, active=active) if specs or not active else {}
