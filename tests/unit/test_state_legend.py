"""The canvas state-colour legend: shown only while a Debug session or an
animated run colours the blocks, read from the live colour table, along the
bottom-left of the viewport and clear of the minimap, never part of the
scene."""
from __future__ import annotations

import os
from pathlib import Path

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

REPO = Path(__file__).resolve().parent.parent.parent
MODEL = str(REPO / "new_docs" / "models" / "Bakery1.rbds")


@pytest.fixture(scope="module")
def qapp():
    from PySide6.QtWidgets import QApplication
    yield QApplication.instance() or QApplication([])


@pytest.fixture(autouse=True)
def _clean_settings():
    from PySide6.QtCore import QSettings
    QSettings().clear()
    yield
    QSettings().clear()


@pytest.fixture
def win(qapp):
    from raptor.core.fileio.rbds import load_rbds
    from raptor.gui.ui.main_window import MainWindow
    w = MainWindow()
    w._load_into_app(load_rbds(MODEL), MODEL)
    w.show()
    qapp.processEvents()
    w._dirty = False
    yield w
    w._invalidate_step_session()
    w._dirty = False
    w.close()
    w.deleteLater()
    qapp.processEvents()


def _shown(view) -> bool:
    return view.state_legend_shown()


def test_hidden_by_default(win):
    view = win._diagram_dock.view
    assert not _shown(view)
    assert win._state_legend_action.isChecked()


def test_shown_during_debug_and_hidden_after(qapp, win):
    view = win._diagram_dock.view
    win._step_action.trigger()
    qapp.processEvents()
    assert win._step_session is not None
    assert _shown(view)
    win._invalidate_step_session()
    qapp.processEvents()
    assert not _shown(view)


def test_shown_during_animation_hidden_when_it_ends(win):
    view = win._diagram_dock.view
    view.update_live_states(view.blocks)       # what the animated run paints
    assert _shown(view)
    view.clear_live_states()
    assert not _shown(view)


def test_hidden_when_the_model_closes(win):
    from raptor.core.fileio.rbds import load_rbds
    view = win._diagram_dock.view
    view.update_live_states(view.blocks)
    assert _shown(view)
    view.load_rbd(load_rbds(MODEL))
    assert not _shown(view)


def test_shown_for_failure_effects_view(win):
    view = win._diagram_dock.view
    view.set_fev_view_open(True)
    view.update_live_states(view.blocks)     # as opening the view does
    assert _shown(view)
    view.update_live_states(view.blocks)
    assert _shown(view)
    view.set_fev_view_open(False)
    view.clear_live_states()
    assert not _shown(view)


def test_view_toggle_hides_shows_and_persists(qapp, win):
    from raptor.gui.ui import settings
    view = win._diagram_dock.view
    view.update_live_states(view.blocks)
    assert _shown(view)
    win._state_legend_action.setChecked(False)      # mid-session
    assert not _shown(view)
    assert settings.get_bool("appearance/state_legend", True) is False
    win._state_legend_action.setChecked(True)
    assert _shown(view)
    win._state_legend_action.setChecked(False)
    view.clear_live_states()
    view.update_live_states(view.blocks)
    assert not _shown(view), "the setting holds for the next session"


def test_entries_cover_block_and_unique_state_colours(win):
    from PySide6.QtGui import QColor

    from raptor.gui.resources.design_tokens import APPENDIX_D_STATE_COLOURS
    from raptor.gui.ui.diagram_live import LiveOverlayMixin
    from raptor.gui.ui.state_legend import ORDER, legend_entries
    table = LiveOverlayMixin._LIVE_STATE_COLOURS
    entries = legend_entries()
    by_key = {k: c for k, _l, c in entries}
    # Every block state is still listed, with its own colour.
    assert dict(table).items() <= by_key.items()
    # Node/hierarchy and event states with a colour of their own are listed
    # too: the yellow hierarchy in FEV is Degraded, not PMhold's gold.
    assert by_key["Degraded"] == APPENDIX_D_STATE_COLOURS["degraded"]
    assert by_key["Armed"] == LiveOverlayMixin._EVENT_STATE_COLOURS["Armed"]
    # One entry per colour: shared states (down node, failed block) stay one
    # swatch instead of repeating. The Phased marker is the one striped
    # hatch entry rather than a plain fill colour.
    plain = [(k, c) for k, _l, c in entries if k != "Phased"]
    assert len({QColor(c).name() for _k, c in plain}) == len(plain)
    assert "Phased" in [k for k, _l, _c in entries]
    assert all(label for _k, label, _c in entries)
    # Stress shades are all present from the live colour tables.
    by_label = {lbl: k for k, lbl, _c in entries}
    assert "Under-stress" in by_label and "Over-stress" in by_label
    assert "Standby under-stress" in by_label
    assert "Standby over-stress" in by_label
    # Every distinct live colour in every table is represented, not just a
    # hand-maintained subset.
    plain_colours = {QColor(c).name() for _k, c in plain}
    for live_table in (table,
                       LiveOverlayMixin._NODE_STATE_COLOURS,
                       LiveOverlayMixin._EVENT_STATE_COLOURS,
                       LiveOverlayMixin._STRESS_COLOURS,
                       LiveOverlayMixin._STANDBY_STRESS_COLOURS):
        assert {QColor(c).name() for c in live_table.values()} <= plain_colours
    # a state added to the table without a place in ORDER still gets an entry
    assert set(ORDER) <= set(table)
    view = win._diagram_dock.view
    view.update_live_states(view.blocks)
    assert view._state_legend.entries == entries


