"""A batch that ends once its answer is precise enough: where it ends, what
it keeps, and how the setting is stored."""
from __future__ import annotations

from pathlib import Path

import pytest

from raptor.api.scenarios import Precision, reached
from raptor.core import run_experiment as rx
from raptor.core.engine.run_figures import RunBatch
from raptor.core.engine.runner import run_simulation_with_reports
from raptor.core.fileio.rbd import load_rbd
from raptor.core.fileio.rbds import parse_rbds, render_rbds

GOLD = Path(__file__).resolve().parents[1] / "golden"


def _run(runs, workers, enough):
    rbd = load_rbd(str(GOLD / "TwoBlockRedundancy" / "input.rbd"))
    rows, meta, asked = RunBatch(), {}, []

    def check(done):
        asked.append(done)
        assert len(rows) == done            # in run order, all in the results
        return enough(done)
    logs, _eor, _fin = run_simulation_with_reports(
        rbd, runs, report_sink=rows, metadata_sink=meta, num_workers=workers,
        seed=5, enough_check=check if enough else None)
    return [r.availability for r in rows], meta, asked, logs


def test_one_core_ends_at_the_run_it_was_asked_about():
    whole, meta, _asked, _logs = _run(128, 1, None)
    assert len(whole) == 128 and "enough_after" not in meta
    kept, meta, asked, logs = _run(128, 1, lambda done: done >= 20)
    assert asked == list(range(2, 21, 2))   # 64 parts of 2 runs
    assert meta["enough_after"] == 20 == len(kept) == len(logs)
    assert kept == whole[:20] and "stopped" not in meta


def test_several_cores_finish_the_round_and_repeat_exactly():
    whole, _meta, _asked, _logs = _run(128, 3, None)
    first, meta, asked, logs = _run(128, 3, lambda done: done >= 20)
    # met after 10 parts; 12 is the next whole round of 3
    assert asked[-1] == 20 and meta["enough_after"] == 24 == len(first) == len(logs)
    assert first == whole[:24] and "stopped" not in meta
    again, _meta, _asked, _logs = _run(128, 3, lambda done: done >= 20)
    assert again == first


def test_a_batch_met_only_at_its_end_ran_in_full():
    kept, meta, asked, _logs = _run(6, 2, lambda done: done >= 6)
    assert len(kept) == 6 and 6 not in asked and "enough_after" not in meta


class _Row:
    capacity = None

    def __init__(self, availability=None, mdt=None):
        self.availability, self.mdt = availability, mdt


def test_how_precise_the_runs_are():
    rule = Precision(relative=0.10, confidence=0.95)
    rows = [_Row(0.98 if i % 2 else 0.99) for i in range(40)]
    now = reached(rows, rule)
    assert now.mean == pytest.approx(0.015)         # of the time lost
    assert now.relative == pytest.approx(2.0227 * 0.0050637 / 40 ** 0.5 / 0.015,
                                         rel=1e-3)
    assert not now.met                              # too few runs yet
    assert now.runs_needed > 40
    more = reached(rows * 6, rule)
    assert more.met and more.runs == 240 and more.runs_needed <= 240


def test_no_outage_yet_is_not_precise():
    now = reached([_Row(1.0)] * 500, Precision())
    assert now.relative is None and not now.met and now.runs_needed is None
    assert not reached([_Row()] * 500, Precision(metric="system.mdt")).met


def test_the_setting_is_kept_with_the_model_only_when_changed():
    rbd = load_rbd(str(GOLD / "TwoBlockRedundancy" / "input.rbd"))
    rbd.experiment = rx.normalise(getattr(rbd, "experiment", None))
    assert "stop_when" not in render_rbds(rbd)
    chosen = {"on": True, "metric": "system.mdt", "within": 0.05, "confidence": 0.99}
    rbd.experiment["stop_when"] = dict(chosen)
    back = rx.normalise(parse_rbds(render_rbds(rbd)).experiment)
    assert back["stop_when"] == chosen
    odd = rx.normalise({"stop_when": {"on": 1, "metric": "x", "within": "9",
                                      "confidence": 2}})["stop_when"]
    assert odd == {"on": True, "metric": "system.ao", "within": 0.5,
                   "confidence": 0.95}
    assert rx.normalise({"stop_when": 3})["stop_when"]["on"] is False
