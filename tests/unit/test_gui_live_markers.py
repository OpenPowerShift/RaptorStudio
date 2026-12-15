"""Linked / Cut / stress live markers do not cover block text."""
from __future__ import annotations

import pytest
from PySide6.QtCore import Qt
from PySide6.QtGui import QColor, QImage, QPainter
from PySide6.QtWidgets import QApplication, QStyleOptionGraphicsItem

from raptor.core.fileio.rbd import load_rbd
from raptor.core.model import BlockStatus, ActiveStatus
from raptor.gui.ui.diagram_items import (
    _BlockItem, _EventItem, _HierItem, _LinkItem,
)
from raptor.gui.ui import diagram_link_items

pytestmark = pytest.mark.gui

PHASING1 = "tests/golden/Phasing1/input.rbd"


@pytest.fixture(scope="module")
def qapp():
    return QApplication.instance() or QApplication([])


def _render(item, w=260, h=220, ox=70, oy=70):
    img = QImage(w, h, QImage.Format.Format_ARGB32)
    img.fill(QColor("white"))
    painter = QPainter(img)
    painter.translate(ox, oy)
    item.paint(painter, QStyleOptionGraphicsItem(), None)
    painter.end()
    return img


def _pixels_equal(a, b, x0, x1, y0, y1, ox, oy):
    return all(a.pixel(x + ox, y + oy) == b.pixel(x + ox, y + oy)
               for x in range(x0, x1 + 1)
               for y in range(y0, y1 + 1))


def test_linked_block_uses_an_outer_frame_not_an_inner_square(qapp):
    block = _BlockItem(1, "A", 0, 0)
    plain = _render(block)
    block.set_link_cut("linked")
    linked = _render(block)
    # The old 12x12 square sat at (left+4, 4): these pixels stay untouched.
    assert _pixels_equal(plain, linked, 4, 16, 4, 16, 70, 70)
    # The frame is drawn outside the block body in the Linked colour.
    assert QColor(linked.pixel(70 - 4, 70 + 23)).name() == "#00897b"
    tip = block.toolTip()
    assert "outer frame" in tip and "square" not in tip
    assert block._link_cut == "linked"


def test_cut_block_has_no_square_and_a_cut_marks_its_links(qapp, monkeypatch):
    block = _BlockItem(1, "A", 0, 0)
    plain = _render(block)
    block.set_link_cut("cut")
    cut = _render(block)
    assert _pixels_equal(plain, cut, 0, 108, 0, 46, 70, 70)
    tip = block.toolTip()
    assert "X marks on its links" in tip and "square" not in tip

    # A link touching the cut block draws the X near that boundary.
    src = _BlockItem(2, "S", 0, 0)
    dst = _BlockItem(3, "D", 0, 0)
    dst.set_link_cut("cut")
    link = _LinkItem(src, dst)
    # Use the real route geometry from a small scene.
    from PySide6.QtWidgets import QGraphicsScene
    scene = QGraphicsScene()
    src.setPos(-250, 0)
    dst.setPos(0, 0)
    scene.addItem(src)
    scene.addItem(dst)
    scene.addItem(link)
    link._update_route()
    seen = []
    real = diagram_link_items._draw_cut_x

    def record(painter, centre, size=5.0):
        seen.append((centre.x(), centre.y()))
        real(painter, centre, size)

    monkeypatch.setattr(diagram_link_items, "_draw_cut_x", record)
    _render(link, w=500, h=300, ox=300, oy=150)
    assert len(seen) == 1
    assert seen[0][0] > src.scenePos().x()


def test_event_linked_frame_and_cut_leave_the_event_face_clear(qapp):
    event = _EventItem(1, "E", 0, 0)
    plain = _render(event)
    event.set_link_cut("linked")
    linked = _render(event)
    # The old centre diamond is gone; the outer frame sits outside.
    assert _pixels_equal(plain, linked, -4, 4, -4, 4, 110, 110)
    assert "outer frame" in event.toolTip()
    assert event.boundingRect().width() > event.polygon().boundingRect().width()
    event.set_link_cut("cut")
    cut = _render(event)
    assert _pixels_equal(plain, cut, -4, 4, -4, 4, 110, 110)
    assert "X marks on its links" in event.toolTip()
    assert "diamond" not in event.toolTip()


def test_hierarchy_linked_marker_is_an_outer_ring(qapp):
    item = _HierItem(1, "H", 0, 0)
    plain_bounds = item.boundingRect()
    item.set_link_cut("linked")
    assert item.boundingRect().width() > plain_bounds.width()
    assert "outer frame" in item.toolTip()
    rendered = _render(item, w=260, h=180, ox=130, oy=90)
    # Ring outside the oval in the Linked colour.
    assert QColor(rendered.pixel(130, 90 - item.H // 2 - 5)).name() == "#00897b"
    item.set_link_cut("cut")
    assert "X marks on its links" in item.toolTip()
    assert "diamond" not in item.toolTip()


def test_stress_markers_are_outside_the_block_and_clear_with_live_view(qapp):
    from raptor.gui.ui.diagram import DiagramView
    view = DiagramView()
    view.load_rbd(load_rbd(PHASING1))
    phased = next(bid for bid, b in view.blocks.items() if b.uses_phasing)
    for b in view.blocks.values():
        b.op_status = BlockStatus.RUNNING
    view.blocks[phased].run_state.phase_stress = 0.5
    view.update_live_states(view.blocks)
    item = view._block_items[phased]
    assert item._stress_marker == "under"
    assert "Under-stress" in item.toolTip()
    assert "lower-edge" in item.toolTip()
    plain = _render(_BlockItem(99, "A", 0, 0))
    marker = _render(item)
    # Top/bottom outside marker pixels are drawn; the centre stays the fill.
    assert marker.pixel(70 + int(item.rect().width() / 2),
                        70 + int(item.rect().height()) + 6) != \
        plain.pixel(70 + int(item.rect().width() / 2),
                    70 + int(item.rect().height()) + 6)
    view.blocks[phased].run_state.phase_stress = 2.0
    view.update_live_states(view.blocks)
    assert item._stress_marker == "over"
    assert "Over-stress" in item.toolTip()
    assert "upper-edge" in item.toolTip()
    view.clear_live_states()
    assert item._stress_marker is None


def test_legend_explains_linked_and_cut_markers(qapp):
    from raptor.gui.ui.state_legend import legend_entries, StateLegend
    entries = legend_entries()
    keys = {k: c for k, _l, c in entries}
    assert keys["Linked"] == "#00897B"
    assert keys["Cut"] == "#C62828"
    assert all(lbl for _k, lbl, _c in entries)
    from raptor.gui.ui.diagram import DiagramView
    legend = StateLegend(DiagramView())
    legend.entries = entries
    legend.resize(900, 40)
    assert not legend.grab().isNull()
