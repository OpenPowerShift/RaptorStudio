"""Completion rows draw their swatch once and fit their text; the Watch
panel says N/A, not a dash, and centres its values."""
from __future__ import annotations

import pytest
from PySide6.QtCore import Qt
from PySide6.QtGui import QColor
from PySide6.QtWidgets import QApplication

from raptor.core.debug.refs import ElementKind, state_labels
from raptor.gui.ui.expr_editor import (
    Suggestion, _SuggestionDelegate, _SuggestionPopup, state_help,
)

pytestmark = pytest.mark.gui


@pytest.fixture
def qapp():
    return QApplication.instance() or QApplication([])


def _state_rows():
    out = []
    for label, token in state_labels(ElementKind("block")):
        display = (label if (label == token or "(" in label)
                   else f"{label} ({token})")
        out.append(Suggestion(
            label=display, insert=token,
            detail=state_help("block", token) or token,
            swatch_family="block", swatch_token=token))
    return out


def _lines(doc) -> int:
    doc.size()
    total, block = 0, doc.begin()
    while block.isValid():
        total += block.layout().lineCount()
        block = block.next()
    return total


def test_the_failed_row_draws_one_swatch_and_room_for_its_lines(qapp):
    popup = _SuggestionPopup()
    popup.set_suggestions(_state_rows())
    popup.resize(520, 260)
    popup.show()
    popup.fit_height()
    qapp.processEvents()
    row = popup.list.count() - 1
    item = popup.list.item(row)
    assert "Failed" in item.data(Qt.ItemDataRole.UserRole).label
    rect = popup.list.visualItemRect(item)
    image = popup.list.viewport().grab(rect).toImage()
    background = image.pixelColor(image.width() - 2, rect.height() // 2)
    # The swatch column: one painted run from the top, not a second copy
    # (the style used to draw the icon again, centred in the row).
    x = _SuggestionDelegate._PAD_LEFT + _SuggestionDelegate._ICON // 2
    runs, inside = 0, False
    for y in range(image.height()):
        painted = image.pixelColor(x, y) != background
        if painted and not inside:
            runs += 1
        inside = painted
    assert runs == 1, f"{runs} swatches drawn"
    # The row is as tall as the lines the paint lays out.
    delegate = popup.list.itemDelegate()
    sug = item.data(Qt.ItemDataRole.UserRole)
    width = delegate._text_width(_option(popup.list, rect),
                                 popup.list.model().index(row, 0))
    detail, lines = delegate._fitted(sug, width)
    doc = delegate._row_doc(sug, "#000", "#666", detail, width)
    assert _lines(doc) == lines


def _option(view, rect):
    from PySide6.QtWidgets import QStyleOptionViewItem
    opt = QStyleOptionViewItem()
    opt.rect = rect
    opt.widget = view
    return opt


def test_a_long_description_ends_in_an_ellipsis_within_two_lines(qapp):
    delegate = _SuggestionDelegate()
    sug = Suggestion(label="entered", insert="entered(",
                     detail="entered(ref, state) — true when the element "
                            "moves into the given state, at that instant "
                            "and not before or after it")
    detail, lines = delegate._fitted(sug, 300)
    assert detail.endswith("…") and lines == 2
    assert _lines(delegate._row_doc(sug, "#000", "#666", detail, 300)) == 2


def test_watch_shows_n_a_until_paused_and_centres_values(qapp):
    from raptor.gui.ui.breakpoints_panel import (
        WATCH_NOT_AVAILABLE, BreakpointsPanel,
    )
    panel = BreakpointsPanel()
    panel._watch = ["time", "x", 'block("Nope").state']
    panel.update_watch_values([
        ("time", WATCH_NOT_AVAILABLE, True),
        ("x", "False", True),
        ('block("Nope").state', "⚠ unknown block", False)])
    tree = panel.watch_tree
    na, value, bad = (tree.topLevelItem(i) for i in range(3))
    assert na.text(1) == "N/A" and "—" not in na.text(1)
    assert "pauses" in na.toolTip(1)
    assert value.textAlignment(1) == Qt.AlignmentFlag.AlignCenter
    assert bad.textAlignment(1) & Qt.AlignmentFlag.AlignLeft
    assert QColor(bad.foreground(1).color()).isValid()


def test_a_watch_with_no_values_yet_shows_n_a(qapp):
    from raptor.gui.ui.breakpoints_panel import BreakpointsPanel
    panel = BreakpointsPanel()
    panel._watch = ["time"]
    panel.update_watch_values([])
    assert panel.watch_tree.topLevelItem(0).text(1) == "N/A"
