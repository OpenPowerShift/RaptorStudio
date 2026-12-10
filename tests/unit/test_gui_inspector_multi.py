"""#355: the Inspector edits fields shared by several selected blocks."""
from __future__ import annotations

import os

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication, QComboBox, QPushButton

from raptor.api.build import build_from_spec, series
from raptor.gui.ui.main_window import MainWindow


@pytest.fixture(scope="module")
def qapp():
    return QApplication.instance() or QApplication([])


@pytest.fixture
def win(qapp):
    w = MainWindow()
    w._load_into_app(build_from_spec(series(3)), "multi.rbds")
    yield w
    w._dirty = False
    w.close()


def _select_blocks(win):
    view = win._diagram_dock.view
    bids = sorted(view.blocks)
    for bid in bids:
        view._block_items[bid].setSelected(True)
    win._on_canvas_block_selected(bids[0], "")
    win._flush_canvas_block_selection()
    return bids


def test_multi_selection_shows_shared_fields_and_applies_once(win):
    bids = _select_blocks(win)
    insp = win._inspector
    assert insp.current_target() == ("multi", 0)
    assert "3 blocks selected" in insp._header.text()
    combos = insp._scroll_general.widget().findChildren(QComboBox)
    failure = combos[0]
    target = next(code for code in range(1, 20)
                  if code != win._diagram_dock.view.blocks[bids[0]].fail_distro)
    failure.setCurrentIndex(max(failure.findData(target), 0))
    apply = next(b for b in insp._scroll_general.widget().findChildren(
        QPushButton) if b.text().startswith("Apply to"))
    before = win._diagram_dock.view._stack.count()
    apply.click()
    QApplication.processEvents()
    assert {win._diagram_dock.view.blocks[b].fail_distro for b in bids} == {
        target}
    assert win._diagram_dock.view._stack.count() == before + 1


def test_changing_distribution_keeps_its_seeded_parameters(win):
    """A prefilled old-distribution parameter must not overwrite the
    parameters `change_block_dist` seeds for the new law."""
    bids = _select_blocks(win)
    view = win._diagram_dock.view
    for bid in bids:
        view.blocks[bid].fail_distro = 15
        view.blocks[bid].fail_values = [2.0, 100.0, 0.0]
    win._show_multi_inspector()
    from PySide6.QtWidgets import QComboBox, QPushButton
    failure = win._inspector._scroll_general.widget().findChildren(
        QComboBox)[0]
    failure.setCurrentIndex(max(failure.findData(4), 0))  # Exponential
    apply = next(b for b in win._inspector._scroll_general.widget()
                 .findChildren(QPushButton)
                 if b.text().startswith("Apply to"))
    apply.click()
    QApplication.processEvents()
    for bid in bids:
        block = view.blocks[bid]
        assert block.fail_distro == 4
        assert block.fail_values[:2] != [2.0, 100.0]


def test_a_parameter_only_edit_applies_to_every_block(win):
    """The seed-protection snapshot must be taken at build time, not at
    Apply time, or every parameter edit becomes a no-op."""
    bids = _select_blocks(win)
    view = win._diagram_dock.view
    from PySide6.QtWidgets import QLineEdit, QPushButton
    edits = win._inspector._scroll_general.widget().findChildren(QLineEdit)
    edits[0].setText("42.0")
    apply = next(b for b in win._inspector._scroll_general.widget()
                 .findChildren(QPushButton)
                 if b.text().startswith("Apply to"))
    apply.click()
    QApplication.processEvents()
    assert all(view.blocks[bid].fail_values[0] == 42.0 for bid in bids)


def test_mixed_values_show_an_empty_mixed_box(win):
    bids = _select_blocks(win)
    view = win._diagram_dock.view
    view.blocks[bids[1]].fail_values = [123.0, 0.0, 0.0]
    win._show_multi_inspector()
    from PySide6.QtWidgets import QLineEdit
    edits = [e for e in win._inspector._scroll_general.widget()
             .findChildren(QLineEdit) if e.placeholderText() == "Mixed"]
    assert edits, "a differing shared value must be marked Mixed"
    assert edits[0].text() == ""


def test_multi_edit_sparing_none_label_says_the_block_stays_failed(win):
    """The multi-block Sparing combo uses the same truthful label as the
    single-block Spares tab (see test_gui_block_properties)."""
    _select_blocks(win)
    combos = win._inspector._scroll_general.widget().findChildren(QComboBox)
    spare = next(c for c in combos if c.findData("NONE") >= 0
                 and c.findData("INFINITE") >= 0)
    assert spare.itemText(spare.findData("NONE")) == (
        "None — no spare (block stays failed)")