def test_positioned_along_the_bottom_left_after_resize(qapp, win):
    view = win._diagram_dock.view
    view.update_live_states(view.blocks)
    for size in ((1000, 700), (700, 500)):
        win.resize(*size)
        qapp.processEvents()
        vp = view.viewport().geometry()
        g = view._state_legend.geometry()
        assert vp.contains(g)
        assert g.left() - vp.left() <= 12
        assert vp.bottom() - g.bottom() <= 12
        assert g.right() < vp.center().x() + g.width()   # left-aligned


# -- clear of the navigation minimap -------------------------------------


@pytest.fixture
def every_entry(monkeypatch):
    """A legend as wide as a run's: in Failure Effects View it lists only
    what the level shows, and a short one never meets the minimap."""
    from raptor.gui.ui import state_legend
    monkeypatch.setattr(state_legend, "_on_canvas",
                        lambda view, entries: entries)


def _overflow_the_canvas(view, qapp) -> None:
    """Zoom in until the diagram spills out of the canvas, so the minimap
    comes on screen (it hides while everything fits)."""
    view.zoom_by(4.0)
    view._minimap._refresh()
    qapp.processEvents()
    assert view._minimap.isVisible()


def _assert_clear_of_the_minimap(view) -> None:
    """The legend runs along the bottom edge from the left; the minimap
    lifts itself above the strip and stays inside the viewport."""
    vp = view.viewport().geometry()
    minimap, legend = view._minimap.geometry(), view._state_legend.geometry()
    assert not minimap.intersects(legend), "the legend covers the minimap"
    assert minimap.bottom() < legend.top()
    assert vp.contains(legend)
    assert legend.left() - vp.left() <= 12                 # left-aligned
    assert vp.bottom() - legend.bottom() <= 12
    assert vp.contains(minimap)


def test_the_legend_and_minimap_do_not_meet_in_failure_effects_view(
        qapp, win, every_entry):
    """FEV colours the blocks, so it shows the legend along the bottom
    edge, where the minimap used to be drawn over it."""
    view = win._diagram_dock.view
    view.set_fev_view_open(True)
    view.update_live_states(view.blocks)     # as opening the view does
    _overflow_the_canvas(view, qapp)
    qapp.processEvents()
    assert _shown(view)
    _assert_clear_of_the_minimap(view)


def test_showing_the_legend_lifts_an_already_visible_minimap(
        qapp, win, every_entry):
    """Opening FEV (View > State colour legend takes the same path) on a
    zoomed canvas shows the legend beside a minimap that is already up:
    the lift must happen at once, not on the minimap's next poll."""
    view = win._diagram_dock.view
    _overflow_the_canvas(view, qapp)
    qapp.processEvents()
    assert not _shown(view)
    corner_bottom = view._minimap.geometry().bottom()
    view.set_fev_view_open(True)
    view.update_live_states(view.blocks)     # as opening the view does
    qapp.processEvents()
    assert _shown(view)
    _assert_clear_of_the_minimap(view)
    assert view._minimap.geometry().bottom() < corner_bottom


def test_the_legend_and_minimap_do_not_meet_during_a_run(qapp, win):
    """Same collision in an animated run or a Debug session."""
    view = win._diagram_dock.view
    view.update_live_states(view.blocks)
    _overflow_the_canvas(view, qapp)
    qapp.processEvents()
    assert _shown(view)
    _assert_clear_of_the_minimap(view)


def test_a_minimap_that_appears_later_lifts_above_the_legend(
        qapp, win, every_entry):
    """The minimap shows and hides on its own poll while the legend stays
    up, so it must step above the legend when it takes the corner."""
    view = win._diagram_dock.view
    view.set_fev_view_open(True)
    view.update_live_states(view.blocks)     # as opening the view does
    qapp.processEvents()
    assert _shown(view)
    assert not view._minimap.isVisible()
    _overflow_the_canvas(view, qapp)
    qapp.processEvents()
    _assert_clear_of_the_minimap(view)


