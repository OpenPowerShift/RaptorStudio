"""Focused regressions for the Final Results UX issues.

#199 Y-axis minimum, #205 per-table Copy/CSV actions, #208 click-to-sort
with filters, and #211 the Weak Link row context menu.
"""
from __future__ import annotations

import csv
import io
import os
from pathlib import Path

import pytest

pytest.importorskip("PySide6")
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QPoint, Qt
from PySide6.QtGui import QContextMenuEvent
from PySide6.QtTest import QTest
from PySide6.QtWidgets import (
    QAbstractItemView, QApplication, QInputDialog, QLabel, QMenu, QPushButton,
    QScrollArea, QTableWidget, QVBoxLayout, QWidget)

from raptor.core.engine.runner import run_simulation_with_reports
from raptor.core.fileio.rbd import load_rbd
from raptor.gui.ui import filedialogs as fdg
from raptor.gui.ui.results import RAW_VALUE_ROLE, ResultsDock

REPO = Path(__file__).resolve().parents[2]
GOLD = REPO / "tests" / "golden"

#: Two blocks with a deliberately mixed ranking, enough for the Importance
#: default-order check without another simulation.
IMPORTANCE_SAMPLE = {
    "mode": "both", "runs": 10, "batches": 2, "blocks": 3,
    "metrics": {"Availability": {
        "baseline": 0.9,
        "rows": [
            {"block": "A", "block_id": 1, "birnbaum": 0.02, "raw": 1.5,
             "rrw": 1.1, "vesely_fussell": 0.2, "perfect": 0.92,
             "failed": 0.90, "sem": 0.001},
            {"block": "B", "block_id": 2, "birnbaum": 0.30, "raw": 4.0,
             "rrw": 1.4, "vesely_fussell": 0.5, "perfect": 0.95,
             "failed": 0.65, "sem": 0.002},
            {"block": "C", "block_id": 3, "birnbaum": None, "raw": None,
             "rrw": None, "vesely_fussell": None, "perfect": 0.90,
             "failed": 0.90, "sem": 0.003},
        ]}},
    "notes": [],
}


@pytest.fixture(scope="module")
def qapp():
    return QApplication.instance() or QApplication([])


@pytest.fixture(scope="module")
def rich_dock(qapp):
    """One real run with capacity, cost and weak-link data."""
    rbd = load_rbd(str(GOLD / "Capacity1" / "input.rbd"))
    row = rbd.sections["SYSTEM_DATA"].rows[0]
    row["weakAnalysis"] = "1"
    row["costAnalysis"] = "1"
    row["capacityAnalysis"] = "1"
    report_data: list = []
    logs, eor, fin = run_simulation_with_reports(
        rbd, num_runs=2, date="fixed", report_sink=report_data)
    dock = ResultsDock()
    dock.set_results(logs, eor, fin, report_data=report_data)
    yield dock
    dock.deleteLater()


def _page_body(page: QWidget) -> QWidget:
    return page.widget() if isinstance(page, QScrollArea) else page


def _table_buttons(page: QWidget) -> list[QPushButton]:
    body = _page_body(page)
    return [b for b in body.findChildren(QPushButton)
            if b.accessibleName().startswith(("Copy ", "Save "))]


def _demo_table(dock: ResultsDock, n: int = 30):
    """A table with a real filter bar and full-precision raw values."""
    rows = [[f"B{i:02d}", (f"{i / 100:.2f}", i / 100)] for i in range(n)]
    table = dock._make_table(["Name", "Value"], rows)
    page = QWidget()
    lay = QVBoxLayout(page)
    dock._add_table_header(lay, "Demo", table)
    lay.addWidget(table)
    page.show()
    return page, table


# --------------------------------------------------------------- #199 Y-min

