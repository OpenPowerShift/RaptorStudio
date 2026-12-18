"""*Statistics from* resets the spare-pool and resource statistics.

Raptor 7's `ResetAllStatistics` (IRunsim.mod, the `totalPools>0` loop and the
`SparesTrackingGroup` branch) resets each pool's timed stock monitor and sets
`currNumWaits`, `currNumArrivals` and `currInitNumber` again. A timed monitor's
mean then covers only the time since the reset.

Two port bugs broke this:

- the TimeSim delayed reset called the cascade's reset only, so the pools
  were never reset at all;
- `ResourceQueue` kept the run-start initial stock and divided the mean by the
  whole run, so even the CycleSim path (which did reset the pools) printed a
  diluted mean and the wrong InitNumSpares.

Availability must not move: the pool statistics are reporting only.
"""
from __future__ import annotations

from pathlib import Path

import pytest

from raptor.core.engine.pool import ResourceQueue
from raptor.core.engine.runner import run_simulation_with_reports
from raptor.core.fileio.rbd import load_rbd

REPO = Path(__file__).resolve().parents[2]
GOLDEN = REPO / "tests" / "golden"


class TestTheQueue:
    def _queue(self, clock):
        q = ResourceQueue(resources=4, time_fn=lambda: clock["t"])
        q.begin_run(4, 0.0)
        return q

    def test_the_mean_covers_only_the_window_after_a_reset(self):
        clock = {"t": 0.0}
        q = self._queue(clock)
        clock["t"] = 10.0
        assert q.request(1, 2)              # 4 -> 2 at t=10
        clock["t"] = 50.0
        q.reset_statistics(50.0)            # window starts here, stock 2
        clock["t"] = 75.0
        q.release_kinds(1)                  # 2 -> 3 at t=75
        # 25 h at 2 and 25 h at 3 over a 50 h window.
        assert q.mean_stock(100.0) == pytest.approx(2.5)

    def test_a_reset_restarts_the_initial_stock_and_the_counters(self):
        clock = {"t": 0.0}
        q = self._queue(clock)
        clock["t"] = 10.0
        q.request(1, 4)
        assert not q.request(2, 1)          # one wait before the reset
        clock["t"] = 50.0
        q.reset_statistics(50.0)
        assert (q.init_stock, q.waits, q.arrivals) == (0, 0, 0)
        assert q.stock_extremes(100.0) == (0, 0)

    def test_without_a_reset_the_mean_still_covers_the_whole_run(self):
        clock = {"t": 0.0}
        q = self._queue(clock)
        clock["t"] = 50.0
        q.request(1, 2)
        assert q.mean_stock(100.0) == pytest.approx(3.0)


def _pool_rows(lines: list[str]) -> list[list[str]]:
    """The Custom, SparePool and Resource table rows of an End_Of_Run
    report, run by run, split into fields."""
    out, in_table, seen_header = [], False, False
    for line in lines:
        if line.strip() in ("Custom_Sparing_Information",
                            "SparePool_Sparing_Information",
                            "Resource_Information"):
            in_table, seen_header = True, False
        elif in_table and line.split() and line.split()[0].endswith("Name"):
            seen_header = True
        elif in_table and seen_header:
            if not line.strip():
                in_table = False
            else:
                out.append(line.split())
    return out


def test_cyclesim_pool_statistics_match_raptor_7_after_the_reset():
    """`CycleSimStartStatsCapacityProbe` (CycleSim, StartStats 5 cycles,
    three spare pools, one Custom block, one resource): every pool row of
    all ten runs matches Raptor 7's End_Of_Run capture. Before the fix,
    InitNumSpares kept the run-start stock and AveStock was diluted by the
    pre-reset time (for example Cells run 1: 3 and 0.91, not 2 and 0.96)."""
    real = (GOLDEN / "CycleSimStartStatsCapacityProbe" / "legacy" / "output_option_experiment"
            / "rpt_end_of_run_7_everything.txt").read_text().splitlines()
    _, eor, _ = run_simulation_with_reports(
        load_rbd(str(GOLDEN / "CycleSimStartStatsCapacityProbe" / "input.rbd")),
        date="X", collect_logs=False, cost_sink=[])
    ours = "\n".join(eor).splitlines()
    real_rows, our_rows = _pool_rows(real), _pool_rows(ours)
    assert len(real_rows) == 50  # 10 runs x (1 custom + 3 pools + 1 resource)
    assert our_rows == real_rows


