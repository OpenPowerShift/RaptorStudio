"""The *Stop early when* controls, and the Results tables during a run: headings
that stay in sight, tinted changes, and a tooltip on every heading."""
from __future__ import annotations

import os
import time

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
pytest.importorskip("PySide6")

from PySide6.QtCore import QPoint  # noqa: E402
from PySide6.QtWidgets import (  # noqa: E402
    QApplication, QScrollArea, QTableWidget, QTableWidgetItem, QVBoxLayout, QWidget,
)

from raptor.core.fileio.rbds import load_rbds  # noqa: E402
from raptor.gui.widgets import change_flash  # noqa: E402

MODELS = "new_docs/models"


@pytest.fixture(scope="module")
def app():
    return QApplication.instance() or QApplication([])


@pytest.fixture()
def window(app, monkeypatch):
    from raptor.gui import cores
    from raptor.gui.ui.main_window import MainWindow
    monkeypatch.setattr(cores, "chosen", lambda: 1)
    win = MainWindow()
    yield win
    win._dirty = False
    win.close()


def run(app, win, model: str, trials: int) -> None:
    win._load_into_app(load_rbds(f"{MODELS}/{model}"), None)
    win._set_exp_field("trials", trials)
    win._start_background_run(trials)
    end = time.monotonic() + 90
    while win._run_in_progress and time.monotonic() < end:
        app.processEvents()
        time.sleep(0.002)
    assert not win._run_in_progress


def test_both_places_show_one_setting(app, window):
    window._load_into_app(load_rbds(f"{MODELS}/WindFarm1.rbds"), None)
    panel, page = window._run_panel._stop_when, window._results._stop_when
    page.box.click()
    assert panel.box.isChecked()
    panel.confidence.setCurrentIndex(panel.confidence.findData(0.99))
    assert page.setting() == panel.setting() == {
        "on": True, "metric": "system.ao", "within": 0.1, "confidence": 0.99}
    window._undo_stack.undo()
    assert page.setting()["confidence"] == 0.95


def test_the_setting_can_change_during_a_run(app, window, monkeypatch):
    from raptor.gui.ui.early_stop import EarlyStop
    window._load_into_app(load_rbds(f"{MODELS}/WindFarm1.rbds"), None)
    rule = EarlyStop(window._current_experiment()["stop_when"], 100)
    window._early_stop = rule
    window._run_in_progress = True
    try:
        window._results._stop_when.box.click()
        assert rule.setting["on"]
        assert window._current_experiment()["stop_when"]["on"]
    finally:
        window._run_in_progress = False
        window._early_stop = None


def test_a_run_ends_early_and_its_count_becomes_the_trials(app, window):
    window._load_into_app(load_rbds(f"{MODELS}/WindFarm1.rbds"), None)
    model = f"{MODELS}/WindFarm1.rbds"
    window._load_into_app(load_rbds(model), None)
    window._set_exp_fields({"trials": 640, "stop_when": {
        "on": True, "metric": "system.mdt", "within": 0.5, "confidence": 0.9}})
    window._start_background_run(640)
    end = time.monotonic() + 90
    while window._run_in_progress and time.monotonic() < end:
        app.processEvents()
        time.sleep(0.002)
    results = window._results
    runs = results.run_count()
    assert 50 <= runs < 640
    assert results._manifest["ended_early"]["runs"] == runs
    assert "Ended early" in results._stop_when.status.text()
    assert not results._stop_when.use.isHidden()
    results._stop_when.use.click()
    now = window._current_experiment()
    assert (now["trials"], now["stop_when"]["on"]) == (runs, False)
    window._undo_stack.undo()
    now = window._current_experiment()
    assert (now["trials"], now["stop_when"]["on"]) == (640, True)


def test_the_cards_say_how_far_the_mean_may_be_off(app, window):
    run(app, window, "WindFarm1.rbds", 20)
    cards = window._results._cards
    assert "± " in cards["Availability"]._range.text()
    assert "(95 %)" in cards["Availability"]._range.text()
    for card in cards.values():         # none on a `>` lower bound
        if "rough estimate" in card._range.text():
            assert "± " not in card._range.text()


