"""Apply (What If, Recommend) of a ``rate:`` change sets the rate.

It wrote the new value into the linked fields only, and left the rate at
its old value. The next run propagates the rates into their fields, so it
ran the old model again: an applied change that silently vanished."""
from __future__ import annotations

import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from PySide6.QtWidgets import QApplication

from raptor.core.fileio.model_file import load_model_file

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
MODEL = os.path.join(REPO, "new_docs", "models", "WindFarm3.rbds")


@pytest.fixture(scope="module")
def qapp():
    return QApplication.instance() or QApplication([])


def _rate(rbd, name):
    return next(r for r in rbd.rates if r["name"] == name)


def _linked(rbd, rate):
    """The value of every field linked to `rate` (here the crane parts'
    pre-repair delay: PreLDTParam2 is the row's Param2#1)."""
    by_id = {str(row["ID"]): row for row in rbd.sections["BLOCK_DATA"].rows}
    out = []
    for key, link in rbd.formulas.items():
        kind, element, column = key.split(":")
        if kind == "block" and link.get("rate") == rate:
            assert column == "PreLDTParam2"
            out.append(float(by_id[element]["Param2#1"]))
    return out


@pytest.mark.parametrize("kind", ["expression", "rate"])    # "rate:" is the name before #900
def test_apply_of_a_rate_change_sets_the_rate_and_its_fields(qapp, kind):
    from raptor.api.rates import propagate_rates
    from raptor.gui.ui.analysis_dialog import apply_changes
    from raptor.gui.ui.main_window import MainWindow
    win = MainWindow()
    win._load_into_app(load_model_file(MODEL), "x")
    rbd = win._diagram_dock.view._rbd_ref
    assert _linked(rbd, "Crane_mobilisation") and \
        set(_linked(rbd, "Crane_mobilisation")) == {336.0}

    assert apply_changes(win, [f"{kind}:Crane_mobilisation=24"], "Fast crane") is None
    rbd = win._diagram_dock.view._rbd_ref
    assert float(_rate(rbd, "Crane_mobilisation")["expr"]) == 24
    assert set(_linked(rbd, "Crane_mobilisation")) == {24.0}
    # what the next run does first: the fields stay at the new value
    propagate_rates(rbd)
    assert set(_linked(rbd, "Crane_mobilisation")) == {24.0}

    win._diagram_dock.view._stack.undo()      # one step takes it all back
    rbd = win._diagram_dock.view._rbd_ref
    assert float(_rate(rbd, "Crane_mobilisation")["expr"]) == 336
    assert set(_linked(rbd, "Crane_mobilisation")) == {336.0}
