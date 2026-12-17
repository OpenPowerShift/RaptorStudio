"""Translated labels for the breakpoint editor and list.

The core debugger keeps canonical state tokens (``RepHold``, ``AllUp``)
and mode names; the GUI shows the same vocabulary as the state legend so a
breakpoint reads like the canvas it watches.
"""
from __future__ import annotations

from collections import Counter

from raptor.core.debug.breakpoints import BreakpointMode
from raptor.core.debug.refs import ElementKind
from raptor.gui.i18n import tr


def mode_label(mode: BreakpointMode) -> str:
    if mode is BreakpointMode.ENTERS:
        return tr("one element enters a state")
    if mode is BreakpointMode.ANY_CHANGES:
        return tr("any selected element changes")
    if mode is BreakpointMode.ANY_ENTERS:
        return tr("any selected element enters a state")
    if mode is BreakpointMode.ANY_STATE:
        return tr("any selected element is in a state")
    return tr("all selected elements are in a state")


def _target_labels(spec) -> list[str]:
    labels = [target.label() for target in spec.targets]
    counts = Counter(labels)
    return [f"{label} [{target.id}]" if counts[label] > 1 else label
            for label, target in zip(labels, spec.targets)]


def summary_label(spec) -> str:
    """The condition in the dock's words, without rewriting model names."""
    if getattr(spec, "compiled", None) is not None or \
            getattr(spec, "expression", "").strip():
        return str(spec.expression).strip() or tr("No condition")
    if not spec.targets:
        return tr("No element")
    labels = _target_labels(spec)
    names = ", ".join(labels[:3])
    if len(labels) > 3:
        names += f" +{len(labels) - 3}"
    states = display_states(spec.effective_states())
    state = " / ".join(state_label(spec.targets[0].kind, token)
                       for token in states)
    if len(states) > 1:
        state = tr("any of {states}").format(states=state)
    if spec.mode is BreakpointMode.ENTERS:
        return tr("{names} enters {state}").format(names=names, state=state)
    if spec.mode is BreakpointMode.ANY_ENTERS:
        return tr("Any of {names} enters {state}").format(
            names=names, state=state)
    if spec.mode is BreakpointMode.ANY_STATE:
        return tr("Any of {names} is in {state}").format(
            names=names, state=state)
    if spec.mode is BreakpointMode.ALL_STATE:
        return tr("All of {names} are in {state}").format(
            names=names, state=state)
    if len(spec.targets) > 1:
        return tr("Any of {names} changes state").format(names=names)
    return tr("{names} changes state").format(names=names)


def match_label(match, *, changed: bool, spec=None) -> str:
    """One element that actually matched, in the canvas's vocabulary."""
    kind = match.ref.kind
    now = state_label(kind, match.current or "")
    name = match.ref.label()
    if spec is not None and len(_target_labels(spec)) > 1:
        names = _target_labels(spec)
        for target, label in zip(spec.targets, names):
            if target.key == match.ref.key:
                name = label
                break
    if changed and match.previous not in (None, match.current):
        before = state_label(kind, match.previous)
        return tr("{name} changed from {before} to {after}").format(
            name=name, before=before, after=now)
    return tr("{name} is {state}").format(name=name, state=now)


def hit_label(hit, spec=None) -> str:
    """What actually matched, rather than the condition's first target."""
    if spec is not None and (getattr(spec, "compiled", None) is not None
                             or getattr(spec, "expression", "").strip()):
        return hit.summary or summary_label(spec)
    if not hit.matches:
        return hit.summary
    changed = spec is not None and spec.mode in (
        BreakpointMode.ENTERS, BreakpointMode.ANY_CHANGES,
        BreakpointMode.ANY_ENTERS)
    parts = [match_label(match, changed=changed, spec=spec)
             for match in hit.matches[:3]]
    if len(hit.matches) > 3:
        parts.append(f"+{len(hit.matches) - 3}")
    return ", ".join(parts)


def name_label(spec) -> str:
    """A custom name, or the condition itself when the name is automatic."""
    return spec.name.strip() or summary_label(spec)


def state_label(kind: ElementKind, token: str) -> str:
    if kind is ElementKind.BLOCK:
        labels = {
            "Running": tr("Running"),
            "Standby": tr("Standby"),
            "Idle": tr("Idle"),
            "Repairing": tr("Failed, in repair"),
            "Failed": tr("Failed (any failure)"),
            "RepHold": tr("Repair hold"),
            "PM": tr("Maintenance"),
            "PMhold": tr("Maintenance hold"),
            "Done": tr("Done"),
        }
    elif kind in (ElementKind.NODE, ElementKind.HIER):
        labels = {
            "AllUp": tr("Good"),
            "Down": tr("Bad"),
            "Degraded": tr("Degraded"),
            "NodeIdle": tr("Idle"),
            "NodePM": tr("Maintenance"),
            "NodeStandby": tr("Standby"),
        }
    elif kind is ElementKind.EVENT:
        labels = {
            "Armed": tr("Armed"),
            "Success": tr("Success"),
            "Failure": tr("Failure"),
        }
    else:
        labels = {
            "LinkUp": tr("Link up"),
            "LinkDown": tr("Link down"),
            "LinkIdle": tr("Idle"),
            "LinkStandby": tr("Standby"),
            "LinkPM": tr("Maintenance"),
            "LinkDone": tr("Done"),
        }
    return labels.get(token, token)


def display_states(states: tuple[str, ...]) -> tuple[str, ...]:
    """Drop explicit repair states already covered by the Failed shortcut."""
    if "Failed" in states:
        states = tuple(state for state in states
                       if state not in ("Repairing", "RepHold"))
    return states


def state_pairs(kind: ElementKind) -> list[tuple[str, str]]:
    from raptor.core.debug.refs import state_labels
    pairs = [(state_label(kind, token), token) for _label, token
             in state_labels(kind)]
    if kind is ElementKind.BLOCK:
        order = ("Running", "Standby", "Idle", "Repairing", "RepHold",
                 "PM", "PMhold", "Done", "Failed")
        by_token = {token: label for label, token in pairs}
        return [(by_token[token], token) for token in order
                if token in by_token]
    return pairs