def test_the_minimap_returns_to_its_corner_when_the_legend_leaves(
        qapp, win, every_entry):
    view = win._diagram_dock.view
    view.set_fev_view_open(True)
    view.update_live_states(view.blocks)     # as opening the view does
    _overflow_the_canvas(view, qapp)
    qapp.processEvents()
    assert view._minimap.isVisible()
    raised = view._minimap.geometry().bottom()
    # The legend leaves while the minimap stays: ending the run, or View >
    # State colour legend turned off mid-session.
    view.set_fev_view_open(False)
    view.clear_live_states()
    qapp.processEvents()
    assert not _shown(view)
    vp = view.viewport().geometry()
    g = view._minimap.geometry()
    assert g.bottom() > raised
    assert vp.bottom() - g.bottom() <= 12


def test_a_wide_canvas_leaves_the_minimap_on_the_bottom_edge(qapp):
    """With room beside the strip the minimap is not lifted: it stays in
    its corner, on the same bottom edge as the legend."""
    from raptor.core.fileio.rbds import load_rbds
    from raptor.gui.ui.diagram import DiagramDock
    from raptor.gui.ui.state_legend import StateLegend

    dock = DiagramDock()
    # Wide enough for the expanded stress/phase legend beside the
    # minimap even with the larger platform font metrics.
    dock.resize(1800, 700)
    dock.show()
    view = dock.view
    view.load_rbd(load_rbds(MODEL))
    legend = view._state_legend = StateLegend(view)
    legend.show()
    view.scale(20, 20)
    view._user_zoomed = True
    view._minimap._refresh()
    qapp.processEvents()
    vp = view.viewport().geometry()
    minimap, g = view._minimap.geometry(), legend.geometry()
    assert view._minimap.isVisible()
    assert g.right() < minimap.left()             # room between them
    assert vp.bottom() - minimap.bottom() <= 12   # minimap in the corner
    assert vp.bottom() - g.bottom() <= 12
    dock.close()


def test_the_stack_is_right_after_a_hidden_window_frame(
        qapp, win, every_entry):
    """A live frame while the window is not on screen still places the
    overlays for the window that comes back."""
    view = win._diagram_dock.view
    view.set_fev_view_open(True)
    view.update_live_states(view.blocks)     # as opening the view does
    _overflow_the_canvas(view, qapp)
    qapp.processEvents()
    win.hide()
    qapp.processEvents()
    view._state_legend.refresh()      # what a live frame does
    win.show()
    qapp.processEvents()
    _assert_clear_of_the_minimap(view)


def test_the_legend_keeps_the_bottom_edge_on_a_crowded_canvas(qapp, win):
    """A canvas too short above the legend still shows it whole: the
    minimap is pushed to the top edge rather than the legend moving."""
    view = win._diagram_dock.view
    view.set_fev_view_open(True)
    view.update_live_states(view.blocks)     # as opening the view does
    qapp.processEvents()
    legend, minimap = view._state_legend, view._minimap
    vp = view.viewport().geometry()
    # A legend tall enough to leave no room for the minimap above it, and
    # reaching across the minimap's column as a wrapped legend does.
    legend.setGeometry(vp.left() + 6, vp.top() + 6,
                       vp.width() - 12, vp.height() - 12)
    minimap.show()
    minimap._reposition()
    g = minimap.geometry()
    assert vp.contains(g)
    assert g.top() == vp.top() + 10


def test_does_not_move_or_disappear_when_the_canvas_pans(qapp, win):
    """A viewport child is scrolled with the scene by QGraphicsView; the
    legend is a child of the view so a pan must leave it where it is."""
    view = win._diagram_dock.view
    view.update_live_states(view.blocks)
    legend = view._state_legend
    before = legend.geometry()
    view.horizontalScrollBar().setValue(
        view.horizontalScrollBar().value() + 250)
    view.verticalScrollBar().setValue(
        view.verticalScrollBar().value() + 150)
    assert legend.geometry() == before
    # Zooming in can bring the minimap on screen, and it then lifts above
    # the legend; the legend must still be shown whole, on the canvas.
    view.zoom_by(1.5)
    qapp.processEvents()
    assert _shown(view)
    assert view.viewport().geometry().contains(legend.geometry())


def test_transparent_to_mouse_and_not_in_the_scene(win):
    from PySide6.QtCore import Qt
    view = win._diagram_dock.view
    before = len(view._scene.items())
    view.update_live_states(view.blocks)
    legend = view._state_legend
    assert legend.testAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
    assert legend.parent() is view
    assert len(view._scene.items()) == before
    assert legend not in [i for i in view._scene.items()
                          if hasattr(i, "widget") and i.widget() is legend]


