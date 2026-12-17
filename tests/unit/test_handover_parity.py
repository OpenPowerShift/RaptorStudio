"""Band hand-over routing: one geometric rule, same result from MCP and GUI."""
from __future__ import annotations

import tempfile
from itertools import pairwise

import pytest

from raptor.core.fileio.band_handover import (
    handover_points, handover_polyline, handover_sides, side_beside)


def _spec(n=14):
    seq = ["Start"] + [f"B{i}" for i in range(n)] + ["End"]
    return {
        "name": "chain",
        "blocks": [{"name": f"B{i}"} for i in range(n)],
        "nodes": [{"id": 1, "name": "Start", "type": "start"},
                  {"id": 2, "name": "End", "type": "end"}],
        "links": [{"from": a, "to": b} for a, b in pairwise(seq)],
        "system": {"term_condition": 100, "num_runs": 1},
    }


def _call(result):
    assert not result.is_error, result.content
    return result.structured_content


@pytest.fixture
def model_id():
    from raptor.mcp.server import mcp
    with tempfile.TemporaryDirectory() as tmpdir:
        mcp._raptor_args = type("A", (), {"workspace": tmpdir})()
        mcp._raptor_ws = None
        from raptor.mcp.tools_model import build_model
        yield _call(build_model("chain", _spec(), auto_layout=False))["model_id"]


def _rbd(model_id):
    from raptor.mcp import context
    return context.workspace().get(model_id).rbd


def test_points_sit_outside_the_exit_and_entry_sides():
    src = (500.0, 0.0, 54.0, 23.0)
    dst = (0.0, 120.0, 54.0, 23.0)
    first, second = handover_points(src, dst, "LR")
    assert first[1] > 0.0 + 23.0 and second[1] < 120.0 - 23.0
    assert first[0] == 500.0 and second[0] == 0.0
    route = handover_polyline(src, dst, "LR")
    assert route is not None and len(route) == 5
    assert (route[0][0], route[0][1]) == (500.0, 23.0)
    assert (route[-1][0], route[-1][1]) == (0.0, 97.0)
    assert handover_points((0.0, 0.0, 54.0, 23.0), (200.0, 0.0, 54.0, 23.0),
                           "LR") is None
    assert handover_sides((0.0, 0.0), (200.0, 0.0), "auto") is None
    assert side_beside((0.0, 0.0, 54.0, 23.0), (0.0, 40.0)) == "bottom"


def test_mcp_wrapped_layout_stores_no_handover_points(model_id):
    from raptor.mcp.tools_model import auto_layout
    out = _call(auto_layout(model_id, max_columns=5))
    assert out["routing_points_removed"] == 0
    assert "handover_points" not in out
    assert _rbd(model_id).link_grips == []
    assert _rbd(model_id).flow_directions.get("0") == "LR"


def test_mcp_layout_clears_user_points_and_never_creates_handover_points(
        model_id):
    from raptor.mcp.tools_model import auto_layout
    _call(auto_layout(model_id, max_columns=5))
    rbd = _rbd(model_id)
    rbd.link_grips.append({"kind": "route_grip", "id": 999, "parent": 0,
                           "link": 1, "x": 1.0, "y": 1.0, "active": True})
    out = _call(auto_layout(model_id, max_columns=5))
    assert out["routing_points_removed"] == 1
    assert _rbd(model_id).link_grips == []
    out = _call(auto_layout(model_id))             # snake: no hand-overs
    assert out["routing_points_removed"] == 0
    assert _rbd(model_id).link_grips == []


def test_mcp_and_gui_use_the_same_geometric_handover_rule(model_id):
    pytest.importorskip("PySide6")
    from PySide6.QtWidgets import QApplication
    from raptor.api.build import build_from_spec
    from raptor.core.fileio.band_handover import handover_sides
    from raptor.gui.ui.diagram import DiagramView
    from raptor.mcp.tools_model import auto_layout
    _call(auto_layout(model_id, max_columns=5))
    rbd = _rbd(model_id)
    assert rbd.link_grips == []
    QApplication.instance() or QApplication([])
    view = DiagramView()
    view.load_rbd(build_from_spec(_spec(), auto_layout=False))
    view.auto_layout(direction="LR", max_columns=5)
    assert view._rbd_ref.link_grips == []
    from raptor.gui.ui.diagram_item_core import _BlockItem
    mig = [l for l in view._links
           if isinstance(l._from, _BlockItem)
           and isinstance(l._to, _BlockItem)
           and handover_sides((l._from.scenePos().x(), l._from.scenePos().y()),
                              (l._to.scenePos().x(), l._to.scenePos().y()),
                              "LR") is not None]
    assert mig, "wrapped GUI layout draws a hand-over geometrically"


def test_svg_draws_geometric_band_handovers_without_stored_points(model_id):
    from raptor.mcp.tools_model import auto_layout
    from raptor.render.svg import render_svg
    _call(auto_layout(model_id, max_columns=5))
    rbd = _rbd(model_id)
    assert rbd.link_grips == []
    svg, _meta = render_svg(rbd, routing="straight")
    assert svg.count("<polyline") >= 1
    assert "points=" in svg
