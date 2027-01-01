"""Dock layout: saved with its chrome, restored without trusting the blob, and Reset Panels puts it all back."""
from __future__ import annotations

import json
import os

import pytest

pytest.importorskip("PySide6")
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QSettings, Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication

from raptor.gui.ui import settings
from raptor.gui.ui.main_window import MainWindow

pytestmark = pytest.mark.gui


@pytest.fixture(scope="module")
def qapp():
    return QApplication.instance() or QApplication([])


@pytest.fixture(autouse=True)
def _clean_settings():
    QSettings().clear()
    yield
    QSettings().clear()


def _shown(qapp):
    w = MainWindow()
    w._dirty = False
    w.resize(1500, 900)
    w.show()
    for _ in range(6):
        qapp.processEvents()
    return w


def _arrangement(w):
    return {d.windowTitle(): (w.dockWidgetArea(d), d.isFloating(), d.isVisible()) for d in w.findChildren(type(w._results_dock))
            if d.parent() is w}


def test_blob_round_trips_the_chrome(qapp):
    w = _shown(qapp)
    w._hide_panel(w._explorer_dock)
    w._set_dock_collapsed("right", True)
    blob = json.loads(json.dumps(w._layout_blob()))
    assert blob["collapsed"] == ["right"]
    # as releases up to 0.13.0 read it
    assert blob["chrome"]["Inspector"]["minimized"] is True
    w2 = _shown(qapp)
    assert w2._apply_layout_blob(blob) is True
    assert w2._explorer_dock.isHidden() is True
    assert w2._dock_chrome_entries[w2._inspector_dock]["collapsed"] is True
    for x in (w, w2):
        x.close()


@pytest.mark.parametrize("bad", [None, "x", {}, {"v": 99}, {"v": 1}, {"v": 1, "state": "!!!", "chrome": {}},
                                 {"v": 1, "state": "AAAA", "chrome": {}}, {"v": 1, "state": "AAAA", "chrome": []},
                                 {"v": 1, "chrome": {}}])
def test_a_corrupt_blob_is_refused_and_changes_nothing(qapp, bad):
    w = _shown(qapp)
    before = _arrangement(w)
    assert w._apply_layout_blob(bad) is False
    assert _arrangement(w) == before
    w.close()


def test_saved_on_close_and_restored_on_start(qapp):
    w = _shown(qapp)
    w.enable_layout_persistence()
    w._hide_panel(w._explorer_dock)
    w.close()
    assert settings.get("layout/docks")
    w2 = MainWindow()
    w2._dirty = False
    w2.enable_layout_persistence()
    w2.show()
    for _ in range(8):
        qapp.processEvents()
    import time
    time.sleep(0.05)
    qapp.processEvents()
    assert w2._explorer_dock.isHidden() is True
    w2.close()


def test_show_results_restores_a_minimized_floating_results(qapp):
    """Show Results on a collapsed floating dock used to maximise the
    empty 36px shell; it must expand the content first."""
    w = _shown(qapp)
    d = w._results_dock
    w._set_dock_collapsed("bottom", True)
    w._float_panel(d, True)
    w._show_results_full()
    for _ in range(4):
        qapp.processEvents()
    assert d.widget().isHidden() is False
    assert w._dock_chrome_entries[w._results_dock]["collapsed"] is False
    w._dirty = False
    w.close()


def test_floating_never_carries_a_titlebar_collapse(qapp):
    w = _shown(qapp)
    d = w._results_dock
    w._set_dock_collapsed("bottom", True)
    w._float_panel(d, True)
    for _ in range(4):
        qapp.processEvents()
    assert d.widget().isHidden() is False
    assert w._dock_chrome_entries[w._results_dock]["collapsed"] is False
    w._dirty = False
    w.close()


def test_old_blobs_with_minimized_floating_results_restore_content(qapp):
    """A layout blob written by a build that allowed this combination
    used to reopen as an empty floating window. Repair it on load."""
    w = _shown(qapp)
    w._float_panel(w._results_dock, True)
    for _ in range(4):
        qapp.processEvents()
    blob = json.loads(json.dumps(w._layout_blob()))
    blob["chrome"]["Results"]["minimized"] = True
    w2 = _shown(qapp)
    assert w2._apply_layout_blob(blob) is True
    for _ in range(4):
        qapp.processEvents()
    assert w2._results_dock.isFloating()
    assert w2._results_dock.widget().isHidden() is False
    assert w2._dock_chrome_entries[w2._results_dock]["collapsed"] is False
    for x in (w, w2):
        x._dirty = False
        x.close()


def test_bottom_dock_tab_labels_are_never_elided(qapp):
    """Floating/re-docking can create a fresh tab bar with ElideRight;
    Data Tables/Results/Run must keep their full names."""
    from PySide6.QtWidgets import QTabBar
    w = _shown(qapp)
    for floating in (True, False, True, False):
        w._float_panel(w._results_dock, floating)
        for _ in range(6):
            qapp.processEvents()
        for bar in w.findChildren(QTabBar):
            if bar.objectName() == "qt_tabwidget_tabbar":
                continue
            assert bar.elideMode() == Qt.TextElideMode.ElideNone
    w._dirty = False
    w.close()


def test_reset_layout_restores_the_results_tab_title(qapp):
    """Re-docking the Results window directly left the floating title
    ('Results — model') on the tab."""
    w = _shown(qapp)
    w.setWindowTitle("RAPTOR Studio — input.rbd")
    w._float_panel(w._results_dock, True)
    for _ in range(4):
        qapp.processEvents()
    assert w._results_dock.windowTitle() != "Results"
    w.reset_layout()
    for _ in range(4):
        qapp.processEvents()
    assert w._results_dock.windowTitle() == "Results"
    assert w._results_dock.isFloating() is False
    w._dirty = False
    w.close()


def test_an_unusable_saved_layout_is_forgotten(qapp):
    """Keeping a rejected blob made every launch retry the same restore."""
    settings.set_value("layout/docks", json.dumps({"v": 99}))
    w = MainWindow()
    w._dirty = False
    w.enable_layout_persistence()
    w.show()
    for _ in range(6):
        qapp.processEvents()
    assert settings.get("layout/docks") is None
    w.close()


def test_reset_layout_restores_areas_chrome_and_forgets_the_saved_layout(qapp):
    w = _shown(qapp)
    first = {d: w.dockWidgetArea(d) for d in (w._explorer_dock, w._inspector_dock, w._results_dock,
                                               w._data_tables_dock, w._run_dock)}
    w._hide_panel(w._explorer_dock)
    w._set_dock_collapsed("bottom", True)
    w._inspector_dock.setFloating(True)
    settings.set_value("layout/docks", "stale")
    w.reset_layout()
    for _ in range(4):
        qapp.processEvents()
    assert {d: w.dockWidgetArea(d) for d in first} == first
    assert not w._inspector_dock.isFloating()
    assert not w._collapsed_docks
    assert not any(e["collapsed"] for e in w._dock_chrome_entries.values())
    assert w._explorer_dock.isVisible() and w._inspector_dock.isVisible()
    assert settings.get("layout/docks") is None
    # the three bottom docks share one tabbed slot again, Results in front
    assert set(w.tabifiedDockWidgets(w._results_dock)) == {w._data_tables_dock, w._run_dock}
    assert w.dockWidgetArea(w._live_log_dock) == Qt.RightDockWidgetArea and not w._live_log_dock.isVisible()
    w.close()


def test_results_strip_is_resizable_after_the_run_tab_sized_itself(qapp):
    """The Run tab pins the shared bottom strip to its content height.

    That cap used to survive when Results was raised, so after opening
    Simulate the Results panel could never be made taller than the Run
    panel again. Results must keep the splitter free both ways, and Run
    must return to its own height when its tab comes back.
    """
    from pathlib import Path

    from raptor.core.fileio.rbd import load_rbd

    gold = Path(__file__).resolve().parents[1] / "golden" / "Phasing3" / "input.rbd"
    w = _shown(qapp)
    w._load_into_app(load_rbd(str(gold)), None)

    def pump():
        for _ in range(10):
            qapp.processEvents()

    pump()
    w._results._report_data = [object()]        # "a run finished"
    w._ribbon.tab_bar.setCurrentIndex(w._simulate_page_index)
    pump()

    run, results = w._run_dock, w._results_dock
    run_height = run.maximumHeight()
    assert run_height < w._max_bottom_dock_height()

    w._show_results_full()
    pump()
    assert results.height() > run_height + 50, \
        "the hidden Run tab still capped Results"

    w.resizeDocks([results], [200], Qt.Orientation.Vertical)
    pump()
    smaller = results.height()
    assert smaller < run_height

    w.resizeDocks([results], [400], Qt.Orientation.Vertical)
    pump()
    assert results.height() > smaller + 100

    run.raise_()
    pump()
    assert run.maximumHeight() == run_height
    assert run.height() <= run_height + 5
    w._dirty = False
    w.close()


