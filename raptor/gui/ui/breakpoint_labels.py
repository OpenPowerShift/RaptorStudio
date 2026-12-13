"""Translated labels for the breakpoint editor and list.

The core debugger keeps canonical state tokens (``RepHold``, ``AllUp``)
and mode names; the GUI shows the same vocabulary as the state legend so a
breakpoint reads like the canvas it watches.
"""
from __future__ import annotations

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


def summary_label(spec) -> str:
    """The condition in the dock's words, without rewriting model names."""
    if not spec.targets:
        return tr("No element")
    names = ", ".join(target.label() for target in spec.targets[:3])
    if len(spec.targets) > 3:
        names += f" +{len(spec.targets) - 3}"
    state = state_label(spec.targets[0].kind, spec.state)
    if spec.mode is BreakpointMode.ENTERS:
        return tr("{names} enters {state}").format(names=names, state=state)
    if spec.mode is BreakpointMode.ANY_ENTERS:
        return tr("Any of {names} enters {state}").format(
            names=names, state=state)
    if spec.mode is BreakpointMode.ANY_STATE:
        return tr("Any of {names} is {state}").format(
            names=names, state=state)
    if spec.mode is BreakpointMode.ALL_STATE:
        return tr("All of {names} are {state}").format(
            names=names, state=state)
    return tr("{names} changes state").format(names=names)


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


def state_pairs(kind: ElementKind) -> list[tuple[str, str]]:
    from raptor.core.debug.refs import state_labels
    return [(state_label(kind, token), token) for _label, token
            in state_labels(kind)]
