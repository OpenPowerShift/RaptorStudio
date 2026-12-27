"""Live-view parity with Raptor 7's own drawing code.

Pins the three things the BESS model exposed: the DSI is Raptor's two
stacked triangles (not a dot), Degraded is Yellow (not the over-stress
green), and a frame no longer rescans every LINK_DATA row once per
hierarchy. The flow label follows `RBDNodeObj.ShowFlow`'s K/M/G
thresholds, and `_live_state_signature` is what lets the GUI skip the
identical t=0 kickoff frames.
"""
from __future__ import annotations

from types import SimpleNamespace

import pytest
from PySide6.QtCore import QPointF
from PySide6.QtWidgets import (
    QApplication, QGraphicsEllipseItem, QGraphicsPathItem,
)

from PySide6.QtGui import QColor

from raptor.core.fileio.rbd import load_rbd
from raptor.core.model import LinkStatus, NodeStatus
from raptor.gui.ui.diagram import DiagramView
from raptor.gui.resources.design_tokens import (
    APPENDIX_D_STATE_COLOURS, COLOUR,
)
from raptor.gui.ui.diagram_live import _flow_label
from raptor.gui.ui.window_support import _live_state_signature

MODEL = "tests/golden/HierarchyExample/input.rbd"


@pytest.fixture(scope="module")
def qapp():
    return QApplication.instance() or QApplication([])


def test_flow_label_matches_showflow_thresholds():
    # RBDNodeObj.ShowFlow, Raptor 7.
    assert _flow_label(0) == "0"
    assert _flow_label(9999) == "9999"
    assert _flow_label(10000) == "10K"
    assert _flow_label(26880) == "27K"
    assert _flow_label(999499) == "999K"
    assert _flow_label(1234567) == "1.2M"
    assert _flow_label(9950000) == "10M"
    # The source's 1.0B-9.9B branch still appends "M".
    assert _flow_label(999500000) == "1.0M"
    assert _flow_label(9000000000) == "9.0M"
    assert _flow_label(100000000000) == "100000000000"


def test_dsi_is_raptors_two_triangles_not_a_dot(qapp):
    v = DiagramView()
    v.load_rbd(load_rbd(MODEL))
    item = next(iter(v._hier_items.values()))
    item.set_dsi({"state": "Degraded", "nodes": 0, "down": 0,
                  "degraded": 0})
    assert isinstance(item._dsi_dot, QGraphicsPathItem)
    assert not isinstance(item._dsi_dot, QGraphicsEllipseItem)
    # HierMid is two separate closed triangles, centred on the oval.
    assert len(item._dsi_dot.path().toSubpathPolygons()) == 2
    assert item._dsi_dot.pos() == QPointF(0, -1)
    # `WHEN Degraded: SetColor(Yellow)` -- not the over-stress green.
    assert item._dsi_dot.brush().color().name() == "#ffff00"
    assert "Descendant Status Indicator (DSI)" in item._dsi_dot.toolTip()


def test_hierarchy_name_is_inside_at_rest_and_below_while_simulating(qapp):
    """At rest the name is in the oval. A simulation view owns the body's
    centre (DSI triangles) and colour, so the name drops under the oval
    and never overlaps the triangles."""
    v = DiagramView()
    v.load_rbd(load_rbd(MODEL))
    item = next(iter(v._hier_items.values()))
    assert item._label.pos().y() < item.H / 2 - item._label.boundingRect().height()
    assert item._label.pos().y() < 0
    item.set_dsi({"state": "Degraded", "nodes": 0, "down": 0,
                  "degraded": 0})
    assert item._label.pos().y() >= item.H / 2
    assert not item._label.sceneBoundingRect().intersects(
        item._dsi_dot.sceneBoundingRect())
    item.set_anal_label("0.980")
    assert item._anal_label.pos().y() > (
        item._label.pos().y() + item._label.boundingRect().height())
    item.set_dsi(None)
    assert item._label.pos().y() < 0
    assert item._anal_label.pos().y() >= item.H / 2
    # a live state fill (Animate / Step / Failure Effects) does the same
    item.set_live_fill("#00aa00")
    assert item._label.pos().y() >= item.H / 2
    item.retheme(COLOUR)
    assert item._label.pos().y() < 0


def test_boundary_link_map_is_cached_and_invalidated(qapp):
    v = DiagramView()
    v.load_rbd(load_rbd(MODEL))
    first = v._hier_boundary_links()
    assert first, "HierarchyExample must have hierarchy boundary links"
    assert v._hier_boundary_links() is first, \
        "every frame must reuse the map, not rescan LINK_DATA"
    v._invalidate_live_caches()
    assert v._hier_boundary_links() is not first