#: Two runs of the availability plot: time, Ao, green, yellow, red, interval.
_AO_LINES = [
    "SimulationTime Ao Green Yellow Red Interval",
    "10 0.9991 0.9991 0 0.0009 0.9991", "20 0.9992 0.9992 0 0.0008 0.9993",
    "20 0.9992 0.9992 0 0.0008",
    "", "*" * 30 + "End_of_Run_1" + "*" * 30, "",
    "10 0.9994 0.9994 0 0.0006 0.9994", "20 0.9995 0.9995 0 0.0005 0.9996",
    "20 0.9995 0.9995 0 0.0005",
    "", "*" * 30 + "End_of_Run_2" + "*" * 30, "",
]


def _dock_with_plot():
    dock = ResultsDock()
    dock._ao_lines = list(_AO_LINES)
    dock._update_graphs()
    return dock


def test_a_large_plot_is_sampled_not_truncated_to_its_first_rows(qapp):
    rows = ["SimulationTime Ao Green Yellow Red Interval"]
    for run in range(2):
        for i in range(2500):
            rows.append(f"{i + 1} {0.99 - i / 1000000:.6f} 0.9 0.08 0.02 0.99")
        rows += ["", "*" * 30 + f"End_of_Run_{run + 1}" + "*" * 30, ""]
    dock = ResultsDock()
    dock._ao_lines = rows
    dock._update_graphs()
    page = dock._charts_page
    assert len(page._ao_runs) == 2
    assert page._ao_runs[0]["t"][0] == 1.0
    assert page._ao_runs[0]["t"][-1] == 2500.0
    note = page.note.text()
    assert "use all" in note and "first" not in note
    page.select("capacity-band")
    # the note belongs to the charts over time, not to every result chart
    page.select("trial-outcome")
    assert not page.note.isVisibleTo(page)


@pytest.mark.parametrize("key,shown", [
    ("availability-through-run", True),
    ("interval-availability", True),
    ("availability-band", True),
    ("convergence", False),
])
def test_the_axis_floor_control_appears_only_where_it_applies(qapp, key, shown):
    dock = _dock_with_plot()
    dock._charts_page.set_inputs(per_run=[{"availability": 0.999},
                                          {"availability": 0.9995}])
    page = dock._charts_page
    assert page.select(key)
    assert page.floor_button.isVisibleTo(page) is shown
    if shown:
        assert page.floor_button.text() == "Axis from: auto"
        assert "99.9999 %" in page.floor_button.toolTip()


def test_axis_floor_dialog_round_trip_and_range(qapp, monkeypatch):
    dock = _dock_with_plot()
    calls: dict[str, object] = {}

    def fake_get_double(parent, title, label, value, minimum, maximum,
                        decimals):
        calls.update(minimum=minimum, maximum=maximum, decimals=decimals)
        return 25.0, True                      # entered in percent

    monkeypatch.setattr(QInputDialog, "getDouble",
                        staticmethod(fake_get_double))
    seen: list[float] = []
    dock.y_axis_min_changed.connect(seen.append)
    page = dock._charts_page
    page.select("availability-band")
    page.floor_button.click()

    assert calls == {"minimum": 0.0, "maximum": 99.9999, "decimals": 4}
    assert dock.y_axis_min == 0.25
    assert seen == [0.25]
    assert page.floor_button.text() == "Axis from: 25 %"
    assert page.selected_spec().provenance["y_range"] == [0.25, 1.0]


def test_axis_floor_dialog_cancel_changes_nothing(qapp, monkeypatch):
    dock = _dock_with_plot()
    dock.set_y_axis_min(0.4)
    monkeypatch.setattr(QInputDialog, "getDouble",
                        staticmethod(lambda *a, **k: (0.8, False)))
    seen: list[float] = []
    dock.y_axis_min_changed.connect(seen.append)
    dock._charts_page.select("availability-band")
    dock._charts_page.floor_button.click()
    assert dock.y_axis_min == 0.4 and seen == []


def test_a_manual_floor_wins_over_the_fitted_axis(qapp):
    from raptor.api.insight import timecharts
    from raptor.api.series import parse_ao_runs
    runs = parse_ao_runs("\n".join(_AO_LINES))
    fitted = timecharts.availability_band(runs).provenance["y_range"]
    assert 0.99 <= fitted[0] < 0.9991 and fitted[1] == 1.0
    for floor in (0.5, 0.999):
        assert timecharts.availability_band(
            runs, y_floor=floor).provenance["y_range"] == [floor, 1.0]