def test_every_heading_has_a_tooltip_and_pages_keep_their_place(app, window):
    run(app, window, "WindFarm8.rbds", 3)
    results = window._results
    window._results_dock.setFloating(True)
    window._results_dock.resize(1100, 520)
    window._results_dock.show()
    results._tabs.setCurrentWidget(results._details_holder)
    tabs = results._details_tabs
    tops, bare = set(), []
    for i in range(tabs.count()):
        tabs.setCurrentIndex(i)
        app.processEvents()
        tops.add(tabs.mapTo(results, QPoint(0, 0)).y())
        for table in tabs.widget(i).findChildren(QTableWidget):
            for c in range(table.columnCount()):
                head = table.horizontalHeaderItem(c)
                if head is not None and head.text() and not head.toolTip():
                    bare.append((tabs.tabText(i), head.text()))
    assert bare == []
    assert len(tops) == 1


def _table(rows: int) -> QTableWidget:
    table = QTableWidget(rows, 2)
    table.setHorizontalHeaderLabels(["Name", "Total"])
    for r in range(rows):
        table.setItem(r, 0, QTableWidgetItem(f"b{r}"))
        table.setItem(r, 1, QTableWidgetItem(str(r)))
    table.setMinimumHeight(30 * (rows + 1))
    return table


def test_headings_stay_in_sight(app):
    from raptor.gui.widgets.sticky_headers import keep_headers
    inner = QWidget()
    lay = QVBoxLayout(inner)
    first, second = _table(40), _table(40)
    lay.addWidget(first)
    lay.addWidget(second)
    page = QScrollArea()
    page.setWidgetResizable(True)
    page.setWidget(inner)
    keep_headers(page)
    page.resize(400, 300)
    page.show()
    app.processEvents()
    page.verticalScrollBar().setValue(400)
    app.processEvents()
    header = first.horizontalHeader()
    assert header.mapTo(page.viewport(), QPoint(0, 0)).y() == 0
    assert second.horizontalHeader().y() == second.frameWidth()
    page.verticalScrollBar().setValue(0)
    assert header.y() == first.frameWidth()
    page.close()


@pytest.mark.parametrize("choice, least, tinted", [
    ("any", 0.0, 2), ("1", 0.01, 1), ("off", None, 0)])
def test_changes_are_tinted_by_the_preference(app, monkeypatch, choice, least, tinted):
    from raptor.gui.ui import settings
    from raptor.gui.ui.results_common import RAW_VALUE_ROLE
    monkeypatch.setattr(settings, "get", lambda key, default=None: choice)
    monkeypatch.setattr(settings, "get_bool", lambda key, default=False: False)
    assert change_flash.least_change() == least
    table = _table(3)
    for r, value in enumerate((100.0, 100.0, 100.0)):
        table.item(r, 1).setText(f"{value:.1f}")
        table.item(r, 1).setData(RAW_VALUE_ROLE, value)
    before = change_flash.note(table)
    for r, value in enumerate((100.0, 100.5, 120.0)):
        table.item(r, 1).setText(f"{value:.1f}")
        table.item(r, 1).setData(RAW_VALUE_ROLE, value)
    assert change_flash.flash(table, before) == tinted


def test_a_missed_target_is_reported_and_offers_more_trials(app, window):
    window._load_into_app(load_rbds(f"{MODELS}/WindFarm1.rbds"), None)
    window._set_exp_fields({"trials": 60, "stop_when": {
        "on": True, "metric": "system.ao", "within": 0.01, "confidence": 0.99}})
    window._start_background_run(60)
    end = time.monotonic() + 90
    while window._run_in_progress and time.monotonic() < end:
        app.processEvents()
        time.sleep(0.002)
    row = window._results._stop_when
    assert window._results.run_count() == 60
    assert row.status.text().startswith("Target not reached.")
    assert "not precise enough yet" in window._statusbar.currentMessage()
    assert row.use.text().startswith("Raise trials to ")
    row.use.click()
    now = window._current_experiment()
    assert now["trials"] > 60 and now["stop_when"]["on"]


def test_more_trials_rounds_up_with_some_to_spare():
    from raptor.gui.widgets.stop_when import more_trials
    assert [more_trials(n) for n in (0, 95, 4276, 9_900_000)] == [0, 110, 4800, 0]


def test_the_measure_chosen_on_the_overview_rewrites_its_line(app, window):
    """#717: the row already held the new setting when the model reported it,
    so the line under it kept speaking of the old measure."""
    run(app, window, "WindFarm1.rbds", 30)
    page = window._results._stop_when
    before = page.status.text()
    page.measure.setCurrentIndex(page.measure.findData("system.capacity"))
    assert page.setting()["metric"] == "system.capacity"
    assert page.status.text() != before
    assert "elivered capacity" in page.status.text()
