"""The Results pages: the list down the left, the totals of the cost tables,
the figures and texts of a batch still running, and the digits that roll."""
from __future__ import annotations

import os
import time
from pathlib import Path

import pytest

pytest.importorskip("PySide6")
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QTableWidget, QWidget

from raptor.api.insight.attribution import attribute_logs
from raptor.core.engine.runner import run_simulation, run_simulation_with_reports
from raptor.core.fileio.rbd import load_rbd
from raptor.gui.ui.results import RAW_VALUE_ROLE, ResultsDock
from raptor.gui.ui.results_common import (
    KEY_ROLE, PARENT_ROLE, _SortItem, is_total_row, mark_total, refresh_total,
)
from raptor.gui.widgets.hierarchy_picker import HierarchyTreePicker
from raptor.gui.widgets.rolling_number import RollingNumber
from raptor.gui.widgets.side_nav import NavItem, SideNav

from tests.unit.test_driver_pass import _window
from tests.unit.test_partial_results_gui import (  # noqa: F401 - fixtures
    RUNS, _close, _finish, _wait, gate, no_throttle, qapp,
)

GOLD = Path(__file__).resolve().parents[1] / "golden"


# ---- the list down the left -------------------------------------------------
def test_the_list_says_what_was_chosen_and_follows_silently(qapp):   # noqa: F811
    nav = SideNav(QWidget(), "Parts")
    chosen: list[str] = []
    nav.chosen.connect(chosen.append)
    nav.resize(900, 400)
    nav.show()
    nav.set_items([NavItem("a", "A")])
    assert not nav.list.isVisible() and not nav.combo.isVisible()    # nothing to choose
    nav.set_items([NavItem("a", "A"), NavItem("b", "B"),
                   NavItem("b1", "B one", child=True)], "a")
    assert nav.list.isVisible() and not nav.combo.isVisible()
    nav.set_current("b1")
    assert nav.current() == "b1" and nav.combo.currentData() == "b1"
    assert not chosen
    top = nav.list.topLevelItem(1)
    assert top is not None and top.childCount() == 1
    nav.list.setCurrentItem(top)
    assert chosen == ["b"]
    # too narrow for a list: the same entries in a drop-down
    nav.resize(400, 400)
    qapp.processEvents()
    assert nav.combo.isVisible() and not nav.list.isVisible()
    nav.combo.activated.emit(0)
    assert chosen[-1] == "a" and nav.current() == "a"
    # the same entries again keep the place
    nav.set_items(nav.items())
    assert nav.current() == "a"
    nav.close()


# ---- digits that roll -------------------------------------------------------
def test_a_card_rolls_to_a_live_value_and_reads_as_it_at_once(
        qapp, monkeypatch):                                          # noqa: F811
    from raptor.gui.ui import settings
    number = RollingNumber()
    number.resize(200, 30)
    number.show()
    number.show_value("—")
    number.show_value("9.5 hours", roll=True)
    assert not number.rolling()             # from no number there is no way to roll
    still = number.grab().toImage()
    number.show_value("10.4 hours", roll=True)
    assert number.rolling() and number.text() == "10.4 hours"
    assert number.grab().toImage() != still
    number.show_value("9.9 hours", "<b>&gt;</b> 9.9 hours", roll=True,
                      mark="> ", mark_colour="#ff0000")
    number.grab()                           # down, with its mark
    number._began -= 10
    number._step()
    assert not number.rolling()
    for off in ({"appearance/rolling_numbers": False},
                {"appearance/reduce_motion": True}):
        monkeypatch.setattr(settings, "get_bool",
                            lambda key, default, off=off: off.get(key, default))
        number.show_value("12.0 hours", roll=True)
        assert not number.rolling() and number.text() == "12.0 hours"
        number.show_value("9.9 hours")
    number.close()


# ---- totals -----------------------------------------------------------------
def _table(rows) -> QTableWidget:
    table = QTableWidget(len(rows), 2)
    for r, (name, value, key, parent) in enumerate(rows):
        first, amount = _SortItem(name), _SortItem(str(value))
        amount.setData(RAW_VALUE_ROLE, float(value))
        first.setData(KEY_ROLE, key)
        first.setData(PARENT_ROLE, parent)
        table.setItem(r, 0, first)
        table.setItem(r, 1, amount)
    return table


