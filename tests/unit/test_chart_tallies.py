"""The charts that need every run's per-element figures read running totals
kept by the batch, and draw what reading every run again would."""
from __future__ import annotations

import pathlib

import pytest

from raptor.api.insight import charts
from raptor.api.insight.cost_series import report_category_totals
from raptor.api.run import RunRows, _rd_to_dict
from raptor.core.engine.chart_tallies import Spread, tallies_of
from raptor.core.engine.run_figures import RunBatch
from raptor.core.engine.runner import run_simulation
from raptor.core.fileio.rbd import load_rbd

GOLD = pathlib.Path(__file__).resolve().parents[1] / "golden"


@pytest.fixture(scope="module", params=[1, 2])
def batch(request):
    rows = RunBatch()
    run_simulation(load_rbd(str(GOLD / "FactoryDemo" / "input.rbd")),
                   num_runs=5, num_workers=request.param, _report_sink=rows)
    assert len(rows) == 5
    return rows


def _no_reading(monkeypatch):
    def read(_self, _i):
        raise AssertionError("read a run's detail back from disk")
    monkeypatch.setattr("raptor.core.engine.run_figures.FigureSpool.read", read)


def _same(a, b):
    assert [sorted(row) for row in a] == [sorted(row) for row in b]
    for x, y in zip(a, b, strict=True):
        for key, value in x.items():
            assert (value == pytest.approx(y[key], rel=1e-9)
                    if isinstance(value, float) else value == y[key]), key


def test_costs_come_from_the_totals(batch, monkeypatch):
    plain = list(batch)
    costs, categories = charts.element_costs(plain), report_category_totals(plain)
    assert costs and categories
    _no_reading(monkeypatch)
    _same(charts.element_costs(batch), costs)
    assert report_category_totals(batch) == pytest.approx(categories)


def test_component_failures_come_from_the_totals(batch, monkeypatch):
    plain = charts.component_failure_pareto([_rd_to_dict(r) for r in batch])
    assert plain.series
    _no_reading(monkeypatch)
    kept = charts.component_failure_pareto(RunRows(batch))
    _same(kept.series, plain.series)
    assert kept.caption == plain.caption


def test_totals_are_used_only_for_exactly_their_runs(batch):
    assert tallies_of(batch) is batch.tallies
    assert tallies_of(RunRows(batch)) is batch.tallies
    assert tallies_of(list(batch)) is None
    worker = RunBatch(collect_totals=False)
    worker.append(batch[0])
    assert tallies_of(worker) is None


def test_a_snapshot_keeps_the_totals_of_its_own_runs(batch):
    from raptor.gui.ui.partial_results import _BatchSnapshot
    growing = RunBatch()
    growing.extend([batch[0], batch[1]])
    snap = _BatchSnapshot(growing, 2)
    growing.append(batch[2])
    assert tallies_of(snap).count == 2
    _same(charts.element_costs(snap),
          charts.element_costs([batch[0], batch[1]]))


def test_a_run_an_element_is_absent_from_counts_as_zero():
    spread = Spread()
    for value in (3.0, 5.0):
        spread.add(value)
    assert spread.sem(5) == pytest.approx(charts._sem([0.0, 3.0, 0.0, 5.0, 0.0]))
    assert spread.sem(1) is None
    assert Spread().sem(4) is None


def test_the_run_ribbon_reads_only_the_runs_it_draws():
    read = []

    class Rows(list):
        def __getitem__(self, i):
            read.append(i)
            return {"color_timeline": [(0.0, "Yellow"), (5.0, "Green")]}

    outages = {"runs": [{"start": 0.0, "end": 10.0, "red": [1.0, 1.0 + k / 100]}
                        for k in range(50)]}
    spec = charts.ensemble_ribbon({"outages": outages, "runs": 50}, max_runs=10,
                                  per_run=Rows([None] * 50))
    assert len(read) == len(spec.series) == 10
    assert all(row["yellow"] == [[0.0, 5.0]] for row in spec.series)


def test_when_the_runs_ended_is_known_without_reading_them(batch, monkeypatch):
    ends = [row["ending_sim_time"] for row in RunRows(batch)]
    _no_reading(monkeypatch)
    assert RunRows(batch).ending_times() == ends


def test_capacity_quantiles_need_one_pass():
    from raptor.api.insight.timecharts import _weighted_quantiles
    shares = (0.0, 0.25, 0.5, 1.0)
    assert _weighted_quantiles([4.0, 1.0, 3.0, 2.0], [1.0] * 4, shares) == [
        1.0, 1.0, 2.0, 4.0]
    assert _weighted_quantiles([4.0, 1.0], [3.0, 1.0], shares) == [
        1.0, 1.0, 4.0, 4.0]
    assert _weighted_quantiles([4.0, 1.0], [0.0, 0.0], shares) == [
        1.0, 1.0, 1.0, 4.0]
    assert _weighted_quantiles([], [], shares) == [0.0] * 4
