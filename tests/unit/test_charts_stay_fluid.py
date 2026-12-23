"""A big batch's charts must not stop the window answering: chart builders
read the batch once, the overview's charts are worked out off the GUI
thread and only drawn while on screen, and a running batch's refresh waits
for a chart still being built."""
from __future__ import annotations

import os
import time
from types import SimpleNamespace

import pytest

pytest.importorskip("PySide6")
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtGui import QPixmap
from PySide6.QtWidgets import QApplication

from raptor.api.insight import charts
from raptor.gui.ui.chart_group_overview import (
    CardData, ChartGroupOverview, Section,
)
from raptor.gui.ui.partial_results import PartialPublisher

from tests.unit.test_chart_smoothness import _page


@pytest.fixture(scope="module")
def qapp():
    return QApplication.instance() or QApplication([])


def _wait(qapp, condition, timeout=30.0):
    deadline = time.monotonic() + timeout
    while not condition():
        assert time.monotonic() < deadline, "timed out"
        qapp.processEvents()
        time.sleep(0.01)


def test_element_costs_reads_the_batch_once():
    """Each part that cost nothing used to read every run back again, so the
    cost charts of a 1,000-run batch took 11 s each."""
    reads = []
    empty = SimpleNamespace(name="Spare", total=0.0)
    cost = SimpleNamespace(
        blocks={1: SimpleNamespace(name="Pump", total=0.0)},
        spare_pools={i: empty for i in range(5)}, resources={}, events={},
        system_down_cost=0.0, system_lost_flow_cost=0.0)

    class Batch:
        def __iter__(self):
            reads.append(1)
            return iter([SimpleNamespace(cost=cost)] * 3)

    rows = charts.element_costs(Batch())
    assert [row["name"] for row in rows] == ["Pump"]   # a block stays at $0
    assert len(reads) == 1


def test_a_hidden_overview_draws_nothing(qapp):
    drawn = []
    overview = ChartGroupOverview()
    overview.set_providers(lambda _k, _w: None,
                           lambda key, _w: drawn.append(key) or QPixmap(4, 4))
    cards = [CardData("a", "A", ""), CardData("b", "B", "")]
    overview.show_sections("g", "G", "", [Section("", "", cards)])
    for _ in range(5):
        qapp.processEvents()
    assert drawn == [] and overview.pending() == 2
    overview.show()
    _wait(qapp, lambda: not overview.pending())
    assert sorted(drawn) == ["a", "b"]
    overview.close()


def test_the_overview_charts_are_built_off_the_gui_thread(qapp, monkeypatch):
    import threading
    page = _page(qapp)
    monkeypatch.delenv("RAPTOR_CHARTS_SYNC", raising=False)
    threads = []
    original = page._safe

    def safe(entry):
        threads.append(threading.current_thread() is threading.main_thread())
        return original(entry)

    monkeypatch.setattr(page, "_safe", safe)
    page.nav.setCurrentItem(page._all_item)
    _wait(qapp, lambda: not page.overview.pending() and not page.building)
    assert threads and not any(threads)
    assert page._thumbs
    page.close()


def test_the_page_says_while_a_chart_is_being_built(qapp, monkeypatch):
    page = _page(qapp)
    assert not page.building
    monkeypatch.delenv("RAPTOR_CHARTS_SYNC", raising=False)
    monkeypatch.setattr(page._jobs, "request", lambda *_a, **_k: None)
    page.select("ecdf")
    assert page.building
    page._on_chart_built("ecdf", page._chart_token, None, "no")
    assert not page.building
    page.close()


def test_runs_merged_in_a_burst_are_published_once_due(monkeypatch):
    """A parallel batch's chunks land all at once; the runs after the first
    snapshot of a burst waited for the next burst."""
    from raptor.gui.ui import partial_results
    now = [1000.0]
    monkeypatch.setattr(partial_results.time, "monotonic", lambda: now[0])
    published: list = []
    rows: list = []
    publisher = PartialPublisher(published.append, total=100, batch=rows)
    for _ in range(8):
        rows.append(object())
        publisher.on_run(SimpleNamespace(row=rows[-1]))
    assert [snap.done for snap in published] == [1]
    publisher.flush()
    assert len(published) == 1                  # not due yet
    now[0] += 10.1
    publisher.flush()
    publisher.flush()
    assert [snap.done for snap in published] == [1, 8]


def test_a_partial_redraw_is_not_held_for_ever(monkeypatch):
    """All Charts builds one chart after another, so "something is being
    built" can stay true for minutes: the results must still be drawn."""
    from raptor.gui.ui import background_run_mixin as mixin

    clock = [100.0]
    monkeypatch.setattr(mixin.time, "monotonic", lambda: clock[0])
    win = SimpleNamespace(_results=SimpleNamespace(building_charts=True),
                          _REDRAW_HOLD_LIMIT=30.0, _bg_held_since=None)
    hold = mixin.BackgroundRunMixin._hold_redraw

    assert hold(win, True)
    clock[0] += 29.0
    assert hold(win, True)
    clock[0] += 2.0
    assert not hold(win, True)          # waited long enough: draw
    assert hold(win, False)             # but the live plots still wait
    win._results.building_charts = False
    assert not hold(win, True)