def _names(table):
    return [table.item(r, 0).text() for r in range(table.rowCount())]


def test_a_total_stays_last_and_counts_the_rows_shown_once(qapp):    # noqa: F811
    # Zeta sorts after "Total", and B is inside A
    table = _table([("Zeta", 5, 3, 0), ("A", 30, 1, 0), ("B", 10, 2, 1),
                    ("Total", 35, None, None)])
    mark_total(table, 3, money=lambda v: f"{v:g}")
    for column in (0, 1):
        for order in (Qt.SortOrder.AscendingOrder, Qt.SortOrder.DescendingOrder):
            table.sortByColumn(column, order)
            assert _names(table)[-1] == "Total" and is_total_row(table, 3)
    where = {name: r for r, name in enumerate(_names(table))}
    table.setRowHidden(where["Zeta"], True)
    refresh_total(table)
    assert _names(table)[-1] == "Total of the rows shown"
    assert table.item(3, 1).text() == "30"          # B's 10 is in A's 30
    table.setRowHidden(where["A"], True)
    refresh_total(table)
    assert table.item(3, 1).text() == "10"
    for r in range(3):
        table.setRowHidden(r, True)
    refresh_total(table)
    assert table.isRowHidden(3)                     # nothing to total
    for r in range(3):
        table.setRowHidden(r, False)
    refresh_total(table)
    assert _names(table)[-1] == "Total" and table.item(3, 1).text() == "35"


def test_a_total_that_is_no_sum_hides_while_rows_are_missing(qapp):  # noqa: F811
    table = _table([("A", 1, 1, 0), ("B", 2, 2, 0), ("Grand total", 9, None, None)])
    mark_total(table, 2)
    table.setRowHidden(0, True)
    refresh_total(table)
    assert table.isRowHidden(2)
    table.setRowHidden(0, False)
    refresh_total(table)
    assert not table.isRowHidden(2) and table.item(2, 1).text() == "9"
    refresh_total(QTableWidget(1, 1))               # a table without one


@pytest.fixture(scope="module")
def cost_dock(qapp):                                                 # noqa: F811
    rbd = load_rbd(str(GOLD / "NestedHierarchyCost" / "input.rbd"))
    rbd.sections["SYSTEM_DATA"].rows[0]["costAnalysis"] = "1"
    rows: list = []
    logs, eor, fin = run_simulation_with_reports(
        rbd, num_runs=3, date="fixed", report_sink=rows, seed=3)
    dock = ResultsDock()
    dock.resize(1100, 700)
    dock.set_results(logs, eor, fin, report_data=rows, units="hours", rbd=rbd)
    dock.show()
    dock._tabs.setCurrentWidget(dock._details_holder)
    qapp.processEvents()
    yield dock
    dock.close()
    dock.deleteLater()


def test_every_cost_table_ends_with_its_total(cost_dock):
    tables = [t for t in cost_dock._cost_tables if t.rowCount() > 1]
    assert tables
    for table in tables:
        last = table.rowCount() - 1
        assert is_total_row(table, last)
        assert not any(is_total_row(table, r) for r in range(last))
        table.sortByColumn(0, Qt.SortOrder.DescendingOrder)
        assert is_total_row(table, last)


def test_the_tables_list_opens_a_page_and_goes_to_a_table(cost_dock, qapp):  # noqa: F811
    nav, tabs = cost_dock._tables_nav, cost_dock._details_tabs
    titles = [i.title for i in nav.items() if not i.child]
    assert titles == [tabs.tabText(i) for i in range(tabs.count())]
    assert not tabs.tabBar().isVisible()
    inside = [i.key for i in nav.items() if i.child and i.key.startswith("Cost\n")]
    assert len(inside) > 1
    nav.chosen.emit(inside[-1])
    for _ in range(3):
        qapp.processEvents()
    assert tabs.tabText(tabs.currentIndex()) == "Cost"
    page = tabs.currentWidget()
    assert page.verticalScrollBar().value() > 0


