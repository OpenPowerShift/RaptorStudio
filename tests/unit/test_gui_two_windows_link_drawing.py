"""Two open models keep their own page flow and link style.

Every window lives in one process. The canvas's page-flow direction and
link style were module-wide, so the window drawn last decided them: moving
an element in the other one drew its links by the wrong model's setting."""
from __future__ import annotations

import pytest
from PySide6.QtWidgets import QApplication

pytestmark = pytest.mark.gui

MODEL = "new_docs/models/Hospital4.rbds"


@pytest.fixture
def windows():
    from raptor.gui.ui import settings
    from raptor.gui.ui.main_window import MainWindow
    QApplication.instance() or QApplication([])
    settings.set_value("startup/show_start_page", False)
    made = []

    def make(model=MODEL):
        w = MainWindow()
        w.resize(1400, 900)
        w.show()
        w._open_path(model)
        QApplication.processEvents()
        made.append(w)
        return w

    yield make
    for w in made:
        w._dirty = False
        w.close()


def _routes(view):
    out = {}
    for link in view._links:
        p = link.path()
        out[link._link_num] = tuple(
            (round(p.elementAt(i).x, 1), round(p.elementAt(i).y, 1))
            for i in range(p.elementCount()))
    return out


def _redraw(view):
    from raptor.gui.ui.diagram_items import reroute
    reroute(view.scene(), view._links)
    return _routes(view)


@pytest.mark.parametrize("direction", ["TB", "RL"])
def test_a_layout_in_one_window_leaves_the_other_windows_flow(windows, direction):
    first, second = windows(), windows()
    a, b = first._diagram_dock.view, second._diagram_dock.view
    before = _redraw(a)
    b.auto_layout(direction=direction)
    laid_out = _redraw(b)
    assert _redraw(a) == before
    assert _redraw(b) == laid_out


def test_a_link_style_chosen_in_one_window_leaves_the_other(windows):
    first, second = windows(), windows()
    a, b = first._diagram_dock.view, second._diagram_dock.view
    before = _redraw(a)
    combo = second._link_routing_combo
    combo.setCurrentIndex(combo.findData("orthogonal"))
    right_angles = _redraw(b)
    assert right_angles != before
    assert _redraw(a) == before
    assert _redraw(b) == right_angles
    # The style is saved with the model: each file gets its own window's.
    assert a.view_options()["link_routing"] == "straight"
    assert b.view_options()["link_routing"] == "orthogonal"
