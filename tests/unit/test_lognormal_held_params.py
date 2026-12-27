"""A Lognormal Pre-LDT with a Mean of 0 (#824): an SD, or ``@Rate`` in the
Mean, typed first is held with a message on screen (not refused), and
applied with the field that makes the pair valid."""
from __future__ import annotations

import pytest
from PySide6.QtWidgets import QApplication, QLabel, QLineEdit

from raptor.api import build

pytestmark = pytest.mark.gui


@pytest.fixture
def win():
    from raptor.gui.ui import settings
    from raptor.gui.ui.main_window import MainWindow
    QApplication.instance() or QApplication([])
    settings.set_value("startup/show_start_page", False)
    spec = {"blocks": [{"name": "Inverter", "fail_params": [876, 0, 0]}],
            "nodes": [{"name": "Start", "type": 1}, {"name": "End", "type": 3}],
            "links": [{"from": "Start", "to": "Inverter"},
                      {"from": "Inverter", "to": "End"}],
            "rates": [{"name": "Inverter_response", "expr": "48"}]}
    rbd = build.build_from_spec(spec)
    row = next(r for r in rbd.sections["BLOCK_DATA"].rows
               if r.get("blockName") == "Inverter")
    row["Pre-LDTDist"], row["Param1#1"], row["Param2#1"] = "7", "0", "0"
    w = MainWindow()
    w._load_into_app(rbd, None)
    yield w
    w._dirty = False
    w.close()


def _bid(w) -> int:
    return next(b for b, blk in w._diagram_dock.view.blocks.items()
                if blk.name == "Inverter")


def _redraw(w):
    dock = w._inspector
    dock._populate_block(w._diagram_dock.view.blocks[_bid(w)])
    dock.ensure_all_tabs_built()
    QApplication.processEvents()
    return dock


def _field(dock, name: str) -> QLineEdit:
    return next(e for e in dock.findChildren(QLineEdit)
                if e.accessibleName().startswith(f"Pre-LDT {name}"))


def _held_note(dock) -> str:
    return " ".join(lbl.text() for lbl in dock.findChildren(QLabel)
                    if not lbl.isHidden() and
                    lbl.text().startswith("Not applied yet"))


def _type(edit: QLineEdit, text: str) -> None:
    edit.setText(text)
    edit.editingFinished.emit()
    QApplication.processEvents()


def test_a_rate_in_the_mean_is_held_until_the_sd_is_typed(win):
    view = win._diagram_dock.view
    dock = _redraw(win)
    said = []
    dock.validation_failed.connect(said.append)
    mean = _field(dock, "Mean")
    _type(mean, "@Inverter_response")
    assert mean.text() == "@Inverter_response"        # not refused
    assert said and "Not applied" in said[-1]
    note = _held_note(dock)
    assert "Mean" in note and "Standard Dev" in note  # says what and why
    assert view.blocks[_bid(win)].pre_params[:2] == [0.0, 0.0]
    _type(_field(dock, "Standard Dev"), "5")
    assert view.blocks[_bid(win)].pre_params[:2] == [48.0, 5.0]
    key = f"block:{_bid(win)}:PreLDTParam1"
    assert view._rbd_ref.formulas[key]["rate"] == "Inverter_response"
    dock = _redraw(win)
    assert _field(dock, "Mean").text() == "@Inverter_response"
    assert not _held_note(dock)


def test_an_sd_typed_first_survives_a_redraw_and_is_applied(win):
    view = win._diagram_dock.view
    dock = _redraw(win)
    _type(_field(dock, "Standard Dev"), "5")
    dock = _redraw(win)                     # e.g. another selection and back
    assert _field(dock, "Standard Dev").text() == "5"
    assert "Standard Dev" in _held_note(dock)
    _type(_field(dock, "Mean"), "40")
    assert view.blocks[_bid(win)].pre_params[:2] == [40.0, 5.0]
    assert not _held_note(dock)


def test_typing_the_old_value_back_releases_the_hold(win):
    view = win._diagram_dock.view
    dock = _redraw(win)
    sd = _field(dock, "Standard Dev")
    _type(sd, "5")
    _type(sd, "0")
    assert not _held_note(dock)
    _type(_field(dock, "Mean"), "40")          # SD 0: the Mean is held
    assert view.blocks[_bid(win)].pre_params[:2] == [0.0, 0.0]
    assert _held_note(dock).startswith("Not applied yet: Mean.")
