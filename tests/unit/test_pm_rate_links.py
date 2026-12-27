"""A PM frequency (and the PM stagger) can be linked to a rate in the GUI
(#824): the Inspector's PM fields and the Data Tables' Preventive
Maintenance Frequency cell take ``@Rate``, show the link instead of the bare
number, and a typed number unlinks the field visibly, in one undo step."""
from __future__ import annotations

import pytest
from PySide6.QtWidgets import QApplication, QLineEdit, QPushButton

from raptor.api import build

pytestmark = pytest.mark.gui

KEY_FREQ = "PMFreq"


def _rbd(*, levels: bool = False):
    spec = {
        "blocks": [{"name": "Panel", "fail_params": [876, 0, 0],
                    "uses_pm": 1, "pm_freq": 336, "pm_stagger_time": 10},
                   {"name": "Spare", "fail_params": [876, 0, 0],
                    "uses_pm": 1, "pm_freq": 500}],
        "nodes": [{"name": "Start", "type": 1}, {"name": "End", "type": 3}],
        "links": [{"from": "Start", "to": "Panel"},
                  {"from": "Panel", "to": "Spare"},
                  {"from": "Spare", "to": "End"}],
        "rates": [{"name": "Clean_interval", "expr": "720"},
                  {"name": "Short", "expr": "100"}],
    }
    return build.build_from_spec(spec)


def _bid(rbd, name: str) -> int:
    return next(int(r["ID"]) for r in rbd.sections["BLOCK_DATA"].rows
                if r.get("blockName") == name)


def _row(rbd, bid: int) -> dict:
    return next(r for r in rbd.sections["BLOCK_DATA"].rows
                if int(r["ID"]) == bid)


@pytest.fixture
def win():
    from raptor.gui.ui import settings
    from raptor.gui.ui.main_window import MainWindow
    QApplication.instance() or QApplication([])
    settings.set_value("startup/show_start_page", False)
    w = MainWindow()
    w._load_into_app(_rbd(), None)
    yield w
    w._dirty = False
    w.close()


def _inspect(w, bid: int):
    v = w._diagram_dock.view
    v._scene.clearSelection()
    v._block_items[bid].setSelected(True)
    QApplication.processEvents()
    dock = w._inspector
    dock._populate_block(v.blocks[bid])
    dock.ensure_all_tabs_built()
    QApplication.processEvents()
    return dock


def _field(dock, label: str) -> QLineEdit:
    page = dock._scroll_pm.widget()
    return next(e for e in page.findChildren(QLineEdit)
                if e.accessibleName().startswith(label))


def _type(edit: QLineEdit, text: str) -> None:
    edit.setText(text)
    edit.editingFinished.emit()
    QApplication.processEvents()


def test_the_inspector_links_the_pm_frequency_to_a_rate(win):
    rbd = win._diagram_dock.view._rbd_ref
    bid = _bid(rbd, "Panel")
    dock = _inspect(win, bid)
    freq = _field(dock, "Frequency")
    assert freq.validator() is None            # "@" is not refused
    assert any(b.text() == "📎" for b in
               freq.parentWidget().findChildren(QPushButton))
    steps = win._undo_stack.count()
    _type(freq, "@Clean_interval")
    key = f"block:{bid}:{KEY_FREQ}"
    assert rbd.formulas[key]["rate"] == "Clean_interval"
    assert win._diagram_dock.view.blocks[bid].pm_freq == 720.0
    assert float(_row(rbd, bid)["PMFreq"]) == 720.0
    assert win._undo_stack.count() == steps + 1        # one undo step
    # shown as linked, not as the bare number
    assert _field(_inspect(win, bid), "Frequency").text() == "@Clean_interval"
    # the rate drives it
    from raptor.api.rates import propagate_rates
    rbd.rates[0]["expr"] = "1000"
    propagate_rates(rbd)
    assert float(_row(rbd, bid)["PMFreq"]) == 1000.0
    rbd.rates[0]["expr"] = "720"
    propagate_rates(rbd)
    win._undo_stack.undo()
    assert key not in rbd.formulas
    assert win._diagram_dock.view.blocks[bid].pm_freq == 336.0
    win._undo_stack.redo()
    assert rbd.formulas[key]["rate"] == "Clean_interval"


def test_a_number_typed_over_the_link_unlinks_it_with_undo(win):
    view = win._diagram_dock.view
    rbd = view._rbd_ref
    bid = _bid(rbd, "Panel")
    key = f"block:{bid}:{KEY_FREQ}"
    _type(_field(_inspect(win, bid), "Frequency"), "@Clean_interval")
    freq = _field(_inspect(win, bid), "Frequency")
    _type(freq, "720")                  # the same number: still unlinks
    assert key not in rbd.formulas
    assert freq.text() == "720"
    _type(_field(_inspect(win, bid), "Frequency"), "400")
    assert view.blocks[bid].pm_freq == 400.0 and key not in rbd.formulas
    win._undo_stack.undo()
    win._undo_stack.undo()
    assert rbd.formulas[key]["rate"] == "Clean_interval"
    assert view.blocks[bid].pm_freq == 720.0


