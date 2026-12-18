"""The batch's per-run figures: compact in memory, detail spooled on disk.

`RunBatch` is the retained record a very long batch keeps; `BatchTotals`
is the one-pass fold the Final Results report reads. The report text must
not move, so the fold is compared with the list-of-runs path.
"""
from __future__ import annotations

import copy
import gc
import tracemalloc
from pathlib import Path

import pytest

from raptor.core.engine.run_figures import RunBatch, RunDetail
from raptor.core.engine.runner import run_simulation_with_reports
from raptor.core.fileio.rbd import load_rbd

REPO = Path(__file__).resolve().parent.parent.parent
MODEL = REPO / "tests" / "golden" / "Capacity1" / "input.rbd"

#: Fixtures with the sections the fold must reproduce: capacity, cost,
#: weak link, stock/spares, phases, events and CycleSim.
FOLD_MODELS = (
    "Capacity1", "LadL7Weak", "LadL6Full", "FactoryDemo", "Phasing3",
    "LadL7Cost", "Events", "CYCLESIM",
)


def _model(name: str) -> Path:
    for base in ("golden", "ladder", "fixtures"):
        path = REPO / "tests" / base / name / "input.rbd"
        if path.is_file():
            return path
    return MODEL


def _run(rows_sink, runs=2, **kwargs):
    rbd = load_rbd(str(MODEL))
    return run_simulation_with_reports(
        rbd, num_runs=runs, report_sink=rows_sink, collect_logs=False,
        date="TEST", **kwargs)


def _one_row():
    rows: list = []
    _run(rows, runs=1)
    return rows[0]


def _with_detail(row, blocks: int):
    out = copy.copy(row)
    out.criticality = {
        i: {"name": f"B{i}", "parent_id": 0, "failure": 1.0 / blocks,
            "downtime": None, "cost": None, "downing_event": None}
        for i in range(blocks)}
    out.weak_stats = {
        i: {"name": f"B{i}", "run": 1.0, "standby": 0.0, "idle": 0.0,
            "repair": 0.0, "rep_hold": 0.0, "pm": 0.0, "pm_hold": 0.0,
            "done": 0.0, "m_completed": 1}
        for i in range(blocks)}
    return out


def test_a_row_comes_back_with_its_detail():
    row = _one_row()
    row.criticality = {7: {"name": "B7", "failure": 1.0}}
    row.color_timeline = [(0.0, "Green"), (1.0, "Red")]
    batch = RunBatch()
    batch.append(row)
    back = batch[0]
    assert back.criticality == row.criticality
    assert back.color_timeline == row.color_timeline
    assert batch.compact_rows()[0].criticality == {}
    assert batch.size_bytes() > 0
    batch.close()


def test_the_detail_block_is_split_and_rebuilt():
    row = _one_row()
    detail = RunDetail.of(row)
    assert detail.capacity is not None
    assert detail.apply_to(copy.copy(row)).availability == row.availability


def test_retained_memory_per_run_does_not_grow_with_the_element_maps():
    row = _with_detail(_one_row(), 2000)
    tracemalloc.start()
    batch = RunBatch()
    batch.append(row)
    after_one, _ = tracemalloc.get_traced_memory()
    for _ in range(19):
        batch.append(row)
    after_twenty, _ = tracemalloc.get_traced_memory()
    first_delta = (after_twenty - after_one) / 19.0
    for _ in range(20):
        batch.append(row)
    after_forty, _ = tracemalloc.get_traced_memory()
    second_delta = (after_forty - after_twenty) / 20.0
    tracemalloc.stop()
    # The per-element fold is a one-time cost; each later run adds only its
    # compact scalar record, not another 2,000-entry criticality/weak block.
    assert first_delta < 100_000, first_delta
    assert second_delta < 100_000, second_delta
    assert second_delta < first_delta * 2.0
    assert len(batch) == 40
    assert batch.size_bytes() > 40 * 10_000
    batch.close()
    del batch
    gc.collect()


def test_the_spooled_detail_is_released_with_the_batch():
    batch = RunBatch()
    batch.append(_one_row())
    path = Path(batch.detail_path)
    assert path.exists()
    batch.close()
    assert not path.exists()


def test_final_results_from_the_fold_match_the_list_of_runs():
    old: list = []
    _, _, old_final = _run(old)
    batch = RunBatch()
    _, _, new_final = _run(batch)
    assert new_final == old_final
    batch.close()


@pytest.mark.parametrize("name", FOLD_MODELS)
def test_every_section_folds_byte_identically(name):
    rbd = load_rbd(str(_model(name)))
    old: list = []
    _, _, old_final = run_simulation_with_reports(
        rbd, num_runs=2, report_sink=old, collect_logs=False, date="TEST")
    batch = RunBatch()
    _, _, new_final = run_simulation_with_reports(
        rbd, num_runs=2, report_sink=batch, collect_logs=False, date="TEST")
    assert new_final == old_final
    batch.close()


