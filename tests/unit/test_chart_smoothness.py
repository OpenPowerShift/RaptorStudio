"""The Charts page stays smooth to read while a batch is still running:
hovering, zooming, scrolling and switching charts or groups do not redo work
the last refresh already did, and a refresh keeps where the reader was."""
from __future__ import annotations

import os

import pytest

pytest.importorskip("PySide6")
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QPoint
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication

from raptor.gui.ui.chart_widget import ChartWidget
from raptor.gui.ui.charts_page import ChartsPage

from tests.unit.insight.test_chart_widget_drag_band import _timeline
from tests.unit.test_charts_page import _inputs, _series


@pytest.fixture(scope="module")
def qapp():
    return QApplication.instance() or QApplication([])


def _counting(widget: ChartWidget) -> list[int]:
    """Count the widget's full paints of the chart (not the cursor)."""
    calls = [0]
    original = widget._paint_body

    def body(*args, **kwargs):
        calls[0] += 1
        return original(*args, **kwargs)

    widget._paint_body = body
    return calls


def _feed(page: ChartsPage, done: int, total: int = 100) -> None:
    per_run, attribution, importance = _inputs()
    page.set_inputs(per_run=per_run, attribution=attribution,
                    importance=importance, units="hours", run_id="r_1",
                    partial=(done, total))


def _page(qapp) -> ChartsPage:
    page = ChartsPage()
    page.resize(1100, 700)
    page.show()
    _feed(page, 1)
    page.set_series(*_series())
    qapp.processEvents()
    return page


def test_the_reading_cursor_does_not_repaint_the_chart(qapp):
    widget = ChartWidget()
    widget.resize(700, 300)
    widget.set_spec(_timeline())
    widget.show()
    before = widget.grab().toImage()
    paints = _counting(widget)
    frame = widget._zoom_frame
    y = int(frame.rect.center().y())
    for x in (frame.x(20.0), frame.x(50.0), frame.x(80.0)):
        QTest.mouseMove(widget, QPoint(int(x), y))
        widget.grab()
    assert paints[0] == 0
    # the cursor is drawn all the same, over the kept picture
    assert widget.grab().toImage() != before
    widget.resize(600, 300)
    widget.grab()
    assert paints[0] == 1                      # a new size paints it again


def test_the_same_chart_redrawn_keeps_its_zoom(qapp):
    widget = ChartWidget()
    widget.set_spec(_timeline())
    widget.zoom_to(20.0, 60.0)
    widget.set_spec(_timeline(), keep_view=True)
    assert widget._zoom == (20.0, 60.0)
    widget.set_spec(_timeline())
    assert widget._zoom is None


def test_going_back_to_a_chart_shows_its_picture_again(qapp):
    widget = ChartWidget()
    widget.resize(700, 300)
    widget.show()
    first, second = _timeline(), _timeline()
    widget.set_spec(first)
    widget.grab()
    widget.set_spec(second)
    widget.grab()
    paints = _counting(widget)
    widget.set_spec(first)
    widget.grab()
    assert paints[0] == 0
    assert widget._zoom_frame is not None       # its frame came back too


def test_a_partial_refresh_keeps_the_zoom_and_the_list(qapp):
    page = _page(qapp)
    assert page.select("availability-band")
    page.chart.zoom_to(12.0, 18.0)
    rows = page._chart_items()
    _feed(page, 2)
    page.set_series(*_series())
    qapp.processEvents()
    assert page.selected_key() == "availability-band"
    assert page.chart._zoom == (12.0, 18.0)
    # the same rows, restyled in place: the list kept its scroll and hover
    assert page._chart_items() == rows
    assert "Partial: 2 of 100" in (page.chart.spec().subtitle or "")
    page.select("ecdf")
    assert page.chart._zoom is None              # another chart: whole run


def test_a_partial_refresh_keeps_the_overview_cards_and_pictures(qapp):
    page = _page(qapp)
    page.nav.setCurrentItem(page._all_item)
    page.overview.flush()
    cards = list(page.overview.cards)
    pictures = {card.data.key: card.thumb._pixmap for card in cards}
    renders = []
    original = page._thumb_render
    page.overview._render = lambda key, width: renders.append(key) or original(key, width)
    _feed(page, 2)
    page.set_series(*_series())
    page.overview.flush()
    assert page.overview.cards == cards
    # pictures drawn moments ago stand in until they are a while old
    assert renders == []
    assert {card.data.key: card.thumb._pixmap for card in cards} == pictures


