"""The Charts tab builds in a worker and keeps a bounded spec cache."""
from __future__ import annotations

import os

import pytest

pytest.importorskip("PySide6")
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication  # noqa: E402

from raptor.gui.ui.charts_page import ChartsPage  # noqa: E402


def _per_run(n: int = 3) -> list[dict]:
    return [{
        "availability": 0.99, "dependability": 0.99,
        "mtbde": 10.0, "downtime": 1.0, "uptime": 99.0,
        "total_time": 100.0, "num_system_failures": 2,
        "green_percent": 98.0, "yellow_percent": 1.0, "red_percent": 1.0,
        "color_timeline": [[0.0, "Green"], [50.0, "Red"]],
        "ending_sim_time": 100.0,
    } for _ in range(n)]


def _attribution() -> dict:
    return {
        "system": {"red_time": {"mean": 1.0}},
        "runs": 3, "units": "hours",
        "hierarchies": [], "phases": [], "causes": {},
        "outages": {"schema": "raptor-outages/1", "runs": [
            {"start": 0.0, "end": 100.0, "red": [50.0, 51.0]},
            {"start": 0.0, "end": 100.0, "red": []},
            {"start": 0.0, "end": 100.0, "red": [10.0, 12.0]},
        ]},
    }


@pytest.fixture(scope="module")
def qapp():
    return QApplication.instance() or QApplication([])


@pytest.fixture
def page(qapp, monkeypatch):
    monkeypatch.delenv("RAPTOR_CHARTS_SYNC", raising=False)
    p = ChartsPage()
    p.set_inputs(per_run=_per_run(), attribution=_attribution(),
                 units="hours")
    yield p
    p._jobs.wait(5000)
    p.deleteLater()


def _wait(page, app) -> None:
    assert page._jobs.wait(5000)
    for _ in range(3):
        app.processEvents()


def test_a_slow_chart_is_built_off_the_gui_thread(page, qapp):
    page.select("Run-to-run system state")
    # The request is asynchronous: the chart is not there yet, and the
    # page says which one is being built.
    assert not page.busy_label.isHidden()
    assert "Updating" in page.busy_label.text()
    _wait(page, qapp)
    assert page.busy_label.isHidden()
    assert page.chart.spec() is not None
    assert page._chart_cache


def test_revisiting_a_chart_uses_the_cache(page, qapp):
    page.select("Run-to-run system state")
    _wait(page, qapp)
    cached = len(page._chart_cache)
    page.select("Run-to-run outcome")
    _wait(page, qapp)
    page.select("Run-to-run system state")
    qapp.processEvents()
    assert page.busy_label.isHidden()
    assert len(page._chart_cache) == cached
    assert page.chart.spec() is not None


def test_series_updates_invalidate_the_spec_cache(page):
    epoch = page._cache_epoch
    page.set_series([], [])
    assert page._cache_epoch > epoch
    epoch = page._cache_epoch
    page.set_cost_series([])
    assert page._cache_epoch > epoch


def test_a_stale_build_is_discarded(page, qapp):
    page.select("Run-to-run system state")
    page.select("Run-to-run outcome")
    _wait(page, qapp)
    # The first request was superseded; the page shows the second chart.
    assert page.chart.spec() is not None


def test_chart_jobs_build_with_cyclic_gc_off(qapp):
    """#652: a collection on a pool thread can free PySide objects the GUI
    thread owns (it segfaulted building the cost charts of a big batch).
    The job builds with cyclic GC off and turns it back on afterwards,
    also when the builder raises."""
    import gc

    from raptor.gui.ui.chart_jobs import ChartJobs
    seen: list[bool] = []

    def build():
        seen.append(gc.isenabled())
        return None

    def broken():
        seen.append(gc.isenabled())
        raise RuntimeError("boom")

    jobs = ChartJobs()
    assert gc.isenabled()
    for builder in (build, broken):
        jobs.request("k", 1, builder)
        assert jobs.wait()
    assert seen == [False, False]
    assert gc.isenabled()
