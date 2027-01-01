"""Regression tests for the paper-cut pass.

Small, user-facing fixes that do not belong to one feature module: the
issue-report body, Shift selection, live Zoom %, the Parts Library View
toggle, the perfect-availability easter egg and the annotation anchor
button layout.
"""
from __future__ import annotations

import os
from pathlib import Path

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QPointF, Qt
from PySide6.QtGui import QMouseEvent
from PySide6.QtWidgets import QApplication, QLabel, QPushButton

REPO = Path(__file__).resolve().parents[2]
GOLD = REPO / "tests" / "golden"


@pytest.fixture(scope="module")
def qapp():
    return QApplication.instance() or QApplication([])


def _window(qapp, model="TwoBlockRedundancy"):
    from raptor.core.fileio.rbd import load_rbd
    from raptor.gui.ui.main_window import MainWindow
    w = MainWindow()
    w.resize(1500, 900)
    w.show()
    w._load_into_app(load_rbd(str(GOLD / model / "input.rbd")), "x")
    for _ in range(8):
        qapp.processEvents()
    return w


def test_issue_report_asks_for_expected_actual_and_a_zip(qapp, monkeypatch):
    import raptor.gui.ui.help_mixin as help_mixin
    seen = {}
    monkeypatch.setattr(help_mixin.QDesktopServices, "openUrl",
                        lambda url: seen.setdefault("url", url.toString()))
    w = _window(qapp)
    try:
        w._report_issue()
        body = seen["url"]
        assert "Expected behaviour" in body
        assert "Actual behaviour" in body
        assert "zip" in body.lower()
        assert ".rbds" in body and ".zip" in body
    finally:
        w._dirty = False
        w.close()


def test_shift_click_adds_to_a_canvas_selection(qapp):
    w = _window(qapp, "Capacity2")
    try:
        v = w._diagram_dock.view
        ids = sorted(i for i in v._block_items if i)
        first, second = v._block_items[ids[0]], v._block_items[ids[1]]
        first.setSelected(True)

        pos = v.mapFromScene(second.sceneBoundingRect().center())
        event = QMouseEvent(
            QMouseEvent.Type.MouseButtonPress, QPointF(pos),
            Qt.MouseButton.LeftButton, Qt.MouseButton.LeftButton,
            Qt.KeyboardModifier.ShiftModifier)
        v.mousePressEvent(event)

        assert first.isSelected(), "Shift-click must keep the old selection"
        assert second.isSelected(), "Shift-click must add the clicked item"
    finally:
        w._dirty = False
        w.close()


def test_zoom_percent_previews_and_cancel_restores(qapp, monkeypatch):
    import raptor.gui.ui.main_window as main_window
    w = _window(qapp)
    try:
        v = w._diagram_dock.view
        before = v.transform().m11()

        def fake_exec(dlg):
            from PySide6.QtWidgets import QDoubleSpinBox
            spin = dlg.findChild(QDoubleSpinBox)
            spin.setValue(v.zoom_percent() * 2)
            ok = next(b for b in dlg.findChildren(QPushButton)
                      if b.text() == "OK")
            ok.click()
            return 1

        monkeypatch.setattr(main_window, "exec_dialog", fake_exec)
        w._show_zoom_percent()
        assert v.zoom_percent() == pytest.approx(round(before * 100) * 2,
                                                 abs=2)

        def fake_cancel(dlg):
            from PySide6.QtWidgets import QDoubleSpinBox
            dlg.findChild(QDoubleSpinBox).setValue(400)
            cancel = next(b for b in dlg.findChildren(QPushButton)
                          if b.text() == "Cancel")
            cancel.click()
            return 0

        zoomed = v.transform().m11()
        monkeypatch.setattr(main_window, "exec_dialog", fake_cancel)
        w._show_zoom_percent()
        assert v.transform().m11() == pytest.approx(zoomed, abs=1e-6)
    finally:
        w._dirty = False
        w.close()


