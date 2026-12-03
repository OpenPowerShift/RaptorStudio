"""One "Show on canvas" control drives the overlay actions (7.6.1)."""
from __future__ import annotations

import os

import pytest

pytest.importorskip("PySide6")
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication

from pathlib import Path

from raptor.core.fileio.rbd import load_rbd
from raptor.gui.ui.main_window import MainWindow

GOLD = Path(__file__).resolve().parents[1] / "golden"


@pytest.fixture(scope="module")
def qapp():
    return QApplication.instance() or QApplication([])


def test_one_combo_lists_every_overlay_and_none(qapp):
    win = MainWindow()
    combo = win._overlay_combo
    assert combo.count() == 9
    assert combo.itemText(0) == "No canvas overlay"
    labels = {"Share of downtime", "Lost capacity",
              "Weak link (own metric)", "Capacity", "Cost", "Spares",
              "Importance", "Advisor findings"}
    assert {label for label, _attr in win._overlay_entries[1:]} == labels
    # With nothing run, each greyed row says why in its own text (G42).
    texts = {combo.itemText(i) for i in range(1, combo.count())}
    assert "Cost (run first)" in texts
    assert "Advisor findings (no findings)" in texts


def test_choosing_an_overlay_checks_only_that_action(qapp):
    win = MainWindow()
    win._load_into_app(load_rbd(str(GOLD / "TwoBlockRedundancy/input.rbd")),
                       "x")
    win._run_count_spin.setValue(1)
    win._run_simulation()
    qapp.processEvents()
    combo = win._overlay_combo
    win._weak_color_action.setEnabled(True)
    win._weak_color_action.setChecked(True)
    assert combo.currentText() == "Weak link (own metric)"
    combo.setCurrentIndex(0)
    assert not win._weak_color_action.isChecked()


def test_show_and_colour_by_are_two_labelled_controls_in_one_group(qapp):
    """G42: the overlay picker is split into "Show" (which result) and
    "Colour by" (the metric the Weak link overlay colours by), side by side
    in Show on Canvas; the Bands group keeps only the thresholds."""
    from PySide6.QtWidgets import QLabel
    win = MainWindow()
    show, colour_by = win._overlay_combo, win._weak_type_combo
    assert show.accessibleName() == "Show"
    assert colour_by.accessibleName() == "Colour by"
    assert [colour_by.itemData(i) for i in range(colour_by.count())] == [
        "Availability", "Dependability", "Reliability"]

    def label_of(widget):
        box = widget.parentWidget()
        return [lab.text() for lab in box.findChildren(QLabel)]
    assert label_of(show) == ["Show"] and label_of(colour_by) == ["Colour by"]
    # same ribbon group: the two boxes share a parent
    assert show.parentWidget().parentWidget() is colour_by.parentWidget().parentWidget()
    assert win._gy_spin.parentWidget().parentWidget() is not \
        colour_by.parentWidget().parentWidget()
    assert "Metric" not in label_of(win._gy_spin)


def test_colour_by_still_writes_the_models_metric(qapp):
    """The setting it carries is the model's NodeAnalType, as the Metric
    box's was: choosing Reliability is saved on the model and comes back
    on reload."""
    win = MainWindow()
    win._load_into_app(load_rbd(str(GOLD / "TwoBlockRedundancy/input.rbd")), "x")
    combo = win._weak_type_combo
    combo.setCurrentIndex(combo.findData("Reliability"))
    from raptor.core.fileio.typed import system_config_from_row
    cfg = system_config_from_row(win._rbd.sections["SYSTEM_DATA"].rows[0])
    assert cfg.node_anal_type == "Reliability"
    combo.setCurrentIndex(combo.findData("Availability"))
    win._sync_analysis_checkboxes()
    assert combo.currentData() == "Availability"
    win._dirty = False