# -------------------------------------------------------- #205 table actions

def test_no_global_copy_export_header_row_remains(rich_dock):
    texts = [b.text() for b in rich_dock.findChildren(QPushButton)]
    assert "Copy Table" not in texts
    assert "Export CSV…" not in texts
    assert "Export Tables…" not in texts


def test_every_results_table_card_has_a_copy_csv_pair(rich_dock):
    checked = 0
    for i in range(rich_dock._details_tabs.count()):
        page = rich_dock._details_tabs.widget(i)
        body = _page_body(page)
        tables = [t for t in body.findChildren(QTableWidget)
                  if t.rowCount() > 0]
        if not tables:
            continue
        buttons = _table_buttons(page)
        assert len(buttons) == 2 * len(tables), (
            rich_dock._details_tabs.tabText(i))
        for button in buttons:
            assert button.text() == ""
            assert button.accessibleName()
            assert button.toolTip()
            assert not button.icon().isNull()
        checked += 1
    assert checked >= 4, "expected Summary/Logistics/Sparing/Capacity/Cost/Weak"


def test_per_table_actions_hug_a_narrow_table_on_a_wide_page(qapp):
    dock = ResultsDock()
    page = QWidget()
    page.resize(900, 600)
    lay = QVBoxLayout(page)
    table = dock._make_table(
        ["Name", "Value"], [["x", ("1.00", 1.0)]])
    dock._add_table_header(lay, "Narrow", table)
    lay.addWidget(table)
    lay.addStretch(1)
    page.show()
    QApplication.processEvents()

    strip = page.findChild(QWidget, "TableActionStrip")
    assert strip is not None
    assert table.width() < page.width() // 2
    assert strip.width() == table.width()
    title = strip.findChild(QLabel, "TableTitle")
    assert title is not None and title.width() > 0
    strip_right = strip.mapTo(page, QPoint(strip.width(), 0)).x()
    table_right = table.mapTo(page, QPoint(table.width(), 0)).x()
    assert abs(strip_right - table_right) <= 1
    copy = strip.findChild(QPushButton, "TableCopyButton")
    assert copy is not None
    assert copy.accessibleName() == "Copy Narrow table"
    buttons = strip.findChildren(QPushButton)
    assert {b.objectName() for b in buttons} == {
        "TableCopyButton", "TableCsvButton"}
    assert max(b.geometry().right() for b in buttons) >= strip.width() - 8

    page.resize(1200, 700)
    QApplication.processEvents()
    assert strip.width() == table.width()
    page.deleteLater()
    dock.deleteLater()


def test_action_strip_clamps_a_wide_table_to_its_scroll_viewport(qapp):
    dock = ResultsDock()
    inner = QWidget()
    lay = QVBoxLayout(inner)
    headers = [f"Very long column heading {i}" for i in range(12)]
    table = dock._make_table(
        headers, [[f"value {i}" for i in range(12)]])
    table.setMinimumWidth(900)      # wider than the scroll viewport
    dock._add_table_header(lay, "Wide", table)
    lay.addWidget(table)
    lay.addStretch(1)
    scroll = dock._scroll_wrap(inner)
    scroll.resize(320, 240)
    scroll.show()
    QApplication.processEvents()
    QTest.qWait(20)

    strip = inner.findChild(QWidget, "TableActionStrip")
    assert strip is not None
    viewport = scroll.viewport().width()
    assert table.width() > viewport, "fixture must be wider than the viewport"
    assert strip.width() <= viewport
    left = strip.mapTo(scroll.viewport(), QPoint(0, 0)).x()
    assert strip.width() == viewport - left
    csv = strip.findChild(QPushButton, "TableCsvButton")
    assert csv is not None
    right = strip.mapTo(scroll.viewport(),
                        QPoint(strip.width(), 0)).x()
    assert right <= viewport + 1

    scroll.resize(380, 260)
    QApplication.processEvents()
    viewport = scroll.viewport().width()
    left = strip.mapTo(scroll.viewport(), QPoint(0, 0)).x()
    assert strip.width() == viewport - left
    scroll.deleteLater()
    dock.deleteLater()


