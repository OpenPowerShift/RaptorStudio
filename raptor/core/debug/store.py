"""Save/load the `.rbds` `debug` section (breakpoints, scope, watch, groups)."""
from __future__ import annotations

import logging
from dataclasses import dataclass, field
from typing import Any
from uuid import uuid4

from raptor.core.debug.breakpoints import (
    BreakpointMode,
    BreakpointSpec,
    cleaned_spec,
    compile_spec_log_parts,
)
from raptor.core.debug.expr import (
    ExpressionError,
    compile_expression,
    format_error,
    load_stored_expression,
    serialise_expression,
)
from raptor.core.debug.model_index import DebugScope
from raptor.core.debug.refs import (
    ElementRef,
    ref_from_dict,
    ref_to_dict,
)

_LOG = logging.getLogger(__name__)
_VERSION = 2


@dataclass
class DebugDocument:
    specs: list[BreakpointSpec] = field(default_factory=list)
    active: bool = True
    scope: DebugScope = field(default_factory=DebugScope)
    watch: list[str] = field(default_factory=list)
    groups: list[dict] = field(default_factory=list)


def _ref_dict(ref: ElementRef) -> dict:
    return ref_to_dict(ref)


def _ref_from_dict(raw: Any) -> ElementRef | None:
    return ref_from_dict(raw)


def _to_int_or_none(value: Any) -> int | None:
    if value is None or value == "":
        return None
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def to_dict(specs: Any, *, active: bool = True,
            scope: DebugScope | None = None,
            watch: list[str] | None = None,
            groups: list[dict] | None = None) -> dict:
    out = []
    for spec in specs:
        clean = cleaned_spec(spec)
        item: dict[str, Any] = {
            "id": clean.id,
            "name": clean.name,
            "enabled": bool(clean.enabled),
            "mode": clean.mode.value,
            "state": clean.state,
            "states": list(clean.effective_states()),
            "ignore_first": int(clean.ignore_first),
            "targets": [_ref_dict(r) for r in clean.targets],
            "source_mode": clean.source_mode,
            "action": clean.action,
            "message": clean.message,
            "fire_on": clean.fire_on,
            "run_from": clean.run_from,
            "run_to": clean.run_to,
            "every_n": int(clean.every_n),
            "timing": clean.timing,
        }
        if clean.group_id:
            item["group"] = clean.group_id
        if clean.compiled is not None:
            ast, refs = serialise_expression(clean.compiled)
            item["expression"] = clean.compiled.source
            item["ast"] = ast
            item["refs"] = refs
        elif clean.stored_ast is not None and clean.stored_refs is not None:
            item["expression"] = clean.expression
            item["ast"] = clean.stored_ast
            item["refs"] = clean.stored_refs
        elif clean.expression:
            item["expression"] = clean.expression
        out.append(item)
    doc: dict[str, Any] = {
        "version": _VERSION,
        "active": bool(active),
        "scope": (scope or DebugScope()).to_dict(),
        "breakpoints": out,
    }
    if watch:
        doc["watch"] = [str(w) for w in watch]
    if groups:
        doc["groups"] = list(groups)
    return doc