# ---------------------------------------------------------------------
# Edge-aware dock sizing and the custom titlebar's drag gesture
# ---------------------------------------------------------------------

def _pump(qapp, turns: int = 6) -> None:
    for _ in range(turns):
        qapp.processEvents()


def _drag_bottom_divider(qapp, w, by: int) -> None:
    """Drag the divider above the bottom dock, as the mouse does."""
    from PySide6.QtCore import QPoint
    from PySide6.QtTest import QTest
    x, top = w.width() // 2, w._front_panel("bottom").geometry().top()
    ys = [y for y in range(top - 12, top + 2) if w.isSeparator(QPoint(x, y))]
    start = QPoint(x, ys[len(ys) // 2])
    end = QPoint(x, start.y() + by)
    QTest.mousePress(w, Qt.MouseButton.LeftButton, pos=start)
    QTest.mouseMove(w, end)
    _pump(qapp)
    QTest.mouseRelease(w, Qt.MouseButton.LeftButton, pos=end)
    _pump(qapp)


def test_a_restored_layout_cannot_show_the_live_log_without_a_session(qapp):
    """A layout saved during a stepped run used to reopen the Live Log
    over the Inspector on the next, unrun launch."""
    w = _shown(qapp)
    w._live_log_dock.show()
    _pump(qapp)
    assert w._live_log_dock.isVisible()
    blob = json.loads(json.dumps(w._layout_blob()))

    w2 = _shown(qapp)
    assert w2._apply_layout_blob(blob) is True
    _pump(qapp)
    assert w2._live_log_dock.isVisible() is False
    assert w2._inspector_dock.isVisible()
    assert w2._inspector_dock.widget().isVisible()
    for x in (w, w2):
        x._dirty = False
        x.close()


def test_float_and_redock_keep_a_widened_side_dock(qapp):
    """Redock used to target `normal_min` (the 340 px floor), not the
    width the user had chosen, and side entries were missing from the
    chrome map entirely."""
    w = _shown(qapp)
    dock = w._inspector_dock
    w.resizeDocks([dock], [520], Qt.Orientation.Horizontal)
    _pump(qapp)
    before = dock.width()
    assert before > 450

    dock.setFloating(True)
    _pump(qapp)
    assert dock.isFloating()
    assert dock.maximumWidth() > 1000
    dock.resize(280, 220)
    _pump(qapp)

    w._redock(dock)
    _pump(qapp)
    assert not dock.isFloating()
    assert dock.minimumWidth() == w._side_dock_min_width()
    assert dock.width() >= before - 20, (dock.width(), before)
    w._dirty = False
    w.close()


def test_float_and_redock_keep_a_taller_bottom_dock(qapp):
    w = _shown(qapp)
    dock = w._results_dock
    w.resizeDocks([dock], [330], Qt.Orientation.Vertical)
    _pump(qapp)
    before = dock.height()
    assert before > 250

    w._float_panel(dock, True)
    _pump(qapp)
    assert dock.isFloating()

    w._redock(dock)
    _pump(qapp)
    assert not dock.isFloating()
    assert dock.height() >= before - 20, (dock.height(), before)
    w._dirty = False
    w.close()


def test_a_model_load_does_not_shrink_docks_the_user_sized(qapp):
    """`_give_canvas_room` forced 320/400/150 on every Open, throwing
    away the sizes just chosen with the splitter."""
    from pathlib import Path

    from raptor.core.fileio.rbd import load_rbd

    gold = Path(__file__).resolve().parents[1] / "golden" / "Phasing3" / "input.rbd"
    w = _shown(qapp)
    w._load_into_app(load_rbd(str(gold)), None)
    _pump(qapp, 10)

    w.resizeDocks([w._inspector_dock], [520], Qt.Orientation.Horizontal)
    w.resizeDocks([w._results_dock], [320], Qt.Orientation.Vertical)
    _pump(qapp)
    side_width, bottom_height = \
        w._inspector_dock.width(), w._results_dock.height()
    assert side_width > 450 and bottom_height > 250

    w._load_into_app(load_rbd(str(gold)), None)
    _pump(qapp, 10)
    assert w._inspector_dock.width() >= side_width - 20, \
        (w._inspector_dock.width(), side_width)
    assert w._results_dock.height() >= bottom_height - 20, \
        (w._results_dock.height(), bottom_height)
    w._dirty = False
    w.close()


def test_custom_titlebar_drag_floats_the_dock(qapp):
    """`setTitleBarWidget()` replaces Qt's own title bar, so the built-in
    drag-to-float gesture went with it. QTest's drag helper is unreliable
    offscreen, so this feeds the title-bar handlers the same press/move/
    release sequence Qt would deliver and checks the custom title bar
    forwards it to the float gesture when the drop is outside the main
    window (inside it, the release docks to the nearest edge)."""
    from PySide6.QtCore import QEvent, QPoint, QPointF
    from PySide6.QtGui import QMouseEvent

    w = _shown(qapp)
    dock = w._explorer_dock
    titlebar = dock.titleBarWidget()
    from raptor.gui.ui.dock_layout_mixin import _DockTitleBar
    assert isinstance(titlebar, _DockTitleBar)
    start = titlebar.mapToGlobal(titlebar.rect().center())
    moved = QPoint(start.x() + 40, start.y() + 40)
    outside = QPoint(w.frameGeometry().left() - 500,
                     w.frameGeometry().top() + 100)
    local = QPointF(titlebar.rect().center())
    for event_type, global_pos, button, buttons in (
            (QEvent.Type.MouseButtonPress, start,
             Qt.MouseButton.LeftButton, Qt.MouseButton.LeftButton),
            (QEvent.Type.MouseMove, moved,
             Qt.MouseButton.NoButton, Qt.MouseButton.LeftButton),
            (QEvent.Type.MouseButtonRelease, outside,
             Qt.MouseButton.LeftButton, Qt.MouseButton.NoButton)):
        event = QMouseEvent(event_type, local, QPointF(global_pos), button,
                            buttons, Qt.KeyboardModifier.NoModifier)
        titlebar.event(event)
        _pump(qapp, 2)
    assert dock.isFloating()
    assert titlebar.isVisible()
    w._dirty = False
    w.close()


def test_custom_titlebar_drag_redocks_to_the_nearest_edge(qapp):
    """A custom title-bar drag that ends over the main window must not
    leave the panel floating forever: it docks on the nearest edge."""
    from PySide6.QtCore import QEvent, QPoint, QPointF
    from PySide6.QtGui import QMouseEvent

    w = _shown(qapp)
    dock = w._explorer_dock
    titlebar = dock.titleBarWidget()
    start = titlebar.mapToGlobal(titlebar.rect().center())
    target = w.mapToGlobal(QPoint(w.width() - 30, w.height() // 2))
    local = QPointF(titlebar.rect().center())
    for event_type, global_pos, button, buttons in (
            (QEvent.Type.MouseButtonPress, start,
             Qt.MouseButton.LeftButton, Qt.MouseButton.LeftButton),
            (QEvent.Type.MouseMove, target,
             Qt.MouseButton.NoButton, Qt.MouseButton.LeftButton),
            (QEvent.Type.MouseButtonRelease, target,
             Qt.MouseButton.LeftButton, Qt.MouseButton.NoButton)):
        event = QMouseEvent(event_type, local, QPointF(global_pos), button,
                            buttons, Qt.KeyboardModifier.NoModifier)
        titlebar.event(event)
        _pump(qapp, 3)
    assert not dock.isFloating()
    assert w.dockWidgetArea(dock) == Qt.DockWidgetArea.RightDockWidgetArea
    w._dirty = False
    w.close()


def test_a_lost_release_clears_the_titlebar_drag_state(qapp):
    from PySide6.QtCore import QEvent, QPointF
    from PySide6.QtGui import QMouseEvent

    w = _shown(qapp)
    dock = w._explorer_dock
    titlebar = dock.titleBarWidget()
    start = titlebar.mapToGlobal(titlebar.rect().center())
    local = QPointF(titlebar.rect().center())
    press = QMouseEvent(QEvent.Type.MouseButtonPress, local,
                        QPointF(start), Qt.MouseButton.LeftButton,
                        Qt.MouseButton.LeftButton,
                        Qt.KeyboardModifier.NoModifier)
    titlebar.event(press)
    # A move with no held button means the release was lost.
    stale = QMouseEvent(QEvent.Type.MouseMove, local,
                        QPointF(start.x() + 80, start.y() + 80),
                        Qt.MouseButton.NoButton, Qt.MouseButton.NoButton,
                        Qt.KeyboardModifier.NoModifier)
    titlebar.event(stale)
    assert not dock.isFloating()
    # The state is cleared: a later button-bearing move without a press
    # cannot resume the old drag.
    moved = QMouseEvent(QEvent.Type.MouseMove, local,
                        QPointF(start.x() + 120, start.y() + 120),
                        Qt.MouseButton.NoButton,
                        Qt.MouseButton.LeftButton,
                        Qt.KeyboardModifier.NoModifier)
    titlebar.event(moved)
    assert not dock.isFloating()
    w._dirty = False
    w.close()


def test_a_model_edit_keeps_a_closed_inspector_closed(qapp):
    """Only a step session ending may reset the right docks. A normal
    edit used to reopen the Inspector on every `_mark_dirty`."""
    from pathlib import Path

    from raptor.core.fileio.rbd import load_rbd

    gold = Path(__file__).resolve().parents[1] / "golden" / "Phasing3" / "input.rbd"
    w = _shown(qapp)
    w._load_into_app(load_rbd(str(gold)), None)
    _pump(qapp, 8)
    w._hide_panel(w._inspector_dock)
    _pump(qapp)
    view = w._diagram_dock.view
    bid = next(iter(view.blocks))
    view.rename_block(bid, "Edited_block")
    _pump(qapp)
    assert w._inspector_dock.isHidden() is True
    w._dirty = False
    w.close()


def test_a_restored_minimized_inspector_stays_minimized_and_hidden(qapp):
    w = _shown(qapp)
    w._set_dock_collapsed("right", True)
    _pump(qapp)
    blob = json.loads(json.dumps(w._layout_blob()))
    w2 = _shown(qapp)
    assert w2._apply_layout_blob(blob) is True
    _pump(qapp)
    assert w2._dock_chrome_entries[w2._inspector_dock]["collapsed"] is True
    assert w2._inspector_dock.widget().isHidden()
    assert w2._inspector_dock.minimumWidth() == \
        w2._inspector_dock.maximumWidth()
    for x in (w, w2):
        x._dirty = False
        x.close()


def test_a_floating_live_log_from_a_restored_layout_is_docked_before_hiding(qapp):
    w = _shown(qapp)
    live = w._live_log_dock
    live.setFloating(True)
    live.show()
    _pump(qapp)
    blob = json.loads(json.dumps(w._layout_blob()))
    w2 = _shown(qapp)
    assert w2._apply_layout_blob(blob) is True
    _pump(qapp)
    assert not w2._live_log_dock.isFloating()
    assert not w2._live_log_dock.isVisible()
    for x in (w, w2):
        x._dirty = False
        x.close()


def test_side_dock_minimize_and_restore_keeps_the_user_width(qapp):
    w = _shown(qapp)
    dock = w._inspector_dock
    w.resizeDocks([dock], [520], Qt.Orientation.Horizontal)
    _pump(qapp)
    before = dock.width()
    assert before > 450
    button = w._dock_chrome_entries[dock]["min_btn"]
    button.click()          # collapse
    _pump(qapp)
    assert dock.width() < 40
    button.click()          # expand
    _pump(qapp)
    assert dock.width() >= before - 20, (dock.width(), before)
    w._dirty = False
    w.close()


def test_side_dock_close_restore_keeps_the_user_width(qapp):
    w = _shown(qapp)
    dock = w._inspector_dock
    w.resizeDocks([dock], [520], Qt.Orientation.Horizontal)
    _pump(qapp)
    before = dock.width()
    w._hide_panel(dock)
    _pump(qapp)
    w._show_panel(dock)
    _pump(qapp)
    assert dock.width() >= before - 20, (dock.width(), before)
    w._dirty = False
    w.close()


def test_floating_a_minimized_dock_restores_its_content(qapp):
    w = _shown(qapp)
    w._set_dock_collapsed("right", True)
    _pump(qapp)
    dock = w._inspector_dock
    dock.setFloating(True)
    _pump(qapp)
    assert dock.widget().isHidden() is False
    assert w._dock_chrome_entries[dock]["collapsed"] is False
    w._dirty = False
    w.close()


def test_resize_before_the_first_model_load_is_preserved(qapp):
    from pathlib import Path

    from raptor.core.fileio.rbd import load_rbd

    gold = Path(__file__).resolve().parents[1] / "golden" / "Phasing3" / "input.rbd"
    w = _shown(qapp)
    w.resizeDocks([w._inspector_dock], [520], Qt.Orientation.Horizontal)
    w.resizeDocks([w._results_dock], [330], Qt.Orientation.Vertical)
    _pump(qapp)
    side, bottom = w._inspector_dock.width(), w._results_dock.height()
    assert side > 450 and bottom > 250

    w._load_into_app(load_rbd(str(gold)), None)
    _pump(qapp, 10)
    assert w._inspector_dock.width() >= side - 20, \
        (w._inspector_dock.width(), side)
    assert w._results_dock.height() >= bottom - 20, \
        (w._results_dock.height(), bottom)
    w._dirty = False
    w.close()


def test_the_first_model_load_clamps_the_default_bottom_strip(qapp):
    from pathlib import Path

    from raptor.core.fileio.rbd import load_rbd

    gold = Path(__file__).resolve().parents[1] / "golden" / "Phasing3" / "input.rbd"
    w = _shown(qapp)
    before = w._results_dock.height()
    assert before > 200
    w._load_into_app(load_rbd(str(gold)), None)
    _pump(qapp, 10)
    assert w._results_dock.height() < before
    assert w._results_dock.height() <= 200
    w._dirty = False
    w.close()


def test_a_minimized_side_dock_does_not_block_the_bottom_first_load_clamp(qapp):
    from pathlib import Path

    from raptor.core.fileio.rbd import load_rbd

    gold = Path(__file__).resolve().parents[1] / "golden" / "Phasing3" / "input.rbd"
    w = _shown(qapp)
    w._set_dock_collapsed("right", True)
    _pump(qapp)
    w._load_into_app(load_rbd(str(gold)), None)
    _pump(qapp, 10)
    assert w._results_dock.height() <= 200, w._results_dock.height()
    w._dirty = False
    w.close()


def test_compact_side_docks_do_not_block_the_bottom_first_load_clamp(qapp):
    from pathlib import Path

    from raptor.core.fileio.rbd import load_rbd

    gold = Path(__file__).resolve().parents[1] / "golden" / "Phasing3" / "input.rbd"
    w = _shown(qapp)
    w.resize(900, 900)
    _pump(qapp, 8)
    assert w._compact_forced
    w._load_into_app(load_rbd(str(gold)), None)
    _pump(qapp, 10)
    assert w._results_dock.height() <= 200, w._results_dock.height()
    w._dirty = False
    w.close()


def test_compact_layout_preserves_closed_and_manual_minimized_docks(qapp):
    w = _shown(qapp)
    inspector = w._inspector_dock
    w.resizeDocks([inspector], [520], Qt.Orientation.Horizontal)
    _pump(qapp)
    before = inspector.width()
    w._hide_panel(w._inspector_dock)
    _pump(qapp)
    saved_width = w._side_width_memory()["right"]
    assert saved_width >= before - 20

    w.resize(900, 900)
    _pump(qapp, 8)
    assert w._inspector_dock.isHidden() is True
    assert w._side_width_memory()["right"] == saved_width
    w.resize(1500, 900)
    _pump(qapp, 8)
    assert w._inspector_dock.isHidden() is True
    assert w._side_width_memory()["right"] == saved_width

    # A dock the user minimized before compact must stay minimized when
    # the window widens again.
    w2 = _shown(qapp)
    w2._set_dock_collapsed("right", True)
    _pump(qapp)
    w2.resize(900, 900)
    _pump(qapp, 8)
    assert w2._dock_chrome_entries[w2._inspector_dock]["collapsed"] is True
    assert "right" not in w2._compact_collapsed
    w2.resize(1500, 900)
    _pump(qapp, 8)
    assert w2._dock_chrome_entries[w2._inspector_dock]["collapsed"] is True
    assert w2._inspector_dock.widget().isHidden()
    for x in (w, w2):
        x._dirty = False
        x.close()


def test_floating_a_compact_minimized_dock_clears_compact_ownership(qapp):
    w = _shown(qapp)
    w.resize(900, 900)
    _pump(qapp, 8)
    assert "right" in w._compact_collapsed
    dock = w._inspector_dock
    dock.setFloating(True)
    _pump(qapp)
    assert "right" not in w._compact_collapsed
    assert dock.widget().isHidden() is False
    w.resize(1500, 900)
    _pump(qapp, 8)
    assert dock.isFloating()
    assert dock.widget().isHidden() is False
    # Floating, the panel is the user's own window: only a small floor.
    from raptor.gui.resources.design_tokens import px
    fw, fh = w.FLOAT_MIN_SIZE
    assert dock.minimumWidth() == int(px(fw))
    assert dock.minimumHeight() == int(px(fh))
    w._dirty = False
    w.close()


def test_reset_layout_and_stub_restore_clear_compact_ownership(qapp):
    w = _shown(qapp)
    w.resize(900, 900)
    _pump(qapp, 8)
    assert "right" in w._compact_collapsed
    w.reset_layout()
    _pump(qapp, 8)
    assert not w._compact_collapsed

    # A stub/Properties restore also takes the dock back from compact.
    w._compact_collapsed.add("right")
    w._hide_panel(w._inspector_dock)
    _pump(qapp)
    w._show_panel(w._inspector_dock)
    _pump(qapp)
    assert "right" not in w._compact_collapsed

    w._compact_collapsed.add("right")
    w._set_dock_collapsed("right", True)
    _pump(qapp)
    w._show_inspector_dock()
    _pump(qapp)
    assert "right" not in w._compact_collapsed
    w._dirty = False
    w.close()


def test_compact_layout_does_not_minimize_a_floating_side_dock(qapp):
    w = _shown(qapp)
    dock = w._inspector_dock
    dock.setFloating(True)
    _pump(qapp)
    w.resize(900, 900)
    _pump(qapp, 8)
    assert w._compact_forced
    assert dock.isFloating()
    assert w._dock_chrome_entries[w._inspector_dock]["collapsed"] is False
    assert dock.widget().isHidden() is False
    assert "right" not in w._compact_collapsed
    w._dirty = False
    w.close()


def test_ribbon_action_expands_a_minimized_side_dock(qapp):
    w = _shown(qapp)
    action, dock = w._inspector_toggle_action, w._inspector_dock
    w._set_dock_collapsed("right", True)
    _pump(qapp)
    assert action.isEnabled() and action.isChecked()
    action.trigger()
    _pump(qapp)
    assert action.isChecked()
    assert w._dock_chrome_entries[w._inspector_dock]["collapsed"] is False
    assert dock.widget().isHidden() is False
    w._dirty = False
    w.close()


def test_a_closed_inspector_round_trips_through_the_layout_blob(qapp):
    w = _shown(qapp)
    w._hide_panel(w._inspector_dock)
    _pump(qapp)
    blob = json.loads(json.dumps(w._layout_blob()))
    w2 = _shown(qapp)
    assert w2._apply_layout_blob(blob) is True
    _pump(qapp)
    assert w2._inspector_dock.isHidden() is True
    for x in (w, w2):
        x._dirty = False
        x.close()


def test_collapsed_side_width_and_bottom_height_survive_a_blob(qapp):
    w = _shown(qapp)
    inspector, results = w._inspector_dock, w._results_dock
    w.resizeDocks([inspector], [520], Qt.Orientation.Horizontal)
    w.resizeDocks([results], [330], Qt.Orientation.Vertical)
    _pump(qapp)
    side_width, bottom_height = inspector.width(), results.height()
    w._set_dock_collapsed("right", True)
    w._set_dock_collapsed("bottom", True)
    _pump(qapp)
    blob = json.loads(json.dumps(w._layout_blob()))
    assert blob["side_widths"]["right"] > 400
    assert blob["chrome"]["Results"]["docked_height"] > 250

    w2 = _shown(qapp)
    assert w2._apply_layout_blob(blob) is True
    _pump(qapp)
    w2._set_dock_collapsed("right", False)
    w2._set_dock_collapsed("bottom", False)
    _pump(qapp, 8)
    assert w2._inspector_dock.width() >= side_width - 20, \
        (w2._inspector_dock.width(), side_width)
    assert w2._results_dock.height() >= bottom_height - 20, \
        (w2._results_dock.height(), bottom_height)
    for x in (w, w2):
        x._dirty = False
        x.close()


def test_floating_a_minimized_dock_then_redocking_keeps_its_extent(qapp):
    w = _shown(qapp)
    inspector = w._inspector_dock
    w.resizeDocks([inspector], [520], Qt.Orientation.Horizontal)
    _pump(qapp)
    before = inspector.width()
    w._set_dock_collapsed("right", True)
    _pump(qapp)
    inspector.setFloating(True)
    _pump(qapp)
    w._redock(inspector)
    _pump(qapp)
    assert not inspector.isFloating()
    assert inspector.widget().isHidden() is False
    assert inspector.width() >= before - 20, (inspector.width(), before)
    w._dirty = False
    w.close()


def test_floating_a_minimized_bottom_dock_then_redocking_keeps_its_height(qapp):
    w = _shown(qapp)
    results = w._results_dock
    w.resizeDocks([results], [330], Qt.Orientation.Vertical)
    _pump(qapp)
    before = results.height()
    w._set_dock_collapsed("bottom", True)
    _pump(qapp)
    w._float_panel(results, True)
    _pump(qapp)
    w._redock(results)
    _pump(qapp, 8)
    assert not results.isFloating()
    assert results.widget().isHidden() is False
    assert results.height() >= before - 20, (results.height(), before)
    w._dirty = False
    w.close()


def test_a_sizes_changed_after_startup_skips_first_load_defaults(qapp):
    from pathlib import Path

    from raptor.core.fileio.rbd import load_rbd

    gold = Path(__file__).resolve().parents[1] / "golden" / "Phasing3" / "input.rbd"
    w = _shown(qapp)
    assert w._dock_startup_extents
    assert not w._dock_user_sized
    # Simulate a splitter drag: mutate geometry directly, bypassing
    # resizeDocks(). The snapshot comparison must notice.
    w._inspector_dock.setMinimumWidth(500)
    _pump(qapp)
    assert w._dock_sizes_changed_since_startup()
    w._load_into_app(load_rbd(str(gold)), None)
    _pump(qapp, 10)
    assert w._inspector_dock.width() >= 480
    w._dirty = False
    w.close()


def test_double_click_floating_minimized_results_redocks_at_its_height(qapp):
    w = _shown(qapp)
    results = w._results_dock
    w.resizeDocks([results], [330], Qt.Orientation.Vertical)
    _pump(qapp)
    before = results.height()
    w._set_dock_collapsed("bottom", True)
    _pump(qapp)
    w._toggle_dock_floating(results)
    _pump(qapp)
    assert results.isFloating()
    assert results.widget().isHidden() is False
    w._toggle_dock_floating(results)
    _pump(qapp, 8)
    assert not results.isFloating()
    assert results.height() >= before - 20, (results.height(), before)
    w._dirty = False
    w.close()


def test_titlebar_drag_of_minimized_results_redocks_at_its_height(qapp):
    w = _shown(qapp)
    results = w._results_dock
    w.resizeDocks([results], [330], Qt.Orientation.Vertical)
    _pump(qapp)
    before = results.height()
    w._set_dock_collapsed("bottom", True)
    _pump(qapp)
    press = w.mapToGlobal(w.rect().center())
    w._begin_dock_titlebar_drag(results, press)
    _pump(qapp)
    assert results.isFloating()
    assert results.widget().isHidden() is False
    w._redock(results)
    _pump(qapp, 8)
    assert not results.isFloating()
    assert results.height() >= before - 20, (results.height(), before)
    w._dirty = False
    w.close()


def test_a_closed_side_dock_floated_keeps_its_docked_width(qapp):
    w = _shown(qapp)
    inspector = w._inspector_dock
    w.resizeDocks([inspector], [520], Qt.Orientation.Horizontal)
    _pump(qapp)
    before = inspector.width()
    w._hide_panel(w._inspector_dock)
    _pump(qapp)
    w._float_panel(inspector, True)
    _pump(qapp)
    assert w._inspector_dock.isHidden() is False
    assert inspector.widget().isHidden() is False
    assert inspector.width() >= before - 20, (inspector.width(), before)
    assert w._side_width_memory()["right"] >= before - 20
    w._redock(inspector)
    _pump(qapp, 8)
    assert not inspector.isFloating()
    assert inspector.width() >= before - 20, (inspector.width(), before)
    w._dirty = False
    w.close()


def test_floating_minimized_results_does_not_persist_its_floating_height(qapp):
    w = _shown(qapp)
    results = w._results_dock
    w.resizeDocks([results], [330], Qt.Orientation.Vertical)
    _pump(qapp)
    before = results.height()
    w._set_dock_collapsed("bottom", True)
    _pump(qapp)
    w._float_panel(results, True)
    _pump(qapp)
    blob = json.loads(json.dumps(w._layout_blob()))
    assert blob["chrome"]["Results"]["docked_height"] >= before - 20, \
        blob["chrome"]["Results"]
    w._redock(results)
    _pump(qapp, 8)
    assert results.height() >= before - 20, (results.height(), before)
    w._dirty = False
    w.close()


def test_a_closed_side_dock_floated_is_recoverable(qapp):
    w = _shown(qapp)
    dock, action = w._inspector_dock, w._inspector_toggle_action
    w._hide_panel(w._inspector_dock)
    _pump(qapp)
    w._float_panel(dock, True)
    _pump(qapp)
    assert w._inspector_dock.isHidden() is False
    assert dock.widget().isHidden() is False
    dock.close()
    _pump(qapp)
    assert action.isEnabled()
    action.setChecked(True)
    _pump(qapp)
    assert dock.isVisible() and dock.widget().isHidden() is False
    w._dirty = False
    w.close()


def test_set_closed_on_a_floating_side_dock_never_uses_the_stub(qapp):
    from raptor.gui.ui.dock_layout_mixin import _DockTitleBar

    w = _shown(qapp)
    dock, action = w._inspector_dock, w._inspector_toggle_action
    dock.setFloating(True)
    _pump(qapp)
    w._hide_panel(w._inspector_dock)
    _pump(qapp)
    assert isinstance(dock.titleBarWidget(), _DockTitleBar)
    assert dock.widget().isHidden() is False
    assert dock.isHidden()
    assert action.isEnabled()
    action.setChecked(True)
    _pump(qapp)
    assert dock.isVisible() and dock.widget().isHidden() is False
    # Floating, the panel is the user's own window: only a small floor.
    from raptor.gui.resources.design_tokens import px
    fw, fh = w.FLOAT_MIN_SIZE
    assert dock.minimumWidth() == int(px(fw))
    assert dock.minimumHeight() == int(px(fh))
    w._dirty = False
    w.close()


def test_reset_layout_wins_over_a_restored_side_width(qapp):
    w = _shown(qapp)
    inspector = w._inspector_dock
    w.resizeDocks([inspector], [520], Qt.Orientation.Horizontal)
    _pump(qapp)
    w._set_dock_collapsed("right", True)
    _pump(qapp)
    blob = json.loads(json.dumps(w._layout_blob()))
    assert blob["side_widths"]["right"] > 400

    w2 = _shown(qapp)
    assert w2._apply_layout_blob(blob) is True
    _pump(qapp)
    w2.reset_layout()
    _pump(qapp, 12)
    assert 370 <= w2._inspector_dock.width() <= 430, \
        w2._inspector_dock.width()
    for x in (w, w2):
        x._dirty = False
        x.close()


def test_a_splitter_drag_before_a_resize_survives_into_the_first_load(qapp):
    from pathlib import Path

    from raptor.core.fileio.rbd import load_rbd

    gold = Path(__file__).resolve().parents[1] / "golden" / "Phasing3" / "input.rbd"
    w = _shown(qapp)
    _drag_bottom_divider(qapp, w, -60)
    assert w._dock_sizes_changed_since_startup()
    w.resize(1500, 620)
    _pump(qapp, 8)
    assert w._dock_user_sized
    calls = []
    original = w._resize_docks

    def spy(docks, sizes, orientation):
        calls.append(list(docks))
        return original(docks, sizes, orientation)

    w._resize_docks = spy
    w._load_into_app(load_rbd(str(gold)), None)
    _pump(qapp, 10)
    assert all(w._results_dock not in docks for docks in calls), calls
    w._dirty = False
    w.close()


def test_a_pending_resize_rebase_is_safe_after_a_window_is_deleted(qapp):
    w = _shown(qapp)
    w.resize(1500, 620)
    w.close()
    w.deleteLater()
    qapp.processEvents()
    qapp.processEvents()


def test_resize_then_bottom_size_change_still_skips_first_load_defaults(qapp):
    from pathlib import Path

    from raptor.core.fileio.rbd import load_rbd

    gold = Path(__file__).resolve().parents[1] / "golden" / "Phasing3" / "input.rbd"
    w = _shown(qapp)
    w.resize(1500, 620)
    _pump(qapp, 8)
    w._results_dock.resize(w._results_dock.width(), 260)
    _pump(qapp, 6)
    assert w._dock_sizes_changed_since_startup()
    calls = []
    original = w._resize_docks

    def spy(docks, sizes, orientation):
        calls.append(list(docks))
        return original(docks, sizes, orientation)

    w._resize_docks = spy
    w._load_into_app(load_rbd(str(gold)), None)
    _pump(qapp, 10)
    assert all(w._results_dock not in docks for docks in calls), calls
    w._dirty = False
    w.close()


def test_active_bottom_cap_grows_back_after_window_shrink(qapp):
    from pathlib import Path

    from raptor.core.fileio.rbd import load_rbd

    gold = Path(__file__).resolve().parents[1] / "golden" / "Phasing3" / "input.rbd"
    w = _shown(qapp)
    w._load_into_app(load_rbd(str(gold)), None)
    _pump(qapp, 8)
    w.resize(1500, 620)
    _pump(qapp, 6)
    small = w._results_dock.maximumHeight()
    w.resize(1500, 1000)
    _pump(qapp, 6)
    assert w._results_dock.maximumHeight() > small
    w._dirty = False
    w.close()


def test_a_titlebar_drop_at_the_top_does_not_join_the_bottom_strip(qapp):
    from PySide6.QtCore import QEvent, QPoint, QPointF
    from PySide6.QtGui import QMouseEvent

    w = _shown(qapp)
    w.resize(1500, 620)
    _pump(qapp)
    dock = w._explorer_dock
    titlebar = dock.titleBarWidget()
    start = titlebar.mapToGlobal(titlebar.rect().center())
    target = w.mapToGlobal(QPoint(w.width() // 2, 5))
    local = QPointF(titlebar.rect().center())
    for event_type, global_pos, button, buttons in (
            (QEvent.Type.MouseButtonPress, start,
             Qt.MouseButton.LeftButton, Qt.MouseButton.LeftButton),
            (QEvent.Type.MouseMove, target,
             Qt.MouseButton.NoButton, Qt.MouseButton.LeftButton),
            (QEvent.Type.MouseButtonRelease, target,
             Qt.MouseButton.LeftButton, Qt.MouseButton.NoButton)):
        event = QMouseEvent(event_type, local, QPointF(global_pos), button,
                            buttons, Qt.KeyboardModifier.NoModifier)
        titlebar.event(event)
        _pump(qapp, 3)
    assert not dock.isFloating()
    assert w.dockWidgetArea(dock) != Qt.DockWidgetArea.TopDockWidgetArea
    assert w.dockWidgetArea(dock) != Qt.DockWidgetArea.BottomDockWidgetArea
    assert dock not in w.tabifiedDockWidgets(w._data_tables_dock)
    w._dirty = False
    w.close()


def test_closed_explorer_action_stays_enabled_and_reopens(qapp):
    w = _shown(qapp)
    dock, action = w._explorer_dock, w._explorer_toggle_action
    w._hide_panel(w._explorer_dock)
    _pump(qapp)
    assert action.isEnabled(), "closed side dock must stay recoverable"
    action.setChecked(True)
    _pump(qapp)
    assert dock.isVisible() and not dock.widget().isHidden()
    w._dirty = False
    w.close()


def test_a_detached_panel_is_an_ordinary_window(qapp):
    """The system draws its minimise, maximise and close; the panel's own
    bar keeps only Redock (and Maximise for the wide panels)."""
    w = _shown(qapp)
    for dock in w._panels():
        # A raw setFloating (a restored layout, a title-bar drag) counts too.
        dock.setFloating(True)
        dock.show()
        _pump(qapp, 3)
        name = dock.windowTitle()
        assert dock.windowType() == Qt.WindowType.Window, name
        assert dock.windowFlags() & Qt.WindowType.WindowMaximizeButtonHint, name
        assert dock.maximumWidth() > 10000 and dock.maximumHeight() > 10000
        entry = w._dock_chrome_entries[dock]
        for key in ("min_btn", "float_btn", "close_btn"):
            assert entry[key].isHidden(), (name, key)
        assert entry["dock_btn"].isVisible(), name
        dock.showMaximized()
        _pump(qapp, 3)
        assert dock.isMaximized(), name
        w._redock(dock)
        _pump(qapp, 3)
        assert not dock.isFloating() and not dock.isMaximized(), name
        assert dock.windowType() != Qt.WindowType.Window, name
        assert not entry["min_btn"].isHidden(), name
    w._dirty = False
    w.close()


def test_wayland_titlebar_drag_uses_system_move(qapp, monkeypatch):
    from PySide6.QtCore import QEvent, QPointF
    from PySide6.QtGui import QMouseEvent

    w = _shown(qapp)
    dock = w._explorer_dock
    calls = []
    monkeypatch.setattr(w, "_system_move_supported", lambda: True)
    monkeypatch.setattr(
        w, "_start_dock_system_move", lambda d: calls.append(d) or True)
    titlebar = dock.titleBarWidget()
    start = titlebar.mapToGlobal(titlebar.rect().center())
    local = QPointF(titlebar.rect().center())
    press = QMouseEvent(
        QEvent.Type.MouseButtonPress, local, QPointF(start),
        Qt.MouseButton.LeftButton, Qt.MouseButton.LeftButton,
        Qt.KeyboardModifier.NoModifier)
    move = QMouseEvent(
        QEvent.Type.MouseMove, local,
        QPointF(start.x() + 40, start.y() + 40),
        Qt.MouseButton.NoButton, Qt.MouseButton.LeftButton,
        Qt.KeyboardModifier.NoModifier)
    titlebar.event(press)
    titlebar.event(move)
    _pump(qapp, 2)
    assert calls == [dock]
    assert dock.isFloating()
    assert titlebar._press_global is None
    w._dirty = False
    w.close()


def test_closing_results_keeps_the_status_bar_and_window_resizable(qapp):
    w = _shown(qapp)
    w.resize(1100, 700)
    _pump(qapp, 8)
    close = w._results_toggle_action
    close.setChecked(False)
    _pump(qapp, 10)
    sb = w.statusBar()
    assert sb.isVisibleTo(w)
    assert sb.geometry().y() + sb.geometry().height() <= w.height()
    # The remaining Run strip must not pin the window's minimum size.
    w.resize(900, 520)
    _pump(qapp, 10)
    assert sb.isVisibleTo(w)
    assert sb.geometry().y() + sb.geometry().height() <= w.height()
    w.reset_layout()
    _pump(qapp, 10)
    assert sb.isVisibleTo(w)
    assert sb.geometry().y() + sb.geometry().height() <= w.height()
    w._dirty = False
    w.close()


def test_no_results_page_floors_the_bottom_splitter(qapp):
    """The results dock is as tall as its tallest page's minimum, so one
    page with a tall minimum (a chart that asked for 300 px) stops the user
    dragging the bottom splitter.  Keep every page's floor small."""
    w = _shown(qapp)
    tabs = w._results._tabs
    floors = {tabs.tabText(i): tabs.widget(i).minimumSizeHint().height()
              for i in range(tabs.count())}
    assert max(floors.values()) <= 160, floors
    w.close()


def test_no_orphan_dock_tab_bar_peeks_over_the_status_bar(qapp):
    """tabifyDockWidget can leave a stale bar for a group behind; it must
    not show through above the status bar."""
    from PySide6.QtWidgets import QTabBar
    w = _shown(qapp)
    for _ in range(4):
        qapp.processEvents()
    status_top = w.statusBar().geometry().top()
    peeking = [[bar.tabText(i) for i in range(bar.count())]
               for bar in w.findChildren(QTabBar)
               if bar.parent() is w and bar.isVisible()
               and bar.geometry().top() < status_top < bar.geometry().bottom()]
    assert peeking == []
    w.close()


def test_a_collapsed_side_group_hides_its_tab_bar(qapp):
    """Collapsing Model Explorer | Part Library leaves a strip one title
    bar wide; their tab bar must not stick out over the canvas (it showed
    as a clipped "art Library < >" strip), and must come back on restore."""
    from PySide6.QtWidgets import QTabBar
    w = _shown(qapp)

    def bar():
        return next(b for b in w.findChildren(QTabBar) if b.parent() is w
                    and "Part Library" in [b.tabText(i) for i in range(b.count())])

    def toggle(prefix):
        button = w._dock_chrome_entries[w._explorer_dock]["min_btn"]
        assert button.accessibleName().startswith(prefix)
        button.click()
        for _ in range(4):
            qapp.processEvents()

    assert bar().geometry().height() > 0
    toggle("Collapse")
    assert bar().geometry().height() == 0
    toggle("Expand")
    assert bar().geometry().height() > 0
    w._dirty = False
    w.close()


# ---------------------------------------------------------------------
# One full-height tabbed slot per side, free side resize
# ---------------------------------------------------------------------

def _visible_bar_for(w, title):
    from PySide6.QtWidgets import QTabBar
    bars = [b for b in w.findChildren(QTabBar)
            if b.parent() is w and b.isVisible()
            and title in [b.tabText(i) for i in range(b.count())]]
    return bars[0] if bars else None


def _active_tab(w, side_title):
    bar = _visible_bar_for(w, side_title)
    assert bar is not None
    return bar.tabText(bar.currentIndex())


def test_side_slots_stay_one_tab_group_when_panels_move_between_sides(qapp):
    w = _shown(qapp)
    assert not w.isDockNestingEnabled()
    inspector, explorer = w._inspector_dock, w._explorer_dock
    library, advisor = w._library_dock, w._advisor_dock

    w._dock_to_area(inspector, Qt.DockWidgetArea.LeftDockWidgetArea)
    _pump(qapp, 8)
    assert w.dockWidgetArea(inspector) == Qt.DockWidgetArea.LeftDockWidgetArea
    left_tabs = set(w.tabifiedDockWidgets(explorer))
    assert {inspector, library} <= left_tabs
    assert _active_tab(w, "Inspector") == "Inspector"
    entry = w._dock_chrome_entries[inspector]
    assert entry["edge"] == "left"
    assert entry["min_btn"].text() == "◂"

    w._show_advisor()
    _pump(qapp, 8)
    w._dock_to_area(inspector, Qt.DockWidgetArea.RightDockWidgetArea)
    _pump(qapp, 8)
    assert w.dockWidgetArea(inspector) == Qt.DockWidgetArea.RightDockWidgetArea
    assert inspector in w.tabifiedDockWidgets(advisor)
    assert _active_tab(w, "Inspector") == "Inspector"
    entry = w._dock_chrome_entries[inspector]
    assert entry["edge"] == "right"
    assert entry["min_btn"].text() == "▸"

    # Dragging Explorer from left to right joins that side's one slot too.
    w._dock_to_area(explorer, Qt.DockWidgetArea.RightDockWidgetArea)
    _pump(qapp, 8)
    assert w.dockWidgetArea(explorer) == Qt.DockWidgetArea.RightDockWidgetArea
    assert explorer in w.tabifiedDockWidgets(advisor)
    assert explorer in w.tabifiedDockWidgets(inspector)
    assert _active_tab(w, "Model Explorer") == "Model Explorer"
    assert w._dock_chrome_entries[explorer]["edge"] == "right"
    w._dirty = False
    w.close()


def test_moving_between_sides_remembers_per_edge_widths(qapp):
    w = _shown(qapp)
    inspector, explorer = w._inspector_dock, w._explorer_dock
    w.resizeDocks([inspector], [460], Qt.Orientation.Horizontal)
    w.resizeDocks([explorer], [280], Qt.Orientation.Horizontal)
    _pump(qapp, 8)
    left_width = w._side_slot_width("left")
    right_width = w._side_slot_width("right")
    assert left_width > 250 and right_width > 420

    w._dock_to_area(inspector, Qt.DockWidgetArea.LeftDockWidgetArea)
    _pump(qapp, 10)
    assert abs(w._side_slot_width("left") - left_width) <= 16
    assert w._side_width_memory()["right"] >= right_width - 16

    w._dock_to_area(inspector, Qt.DockWidgetArea.RightDockWidgetArea)
    _pump(qapp, 10)
    assert abs(w._side_slot_width("right") - right_width) <= 20
    assert w._side_width_memory()["right"] >= right_width - 16
    w._dirty = False
    w.close()


def test_side_slot_compresses_expands_and_survives_tab_switching(qapp):
    from pathlib import Path

    from raptor.core.fileio.rbd import load_rbd

    gold = Path(__file__).resolve().parents[1] / "golden" / "Phasing3" / "input.rbd"
    w = _shown(qapp)
    w._load_into_app(load_rbd(str(gold)), None)
    _pump(qapp, 8)
    w._show_advisor()
    _pump(qapp, 8)
    inspector, advisor = w._inspector_dock, w._advisor_dock
    floor = w._side_dock_min_width()
    assert floor < 200
    assert inspector.minimumWidth() == floor
    assert advisor.minimumWidth() == floor

    bar = _visible_bar_for(w, "Inspector")
    assert bar is not None and bar.count() >= 2
    for index in range(bar.count()):
        bar.setCurrentIndex(index)
        _pump(qapp, 4)
        assert inspector.minimumWidth() == floor
        assert advisor.minimumWidth() == floor
        assert w._side_slot_width("right") > 300

    w.resizeDocks([inspector], [150], Qt.Orientation.Horizontal)
    _pump(qapp, 8)
    small = w._side_slot_width("right")
    assert 110 <= small <= 190, small
    assert w.centralWidget().width() > 300

    w.resizeDocks([inspector], [520], Qt.Orientation.Horizontal)
    _pump(qapp, 8)
    large = w._side_slot_width("right")
    assert large >= 500, large
    assert w.centralWidget().width() > 200

    explorer = w._explorer_dock
    w.resizeDocks([explorer], [150], Qt.Orientation.Horizontal)
    _pump(qapp, 8)
    assert w._side_slot_width("left") <= 190
    w.resizeDocks([explorer], [320], Qt.Orientation.Horizontal)
    _pump(qapp, 8)
    assert w._side_slot_width("left") >= 300
    w._dirty = False
    w.close()


def test_moved_side_dock_layout_round_trips_and_reset_restores_sides(qapp):
    w = _shown(qapp)
    inspector = w._inspector_dock
    library = w._library_dock
    w._dock_to_area(inspector, Qt.DockWidgetArea.LeftDockWidgetArea)
    _pump(qapp, 8)
    w._dock_to_area(library, Qt.DockWidgetArea.RightDockWidgetArea)
    _pump(qapp, 8)
    assert w.dockWidgetArea(inspector) == Qt.DockWidgetArea.LeftDockWidgetArea
    assert w.dockWidgetArea(library) == Qt.DockWidgetArea.RightDockWidgetArea
    blob = json.loads(json.dumps(w._layout_blob()))

    w2 = _shown(qapp)
    assert w2._apply_layout_blob(blob) is True
    _pump(qapp, 12)
    i2, e2, l2 = w2._inspector_dock, w2._explorer_dock, w2._library_dock
    assert w2.dockWidgetArea(i2) == Qt.DockWidgetArea.LeftDockWidgetArea
    assert w2.dockWidgetArea(l2) == Qt.DockWidgetArea.RightDockWidgetArea
    assert i2 in w2.tabifiedDockWidgets(e2)
    assert w2._dock_chrome_entries[i2]["edge"] == "left"
    assert w2._dock_chrome_entries[l2]["edge"] == "right"

    w2.reset_layout()
    _pump(qapp, 12)
    assert w2.dockWidgetArea(i2) == Qt.DockWidgetArea.RightDockWidgetArea
    assert w2.dockWidgetArea(l2) == Qt.DockWidgetArea.LeftDockWidgetArea
    assert l2 in w2.tabifiedDockWidgets(e2)
    assert w2._dock_chrome_entries[i2]["edge"] == "right"
    assert w2._dock_chrome_entries[e2]["edge"] == "left"
    for x in (w, w2):
        x._dirty = False
        x.close()


def test_narrow_window_compact_policy_collapses_moved_side_slots(qapp):
    w = _shown(qapp)
    inspector, explorer = w._inspector_dock, w._explorer_dock
    w._dock_to_area(inspector, Qt.DockWidgetArea.LeftDockWidgetArea)
    _pump(qapp, 8)
    w.resize(900, 900)
    _pump(qapp, 10)
    assert w._compact_forced
    assert w._dock_chrome_entries[inspector]["collapsed"] is True
    assert w._dock_chrome_entries[explorer]["collapsed"] is True
    assert inspector.widget().isHidden()
    assert explorer.widget().isHidden()
    # nothing is left on the right to collapse
    assert w._compact_collapsed == {"left"}
    w.resize(1500, 900)
    _pump(qapp, 10)
    assert not w._compact_forced
    assert w._dock_chrome_entries[inspector]["collapsed"] is False
    assert w._dock_chrome_entries[explorer]["collapsed"] is False
    assert not inspector.widget().isHidden()
    assert not explorer.widget().isHidden()
    w._dirty = False
    w.close()


def test_titlebar_drag_between_sides_tabifies_and_raises(qapp):
    from PySide6.QtCore import QEvent, QPoint, QPointF
    from PySide6.QtGui import QMouseEvent

    w = _shown(qapp)
    inspector, explorer = w._inspector_dock, w._explorer_dock
    titlebar = inspector.titleBarWidget()
    start = titlebar.mapToGlobal(titlebar.rect().center())
    target = w.mapToGlobal(QPoint(30, w.height() // 4))
    local = QPointF(titlebar.rect().center())
    for event_type, global_pos, button, buttons in (
            (QEvent.Type.MouseButtonPress, start,
             Qt.MouseButton.LeftButton, Qt.MouseButton.LeftButton),
            (QEvent.Type.MouseMove, target,
             Qt.MouseButton.NoButton, Qt.MouseButton.LeftButton),
            (QEvent.Type.MouseButtonRelease, target,
             Qt.MouseButton.LeftButton, Qt.MouseButton.NoButton)):
        event = QMouseEvent(event_type, local, QPointF(global_pos), button,
                            buttons, Qt.KeyboardModifier.NoModifier)
        titlebar.event(event)
        _pump(qapp, 3)
    assert w.dockWidgetArea(inspector) == Qt.DockWidgetArea.LeftDockWidgetArea
    assert inspector in w.tabifiedDockWidgets(explorer)
    assert _active_tab(w, "Inspector") == "Inspector"
    assert w._dock_chrome_entries[inspector]["edge"] == "left"
    w._dirty = False
    w.close()


def test_dock_titlebar_context_menu_moves_panel_between_sides(qapp):
    w = _shown(qapp)
    inspector, explorer = w._inspector_dock, w._explorer_dock
    menu = w._dock_context_menu(inspector)
    actions = {a.text(): a for a in menu.actions()}
    assert "Move to Left Dock" in actions
    assert "Move to Right Dock" in actions
    actions["Move to Left Dock"].trigger()
    menu.deleteLater()
    _pump(qapp, 8)
    assert w.dockWidgetArea(inspector) == Qt.DockWidgetArea.LeftDockWidgetArea
    assert inspector in w.tabifiedDockWidgets(explorer)
    assert _active_tab(w, "Inspector") == "Inspector"
    w._dirty = False
    w.close()


# --- Edge rules: side panels left/right, bottom panels at the bottom ----


def test_a_side_panel_sent_to_the_bottom_docks_on_a_side(qapp):
    w = _shown(qapp)
    dock = w._inspector_dock
    right = Qt.DockWidgetArea.RightDockWidgetArea
    left = Qt.DockWidgetArea.LeftDockWidgetArea
    assert dock.allowedAreas() == (left | right)
    w.addDockWidget(Qt.DockWidgetArea.BottomDockWidgetArea, dock)
    _pump(qapp)
    assert w.dockWidgetArea(dock) in (left, right)
    w._dirty = False
    w.close()


def test_a_bottom_panel_stays_at_the_bottom(qapp):
    w = _shown(qapp)
    bottom = Qt.DockWidgetArea.BottomDockWidgetArea
    for dock in (w._results_dock, w._data_tables_dock, w._run_dock):
        assert dock.allowedAreas() == bottom
        w.addDockWidget(Qt.DockWidgetArea.RightDockWidgetArea, dock)
        _pump(qapp)
        assert w.dockWidgetArea(dock) == bottom
    w._dirty = False
    w.close()


def test_dropping_a_floating_panel_respects_its_edges(qapp):
    from PySide6.QtCore import QPoint
    w = _shown(qapp)
    left = Qt.DockWidgetArea.LeftDockWidgetArea
    bottom = Qt.DockWidgetArea.BottomDockWidgetArea
    frame = w.frameGeometry()
    near_bottom_left = QPoint(frame.left() + 40, frame.bottom() - 10)
    inspector = w._inspector_dock
    inspector.setFloating(True)
    _pump(qapp)
    w._finish_dock_titlebar_drag(inspector, near_bottom_left)
    _pump(qapp)
    assert not inspector.isFloating()
    assert w.dockWidgetArea(inspector) == left
    results = w._results_dock
    results.setFloating(True)
    _pump(qapp)
    w._finish_dock_titlebar_drag(results, near_bottom_left)
    _pump(qapp)
    assert not results.isFloating()
    assert w.dockWidgetArea(results) == bottom
    w._dirty = False
    w.close()


def test_the_title_bar_menu_offers_only_allowed_edges(qapp):
    w = _shown(qapp)
    texts = [a.text() for a in
             w._dock_context_menu(w._explorer_dock).actions()]
    assert texts[:2] == ["Move to Left Dock", "Move to Right Dock"]
    assert "Move to Bottom Dock" not in texts
    assert "Move to Left Dock" not in [
        a.text() for a in w._dock_context_menu(w._results_dock).actions()]
    w._results_dock.setFloating(True)
    _pump(qapp)
    assert [a.text() for a in
            w._dock_context_menu(w._results_dock).actions()
            if a.text()][0] == "Dock at Bottom"
    w._dirty = False
    w.close()


def test_a_floating_panel_shrinks_freely_and_redocks_with_its_minimum(qapp):
    from raptor.gui.resources.design_tokens import px
    w = _shown(qapp)
    dock = w._data_tables_dock
    content = dock.widget()
    docked_min = content.minimumSize()
    dock.setFloating(True)
    _pump(qapp)
    dock.resize(10, 10)
    _pump(qapp)
    fw, fh = w.FLOAT_MIN_SIZE
    assert dock.width() <= int(px(fw)) + 1
    assert dock.height() <= int(px(fh)) + 1
    dock.setFloating(False)
    _pump(qapp)
    assert content.minimumSize() == docked_min
    w._dirty = False
    w.close()


def test_an_old_layout_with_a_side_panel_at_the_bottom_is_corrected(qapp):
    w = _shown(qapp)
    dock = w._explorer_dock
    # What restoreState() of a layout saved before the edge rules does.
    w._add_dock_widget_raw(Qt.DockWidgetArea.BottomDockWidgetArea, dock)
    _pump(qapp)
    w._apply_dock_home_rules()
    _pump(qapp)
    assert w.dockWidgetArea(dock) in (Qt.DockWidgetArea.LeftDockWidgetArea,
                                      Qt.DockWidgetArea.RightDockWidgetArea)
    w._dirty = False
    w.close()


def test_dropping_data_tables_at_the_bottom_keeps_one_tabbed_strip(qapp):
    from PySide6.QtCore import QPoint
    w = _shown(qapp)
    tables, results = w._data_tables_dock, w._results_dock
    tables.setFloating(True)
    _pump(qapp)
    frame = w.frameGeometry()
    w._finish_dock_titlebar_drag(
        tables, QPoint(frame.center().x(), frame.bottom() - 10))
    _pump(qapp)
    assert not tables.isFloating()
    assert tables in w.tabifiedDockWidgets(results)
    w._dirty = False
    w.close()


def test_a_narrow_window_leaves_a_closed_panel_alone(qapp):
    """A hidden Breakpoints dock shares the left slot. The narrow-window
    collapse pinned its height (the window's minimum then grew taller
    than the screen) and widening again showed it as the front tab."""
    w = _shown(qapp)
    bp = w._breakpoints_dock
    assert bp.isHidden()
    w.resize(900, 700)
    _pump(qapp, 8)
    assert w.minimumHeight() <= 700
    assert w.minimumSizeHint().height() <= 700
    w.resize(1500, 900)
    _pump(qapp, 8)
    assert bp.isHidden()
    assert w.height() <= 950
    w._dirty = False
    w.close()


def test_moving_a_minimised_panel_restores_it_on_its_new_side(qapp):
    w = _shown(qapp)
    dock = w._inspector_dock
    w._set_dock_collapsed("right", True)
    _pump(qapp)
    w._move_dock_to_edge(dock, "left")
    _pump(qapp, 6)
    assert w.dockWidgetArea(dock) == Qt.DockWidgetArea.LeftDockWidgetArea
    assert w._dock_chrome_entries[w._inspector_dock]["collapsed"] is False
    assert dock.widget().isVisible()
    assert dock.width() > 100
    w._dirty = False
    w.close()


def test_every_panel_title_bar_menu_has_actions(qapp):
    w = _shown(qapp)
    for dock in (w._explorer_dock, w._inspector_dock, w._results_dock,
                 w._data_tables_dock, w._run_dock):
        texts = [a.text() for a in w._dock_context_menu(dock).actions()]
        assert "Reset Panels" in texts
    assert "Float Window" in [
        a.text() for a in w._dock_context_menu(w._results_dock).actions()]
    w._dirty = False
    w.close()


# -- the side docks' first widths (#874) -------------------------------------

def _app_window(size=(1600, 950)):
    from raptor.gui.ui.main_window import MainWindow
    w = MainWindow()
    w._clamp_to_screens = lambda: None    # the test screen is 800 px wide
    w.enable_layout_persistence()
    w.resize(*size)
    w.show()
    QTest.qWait(150)
    return w


def _side_widths(w):
    return tuple(w._front_panel(e).width() for e in ("left", "right"))


def _close(w):
    w._dirty = False
    w.close()
    QTest.qWait(20)


def test_the_side_docks_open_at_their_width_with_no_model(qapp):
    from raptor.gui.ui import settings
    settings.remove("layout/docks")
    settings.remove("layout/window_geometry")
    w = _app_window()
    assert w._rbd is None
    assert all(abs(a - b) <= 4 for a, b in zip(_side_widths(w), (320, 400)))
    _close(w)
    again = _app_window()
    assert all(abs(a - b) <= 4 for a, b in zip(_side_widths(again), (320, 400)))
    _close(again)


@pytest.mark.parametrize("dragged", [False, True])
def test_a_width_stuck_at_the_floor_recovers_unless_it_was_chosen(
        qapp, dragged):
    import json
    from raptor.gui.ui import settings
    settings.remove("layout/docks")
    settings.remove("layout/window_geometry")
    w = _app_window()
    w._resize_docks([w._inspector_dock], [120], Qt.Orientation.Horizontal)
    QTest.qWait(50)
    w._side_width_memory()["right"] = None
    if dragged:
        w._on_docks_resized_by_user(["right"])
    stuck = _side_widths(w)[1]
    assert stuck <= 125
    _close(w)
    saved = json.loads(settings.get("layout/docks"))["side_widths"]
    assert ("right" in saved) == dragged
    again = _app_window()
    assert abs(_side_widths(again)[1] - (stuck if dragged else 400)) <= 4
    _close(again)


def test_a_window_closed_before_its_first_layout_pass_is_left_alone(qapp):
    import shiboken6
    w = MainWindow()
    w.show()
    docks = [w._explorer_dock, w._inspector_dock, w._library_dock]
    for dock in docks:
        shiboken6.delete(dock)
    w._give_side_docks_room()       # used to raise RuntimeError
