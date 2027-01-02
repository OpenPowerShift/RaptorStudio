"""The yearly cost tables: a cash flow for a net present value (#904)."""
from __future__ import annotations

import csv
import inspect
from pathlib import Path

import pytest

from raptor.api.insight.cash_flow import cash_flow, interval, mean_years
from raptor.api.insight.cost_series import CATEGORIES, cumulative
from raptor.cli.main import main

ROOT = Path(__file__).resolve().parents[2]
MODELS = ROOT / "new_docs" / "models"
YEAR = 8760.0


def _row(times, **amounts):
    keys = ("purchase", "op", "repair", "idle", "rep_hold", "pm", "pm_hold",
            "standby", "done", "block_spares", "disposal", "pool_spares",
            "resources", "events", "system_down", "lost_flow", "grand",
            "block_first", "pool_first", "resource_first")
    row = {key: [0.0] * len(times) for key in keys}
    row["t"] = list(times)
    row.update({key: list(values) for key, values in amounts.items()})
    return row


def test_what_was_bought_first_is_year_0():
    flow = cash_flow([_row([YEAR, 2 * YEAR], purchase=[100, 100],
                           pool_spares=[50, 80], pool_first=[30, 30],
                           repair=[5, 12])], YEAR)
    assert [(y.year, y.length, y.total) for y in flow.years] == [
        (0, 0.0, 130.0), (1, 1.0, 25.0), (2, 1.0, 37.0)]
    assert flow.exact


@pytest.mark.parametrize(("paid_in", "year"), [(YEAR - 1, 1), (YEAR + 1, 2)])
def test_a_bill_beside_a_year_end_is_in_its_own_year(paid_in, year):
    times = [YEAR, 2 * YEAR]
    flow = cash_flow([_row(times, repair=[1000.0 * (paid_in <= t)
                                          for t in times])], YEAR)
    assert {y.year: y.total for y in flow.years if y.total} == {year: 1000.0}


def test_a_part_year_keeps_its_cost_and_length():
    flow = cash_flow([_row([YEAR, 1.5 * YEAR], op=[10, 16])], YEAR)
    last = flow.years[-1]
    assert (last.year, last.length, last.total) == (2, 0.5, 6.0)


def test_samples_that_miss_a_year_end_are_said_to():
    flow = cash_flow([_row([0.8 * YEAR, 1.6 * YEAR, 2 * YEAR],
                           op=[8, 16, 20])], YEAR)
    assert not flow.exact
    assert flow.years[1].total == pytest.approx(10.0)


def test_years_start_where_the_statistics_do():
    start = 0.5 * YEAR
    flow = cash_flow([_row([start, 1.5 * YEAR, 2.5 * YEAR],
                           op=[99, 10, 25], purchase=[500, 0, 0])], YEAR, start)
    assert [(y.year, y.total) for y in flow.years] == [(0, 0), (1, 10), (2, 15)]


def test_a_run_that_ended_early_counts_as_0():
    flow = cash_flow([_row([YEAR, 2 * YEAR], op=[10, 30]),
                      _row([YEAR], op=[10])], YEAR)
    rows = mean_years(flow)
    assert [(r["year"], r["runs"], r["total"]) for r in rows] \
        == [(0, 2, 0.0), (1, 2, 10.0), (2, 1, 10.0)]


@pytest.mark.parametrize(("start", "want"), [
    (0.0, YEAR), (10 * YEAR, YEAR), (4380.0, 4380.0), (2920.0, 2920.0),
    (1000.0, 730.0)])
def test_the_interval_has_a_sample_at_each_year_end(start, want):
    assert interval(YEAR, start) == want


def _tables(tmp_path, model, *more):
    out = tmp_path / "out"
    assert main(["tables", str(model), "--run", "--yearly-costs", "-n", "6",
                 "-o", str(out), "--table", "results.yearly_costs",
                 "--table", "results.yearly_costs_runs",
                 "--table", "results.per_run", *more]) == 0
    found = {}
    for path in out.glob("*.csv"):
        with open(path, encoding="utf-8-sig", newline="") as handle:
            found[path.stem.split("_results_")[1]] = list(csv.DictReader(handle))
    return found