def test_legend_paints_stress_entries_and_the_striped_phased_swatch(
        qapp, every_entry):
    from raptor.gui.ui.state_legend import StateLegend, legend_entries
    from raptor.gui.ui.diagram import DiagramView
    v = DiagramView()
    legend = StateLegend(v)
    legend.entries = legend_entries(v)
    legend.resize(1200, 48)
    pixmap = legend.grab()
    assert not pixmap.isNull()
    labels = [label for _k, label, _c in legend.entries]
    assert "Under-stress" in labels and "Over-stress" in labels
    assert "Phased" in labels
    # The Failure Effects View dependency cross-hatch is keyed only while
    # that view is open.
    v._fev_view_open = True
    legend.entries = legend_entries(v)
    assert "Induced by dependency" in [label for _k, label, _c in legend.entries]
    assert not legend.grab().isNull()
    v._fev_view_open = False
    assert "Induced by dependency" not in [
        label for _k, label, _c in legend_entries(v)]


def test_the_legend_stays_in_the_viewport_with_every_entry(
        qapp, win, every_entry):
    """All live colours plus the hatches fit on the narrowest canvas the
    app allows: wrapping grows upwards, never past the viewport."""
    view = win._diagram_dock.view
    view.update_live_states(view.blocks)
    view.set_fev_view_open(True)
    view.update_live_states(view.blocks)     # as opening the view does
    qapp.processEvents()
    for size in ((1600, 1000), (1000, 700), (700, 500)):
        win.resize(*size)
        qapp.processEvents()
        vp = view.viewport().geometry()
        legend = view._state_legend.geometry()
        assert vp.contains(legend), (size, vp, legend)


def test_a_hierarchical_level_legend_explains_both_shared_meanings(qapp):
    """Hierarchy ovals reuse block colours but mean Good/Down/PM; the
    legend must not label an oval green only as Running."""
    from raptor.core.fileio.rbd import load_rbd
    from raptor.gui.ui.diagram import DiagramDock
    repo = Path(__file__).resolve().parent.parent.parent
    d = DiagramDock()
    d.resize(1000, 700)
    d.show()
    v = d.view
    v.load_rbd(load_rbd(str(repo / "tests" / "golden" /
                            "HierarchyExample" / "input.rbd")))
    v.update_live_states(v.blocks)
    qapp.processEvents()
    labels = [label for _k, label, _c in v._state_legend.entries]
    assert "Running / Good (hierarchy)" in labels
    assert "Failed, in repair / Down (hierarchy)" in labels
    assert "Maintenance / PM (hierarchy)" in labels
    # Unique hierarchy/event colours stay listed too.
    assert "Degraded" in labels and "Event armed" in labels
    d.close()


# -- clear of the diagram --------------------------------------------------


@pytest.fixture
def arms(qapp):
    """Hexa1, whose six arms make it taller than the canvas is wide for it."""
    from raptor.core.fileio.rbds import load_rbds
    from raptor.gui.ui.main_window import MainWindow
    model = str(REPO / "new_docs" / "models" / "Hexa1.rbds")
    w = MainWindow()
    w.resize(1600, 1000)
    w._load_into_app(load_rbds(model), model)
    w.show()
    qapp.processEvents()
    yield w._diagram_dock.view
    w._dirty = False
    w.close()
    w.deleteLater()
    qapp.processEvents()


def _under_the_legend(view) -> list[str]:
    legend = view._state_legend.geometry().translated(
        -view.viewport().geometry().topLeft())
    return [view.blocks[bid].name for bid, item in view._block_items.items()
            if view.mapFromScene(item.sceneBoundingRect()).boundingRect()
            .intersects(legend)]


def test_a_fitted_diagram_makes_room_for_the_legend(qapp, arms, every_entry):
    """#783: Failure Effects View drew its legend over Arm_6."""
    fitted = arms.zoom_percent()
    arms.set_fev_view_open(True)
    qapp.processEvents()
    assert not _under_the_legend(arms)
    assert fitted * 0.8 < arms.zoom_percent() < fitted
    for fit in (arms.fit_all, arms.reset_zoom):
        fit()
        assert not _under_the_legend(arms)
    arms.window().resize(1400, 900)
    qapp.processEvents()
    assert not _under_the_legend(arms)


@pytest.mark.parametrize("move", ["zoom", "pan"])
def test_the_legend_does_not_move_a_view_the_user_placed(qapp, arms, move):
    if move == "zoom":
        arms.zoom_by(1.1)
    else:
        bar = arms.verticalScrollBar()
        bar.setValue(bar.value() - 40)
    before = arms.transform(), arms.verticalScrollBar().value()
    arms.set_fev_view_open(True)
    qapp.processEvents()
    assert (arms.transform(), arms.verticalScrollBar().value()) == before