# ---- the hierarchy tree in place of a list ----------------------------------
def test_a_picker_without_a_whole_model_entry(qapp):                 # noqa: F811
    first = HierarchyTreePicker(home_text="")
    assert first.count() == 0 and first.currentData() is None
    first.addItem("Plant", "p")
    first.addItem("Plant / Pumps", "q")
    assert first.currentData() == "p"               # as in a combo box
    assert first.findText("Plant / Pumps") == 1 and first.findData("z") == -1
    first.setCurrentIndex(7)
    assert first.currentIndex() == 0
    empty = HierarchyTreePicker(home_text="", placeholder="Go to…")
    empty.setFixedWidth(90)
    empty.addItem("Plant ▸ A very long hierarchy name", 4)
    assert empty.currentIndex() == -1 and empty.currentText() == ""
    assert "Go to" in empty._button.text()
    empty.setCurrentIndex(0)
    assert "…" in empty._button.text()              # shortened to the slot
    assert "very long" in empty._button.toolTip()
    empty.clear()
    assert empty.is_home() and empty.currentData() is None


# ---- a batch still running --------------------------------------------------
def test_the_overview_and_the_texts_fill_in_during_a_run(
        qapp, no_throttle, gate):                                    # noqa: F811
    release, reached = gate
    win = _window(qapp)
    dock = win._results
    try:
        win._results_dock.show()
        win._start_background_run(RUNS)
        # (the first charts of a batch bring their page to the front)
        _wait(qapp, lambda: reached.is_set() and "2 of 6" in
              dock._charts_page.partial_label.text(), what="2 of 6 partial")
        # No more runs finish now: opening the page is enough to fill it.
        dock._tabs.setCurrentWidget(dock._overview_page)
        _wait(qapp, lambda: dock._overview_note.isVisible()
              and " of 6 runs" in dock._overview_note.text.text(), what="the overview")
        assert dock._overview_note.chip.isVisible()
        assert dock._cards["Availability"]._value.text() != "—"
        assert not dock._runs_table.isVisible()
        assert dock._charts_page.partial_chip.isVisibleTo(dock._charts_page)
        assert not dock.has_results()
        dock._tabs.setCurrentWidget(dock._event_page)
        _wait(qapp, lambda: dock._log_model.rowCount() > 0, what="a run's log")
        assert 2 <= dock._run_selector.count() < RUNS
        assert " of 6 runs" in dock._log_kept_note.text()
        dock._run_selector.setCurrentIndex(1)
        dock._tabs.setCurrentWidget(dock._raw_page)
        _wait(qapp, lambda: dock._raw_views["End of Run"].toPlainText().strip(),
              what="the report")
        assert dock._raw_note.isVisible()
        release.set()
        _finish(win, qapp)
        assert dock._live_logs is None and dock._run_selector.count() == RUNS
        assert not dock._raw_note.isVisible()
        dock._tabs.setCurrentWidget(dock._overview_page)
        qapp.processEvents()
        assert not dock._overview_note.isVisible() and dock._runs_table.isVisible()
        assert not dock._charts_page.partial_chip.isVisibleTo(dock._charts_page)
    finally:
        release.set()
        _close(win, qapp)


def test_the_event_log_says_that_no_log_is_ready(qapp):              # noqa: F811
    dock = ResultsDock()
    dock.show()
    dock._tabs.show()
    dock._tabs.setCurrentWidget(dock._event_page)
    qapp.processEvents()

    class Waiting(list):
        has_lines = False
    dock.show_live_text(Waiting(), None, 50)
    assert "starting with run 1" in dock._log_kept_note.text()
    assert dock._live_logs is None
    # looks again soon, not after the 10 s between two updates
    assert dock._live_text_next - time.monotonic() <= 1.0
    dock.close()


# ---- Drivers ----------------------------------------------------------------
def test_the_drivers_list_follows_the_page_and_moves_it(qapp):       # noqa: F811
    from raptor.gui.ui.drivers_page import DriversPage
    page = DriversPage()
    page.resize(900, 320)
    page.show()
    attribution = attribute_logs(
        run_simulation(load_rbd(str(GOLD / "Capacity1" / "input.rbd")), 10))
    attribution["units"] = "hours"
    page.set_attribution(attribution)
    for _ in range(3):
        qapp.processEvents()
    keys = [key for key, _title in page.chart.sections()]
    assert len(keys) >= 3 and [i.key for i in page.nav.items()] == keys
    tops = [page.chart.section_top(k) for k in keys]
    assert tops == sorted(tops) and tops[0] < 20
    assert page.nav.current() == keys[0]
    page.nav.chosen.emit(keys[1])
    qapp.processEvents()
    assert page.nav.current() == keys[1]
    page.close()
    page.deleteLater()