def test_a_scope_change_mid_run_draws_the_pictures_again(qapp):
    page = _page(qapp)
    page.nav.setCurrentItem(page._all_item)
    page.overview.flush()
    held = len(page._thumbs)
    assert held
    page._rebuild()                     # not more runs: anything may differ
    assert not page._thumbs


def test_the_foreground_run_redraws_the_live_rows_on_a_throttle(qapp, monkeypatch):
    from raptor.gui.ui import foreground_run
    from raptor.gui.ui.partial_results import ApplyThrottle

    monkeypatch.setattr(ApplyThrottle, "MIN_INTERVAL", 3600.0)
    calls = []

    class Results:
        def update_live_lines(self, **kwargs):
            calls.append(kwargs)

        def show_live_overview(self, *_a): pass

    class Progress:
        def setValue(self, _v): pass
        def setVisible(self, _v): pass
        def setText(self, _t): pass

    class Dock:
        def isVisible(self): return True

    class Animate:
        def isChecked(self): return False

    class Window:
        _live_sim_action = Animate()
        _results = Results()
        _run_progress = _run_progress_label = Progress()
        _results_dock = Dock()
        _sync_stop = False

        def _update_status_summary(self, *_a): pass
        def _show_run_clock(self, *_a, **_k): pass
        def _effective_event_delay(self): return 0.0
        def _threads_label(self, _n): return ""

    run = foreground_run.ForegroundRun(
        Window(), num_runs=5, units="hours", live_view=False, report_data=[],
        run_metadata={}, ao_lines=["ao"], cap_lines=["cap"])
    for done in range(1, 5):
        run.progress(done, 5)
        run._show_progress()
    assert calls == [{"ao_lines": ["ao"], "cap_lines": ["cap"]}]


def test_results_after_an_empty_list_still_choose_a_chart(qapp):
    """The list's shape is the same before a run and after it; with nothing
    chosen yet the refresh in place must still pick the first chart."""
    page = ChartsPage()
    page.set_inputs()
    page.nav.setCurrentItem(None)
    per_run, attribution, importance = _inputs()
    page.set_inputs(per_run=per_run, attribution=attribution,
                    importance=importance, units="hours", run_id="r_1")
    assert page.selected_key() is not None


def test_more_runs_keep_the_chart_on_screen_while_it_rebuilds(qapp, monkeypatch):
    """The same chart from more runs keeps its picture at full strength
    until the new one is drawn (#662); it used to dim with "Updating…" on
    every refresh, so it seemed to vanish each time runs landed."""
    page = _page(qapp)
    assert page.select("availability-band")
    shown = page.chart.spec()
    assert shown is not None
    monkeypatch.delenv("RAPTOR_CHARTS_SYNC", raising=False)
    requests = []
    monkeypatch.setattr(page._jobs, "request",
                        lambda key, *_a, **_k: requests.append(key))
    _feed(page, 2)
    page.set_series(*_series())
    qapp.processEvents()
    assert requests and requests[-1] == "availability-band"
    assert page.chart.spec() is shown           # the old picture stays up
    assert not page.busy_label.isVisible()
    assert page._chart_dim.opacity() == 1.0
    page.select("ecdf")                          # another chart: say so
    assert requests[-1] == "ecdf"
    assert page.busy_label.isVisible()
    assert page._chart_dim.opacity() < 1.0


def test_a_rebuilt_overview_keeps_the_pictures_it_had(qapp):
    """The final results can change the cards on a page: the charts it
    showed before keep their pictures until new ones are drawn."""
    from raptor.gui.ui.chart_group_overview import CardData, ChartGroupOverview, Section
    from PySide6.QtGui import QPixmap

    overview = ChartGroupOverview()
    picture = QPixmap(40, 30)
    overview.set_providers(lambda _k, _w: None, lambda _k, _w: picture)
    overview.resize(800, 600)
    overview.show()
    first = [CardData("a", "A", ""), CardData("b", "B", "")]
    overview.show_sections("g", "G", "", [Section("", "", first)])
    overview.flush()
    held = {card.data.key: card.thumb.pixmap() for card in overview.cards}
    overview.set_providers(lambda _k, _w: None, lambda _k, _w: None)
    second = [CardData("a", "A", ""), CardData("c", "C", "")]
    overview.show_sections("g", "G", "", [Section("", "", second)])
    by_key = {card.data.key: card for card in overview.cards}
    assert by_key["a"].thumb.pixmap() is held["a"]
    assert not by_key["c"].thumb.has_picture()
    overview.show_sections("other", "O", "", [Section("", "", second)])
    assert not any(card.thumb.has_picture() for card in overview.cards)
