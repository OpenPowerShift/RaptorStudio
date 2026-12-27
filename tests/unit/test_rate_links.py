"""#630: an edit of a rate-linked number drops the link, on every route, and
undo brings back both; Find and Replace reaches rows not drawn yet."""
from __future__ import annotations

import os
from pathlib import Path

import pytest

pytest.importorskip("PySide6")
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication

from raptor.api import build
from raptor.api.rates import propagate_rates
from raptor.core.fileio.rbds import load_rbds, save_rbds
from raptor.gui.ui.main_window import MainWindow
from raptor.gui.ui.rates_dialog import RatesCmd

MODEL = Path(__file__).resolve().parents[2] / "new_docs/models/WindFarm4.rbds"


def _row(rbd, name):
    return next(r for r in rbd.sections["BLOCK_DATA"].rows
                if r.get("blockName") == name)


def _key(rbd, name, field):
    return f"block:{_row(rbd, name)['ID']}:{field}"


def _with_rate(rbd, name, expr):
    """The rates library with one rate's expression changed."""
    return [{**r, "expr": expr} if r["name"] == name else dict(r)
            for r in rbd.rates]


@pytest.fixture(scope="module")
def qapp():
    return QApplication.instance() or QApplication([])


@pytest.fixture()
def win(qapp):
    window = MainWindow()
    window._load_into_app(load_rbds(str(MODEL)), "x")
    window._data_tables._whole = True
    window._data_tables._edit_all = True
    window._data_tables.refresh()
    return window


def test_a_number_set_through_the_api_survives_a_save(tmp_path):
    rbd = load_rbds(str(MODEL))
    key = _key(rbd, "Gearbox_01", "FParam2")
    assert key in rbd.formulas
    build._set_field(rbd, "BLOCK_DATA", _row(rbd, "Gearbox_01"), "block",
                     "FParam2", 60000.0)
    assert key not in rbd.formulas
    save_rbds(rbd, str(tmp_path / "m.rbds"))
    again = load_rbds(str(tmp_path / "m.rbds"))
    assert float(_row(again, "Gearbox_01")["FParam2"]) == 60000.0


def test_an_api_edit_that_names_a_rate_keeps_its_link():
    rbd = load_rbds(str(MODEL))
    key = _key(rbd, "Gearbox_01", "FParam2")
    build._set_field(rbd, "BLOCK_DATA", _row(rbd, "Gearbox_01"), "block",
                     "FParam2", "@Crane_mobilisation")
    assert rbd.formulas[key]["rate"] == "Crane_mobilisation"


def test_a_number_typed_in_data_tables_unlinks_the_rate(win):
    rbd = win._rbd
    key = _key(rbd, "Gearbox_01", "FParam2")
    record = dict(rbd.formulas[key])
    bid = int(_row(rbd, "Gearbox_01")["ID"])
    assert win._data_tables._set_param(bid, "F", 1, 60000.0)
    assert key not in rbd.formulas
    propagate_rates(rbd)
    assert float(_row(rbd, "Gearbox_01")["FParam2"]) == 60000.0
    win._undo_stack.undo()
    assert rbd.formulas[key] == record
    assert float(_row(rbd, "Gearbox_01")["FParam2"]) == 85000.0


def test_undo_of_a_rate_change_restores_a_cell_that_had_drifted(win):
    """A model written by a script can hold another number in a linked cell."""
    rbd = win._rbd
    row = _row(rbd, "Gearbox_01")
    row["FParam2"] = "60000.000000"
    win._undo_stack.push(RatesCmd(
        win._diagram_dock.view, rbd, rbd.rates,
        _with_rate(rbd, "Crane_mobilisation", "96"), rbd.formulas,
        rbd.formulas))
    win._undo_stack.undo()
    assert row["FParam2"] == "60000.000000"


def test_paste_special_drops_the_targets_links(win):
    from raptor.core.edit import paste_special as ps
    rbd = win._rbd
    gearbox = _row(rbd, "Gearbox_01")
    linked = {_key(rbd, "Gearbox_01", f) for f in ("FParam2", "PreLDTParam2")}
    plan = ps.plan_special(
        rbd, ps.source_from_model(rbd, "block", _row(rbd, "Converter_01")),
        ps.targets_in(rbd, [("block", int(gearbox["ID"]))]),
        ("Failure", "Logistics delays"))
    assert linked <= set(plan.unlinked)
    from raptor.gui.ui.diagram_commands import BlockCellsCmd
    before = dict(gearbox)
    win._undo_stack.push(BlockCellsCmd(win._diagram_dock.view, plan.cells, "p"))
    pasted = dict(gearbox)
    assert not linked & set(rbd.formulas)
    rbd.rates = _with_rate(rbd, "Gearbox_scale", "70000")
    propagate_rates(rbd)
    assert dict(gearbox) == pasted
    win._undo_stack.undo()
    assert linked <= set(rbd.formulas) and dict(gearbox) == before


def test_a_new_block_does_not_inherit_a_deleted_blocks_links(win):
    rbd = win._rbd
    view = win._diagram_dock.view
    bid = int(_row(rbd, "Gearbox_01")["ID"])
    view._set_level(int(_row(rbd, "Gearbox_01")["ParentId"]))
    before = dict(rbd.formulas)
    view.scene().clearSelection()
    view._block_items[bid].setSelected(True)
    view.delete_selected()
    assert bid not in view.blocks
    assert not [k for k in rbd.formulas if k.startswith(f"block:{bid}:")]
    win._undo_stack.undo()
    assert rbd.formulas == before


def test_find_and_replace_reaches_rows_not_drawn_yet(win):
    tables = win._data_tables
    table = tables._blocks_table
    tables._tabs.setCurrentWidget(table)
    assert tables._lazy_pending[table], "every row is built: nothing to test"
    held = sum(row.get(col) == "4400.000000"
               for row in win._rbd.sections["BLOCK_DATA"].rows
               for col in ("FParam1", "FParam2", "FParam3",
                           "RParam1", "RParam2", "RParam3"))
    cells = tables._matching_cells(table, "4400", True, False)
    assert len(cells) == held == 13
    assert tables._replace_cells(table, "4400", "4500", True, False) == 13
    assert not any(row.get(col) == "4400.000000"
                   for row in win._rbd.sections["BLOCK_DATA"].rows
                   for col in ("FParam1", "FParam2", "FParam3",
                               "RParam1", "RParam2", "RParam3"))


def test_the_footer_reads_computed_and_undrawn_columns(win):
    tables = win._data_tables
    table = tables._blocks_table
    tables._tabs.setCurrentWidget(table)
    for col in (3, 13):
        table.setCurrentCell(0, col)
        tables._update_stats()
        assert tables._stats.text().startswith(f"{table.rowCount()} value(s)")