def test_every_final_results_table_is_read_only(rich_dock, qapp):
    importance = ResultsDock()
    importance.set_results([], "", "", report_data=[],
                           importance=IMPORTANCE_SAMPLE)
    checked = 0
    try:
        for dock in (rich_dock, importance):
            for i in range(dock._details_tabs.count()):
                page = dock._details_tabs.widget(i)
                for table in _page_body(page).findChildren(QTableWidget):
                    assert table.editTriggers() == \
                        QAbstractItemView.EditTrigger.NoEditTriggers
                    if table.rowCount() and table.columnCount():
                        table.setCurrentCell(0, 0)
                        table.editItem(table.item(0, 0))
                        assert table.state() != \
                            QAbstractItemView.State.EditingState
                        checked += 1
    finally:
        importance.deleteLater()
    assert checked >= 6, "expected every Final Results sub-tab to be covered"


def test_summary_logistics_and_weak_cards_do_not_repeat_headings(rich_dock):
    for tab in ("Summary", "Logistics", "Weak Link"):
        index = next((i for i in range(rich_dock._details_tabs.count())
                      if rich_dock._details_tabs.tabText(i) == tab), None)
        if index is None:
            continue
        page = rich_dock._details_tabs.widget(index)
        body = _page_body(page)
        titles = [lb.text() for lb in body.findChildren(QLabel)
                  if lb.objectName() == "TableTitle"]
        assert titles == [], f"{tab} repeats a table heading: {titles}"
        assert _table_buttons(page), f"{tab} lost its table actions"


def test_weak_page_has_no_generic_goto_buttons(rich_dock):
    index = next(i for i in range(rich_dock._details_tabs.count())
                 if rich_dock._details_tabs.tabText(i) == "Weak Link")
    page = rich_dock._details_tabs.widget(index)
    texts = [b.text() for b in _page_body(page).findChildren(QPushButton)]
    assert "Go to Selected Element" not in texts


def test_cost_block_action_names_do_not_embed_the_live_count(rich_dock):
    cost = rich_dock._cost_tables[0]
    index = next(i for i in range(rich_dock._details_tabs.count())
                 if rich_dock._details_tabs.tabText(i) == "Cost")
    page = rich_dock._details_tabs.widget(index)
    buttons = _table_buttons(page)
    assert buttons
    assert all("(" not in b.accessibleName() for b in buttons)
    name = cost.item(0, 0).text()
    try:
        rich_dock.set_level_filter({name})
        assert "Blocks (" in rich_dock._cost_blocks_label.text()
        assert all("(" not in b.accessibleName()
                   for b in _table_buttons(page))
    finally:
        rich_dock.set_level_filter(None)


def test_importance_table_has_per_table_copy_csv(qapp):
    dock = ResultsDock()
    dock.set_results([], "", "", report_data=[], importance=IMPORTANCE_SAMPLE)
    index = next(i for i in range(dock._details_tabs.count())
                 if dock._details_tabs.tabText(i) == "Importance")
    page = dock._details_tabs.widget(index)
    assert len(_table_buttons(page)) == 2
    buttons = _table_buttons(page)
    assert all(not b.icon().isNull() for b in buttons)
    dock.deleteLater()