def test_the_weak_link_overlay_survives_a_new_run(qapp):
    from raptor.core.fileio.rbd import load_rbd
    from raptor.gui.ui.main_window import MainWindow
    w = MainWindow()
    try:
        rbd = load_rbd(str(GOLD / "Capacity1" / "input.rbd"))
        rbd.sections["SYSTEM_DATA"].rows[0]["weakAnalysis"] = "1"
        w._load_into_app(rbd, "x")
        w._set_exp_field("trials", 2)
        w._dirty = False
        w._run_simulation()
        for _ in range(20):
            qapp.processEvents()
        assert w._weak_color_action.isEnabled()
        w._weak_color_action.trigger()
        assert w._diagram_dock.view._weak_colors_on

        w._run_simulation()
        for _ in range(20):
            qapp.processEvents()
        assert w._weak_color_action.isChecked()
        assert w._diagram_dock.view._weak_colors_on, (
            "a new run must keep the overlay the user was looking at")

        combo = w._weak_type_combo
        combo.setCurrentIndex(combo.findData("Reliability"))
        for _ in range(10):
            qapp.processEvents()
        assert w._diagram_dock.view._weak_colors_on
        visuals = w._diagram_dock.view._last_result_visuals or {}
        assert visuals.get("metric_name") == "Reliability"
    finally:
        w._dirty = False
        w.close()


def test_reveal_in_file_manager_uses_the_platform_opener(monkeypatch, tmp_path):
    import raptor.gui.file_reveal as file_reveal
    model = tmp_path / "model.rbds"
    model.write_text("{}", encoding="utf-8")
    seen = {}
    monkeypatch.setattr(file_reveal.sys, "platform", "linux")
    monkeypatch.setattr(file_reveal.shutil, "which",
                        lambda _name: "/usr/bin/xdg-open")
    monkeypatch.setattr(
        file_reveal.QProcess, "startDetached",
        lambda program, args: seen.update(program=program, args=args) or True)
    assert file_reveal.reveal_in_file_manager(str(model))
    assert seen["program"] == "/usr/bin/xdg-open"
    assert seen["args"] == [str(tmp_path)]


def test_the_parts_library_has_a_view_toggle(qapp):
    w = _window(qapp)
    try:
        assert w._library_toggle_action.text() == "Part Library"
        assert "Part Library" in w._library_toggle_action.toolTip()
        # Behind the Model Explorer's tab: the first press brings it to the
        # front, the next hides it.
        w._library_toggle_action.trigger()
        qapp.processEvents()
        assert w._panel_is_front(w._library_dock)
        w._library_toggle_action.trigger()
        qapp.processEvents()
        assert not w._library_dock.isVisible()
        w._library_toggle_action.trigger()
        qapp.processEvents()
        assert w._library_dock.isVisible()
    finally:
        w._dirty = False
        w.close()


def test_collapsing_the_advisor_does_not_leave_a_blank_strip(qapp):
    w = _window(qapp)
    try:
        w._show_advisor()
        for _ in range(10):
            qapp.processEvents()
        central_before = w.centralWidget().width()
        dock = w._advisor_dock
        w._set_dock_collapsed("right", True)
        for _ in range(20):
            qapp.processEvents()
        # The collapsed titlebar reaches the window edge; no empty dock
        # area is left between it and the window.
        assert dock.geometry().right() + 1 == w.width()
        assert w.centralWidget().width() > central_before

        w._set_dock_collapsed("right", False)
        for _ in range(20):
            qapp.processEvents()
        assert w.centralWidget().width() == central_before
        assert w.width() == 1500
    finally:
        w._dirty = False
        w.close()


def test_perfect_availability_gets_the_easter_egg(qapp):
    from raptor.gui.ui.charts_page import ChartsPage
    page = ChartsPage()
    page.set_inputs(per_run=[{"availability": 1.0}, {"availability": 1.0}])
    assert "Perfection is not easy to achieve" in page._group_blurb(
        "The answer")
    page.set_inputs(per_run=[{"availability": 0.999}])
    assert "Perfection is not easy to achieve" not in page._group_blurb(
        "The answer")


def test_annotation_anchor_buttons_sit_with_their_fields(qapp):
    from raptor.api.annotations import place_annotation
    from raptor.core.fileio.rbd import load_rbd
    from raptor.gui.ui.main_window import MainWindow
    model = GOLD / "FactoryDemo" / "input.rbd"
    rbd = load_rbd(str(model))
    note = place_annotation(rbd, kind="text", text="Check",
                            adjacent_to="ArcticAir_10000", location="above")
    w = MainWindow()
    try:
        w._load_into_app(rbd, str(model))
        for _ in range(8):
            qapp.processEvents()
        v = w._diagram_dock.view
        note = note["id"]
        w._inspector.show_annotation(v._anno_items[note])
        buttons = {b.text(): b for b in w._inspector.findChildren(QPushButton)}
        assert "Break link" in buttons and "Reset position" in buttons
        texts = [lab.text() for lab in w._inspector.findChildren(QLabel)]
        assert not any("Anchored, it moves with its target" in t for t in texts)
    finally:
        w._dirty = False
        w.close()