def _timesim_pool_run(start_stats: float):
    rbd = load_rbd(str(GOLDEN / "LadL2Pool" / "input.rbd"))
    row = rbd.sections["SYSTEM_DATA"].rows[0]
    row["StartStats"] = f"{start_stats:.6f}"
    row["NumRuns"] = "3.000000"
    data: list = []
    _, _, fr = run_simulation_with_reports(rbd, date="X", collect_logs=False,
                                           report_sink=data)
    return data, fr


def test_timesim_statistics_from_resets_every_pool(monkeypatch):
    """`LadL2Pool` (TimeSim 4000 h, three spare pools) with *Statistics from*
    2000 h: each pool is reset at t=2000 and the run's InitNumSpares is the
    stock held then. Before the fix the TimeSim path never reset a pool."""
    seen: list[tuple[float, int]] = []
    original = ResourceQueue.reset_statistics

    def spy(self, now=0.0):
        seen.append((now, self.resources))
        original(self, now)

    monkeypatch.setattr(ResourceQueue, "reset_statistics", spy)
    data, _ = _timesim_pool_run(2000.0)
    run1 = data[0]
    # The driver resets resource queues first, then spare pools.
    n_res, n_spare = len(run1.resource_stock), len(run1.spare_pool_stock)
    assert n_spare == 3
    assert len(seen) == 3 * (n_res + n_spare + len(run1.custom_stock))
    assert {t for t, _ in seen} == {2000.0}
    stock_at_reset = [r for _, r in seen[n_res:n_res + n_spare]]
    assert [s.init for s in run1.spare_pool_stock.values()] == stock_at_reset


def test_timesim_pool_reset_leaves_availability_unchanged(monkeypatch):
    """The pool reset is reporting only: every run's availability and the
    Final Results SUMMARY and LOGISTICS sections are the same whether or not
    the pools are reset. Only the SPARING section may differ."""
    def outcome():
        data, fr = _timesim_pool_run(2000.0)
        head = fr[:fr.index("***SPARING***")]
        return [(d.availability, d.mtbde, d.mdt) for d in data], head

    with_reset = outcome()
    monkeypatch.setattr(ResourceQueue, "reset_statistics", lambda self, now=0.0: None)
    assert outcome() == with_reset


def _initial_cost_cells(lines: list[str]) -> dict[str, str]:
    """The Initial (or InitSpares) column of the Final Results cost tables
    Sparing, SparePools and Resources, by row name."""
    out: dict[str, str] = {}
    in_table = False
    for line in lines:
        parts = line.split()
        if parts[:2] in (["Block", "InitSpares"], ["SparePools", "Initial"],
                         ["Resources", "Initial"]):
            in_table = True
        elif in_table and not parts:
            in_table = False
        elif in_table:
            out[parts[0]] = parts[1]
    return out


def test_statistics_from_charges_no_initial_stock_like_raptor_7():
    """After *Statistics from*, Raptor 7 (`ZeroInitCost`) charges no
    purchase and no initial stock: the Custom block's InitSpares, each spare
    pool's and each resource's Initial are 0.00. Before the fix the port
    charged them in every run (Astronauts: 18,750,000; Thermal's Custom
    stock: 5,185 a spare)."""
    final = (GOLDEN / "CycleSimStartStatsCapacityProbe" / "legacy" / "output_option_experiment"
             / "rpt_final_results_7_everything.txt").read_text().splitlines()
    _, _, ours = run_simulation_with_reports(
        load_rbd(str(GOLDEN / "CycleSimStartStatsCapacityProbe" / "input.rbd")),
        date="X", collect_logs=False)
    real, mine = _initial_cost_cells(final), _initial_cost_cells(ours)
    assert {"Thermal", "Cells", "Electronics", "Astronauts"} <= set(real)
    assert set(real.values()) == {"0.00"}
    assert mine == real