def test_per_table_copy_and_csv_respect_filter_sort_and_precision(
        qapp, monkeypatch, tmp_path):
    dock = ResultsDock()
    page, table = _demo_table(dock, 30)
    bar = table._filter_bar
    bar.set_shown(True)
    bar._editors[0].setText("B1")
    bar._timer.stop()
    bar.apply()
    dock._apply_sort(table, "DEMO", (1, Qt.SortOrder.DescendingOrder))
    bar.apply()       # sorting changes the model layout; re-hide the misses
    visible = bar.visible_rows()
    assert 0 < len(visible) < 30
    raw_order = [table.item(r, 1).data(RAW_VALUE_ROLE) for r in visible]
    assert raw_order == sorted(raw_order, reverse=True)

    copy = next(b for b in page.findChildren(QPushButton)
                if b.accessibleName() == "Copy Demo table")
    copy.click()
    lines = qapp.clipboard().text().splitlines()
    assert lines[0] == "Name\tValue"
    assert [ln.split("\t")[0] for ln in lines[1:]] == [
        table.item(r, 0).text() for r in visible]
    assert str(raw_order[0]) in lines[1]

    target = tmp_path / "demo.csv"
    monkeypatch.setattr(
        fdg, "getSaveFileName",
        staticmethod(lambda *a, **k: (str(target), "CSV (*.csv)")))
    save = next(b for b in page.findChildren(QPushButton)
                if b.accessibleName() == "Save Demo table as CSV")
    save.click()
    parsed = list(csv.reader(io.StringIO(target.read_text(encoding="utf-8"))))
    assert parsed[0] == ["Name", "Value"]
    assert [row[0] for row in parsed[1:]] == [
        table.item(r, 0).text() for r in visible]
    assert parsed[1][1] == f"{raw_order[0]:.17g}" or \
        float(parsed[1][1]) == pytest.approx(raw_order[0])
    page.deleteLater()
    dock.deleteLater()


# ------------------------------------------------------------- #208 sorting

def test_numeric_sort_uses_raw_value_and_keeps_bad_values_last(qapp):
    dock = ResultsDock()
    table = dock._make_table(
        ["Name", "Value"],
        [["a", ("0.10", 0.2)], ["b", ("0.10", 0.1)],
         ["c", ("N/A", None)], ["d", ("—", None)]])
    for i, order in enumerate((Qt.SortOrder.AscendingOrder,
                               Qt.SortOrder.DescendingOrder)):
        dock._apply_sort(table, f"NUMERIC-{i}", (1, order))
        names = [table.item(r, 0).text() for r in range(table.rowCount())]
        assert names[-2:] == ["c", "d"]      # N/A and — always last
    dock._apply_sort(table, "NUMERIC-ASC", (1, Qt.SortOrder.AscendingOrder))
    assert [table.item(r, 0).text() for r in range(2)] == ["b", "a"]
    dock._apply_sort(table, "NUMERIC-DESC", (1, Qt.SortOrder.DescendingOrder))
    assert [table.item(r, 0).text() for r in range(2)] == ["a", "b"]


def test_sort_uses_full_unelided_name(qapp):
    dock = ResultsDock()
    one = "Pump_Alpha_Station_Number_One"
    two = "Pump_Alpha_Station_Number_Two"
    rows = [[dock._elide(two), (1, 1)], [dock._elide(one), (2, 2)]]
    table = dock._make_table(["Name", "X"], rows)
    table.item(0, 0).setData(Qt.ItemDataRole.UserRole, two)
    table.item(1, 0).setData(Qt.ItemDataRole.UserRole, one)
    dock._apply_sort(table, "NAMES", (0, Qt.SortOrder.AscendingOrder))
    assert table.item(0, 0).data(Qt.ItemDataRole.UserRole) == one
    assert table.item(1, 0).data(Qt.ItemDataRole.UserRole) == two


@pytest.mark.parametrize("title,column,order", [
    ("SUMMARY", -1, None),
    ("LOGISTICS", -1, None),
    ("SPARING", 0, Qt.SortOrder.AscendingOrder),
])
def test_section_default_order(rich_dock, title, column, order):
    table = rich_dock.section_table(title)
    if table is None:
        pytest.skip(f"{title} not present in this fixture")
    header = table.horizontalHeader()
    assert header.sortIndicatorSection() == column
    if order is not None:
        assert header.sortIndicatorOrder() == order