def _home_view(qapp):
    """HierarchyExample on its home level, every engine link up."""
    v = DiagramView()
    v.load_rbd(load_rbd(MODEL))
    for link in v.links:
        link.status = LinkStatus.UP
    return v


def _boundary_item(view, hier_id):
    nums = set(view._hier_boundary_link_nums(hier_id))
    return next(it for it in view._links if it._link_num in nums)


def test_a_degraded_hierarchy_keeps_its_output_link_up(qapp):
    """Raptor's `ChangeNodeState` delta ladder treats AllUp and Degraded
    alike, so a yellow (Degraded) hierarchy has not failed its output path:
    the boundary line stays the resting colour, not Idle's sienna. The old
    sienna override is what made a brown line show an "Up" tooltip."""
    v = _home_view(qapp)
    v.hiers[23].status = NodeStatus.DEGRADED
    v.update_live_states(v.blocks)
    item = _boundary_item(v, 23)
    assert item.pen().color().name() == QColor(COLOUR["muted"]).name()
    assert "Up —" in item.toolTip()
    assert "sienna" not in item.toolTip()


def test_a_failed_hierarchy_turns_its_boundary_link_red(qapp):
    v = _home_view(qapp)
    v.hiers[23].status = NodeStatus.DOWN
    v.update_live_states(v.blocks)
    item = _boundary_item(v, 23)
    assert item.pen().color().name() == \
        QColor(APPENDIX_D_STATE_COLOURS["repairing"]).name()
    assert "failed" in item.toolTip() and "red" in item.toolTip()


def test_a_live_hierarchy_tooltip_keeps_its_body_state(qapp):
    """The oval's colour is its OWN state; the DSI text describes what is
    inside. Replacing one with the other made a yellow oval say "everything
    is up, none is degraded"."""
    v = _home_view(qapp)
    hier = v.hiers[23]
    hier.status = NodeStatus.DEGRADED
    hier.dsi_state = NodeStatus.ALL_UP
    v.update_live_states(v.blocks)
    item = v._hier_items[23]
    assert item.brush().color().name() == \
        QColor(APPENDIX_D_STATE_COLOURS["degraded"]).name()
    tip = item.toolTip()
    assert "Degraded" in tip
    assert "Descendant Status Indicator" in tip
    assert "none of them is degraded" in tip   # the DSI detail survives
    assert item._label.toolTip() == tip
    assert "Descendant Status Indicator" in item._dsi_dot.toolTip()
    assert "Degraded" not in item._dsi_dot.toolTip()


def test_fev_recolours_only_the_failed_paths_not_every_link_at_a_node(qapp):
    """Raptor's `ChangeLinkStatus` colours a link by ITS path status. A
    failed path turns red; the still-up inputs to the same (now degraded)
    node stay black. This is the rule to check before expecting every line
    touching a red node to be red."""
    from raptor.core.engine.fev import FevSession
    rbd = load_rbd(MODEL)
    session = FevSession(rbd)
    v = DiagramView()
    v.load_rbd(rbd)
    v.set_fev_view_open(True)
    session.click_block(1)                     # SolarP_500W fails
    v.update_live_states(session.model.blocks_by_id, model=session.model)
    by_num = {it._link_num: it for it in v._links}
    red = QColor(APPENDIX_D_STATE_COLOURS["repairing"]).name()
    muted = QColor(COLOUR["muted"]).name()
    assert by_num[22].pen().color().name() == red      # 500path -> Power
    assert by_num[23].pen().color().name() == muted    # 650path -> Power
    assert by_num[24].pen().color().name() == muted    # 900path -> Power


def test_the_flow_layer_keeps_a_links_live_colour_and_stack(qapp):
    """#585: a paused Failure Effects View paints once, so putting the flow
    layer's widths on (or off) must not wipe its state colours."""
    from raptor.gui.ui.diagram_link_items import _LIVE_LINK_Z
    view = DiagramView()
    view.load_rbd(load_rbd(MODEL))
    link = view._links[0]
    red = QColor(APPENDIX_D_STATE_COLOURS["repairing"]).name()
    link.set_live_fill(red)
    for width, shown in ((7.0, 7.0), (None, 2.5)):
        link.set_flow_width(width, "flow")
        assert link.pen().color().name() == red
        assert link.pen().widthF() == shown
        assert link.zValue() == _LIVE_LINK_Z[red]
    link.set_flow_width(6.0)
    link.set_live_fill(QColor(APPENDIX_D_STATE_COLOURS["idle"]).name())
    assert link.pen().widthF() == 6.0
    view.retheme()                      # leaving the live view clears it
    assert link.pen().color().name() == QColor(COLOUR["muted"]).name()


