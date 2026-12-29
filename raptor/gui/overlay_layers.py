"""The Results > Show on Canvas layers and what each one needs.

`layer_availability` is the single rule for "can this layer be shown with
the results on screen?". It reads exactly what each layer's painter reads
(see `MainWindow._on_*_overlay_toggled`), so the combo, the ribbon actions
and the tests all agree. No widgets here.
"""
from __future__ import annotations

from collections.abc import Iterable
from typing import Any, NamedTuple

from raptor.gui.i18n import tr


class Layer(NamedTuple):
    id: str
    label: str
    action_attr: str


#: Combo order. `id` is stable; `action_attr` is the MainWindow QAction.
LAYERS: tuple[Layer, ...] = (
    Layer("downtime", "Share of downtime", "_downtime_overlay_action"),
    Layer("lost_capacity", "Lost capacity", "_lost_capacity_overlay_action"),
    Layer("weak_link", "Weak link (own metric)", "_weak_color_action"),
    Layer("capacity", "Capacity", "_capacity_overlay_action"),
    Layer("cost", "Cost", "_cost_overlay_action"),
    Layer("spares", "Spares", "_spares_overlay_action"),
    Layer("importance", "Importance", "_importance_overlay_action"),
    Layer("advisor", "Advisor findings", "_advisor_overlay_action"),
)


def _has(report_data: Any, field: str) -> bool:
    """Whether the batch produced `field`, without loading every run's
    spooled detail for a `RunBatch` (a 20,000-run batch is ~16 GB as full
    rows; the fold already knows the answers)."""
    totals = getattr(report_data, "totals", None)
    if totals is not None and getattr(totals, "count", 0) == len(report_data):
        if field == "weak_stats":
            return bool(getattr(totals, "has_weak_stats",
                                getattr(totals, "has_weak", False)))
        if field == "capacity":
            return bool(getattr(totals, "has_capacity", False))
        if field == "cost":
            return bool(getattr(totals, "has_cost", False))
    if field == "weak_stats":
        return any(bool(getattr(d, "weak_stats", None))
                   for d in report_data or ())
    return any(getattr(d, field, None) is not None
               for d in report_data or ())



def _no_weak() -> str:
    return tr("No weak link data in these results: enable Weak Link in the "
              "Run panel's Results to calculate group and run again.")


def _no_cost() -> str:
    return tr("No costs in these results: switch on Cost Analysis and run "
              "again.")


def _no_importance() -> str:
    return tr("No importance measures in these results: switch on Run "
              "panel ▸ Results to calculate ▸ Importance measures and run "
              "again.")


def _no_capacity() -> str:
    return tr("No capacity data in these results: switch on Capacity "
              "analysis and run again.")


def _no_event_log() -> str:
    return tr("Needs the event log: tick Event log under Run panel "
              "▸ Recording and run again.")


def layer_availability(layer_id: str, report_data: Iterable[Any] | None, *,
                       has_event_log: bool = False,
                       has_importance: bool = False,
                       has_element_findings: bool = False) -> str | None:
    """None when the layer can be shown, else a short reason why not.

    `report_data` is the per-run report list of the results on screen
    (empty or None before any run). The keyword flags carry what does not
    live in it: the event log, the importance measures, and whether the
    Advisor has a finding that names an element.
    """
    if layer_id not in {layer.id for layer in LAYERS}:
        raise KeyError(layer_id)
    if layer_id == "advisor":
        return None if has_element_findings else tr(
            "The Advisor has no finding that names an element in this "
            "model.")
    if layer_id == "importance" and has_importance:
        return None     # the measures are all it reads, run rows or not
    if not report_data:
        return tr("Run the simulation first: this layer shows results.")
    # (satisfied, reason-function) pairs, checked in order
    needs = {
        "downtime": [(has_event_log, _no_event_log)],
        "lost_capacity": [(has_event_log, _no_event_log),
                          (_has(report_data, "capacity"), _no_capacity)],
        "weak_link": [(_has(report_data, "weak_stats"), _no_weak)],
        "spares": [(_has(report_data, "weak_stats"), _no_weak)],
        "capacity": [(_has(report_data, "capacity"), _no_capacity)],
        "cost": [(_has(report_data, "cost"), _no_cost)],
        "importance": [(has_importance, _no_importance)],
    }[layer_id]
    for ok, reason in needs:
        if not ok:
            return reason()
    return None


def short_reason(reason: str) -> str:
    """A few words for a greyed layer's own text, "Capacity (needs
    Capacity)", as the Run panel labels "Capacity plot (needs Capacity)".
    The full sentence stays the item's tooltip."""
    short = {
        _no_weak(): tr("needs Weak Link"),
        _no_cost(): tr("needs Cost"),
        _no_importance(): tr("needs Importance"),
        _no_capacity(): tr("needs Capacity"),
        _no_event_log(): tr("needs the event log"),
        tr("Run the simulation first: this layer shows results."):
            tr("run first"),
        tr("The Advisor has no finding that names an element in this "
           "model."): tr("no findings"),
    }
    return short.get(reason, "")


#: The overlay the Colour by / Green ≥ / Red < controls colour by. With
#: another overlay showing they do nothing on the canvas.
BAND_LAYER = "_weak_color_action"