def test_an_unknown_rate_is_refused_with_a_message(win):
    rbd = win._diagram_dock.view._rbd_ref
    bid = _bid(rbd, "Panel")
    dock = _inspect(win, bid)
    said = []
    dock.validation_failed.connect(said.append)
    freq = _field(dock, "Frequency")
    _type(freq, "@Nope")
    assert said and "Nope" in said[-1]
    assert freq.text() == "336"
    assert not rbd.formulas


def test_the_pm_stagger_links_too(win):
    rbd = win._diagram_dock.view._rbd_ref
    bid = _bid(rbd, "Panel")
    _type(_field(_inspect(win, bid), "At start-up"), "@Short")
    assert rbd.formulas[f"block:{bid}:PMStaggerTime"]["rate"] == "Short"
    assert float(_row(rbd, bid)["PMStaggerTime"]) == 100.0
    assert _field(_inspect(win, bid), "At start-up").text() == "@Short"


def _pm_cell(w, bid: int) -> QLineEdit:
    t = w._data_tables._pm_table
    w._data_tables.refresh(force=True)
    QApplication.processEvents()
    row = next(r for r in range(t.rowCount())
               if int(t.item(r, 1).text()) == bid)
    return t.cellWidget(row, 2).findChild(QLineEdit)


def test_the_data_tables_pm_frequency_cell_links_and_unlinks(win):
    view = win._diagram_dock.view
    rbd = view._rbd_ref
    bid = _bid(rbd, "Spare")
    key = f"block:{bid}:{KEY_FREQ}"
    cell = _pm_cell(win, bid)
    assert cell.validator() is None
    _type(cell, "@Clean_interval")
    assert rbd.formulas[key]["rate"] == "Clean_interval"
    assert view.blocks[bid].pm_freq == 720.0
    cell = _pm_cell(win, bid)
    assert cell.text() == "@Clean_interval"            # shown as linked
    assert "Linked" in cell.toolTip()
    _type(cell, "250")
    assert key not in rbd.formulas and view.blocks[bid].pm_freq == 250.0
    assert _pm_cell(win, bid).text() == "250"
    win._undo_stack.undo()                              # the unlink
    assert rbd.formulas[key]["rate"] == "Clean_interval"
    assert view.blocks[bid].pm_freq == 720.0
    win._undo_stack.undo()                              # the link
    assert key not in rbd.formulas and view.blocks[bid].pm_freq == 500.0


def test_the_data_tables_refuse_an_unknown_rate_with_a_message(win):
    rbd = win._diagram_dock.view._rbd_ref
    bid = _bid(rbd, "Spare")
    said = []
    win._data_tables.validation_failed.connect(said.append)
    cell = _pm_cell(win, bid)
    _type(cell, "@Nope")
    assert said and "Nope" in said[-1]
    assert cell.text() == "500" and not rbd.formulas


@pytest.fixture
def qapp():
    return QApplication.instance() or QApplication([])


def test_a_link_set_on_another_level_is_one_undo_step(qapp):
    """Data Tables > Edit all levels runs the edit on a scratch copy of the
    level; the link it sets must reach the model with the value."""
    from raptor.core.fileio.rbd import load_rbd
    from raptor.gui.ui.diagram import DiagramView
    from pathlib import Path
    gold = Path(__file__).resolve().parents[1] / "golden"
    rbd = load_rbd(str(gold / "SingleHierarchy" / "input.rbd"))
    row = _row(rbd, 3)
    row["usesPM"] = "1"
    rbd.rates = [{"name": "R", "expr": "50", "value": 50.0}]
    v = DiagramView()
    v.load_rbd(rbd)
    assert 3 not in v.blocks                       # inside hierarchy 10
    record = {"rate": "R", "value": 50.0}
    assert v.edit_off_level(
        "block", 3, lambda: v.set_block_linked_value(3, "pm_freq", 50.0,
                                                     record), "Set")
    assert v._rbd_ref.formulas == {"block:3:PMFreq": record}
    assert float(_row(v._rbd_ref, 3)["PMFreq"]) == 50.0
    v._stack.undo()
    assert not v._rbd_ref.formulas
    assert float(_row(v._rbd_ref, 3)["PMFreq"]) == 100.0
    v._stack.redo()
    assert v._rbd_ref.formulas == {"block:3:PMFreq": record}
