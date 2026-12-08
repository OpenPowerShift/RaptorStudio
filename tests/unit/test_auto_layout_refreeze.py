"""Auto Layout re-derives the canvas transform, from the MCP tool and the GUI.

User testing 2026-11-29, graphics finding 1: `build_model(auto_layout=False)`
then the MCP `auto_layout` tool drew a chain's blocks 5 units (40 px) apart
-- 68 px of overlap -- and ~740 px above the origin, while the GUI button and
`build_model(auto_layout=True)` were fine. The tool froze the transform of
the all-at-(0, 0) model before laying out and kept it. Both callers now go
through `view_transform.refreeze_after_layout`.
"""
from __future__ import annotations

import tempfile

import pytest

from raptor.core.fileio import view_transform

CHAIN = {
    "blocks": [{"name": "A"}, {"name": "B"}],
    "nodes": [{"name": "Start", "type": 1}, {"name": "Mid", "type": 2},
              {"name": "End", "type": 3}],
    "links": [{"from": "Start", "to": "A"}, {"from": "A", "to": "Mid"},
              {"from": "Mid", "to": "B"}, {"from": "B", "to": "End"}],
}


def _block_scene(rbd) -> list[tuple[float, float]]:
    vt = view_transform.ensure(rbd)
    return sorted(vt.to_scene(float(r["xPos"]), float(r["yPos"]))
                  for r in rbd.section("BLOCK_DATA").rows
                  if str(r.get("ID")) != "0")


def _assert_spaced(rbd) -> None:
    (ax, ay), (bx, by) = _block_scene(rbd)
    assert bx - ax >= view_transform.BLOCK_W + view_transform.MIN_ELEMENT_GAP
    # every element is laid out on one row; with the fixed 72 px/unit
    # transform a row at model y 92.5 is 540 px down from the fixed top
    assert ax >= 0 and bx >= 0
    assert 0 <= ay <= view_transform.FIXED_FLIP_BASE * view_transform.FIXED_SCALE
    assert 0 <= by <= view_transform.FIXED_FLIP_BASE * view_transform.FIXED_SCALE


@pytest.fixture
def ws_dir():
    from raptor.mcp.server import mcp
    with tempfile.TemporaryDirectory() as tmpdir:
        mcp._raptor_args = type("A", (), {"workspace": tmpdir})()
        mcp._raptor_ws = None
        yield tmpdir


def test_mcp_auto_layout_spaces_an_unlaid_model_like_build_model(ws_dir):
    from raptor.mcp import context
    from raptor.mcp.tools_model import auto_layout, build_model
    raw = build_model("raw", spec=CHAIN, auto_layout=False)
    mid = raw.structured_content["model_id"]
    res = auto_layout(mid)
    assert not res.is_error and res.structured_content["moved"]
    rbd = context.workspace().get(mid).rbd
    _assert_spaced(rbd)
    built = build_model("laid", spec=CHAIN, auto_layout=True)
    ref = context.workspace().get(built.structured_content["model_id"]).rbd
    got, want = _block_scene(rbd), _block_scene(ref)
    assert len(got) == len(want)
    for g, w in zip(got, want):     # approx() refuses nested sequences
        assert g == pytest.approx(w)


def test_gui_auto_layout_spaces_an_unlaid_model(qapp):
    from raptor.api.build import build_from_spec
    from raptor.gui.ui.diagram import DiagramView
    rbd = build_from_spec(dict(CHAIN, name="Raw"), auto_layout=False)
    view = DiagramView()
    view.load_rbd(rbd)
    view.auto_layout(direction="LR")
    _assert_spaced(rbd)


@pytest.fixture(scope="module")
def qapp():
    from PySide6.QtWidgets import QApplication
    return QApplication.instance() or QApplication([])