def test_capacity_cost_and_weak_default_orders(rich_dock):
    cap = rich_dock._cap_table
    assert cap.horizontalHeader().sortIndicatorSection() == 3
    assert cap.horizontalHeader().sortIndicatorOrder() == \
        Qt.SortOrder.DescendingOrder
    flows = [cap.item(r, 3).data(RAW_VALUE_ROLE)
             for r in range(cap.rowCount())]
    assert flows == sorted(flows, reverse=True)

    cost = rich_dock._cost_tables[0]
    assert cost.horizontalHeader().sortIndicatorSection() == 5
    assert cost.horizontalHeader().sortIndicatorOrder() == \
        Qt.SortOrder.DescendingOrder
    totals = [cost.item(r, 5).data(RAW_VALUE_ROLE)
              for r in range(cost.rowCount())]
    # ... and their total last, whatever the order
    assert totals[:-1] == sorted(totals[:-1], reverse=True)
    assert totals[-1] == pytest.approx(sum(totals[:-1]))

    weak_index = next(i for i in range(rich_dock._details_tabs.count())
                      if rich_dock._details_tabs.tabText(i) == "Weak Link")
    weak_page = rich_dock._details_tabs.widget(weak_index)
    blocks = _page_body(weak_page).findChildren(QTableWidget)[0]
    assert blocks.horizontalHeader().sortIndicatorSection() == 2
    assert blocks.horizontalHeader().sortIndicatorOrder() == \
        Qt.SortOrder.DescendingOrder
    values = [blocks.item(r, 2).data(RAW_VALUE_ROLE)
              for r in range(blocks.rowCount())]
    assert values == sorted(values, reverse=True)


def test_importance_defaults_to_birnbaum_descending(qapp):
    dock = ResultsDock()
    dock.set_results([], "", "", report_data=[], importance=IMPORTANCE_SAMPLE)
    index = next(i for i in range(dock._details_tabs.count())
                 if dock._details_tabs.tabText(i) == "Importance")
    table = _page_body(dock._details_tabs.widget(index)).findChildren(
        QTableWidget)[0]
    assert table.horizontalHeader().sortIndicatorSection() == 1
    assert table.horizontalHeader().sortIndicatorOrder() == \
        Qt.SortOrder.DescendingOrder
    values = [table.item(r, 1).data(RAW_VALUE_ROLE)
              for r in range(table.rowCount())]
    assert values[:-1] == sorted(values[:-1], reverse=True)
    assert values[-1] is None       # Birnbaum undefined sorts last
    dock.deleteLater()


def test_the_importance_page_says_how_its_table_is_sorted(qapp):
    """#843: "Ranked by Vesely-Fussell" stood over a table sorted by Birnbaum."""
    from PySide6.QtWidgets import QLabel

    def said(rows):
        entry = {**IMPORTANCE_SAMPLE["metrics"]["Availability"], "rows": rows}
        dock = ResultsDock()
        dock.set_results([], "", "", report_data=[], importance={
            **IMPORTANCE_SAMPLE, "metrics": {"Availability": entry}})
        try:
            return [w.text() for w in dock.findChildren(QLabel)
                    if w.text().startswith("The table starts sorted")]
        finally:
            dock.deleteLater()
    rows = IMPORTANCE_SAMPLE["metrics"]["Availability"]["rows"]
    assert said(rows) == [
        "The table starts sorted by Birnbaum. Select the Vesely-Fussell "
        "heading to sort it by this ranking."]
    # one-sided sets have no Birnbaum: the table is then in the ranking's order
    assert said([{**r, "birnbaum": None} for r in rows]) == []


def test_sort_survives_a_filter_pass(qapp):
    dock = ResultsDock()
    _page, table = _demo_table(dock, 30)
    dock._apply_sort(table, "FILTERED", (1, Qt.SortOrder.DescendingOrder))
    header = table.horizontalHeader()
    before = (header.sortIndicatorSection(), header.sortIndicatorOrder())
    bar = table._filter_bar
    bar.set_shown(True)
    bar._editors[0].setText("B1")
    bar._timer.stop()
    bar.apply()
    assert (header.sortIndicatorSection(),
            header.sortIndicatorOrder()) == before
    visible = bar.visible_rows()
    assert [table.item(r, 1).data(RAW_VALUE_ROLE) for r in visible] == \
        sorted((table.item(r, 1).data(RAW_VALUE_ROLE) for r in visible),
               reverse=True)
    bar.clear()
    assert (header.sortIndicatorSection(),
            header.sortIndicatorOrder()) == before


