"""Fixed yearly costs: what is paid each year whatever fails (#904)."""
from __future__ import annotations

import copy
from pathlib import Path

import pytest

from raptor.api import build, paths, run_tables, tables
from raptor.api.fixed_costs import fixed_costs_of, for_runs
from raptor.api.model_diff import diff_models
from raptor.api.run import model_hash, model_results_hash, run
from raptor.cli.common import open_model, workspace_for
from raptor.core.fileio.rbds import clean_fixed_costs, load_rbds, render_rbds

MODEL = Path(__file__).resolve().parents[2] / "new_docs" / "models" / "WindFarm7.rbds"
COSTS = {"Insurance": 40000.0, "Land lease": 150000.0}


@pytest.fixture
def opened():
    with workspace_for() as ws:
        yield ws, open_model(ws, str(MODEL))


def test_junk_is_dropped_and_the_order_kept():
    raw = {"B": 2, " A  a ": 1.5, "": 3, "zero": 0, "text": "4", "yes": True,
           "nan": float("nan")}
    assert list(clean_fixed_costs(raw).items()) == [("B", 2.0), ("A a", 1.5)]
    assert clean_fixed_costs([1]) == {}


def test_they_are_counted_from_the_statistics_start():
    got = for_runs({"a": 10.0}, "hours", [3 * 8760.0, 2 * 8760.0],
                   [100.0, 50.0], 8760.0)
    assert got is not None
    assert (got.years, got.total, got.with_grand_total) == (1.5, 15.0, 90.0)


@pytest.mark.parametrize(("units", "totals"), [
    ("miles", [1.0]), ("hours", [None]), ("hours", [])])
def test_no_years_or_no_cost_analysis_means_none(units, totals):
    assert for_runs({"a": 10.0}, units, [8760.0], totals) is None


def test_the_file_keeps_them_and_the_hashes_leave_them_out(tmp_path):
    rbd = load_rbds(str(MODEL))
    with_costs = copy.deepcopy(rbd)
    with_costs.fixed_costs = dict(COSTS)
    path = tmp_path / "m.rbds"
    path.write_text(render_rbds(with_costs), encoding="utf-8")
    assert fixed_costs_of(load_rbds(str(path))) == COSTS
    assert "fixed_costs" not in render_rbds(rbd)
    assert model_hash(rbd) == model_hash(with_costs)
    assert model_results_hash(rbd) == model_results_hash(with_costs)


def test_the_comparison_names_each_cost():
    a = load_rbds(str(MODEL))
    b = copy.deepcopy(a)
    b.fixed_costs = dict(COSTS)
    assert "fixed_costs.Insurance" in str(diff_models(a, b))


def test_set_get_and_remove(opened):
    ws, mid = opened
    paths.apply_assignment(ws, mid, "fixed-cost:Insurance=40000")
    paths.apply_assignment(ws, mid, "fixed-cost:Land lease=150000")
    assert fixed_costs_of(ws.get(mid).rbd) == COSTS
    assert paths.get_value(ws, mid, "fixed-cost:Insurance") == 40000.0
    paths.apply_assignment(ws, mid, "fixed-cost:Insurance=0")
    with pytest.raises(paths.PathError, match="Insurance"):
        paths.get_value(ws, mid, "fixed-cost:Insurance")
    with pytest.raises(paths.PathError, match="does not change a run"):
        paths.planned_changes(ws.get(mid).rbd, ["fixed-cost:Insurance=1"])
    with pytest.raises(paths.PathError, match="name"):
        paths.parse_path("fixed-cost:")


@pytest.mark.parametrize(("costs", "units", "says"), [
    ({"a": "x"}, None, "amount"), ({" ": 1.0}, None, "name"),
    ([1], None, "object"), ({"a": 1.0}, "miles", "miles")])
def test_what_cannot_be_kept_is_refused(opened, costs, units, says):
    ws, mid = opened
    with pytest.raises(build.BuildError, match=says):
        build.configure_system(ws, mid, fixed_costs=costs, units=units)
    assert fixed_costs_of(ws.get(mid).rbd) == {}


def test_the_tables_add_them_without_a_new_run(opened):
    ws, mid = opened
    done = run(ws, mid, num_runs=3, interim_cost="yearly", seed=1)

    def found():
        return {t.key: t for t in tables.result_tables(
            run_tables.bundle_from_run(ws, done.run_id))}
    before = found()
    assert "results.fixed_costs" not in before
    build.configure_system(ws, mid, fixed_costs=COSTS)
    after = found()
    rows = {r[0]: r[1:] for r in after["results.fixed_costs"].rows}
    assert rows["Insurance"] == [40000.0, pytest.approx(400000.0)]
    assert rows["Total with fixed costs"][1] == pytest.approx(
        rows["Grand total"][1] + 1_900_000.0)
    yearly = after["results.yearly_costs"]
    assert yearly.headers[-2:] == ["Fixed costs", "Total with fixed costs"]
    assert [r[:-2] for r in yearly.rows] == before["results.yearly_costs"].rows
    assert [r[-2] for r in yearly.rows] == [0.0] + [190000.0] * 10
    assert sum(r[-1] for r in yearly.rows) == pytest.approx(
        rows["Total with fixed costs"][1], rel=1e-6)
    runs = after["results.yearly_costs_runs"]
    assert runs.rows[1][-1] == pytest.approx(runs.rows[1][-3] + 190000.0)