def test_every_live_link_state_colour_has_a_paint_stack():
    """A future link state colour must get an entry in `_LIVE_LINK_Z`, or
    a Down link could be hidden by it again. Up is the resting -1."""
    from raptor.gui.ui.diagram_link_items import _LIVE_LINK_Z
    from raptor.gui.ui.diagram_live import LiveOverlayMixin
    colours = {QColor(c).name()
               for c in LiveOverlayMixin._LINK_STATE_COLOURS.values()}
    assert colours <= set(_LIVE_LINK_Z)
    order = [_LIVE_LINK_Z[QColor(APPENDIX_D_STATE_COLOURS[name]).name()]
             for name in ("repairing", "maintenance", "idle", "warm_standby")]
    assert order == sorted(order, reverse=True) and order[-1] > -1
    assert QColor(COLOUR["muted"]).name() not in _LIVE_LINK_Z


def test_a_down_link_is_not_hidden_by_up_links_on_the_same_fan_lane(qapp):
    """The red path must be the visible one where parallel links share a
    lane. `fan_hint` sends every input to a node along one lane and one
    final segment; all links used to sit at z=-1, so Qt's insertion order
    painted a later Up link over an earlier Down link. The red path then
    appeared to stop at the lane instead of reaching the node. Raptor 7's
    state is unchanged; this is paint order only."""
    from raptor.core.engine.fev import FevSession
    from raptor.gui.ui import diagram_link_items as di
    from raptor.gui.ui.diagram_link_items import _LinkItem, link_routing

    before = link_routing()
    di.set_link_routing("orthogonal")
    try:
        rbd = load_rbd(MODEL)
        session = FevSession(rbd)
        v = DiagramView()
        v.load_rbd(rbd)
        v.set_fev_view_open(True)
        session.click_block(1)                     # SolarP_500W fails
        v.update_live_states(session.model.blocks_by_id, model=session.model)
        by_num = {it._link_num: it for it in v._links}
        down, up = by_num[22], by_num[23]
        assert down.pen().color().name() == \
            QColor(APPENDIX_D_STATE_COLOURS["repairing"]).name()
        assert up.pen().color().name() == QColor(COLOUR["muted"]).name()

        # The last segment of the down link is the shared approach into
        # Power; the up link covers the same segment.
        path = down.path()
        end = path.elementAt(path.elementCount() - 1)
        previous = path.elementAt(path.elementCount() - 2)
        shared = QPointF((end.x + previous.x) / 2,
                         (end.y + previous.y) / 2)
        assert up.shape().contains(shared), \
            "the fixture must share the final approach"
        top = [it for it in v._scene.items(shared) if isinstance(it, _LinkItem)]
        assert top and top[0] is down

        # Selection still wins, and releasing it restores the state stack.
        down.setSelected(True)
        assert down.zValue() == 5
        down.setSelected(False)
        assert down.zValue() > up.zValue()

        v.clear_live_states()
        assert down.zValue() == -1
    finally:
        di.set_link_routing(before)


def _sig(block_status="Running", node_status=NodeStatus.ALL_UP,
         flow=0):
    block = SimpleNamespace(
        op_status=block_status, active_status="Active",
        uses_phasing=False,
        run_state=SimpleNamespace(fev_induced_by_dependency=False, phase_stress=1.0))
    model = SimpleNamespace(
        nodes_by_id={1: SimpleNamespace(status=node_status)},
        hiers_by_id={1: SimpleNamespace(
            status=NodeStatus.ALL_UP, dsi_state=NodeStatus.ALL_UP,
            num_currently_failed=0, dsi_yellows=0)},
        events_by_id={})
    state = SimpleNamespace(color="Green", current_phase=0)
    return _live_state_signature([block], ({1: flow}, {1: flow}),
                                 model, state)


def test_live_signal_ignores_identical_frames_and_sees_changes():
    a = _sig()
    assert a == _sig(), "the t=0 kickoff burst paints the same picture"
    assert a != _sig(block_status="Repairing")
    assert a != _sig(node_status=NodeStatus.DEGRADED)
    assert a != _sig(flow=26880)