def test_a_parallel_worker_spools_its_rows_and_the_parent_folds_them():
    from raptor.core.engine import runner
    old_chunks = runner._PARALLEL_CHUNKS
    runner._PARALLEL_CHUNKS = 3
    try:
        rbd = load_rbd(str(MODEL))
        old: list = []
        _, _, old_final = run_simulation_with_reports(
            rbd, num_runs=6, report_sink=old, collect_logs=False,
            date="TEST", num_workers=2)
        batch = RunBatch()
        _, _, new_final = run_simulation_with_reports(
            rbd, num_runs=6, report_sink=batch, collect_logs=False,
            date="TEST", num_workers=2)
        assert new_final == old_final
        assert [row.run_number for row in batch.compact_rows()] == [
            1, 2, 3, 4, 5, 6]
        assert batch[3].block_spares == old[3].block_spares
    finally:
        runner._PARALLEL_CHUNKS = old_chunks
    batch.close()


def _large_model(blocks: int = 900):
    from raptor.api.build import build_from_spec
    # Fixed, effectively infinite life: a 900-block chain over a long
    # horizon would otherwise spend the test simulating failures. The
    # per-run criticality maps are built for every block either way.
    block_rows = [{"name": f"B{i}", "id": 10 + i, "fail_dist": 19,
                   "fail_params": [1e12, 0.0, 0.0]}
                  for i in range(blocks)]
    nodes = [{"id": 1, "name": "Start", "type": "start"},
             {"id": 2, "name": "End", "type": "end"}]
    links = [{"from": "Start", "to": "B0"}]
    links += [{"from": f"B{i}", "to": f"B{i + 1}"} for i in range(blocks - 1)]
    links += [{"from": f"B{blocks - 1}", "to": "End"}]
    return build_from_spec({
        "name": "Large", "blocks": block_rows, "nodes": nodes, "links": links,
        # Ten years (87,600 hours): the retained figures are the same
        # either way; the horizon matches the issue's scenario.
        "system": {"term_condition": 87_600, "num_runs": 1,
                   "units": "hours"}}, auto_layout=False)


def _retained_after(rbd, runs: int, sink) -> int:
    run_simulation_with_reports(
        rbd, num_runs=runs, report_sink=sink, collect_logs=False, date="TEST")
    gc.collect()
    return tracemalloc.get_traced_memory()[0]


def test_a_large_model_batch_retains_less_than_the_list_of_runs():
    """Before/after on a 900-block model over ten years: the old list of
    full rows grows with runs x elements; `RunBatch` keeps a compact row
    and a spool."""
    runs = 10
    rbd = _large_model()
    tracemalloc.start()
    before_sink: list = []
    before = _retained_after(rbd, runs, before_sink)
    del before_sink
    gc.collect()
    after_sink = RunBatch()
    after = _retained_after(rbd, runs, after_sink)
    tracemalloc.stop()
    try:
        assert before > 2_000_000, before
        assert after < before * 0.5, (before, after)
        assert after / runs < 100_000, after
    finally:
        after_sink.close()


def test_the_averaged_cost_report_fills_the_hierarchy_rows():
    """The Final Results Cost page reads `BatchTotals.average_cost_report`.
    Its hierarchy rows used to carry only the `own` tuple, so every
    hierarchy showed 0 in Purchase, Operating, ... Total while the report
    text gave each turbine its cost. They now agree with the report."""
    from raptor.core.engine.reports import _avg_cost_report
    from raptor.core.fileio.rbds import load_rbds
    # WindFarm5 (12 turbine hierarchies) with cost analysis on
    rbd = load_rbds(str(REPO / "new_docs" / "models" / "WindFarm5.rbds"))
    system = rbd.sections["SYSTEM_DATA"].rows[0]
    system["costAnalysis"] = "1"
    system["StartStats"] = "0.000000"
    system["TermCondition"] = "17520.000000"
    rbd.experiment["analyses"] = [*rbd.experiment["analyses"], "cost"]
    batch = RunBatch()
    run_simulation_with_reports(rbd, num_runs=3, report_sink=batch,
                                collect_logs=False, date="TEST")
    rows = [batch[i].cost for i in range(len(batch))]
    ours = batch.totals.average_cost_report().hiers
    want = _avg_cost_report(rows).hiers
    assert len(ours) == 12
    assert sum(h.total for h in ours.values()) > 0
    for hid, row in want.items():
        assert ours[hid].total == pytest.approx(row.total)
        assert ours[hid].operating == pytest.approx(row.operating)
    batch.close()
