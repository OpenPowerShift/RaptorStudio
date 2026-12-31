"""The canvas fits its model at every size the docks can give it.

Fitting the model can show or hide a scroll bar, and that changes the size
the model is fitted to. When the two undid each other the window froze, so
each sweep runs in a process of its own that can be stopped.
"""
from __future__ import annotations

import subprocess
import sys
from pathlib import Path

import pytest

pytest.importorskip("PySide6")
pytestmark = pytest.mark.gui

ROOT = Path(__file__).resolve().parents[2]

_SWEEP = """
import os, sys
from PySide6.QtWidgets import QApplication
app = QApplication([])
from raptor.core.fileio.model_file import load_model_file
from raptor.gui.ui.main_window import MainWindow
path = sys.argv[1]
w = MainWindow()
w.resize(1600, 1000)
w.show()
w._load_into_app(load_model_file(path), path)
def pump():
    for _ in range(4):
        app.processEvents()
pump()
view = w._diagram_dock.view
view._user_zoomed = False
def sweep(name):
    # Sized directly: every height in turn, without laying the docks out.
    for width in (560, 953, 1240):
        for height in [*range(60, 700), *range(700, 60, -7)]:
            print("at", name, width, height, file=sys.stderr, flush=True)
            view.resize(width, height)
            app.processEvents()
            scale = view.transform().m11()
            shown = view.mapFromScene(view._content_rect).boundingRect()
            canvas = view.viewport().rect()
            assert scale <= 0.0101 or canvas.adjusted(-3, -3, 3, 3).contains(
                shown), (canvas, shown)
sweep("plain")
w._fev_view_action.trigger()
pump()
assert w._fev is not None and not view._state_legend.isHidden()
sweep("failure effects")
view._state_legend.hide()
sweep("failure effects, no legend")
w._fev_view_action.trigger()
pump()
view.resize(953, 400)
view.zoom_by(4.0)
app.processEvents()
assert view.verticalScrollBar().isVisible()
assert view.horizontalScrollBar().isVisible()
before = view.transform().m11()
view.resize(953, 191)
app.processEvents()
assert view.transform().m11() == before      # the user's zoom stays
print("settled")
sys.stdout.flush()
os._exit(0)
"""


@pytest.mark.parametrize(
    "model", ["SolarFarm1", "Airliner1", "Hospital1", "Drone1"])
def test_the_canvas_settles_at_every_height(model, tmp_path):
    try:
        done = subprocess.run(
            [sys.executable, "-c", _SWEEP,
             str(ROOT / "new_docs" / "models" / f"{model}.rbds")],
            capture_output=True, text=True, timeout=90, cwd=ROOT)
    except subprocess.TimeoutExpired as hung:
        tail = (hung.stderr or b"").decode(errors="replace").splitlines()[-1:]
        pytest.fail(f"the canvas never settled at {tail}")
    said = [line for line in done.stderr.splitlines()
            if not line.startswith("at ")]
    assert "settled" in done.stdout, said[-12:]
