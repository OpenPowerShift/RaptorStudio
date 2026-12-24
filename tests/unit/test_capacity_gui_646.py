"""#646: the GUI's capacity results agree with the engine.

* "Capacity across all runs" gives the share delivered from every row of
  the plot (not from the few kept to draw it) and over the statistics
  window, as Capacity_Weighted_Availability does.
* the downtime drivers read the statistics start from the run manifest,
  where it really is (a top-level key).
* the Overview shows the delivered capacity fraction when the run made capacity
  analysis.
"""
from __future__ import annotations

import os

import pytest

from raptor.api.insight import timecharts
from raptor.api.series import parse_capacity_lines
from raptor.core.run_manifest import stats_start

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))


@pytest.fixture(scope="module")
def qapp():
    pytest.importorskip("PySide6")
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    from PySide6.QtWidgets import QApplication
    return QApplication.instance() or QApplication([])


def _dock(fixture: str, qapp):
    from raptor.core.engine.runner import run_simulation_with_reports
    from raptor.core.fileio.rbd import load_rbd
    from raptor.gui.ui.results import ResultsDock
    rbd = load_rbd(os.path.join(REPO, "tests/golden", fixture, "input.rbd"))
    report_data: list = []
    logs, eor, fin = run_simulation_with_reports(
        rbd, num_runs=3, date="fixed", report_sink=report_data)
    dock = ResultsDock()
    dock.set_results(logs, eor, fin, report_data=report_data)
    return dock, report_data


def _plot(runs: int = 3, rows: int = 2000, full: float = 100.0) -> list[str]:
    """Runs that are mostly at full flow with many short dips: the shape a
    wind farm's capacity plot has, and the one decimation got wrong."""
    lines = ["SimulationTime Flow Capacity"]
    for r in range(runs):
        t = 0.0
        for i in range(rows):
            dip = (i + r) % 2 == 1
            flow = (full - 10.0 * (1 + (i % 5))) if dip else full
            lines.append(f"{t:.3f} {flow:g} {full:g}")
            t += 1.0 if dip else 9.0       # dips are short, full spells long
        lines.append(f"*****End_of_Run_{r + 1}*****")
    return lines


def _exact(lines: list[str], start: float, end: float) -> float:
    """Delivered share of every run, the long way, from `start` to `end`."""
    runs = parse_capacity_lines(lines)
    got = cap = 0.0
    for run in runs:
        t, f = run["t"] + [end], run["flow"]
        for i in range(len(f)):
            lo, hi = max(t[i], start), min(t[i + 1], end)
            if hi > lo:
                got += f[i] * (hi - lo)
                cap += 100.0 * (hi - lo)
    return got / cap


@pytest.mark.parametrize("start", [0.0, 4321.0])
def test_band_share_is_exact_after_reducing_the_runs(start):
    lines = _plot()
    full = parse_capacity_lines(lines)
    reduced = parse_capacity_lines(lines, max_points=60)
    assert len(reduced[0]["t"]) < len(full[0]["t"]) // 10
    end = max(r["t"][-1] for r in full) + 5.0
    ends = [end] * len(full)
    want = _exact(lines, start, end)
    for runs in (full, reduced):
        spec = timecharts.capacity_band(runs, generated=100.0, ends=ends,
                                        stats_start=start)
        assert spec.provenance["delivered"] == pytest.approx(want, abs=2e-4)
    # the band itself is the same drawn from either
    a = timecharts.capacity_band(full, generated=100.0, ends=ends)
    b = timecharts.capacity_band(reduced, generated=100.0, ends=ends)
    mean_a = next(s for s in a.series if s["name"] == "mean flow")["y"]
    mean_b = next(s for s in b.series if s["name"] == "mean flow")["y"]
    assert mean_b == pytest.approx(mean_a, rel=0.02)


def test_run_caption_time_below_full_is_exact_after_reducing():
    lines = _plot(runs=1)
    full = parse_capacity_lines(lines)
    reduced = parse_capacity_lines(lines, max_points=60)
    ends = [full[0]["t"][-1] + 5.0]
    a = timecharts.capacity_through_run(full, 1, generated=100.0, ends=ends)
    b = timecharts.capacity_through_run(reduced, 1, generated=100.0, ends=ends)
    assert a.caption == b.caption
    assert a.provenance["delivered"] == pytest.approx(b.provenance["delivered"])


def test_captions_say_the_share_counts_from_the_statistics_start():
    runs = parse_capacity_lines(_plot())
    spec = timecharts.capacity_band(runs, generated=100.0, stats_start=500.0,
                                    units="hours")
    assert spec.caption.endswith(
        "The delivered capacity fraction counts from the statistics start, 500 hours.")
    plain = timecharts.capacity_band(runs, generated=100.0)
    assert "statistics start" not in plain.caption


def test_stored_runs_pass_their_statistics_start(tmp_path):
    (tmp_path / "capacity.txt").write_text("\n".join(_plot()))
    (tmp_path / "summary.json").write_text(
        '{"units": "hours", "start_stats": 250.0}')
    inputs = timecharts.stored_inputs(tmp_path)
    assert inputs["stats_start"] == 250.0
    spec = timecharts.time_chart("capacity-band", cap_runs=inputs["cap_runs"],
                                 generated=100.0,
                                 stats_start=inputs["stats_start"])
    assert "statistics start" in spec.caption


def test_the_manifest_statistics_start_is_a_top_level_key():
    from raptor.core.run_experiment import manifest
    m = manifest({"start_stats": 87600.0}, model_hash="h", model_name="m")
    assert "experiment" not in m
    assert stats_start(m) == 87600.0
    assert stats_start(None) == 0.0
    assert stats_start({"start_stats": "x"}) == 0.0


def test_gui_drivers_read_the_statistics_start_from_the_manifest():
    """The GUI paths used manifest["experiment"]["start_stats"], which is
    never there, so the Sankey and waterfall counted the whole run."""
    for name in ("background_run_mixin.py", "run_mixin.py", "results.py"):
        with open(os.path.join(REPO, "raptor", "gui", "ui", name),
                  encoding="utf-8") as fh:
            text = fh.read()
        assert '.get("experiment")' not in text, name


def test_overview_shows_the_delivered_fraction_with_capacity(qapp):
    dock, report_data = _dock("Capacity2", qapp)
    card = dock._cards["Delivered capacity fraction"]
    assert not card.isHidden()
    from raptor.api.results import capacity_values
    want = sum(capacity_values(d)["capacity_weighted_availability"]
               for d in report_data) / len(report_data)
    assert float(card._value.text()) == pytest.approx(want, abs=1e-4)
    # beside Availability
    grid = dock._card_grid
    assert grid.getItemPosition(grid.indexOf(card))[:2] == (0, 1)


def test_overview_hides_the_delivered_fraction_without_capacity(qapp):
    dock, _ = _dock("TwoBlockRedundancy", qapp)
    assert dock._cards["Delivered capacity fraction"].isHidden()
    grid = dock._card_grid
    assert grid.getItemPosition(
        grid.indexOf(dock._cards["Reliability"]))[:2] == (0, 1)
