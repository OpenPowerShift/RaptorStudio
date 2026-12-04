"""#258: the run-time estimate says WHY a model is slow, not just how long.

The pilot gives a number; these factors are a cheap model inspection and
stay available on a cached estimate.
"""
from __future__ import annotations

from pathlib import Path

from raptor.api.build import build_from_spec
from raptor.api.estimate import slow_run_factors
from raptor.core.fileio.rbd import load_rbd

REPO = Path(__file__).resolve().parents[2]
GOLDEN = REPO / "tests" / "golden"


def test_a_plain_series_model_has_no_slow_factors():
    rbd = build_from_spec({
        "nodes": [{"id": 1, "name": "S", "type": "start"},
                  {"id": 2, "name": "E", "type": "end"}],
        "blocks": [{"name": "A"}],
        "links": [{"from": "S", "to": "A"}, {"from": "A", "to": "E"}],
    })
    assert slow_run_factors(rbd) == []


def test_hierarchy_spares_and_capacity_are_named():
    rbd = load_rbd(str(GOLDEN / "HierarchyExample" / "input.rbd"))
    rbd.section("SYSTEM_DATA").rows[0]["capacityAnalysis"] = "1"
    factors = slow_run_factors(rbd)
    text = "\n".join(factors)
    assert "hierarchy level(s)" in text
    assert "finite or pooled spares" in text
    assert "Capacity analysis is on" in text


def test_event_log_estimates_do_not_share_the_plain_cache(tmp_path):
    from raptor.api.estimate import _cache_path
    from raptor.api.workspace import Workspace
    ws = Workspace(tmp_path)
    plain = _cache_path(ws, "hash", 100)
    logged = _cache_path(ws, "hash", 100, collect_events=True)
    assert plain != logged


def test_importance_and_event_log_are_named():
    rbd = build_from_spec({
        "nodes": [{"id": 1, "name": "S", "type": "start"},
                  {"id": 2, "name": "E", "type": "end"}],
        "blocks": [{"name": "A"}],
        "links": [{"from": "S", "to": "A"}, {"from": "A", "to": "E"}],
    })
    factors = slow_run_factors(
        rbd, collect_events=True, importance_mode="both",
        importance_blocks=1)
    text = "\n".join(factors)
    assert "The event log is collected" in text
    assert "Importance measures (both)" in text