def _load_one(  # noqa: C901, PLR0912, PLR0915
        item: dict, index: Any, capacity_analysis: bool | None,
        seen_ids: set[str]) -> BreakpointSpec | None:
    try:
        mode = BreakpointMode(str(item.get("mode", "enters")))
    except ValueError:
        _LOG.warning("ignoring a breakpoint with unknown mode %r",
                     item.get("mode"))
        return None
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
    run_from = _to_int_or_none(item.get("run_from"))
    run_to = _to_int_or_none(item.get("run_to"))
    try:
        every_n = max(1, int(item.get("every_n", 1) or 1))
    except (TypeError, ValueError):
        every_n = 1
    action = str(item.get("action") or "pause")
    if action not in ("pause", "log"):
        action = "pause"
    fire_on = str(item.get("fire_on") or "rising_edge")
    if fire_on not in ("rising_edge", "level"):
        fire_on = "rising_edge"
    timing = str(item.get("timing") or "entry")
    if timing not in ("entry", "instant"):
        timing = "entry"
    source_mode = str(item.get("source_mode") or "simple")
    if source_mode not in ("simple", "advanced"):
        source_mode = "simple"
    expression_text = str(item.get("expression") or "")
    has_tree = item.get("ast") is not None and item.get("refs") is not None
    compiled = None
    issue = ""
    if index is not None and (has_tree or expression_text):
        if has_tree:
            compiled, issue = load_stored_expression(
                item.get("ast"), item.get("refs"), index,
                capacity_analysis=capacity_analysis)
            if compiled is not None:
                expression_text = compiled.source
        else:
            try:
                compiled = compile_expression(
                    expression_text, index,
                    capacity_analysis=capacity_analysis)
                expression_text = compiled.source
            except ExpressionError as exc:
                issue = format_error(expression_text, exc)
                compiled = None
    spec = BreakpointSpec(
        id=bid,
        name=str(item.get("name") or ""),
        enabled=bool(item.get("enabled", True)),
        mode=mode, targets=targets,
        state=states[0] if states else "",
        states=states,
        ignore_first=ignore_first,
        expression=expression_text,
        compiled=compiled,
        source_mode=source_mode,
        action=action, message=str(item.get("message") or ""),
        fire_on=fire_on, run_from=run_from, run_to=run_to,
        every_n=every_n, timing=timing,
        group_id=str(item.get("group") or item.get("group_id") or ""),
        issue=issue)
    if compiled is None and has_tree:
        spec.stored_ast = item.get("ast")
        spec.stored_refs = item.get("refs")
    if compiled is not None and action == "log":
        try:
            compile_spec_log_parts(spec, index,
                                   capacity_analysis=capacity_analysis)
        except (ValueError, ExpressionError) as exc:
            spec.issue = str(exc)
    if compiled is not None:
        spec.targets = compiled.targets()
    return spec


def document_from_dict(raw: Any, *, index: Any = None,
                       capacity_analysis: bool | None = None) -> DebugDocument:
    if not isinstance(raw, dict):
        return DebugDocument()
    active = bool(raw.get("active", True))
    try:
        version = int(raw.get("version", 1) or 1)
    except (TypeError, ValueError):
        version = 1
    if version > _VERSION:
        _LOG.warning("debug section version %s is newer than this build; "
                     "unsupported breakpoints are skipped", version)
    specs: list[BreakpointSpec] = []
    seen_ids: set[str] = set()
    for item in raw.get("breakpoints") or []:
        if not isinstance(item, dict):
            continue
        spec = _load_one(item, index, capacity_analysis, seen_ids)
        if spec is not None:
            specs.append(spec)
    watch = [str(w) for w in raw.get("watch") or [] if str(w).strip()]
    groups = [dict(g) for g in raw.get("groups") or [] if isinstance(g, dict)]
    scope = DebugScope.from_dict(raw.get("scope"))
    return DebugDocument(specs=specs, active=active, scope=scope,
                         watch=watch, groups=groups)


def from_dict(raw: Any, *, index: Any = None,
              capacity_analysis: bool | None = None
              ) -> tuple[list[BreakpointSpec], bool]:
    doc = document_from_dict(raw, index=index,
                             capacity_analysis=capacity_analysis)
    return doc.specs, doc.active


def load_document(rbd: Any, *, index: Any = None,
                  capacity_analysis: bool | None = None) -> DebugDocument:
    return document_from_dict(getattr(rbd, "debug", None), index=index,
                              capacity_analysis=capacity_analysis)


def load(rbd: Any) -> tuple[list[BreakpointSpec], bool]:
    return from_dict(getattr(rbd, "debug", None))


def save(rbd: Any, specs: Any, *, active: bool,
         scope: DebugScope | None = None,
         watch: list[str] | None = None,
         groups: list[dict] | None = None) -> None:
    specs = list(specs)
    scope_obj = scope or DebugScope()
    empty = (not specs and active and scope_obj.to_dict() == {"mode": "all"}
             and not watch and not groups)
    rbd.debug = ({} if empty else to_dict(
        specs, active=active, scope=scope_obj, watch=watch, groups=groups))


def save_document(rbd: Any, doc: DebugDocument) -> None:
    save(rbd, doc.specs, active=doc.active, scope=doc.scope,
         watch=doc.watch, groups=doc.groups)