@pytest.mark.parametrize("more", [
    (), ("--stats-start", "0"), ("--stats-start", "0", "-t", "30000"),
    ("--stats-start", "4380", "-t", "40000")],
    ids=["warm-up", "from-new", "part-year", "odd-start"])
def test_the_years_of_a_run_add_up_to_its_grand_total(tmp_path, more):
    found = _tables(tmp_path, MODELS / "WindFarm7.rbds", *more)
    for row in found["per_run"]:
        years = [y for y in found["yearly_costs_runs"] if y["Run"] == row["Run"]]
        assert sum(float(y["Total"]) for y in years) \
            == pytest.approx(float(row["Grand Total"]), rel=1e-6)
    mean = sum(float(r["Grand Total"]) for r in found["per_run"]) / 6
    assert sum(float(y["Total"]) for y in found["yearly_costs"]) \
        == pytest.approx(mean, rel=1e-6)


def test_a_new_farm_buys_its_first_spares_in_year_0(tmp_path):
    found = _tables(tmp_path, MODELS / "WindFarm7.rbds", "--stats-start", "0")
    assert float(found["yearly_costs"][0]["Spares"]) > 0
    assert float(found["yearly_costs"][0]["Repair and repair hold"]) == 0


def test_the_other_results_do_not_change(tmp_path):
    with_costs = _tables(tmp_path, MODELS / "WindFarm7.rbds")["per_run"]
    out = tmp_path / "plain"
    assert main(["tables", str(MODELS / "WindFarm7.rbds"), "--run", "-n", "6",
                 "-o", str(out), "--table", "results.per_run"]) == 0
    with open(next(out.glob("*.csv")), encoding="utf-8-sig", newline="") as handle:
        assert list(csv.DictReader(handle)) == with_costs


@pytest.mark.parametrize(("model", "says"), [
    ("Bakery1.rbds", "cost analysis"),
    ("CarWash1.rbds", None)])
def test_a_model_without_yearly_costs_says_why(tmp_path, capsys, model, says):
    code = main(["tables", str(MODELS / model), "--run", "--yearly-costs",
                 "-n", "2", "-o", str(tmp_path)])
    if says:
        assert code != 0 and says in capsys.readouterr().err


def test_it_needs_a_run(tmp_path, capsys):
    assert main(["tables", str(MODELS / "WindFarm7.rbds"), "--yearly-costs",
                 "-o", str(tmp_path)]) != 0
    assert "--run" in capsys.readouterr().err


def test_year_0_and_the_years_are_the_running_total():
    row = _row([YEAR, 2 * YEAR], purchase=[7, 7], op=[1, 3], resources=[4, 9],
               resource_first=[4, 4])
    flow = cash_flow([row], YEAR)
    last = {key: values[-1] for key, values in cumulative(row).items()}
    for key in CATEGORIES:
        assert sum(y.costs[key] for y in flow.years) == last[key]


def test_the_mcp_server_gives_the_same_table():
    from raptor.api import run_tables, tables
    from raptor.api.run import run
    from raptor.cli.common import open_model, workspace_for
    from raptor.mcp.tools_run import simulate
    assert "yearly" in str(inspect.signature(simulate).parameters["interim_cost"])
    with workspace_for() as ws:
        mid = open_model(ws, str(MODELS / "WindFarm7.rbds"))
        done = run(ws, mid, num_runs=3, interim_cost="yearly", seed=1)
        found = {t.key: t for t in tables.result_tables(
            run_tables.bundle_from_run(ws, done.run_id))}
    table = found["results.yearly_costs"]
    assert [row[0] for row in table.rows] == list(range(11))
    assert not any("Approximate" in note for note in table.notes)
    assert any("87,600" in note for note in table.notes)