def test_hierarchy_scope_survives_a_sort_with_a_filter_bar(qapp):
    lines = ["***SPARING***", "Spares_Utilization",
             "blockName             SpareSource            MinUsed      AveUsed   MaxUsed        StDev"]
    for i in range(15):
        name = "alpha" if i == 0 else "beta" if i == 1 else f"row{i:02d}"
        lines.append(f"{name:<22}Custom                       1         1.00         1         0.00")
    dock = ResultsDock()
    dock._populate_details(lines)
    table = dock.section_table("SPARING")
    assert table._filter_bar is not None
    bar = table._filter_bar
    dock.set_level_filter({"alpha", "beta"})
    bar.set_shown(True)
    assert {table.item(r, 0).text() for r in range(table.rowCount())
            if not table.isRowHidden(r)} == {"alpha", "beta"}

    table.sortItems(3, Qt.SortOrder.DescendingOrder)  # AveUsed
    QTest.qWait(50)
    assert table.horizontalHeader().sortIndicatorSection() == 3
    assert {table.item(r, 0).text() for r in range(table.rowCount())
            if not table.isRowHidden(r)} == {"alpha", "beta"}


def test_sort_indicator_survives_a_results_rebuild(qapp):
    dock = ResultsDock()
    lines = [
        "Final_Results_Report for x.rbd  fixed",
        "***SUMMARY***",
        "                         Minimum         Mean            Maximum         St.Dev          SEM",
        "Availability             0.746514202     0.752532575     0.758550947     0.008511264     0.006018372",
        "MTBDE                    100.0           110.0           120.0           1.0             0.1",
    ]
    dock._populate_details(lines)
    table = dock.section_table("SUMMARY")
    table.sortItems(0, Qt.SortOrder.AscendingOrder)  # the user's click
    assert dock._sort_states["SECTION::SUMMARY"] == (
        0, Qt.SortOrder.AscendingOrder)
    dock._populate_details(lines)
    rebuilt = dock.section_table("SUMMARY")
    assert rebuilt.horizontalHeader().sortIndicatorSection() == 0
    assert rebuilt.horizontalHeader().sortIndicatorOrder() == \
        Qt.SortOrder.AscendingOrder
    assert rebuilt.item(0, 0).text() == "Availability"


# --------------------------------------------------------- #211 Weak menus

def test_weak_link_context_menu_selects_row_and_emits_element(rich_dock):
    index = next(i for i in range(rich_dock._details_tabs.count())
                 if rich_dock._details_tabs.tabText(i) == "Weak Link")
    page = rich_dock._details_tabs.widget(index)
    page.show()
    QApplication.processEvents()
    tables = [t for t in _page_body(page).findChildren(QTableWidget)
              if t.rowCount() > 1]
    assert tables
    table = tables[0]
    kind = "block"
    row = 1
    point = table.visualItemRect(table.item(row, 0)).center()
    seen: list[tuple[str, str]] = []
    rich_dock.element_clicked.connect(
        lambda k, n: seen.append((k, n)))
    menu = rich_dock._goto_menu_at(table, kind, point)
    assert isinstance(menu, QMenu)
    assert table.currentRow() == row
    action = next(a for a in menu.actions()
                  if a.text() == "Go to selected element")
    action.trigger()
    name = table.item(row, 0).data(Qt.ItemDataRole.UserRole) or \
        table.item(row, 0).text()
    assert seen[-1] == (kind, name)


