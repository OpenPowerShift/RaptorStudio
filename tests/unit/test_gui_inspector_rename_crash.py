"""Renaming an element in the Inspector must not rebuild the Inspector
from inside the name editor's `editingFinished`.

That signal fires while the QLineEdit is losing focus. The old handlers
called `show_block` / `show_node` / `show_event` / `show_hier`
synchronously, whose `_clear_tab` unparented and deleted the focused
editor. Qt then continued the focus chain through a deleted widget and
crashed in `QWidget::setFocus` (reported as a segfault after typing a
long event name and pressing Tab).
"""
from __future__ import annotations

import pytest
from PySide6.QtWidgets import QApplication

pytestmark = pytest.mark.gui

MODEL = "tests/golden/Phasing3/input.rbd"

#: handler, element kind, Inspector method the handler used to call.
RENAMES = [
    ("_on_block_renamed", "block", "show_block"),
    ("_on_node_renamed", "node", "show_node"),
    ("_on_event_renamed", "event", "show_event"),
    ("_on_hier_renamed", "hier", "show_hier"),
]


@pytest.fixture(scope="module")
def qapp():
    return QApplication.instance() or QApplication([])


@pytest.fixture
def win(qapp):
    from raptor.core.fileio.rbd import load_rbd
    from raptor.gui.ui import settings
    from raptor.gui.ui.main_window import MainWindow

    settings.set_value("startup/show_start_page", False)
    w = MainWindow()
    w.resize(1500, 950)
    w.show()
    w._load_into_app(load_rbd(MODEL), MODEL)
    for _ in range(6):
        qapp.processEvents()
    yield w
    w._dirty = False
    w.close()
    settings.remove("files/open_in")


@pytest.mark.parametrize(("handler", "kind", "show_method"), RENAMES)
def test_a_rename_does_not_rebuild_the_inspector_synchronously(
        win, qapp, monkeypatch, handler, kind, show_method):
    v = win._diagram_dock.view
    store = {"block": v.blocks, "node": v.nodes,
             "event": v.events, "hier": v.hiers}[kind]
    oid = sorted(store)[0]
    inspector = win._inspector
    # Give the Inspector a current target so the deferred refresh has an
    # element to repopulate. Block/Node take an id; Event/Hierarchy take
    # the object.
    target = store[oid] if kind in ("event", "hier") else oid
    getattr(inspector, show_method)(target)
    qapp.processEvents()

    rebuilt = []
    monkeypatch.setattr(inspector, show_method,
                        lambda *_args: rebuilt.append(_args))

    getattr(win, handler)(oid, f"Renamed_{kind}")

    assert rebuilt == [], (
        "the Inspector was rebuilt inside the name editor's "
        "editingFinished; do that on the next event-loop turn instead")

    qapp.processEvents()
    assert rebuilt, "the deferred refresh never repopulated the Inspector"
