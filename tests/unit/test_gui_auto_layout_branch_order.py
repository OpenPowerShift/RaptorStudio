"""GUI Auto Layout draws parallel branches in declaration order
(graphics user testing, Finding 15): Block1 at the top of a left-to-right
fan, on the left of a top-to-bottom one."""
from __future__ import annotations

import pytest
from PySide6.QtWidgets import QApplication

pytestmark = pytest.mark.gui


@pytest.fixture
def view(tmp_path, monkeypatch):
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path / "state"))
    from raptor.api.build import template_spec
    from raptor.core.fileio.rbds import save_rbds
    from raptor.gui.ui import settings
    from raptor.gui.ui.main_window import MainWindow
    path = tmp_path / "kofn.rbds"
    save_rbds(template_spec("k_of_n", n=4, k=2), str(path))
    QApplication.instance() or QApplication([])
    settings.set_value("startup/show_start_page", False)
    w = MainWindow()
    w.resize(1400, 900)
    w.show()
    w._open_path(str(path))
    QApplication.processEvents()
    yield w._diagram_dock.view
    w._dirty = False
    w.close()


def _centres(view):
    out = {view.blocks[bid].name: it.sceneBoundingRect().center()
           for bid, it in view._block_items.items()}
    return [out[f"Block{i}"] for i in range(1, 5)]


def test_left_to_right_stacks_block1_on_top(view):
    view.auto_layout(direction="LR")
    QApplication.processEvents()
    ys = [c.y() for c in _centres(view)]        # scene y grows downward
    assert ys == sorted(ys) and len(set(ys)) == 4


def test_top_to_bottom_puts_block1_on_the_left(view):
    view.auto_layout(direction="TB")
    QApplication.processEvents()
    xs = [c.x() for c in _centres(view)]
    assert xs == sorted(xs) and len(set(xs)) == 4