def test_weak_link_context_menu_uses_the_right_kind_per_table(rich_dock):
    index = next(i for i in range(rich_dock._details_tabs.count())
                 if rich_dock._details_tabs.tabText(i) == "Weak Link")
    page = rich_dock._details_tabs.widget(index)
    page.show()
    QApplication.processEvents()
    tables = [t for t in _page_body(page).findChildren(QTableWidget)
              if t.rowCount() > 1]
    kinds = ["block"] + ["node"] * (len(tables) - 1)
    seen: list[tuple[str, str]] = []
    rich_dock.element_clicked.connect(lambda k, n: seen.append((k, n)))
    for table, kind in zip(tables, kinds):
        point = table.visualItemRect(table.item(0, 0)).center()
        menu = rich_dock._goto_menu_at(table, kind, point)
        assert menu is not None
        next(a for a in menu.actions()
             if a.text() == "Go to selected element").trigger()
        assert seen[-1][0] == kind
    assert [k for k, _n in seen] == kinds


def test_weak_link_empty_context_area_does_nothing(rich_dock):
    index = next(i for i in range(rich_dock._details_tabs.count())
                 if rich_dock._details_tabs.tabText(i) == "Weak Link")
    page = rich_dock._details_tabs.widget(index)
    tables = [t for t in _page_body(page).findChildren(QTableWidget)
              if t.rowCount() > 0]
    assert tables
    assert rich_dock._goto_menu_at(tables[0], "block",
                                   QPoint(-10, -10)) is None


def test_weak_link_real_context_menu_request_and_double_click(
        rich_dock, monkeypatch, qapp):
    index = next(i for i in range(rich_dock._details_tabs.count())
                 if rich_dock._details_tabs.tabText(i) == "Weak Link")
    rich_dock.show()
    rich_dock._tabs.show()
    rich_dock._tabs.setCurrentWidget(rich_dock._details_holder)
    rich_dock._details_tabs.setCurrentIndex(index)
    QApplication.processEvents()
    page = rich_dock._details_tabs.widget(index)
    table = next(t for t in _page_body(page).findChildren(QTableWidget)
                 if t.rowCount() > 1)
    assert table.isVisible() and table.viewport().isVisible()

    requests: list[tuple[object, str, int]] = []

    def fake_show(target, kind, pos):
        menu = rich_dock._goto_menu_at(target, kind, pos)
        if menu is not None:
            requests.append((target, kind, target.currentRow()))
            menu.deleteLater()

    monkeypatch.setattr(rich_dock, "_show_goto_menu", fake_show)
    row = 1
    point = table.visualItemRect(table.item(row, 0)).center()
    event = QContextMenuEvent(
        QContextMenuEvent.Reason.Mouse, point,
        table.viewport().mapToGlobal(point))
    QApplication.sendEvent(table.viewport(), event)
    assert requests == [(table, "block", row)]

    requests.clear()
    # Make a genuinely empty strip inside the viewport, below the last row.
    full = table.maximumHeight() + 40
    table.setMinimumHeight(full)
    table.setMaximumHeight(full)
    QApplication.processEvents()
    empty_point = QPoint(table.viewport().width() - 2,
                         table.viewport().height() - 2)
    assert not table.indexAt(empty_point).isValid()
    empty = QContextMenuEvent(
        QContextMenuEvent.Reason.Mouse, empty_point,
        table.viewport().mapToGlobal(empty_point))
    QApplication.sendEvent(table.viewport(), empty)
    assert requests == []       # empty area does nothing

    seen: list[tuple[str, str]] = []
    rich_dock.element_clicked.connect(lambda k, n: seen.append((k, n)))
    double_point = table.visualItemRect(table.item(0, 0)).center()
    QTest.mouseClick(table.viewport(), Qt.MouseButton.LeftButton,
                     pos=double_point)
    QTest.mouseDClick(table.viewport(), Qt.MouseButton.LeftButton,
                      pos=double_point)
    QTest.qWait(20)
    assert seen and seen[-1][0] == "block"
    table.setMinimumHeight(full - 40)
    table.setMaximumHeight(full - 40)
    rich_dock.hide()
