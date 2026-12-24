"""The time limit covers the pre-run pilot (#730); an MCP `simulate` leaves
the model alone (#733) and honours its options in a precision run (#734)."""
from __future__ import annotations

import asyncio
import copy
import threading
import time

import pytest

from raptor.api import build
from raptor.api.run import RunCancelledError, RunTimeoutError, run
from raptor.api.workspace import Workspace

SPEC = {
    "blocks": [{"name": "A", "fail_dist": "exponential", "fail_params": [100, 0],
                "repair_dist": "exponential", "repair_params": [5, 0]}],
    "nodes": [{"name": "Start", "type": 1}, {"name": "End", "type": 3}],
    "links": [{"from": "Start", "to": "A"}, {"from": "A", "to": "End"}],
    "experiment": {"trials": 2, "termination_type": "TimeSim", "term_condition": 500},
}


def _endless(ws):
    """A valid model whose single replication would take many minutes."""
    spec = copy.deepcopy(SPEC)
    spec["blocks"][0].update(fail_params=[2e-6, 0], repair_params=[2e-6, 0])
    spec["experiment"]["term_condition"] = 600
    return ws.register_model(build.build_from_spec(spec), name="endless")["model_id"]


@pytest.mark.parametrize("confirm", [False, True])
def test_the_time_limit_stops_a_slow_first_replication(tmp_path, confirm):
    ws = Workspace(tmp_path)
    mid = _endless(ws)
    started = time.monotonic()
    with pytest.raises(RunTimeoutError, match="did not complete within"):
        run(ws, mid, num_runs=2, timeout_s=1.0, confirm_long_run=confirm)
    assert time.monotonic() - started < 15


@pytest.mark.parametrize("confirm", [False, True])
def test_an_abort_stops_a_slow_first_replication(tmp_path, confirm):
    ws = Workspace(tmp_path)
    mid = _endless(ws)
    abort = threading.Event()
    timer = threading.Timer(1.0, abort.set)
    timer.start()
    started = time.monotonic()
    with pytest.raises(RunCancelledError):
        run(ws, mid, num_runs=2, timeout_s=300, confirm_long_run=confirm, abort=abort)
    timer.cancel()
    assert time.monotonic() - started < 15


def test_a_stopped_pilot_is_not_cached(tmp_path):
    from raptor.api.estimate import EstimateError, estimate
    ws = Workspace(tmp_path)
    mid = ws.register_model(build.build_from_spec(copy.deepcopy(SPEC)), name="m")["model_id"]
    with pytest.raises(EstimateError):
        estimate(ws, mid, num_runs=10, stop_check=lambda: True)
    assert not estimate(ws, mid, num_runs=10).cached


# --- MCP ------------------------------------------------------------------

@pytest.fixture
def server(tmp_path):
    from raptor.mcp import context
    from raptor.mcp.server import mcp

    def start(**args):
        mcp._raptor_args = type("A", (), {"workspace": str(tmp_path), **args})()
        mcp._raptor_ws = None
        ws = context.workspace()
        return ws, ws.register_model(build.build_from_spec(copy.deepcopy(SPEC)),
                                     name="m")["model_id"]
    return start


def _call(tool, *args, **kwargs):
    result = asyncio.run(tool(*args, **kwargs))
    return result, " ".join(c.text for c in result.content)


def _state(ws, mid):
    from raptor.core.fileio.rbds import render_rbds
    return render_rbds(ws.get(mid).rbd), copy.deepcopy(ws.get(mid).rbd.experiment)


@pytest.mark.parametrize("extra", [
    {}, {"precision": {"min_trials": 2, "max_trials": 2}}])
def test_importance_is_for_one_run_only(server, extra):
    from raptor.mcp.tools_run import simulate
    ws, mid = server()
    before = _state(ws, mid)
    options = extra or {"num_runs": 2}
    result, text = _call(simulate, mid, importance="risk", **options)
    assert not result.is_error, text
    assert result.structured_content["importance"]
    assert _state(ws, mid) == before
    again, _ = _call(simulate, mid, **options)
    assert "importance" not in again.structured_content
    # what the caller turned on is also off again after a run that failed
    failed, _ = _call(simulate, mid, importance="risk", run_length=-1, **options)
    assert failed.is_error and _state(ws, mid) == before


def test_importance_none_overrides_the_models_own(tmp_path):
    ws = Workspace(tmp_path)
    rbd = build.build_from_spec(copy.deepcopy(SPEC))
    rbd.experiment = {**(rbd.experiment or {}), "importance": "risk"}
    mid = ws.register_model(rbd, name="m")["model_id"]
    assert run(ws, mid, num_runs=2).importance
    assert not run(ws, mid, num_runs=2, importance="none").importance
    assert ws.get(mid).rbd.experiment["importance"] == "risk"
    with pytest.raises(ValueError, match="importance must be one of"):
        run(ws, mid, num_runs=2, importance="bogus")


def test_a_default_precision_run_is_held_to_the_server_cap(server):
    from raptor.mcp.tools_run import simulate
    _ws, mid = server(max_runs=20)
    result, text = _call(simulate, mid, precision={"relative": 0.0001})
    assert not result.is_error, text
    data = result.structured_content
    assert data["runs"] == 20
    assert data["precision"]["max_trials"] == 20 and data["precision"]["max_trials_capped"]
    assert any("server cap" in w for w in data["warnings"]) and "server cap" in text


@pytest.mark.parametrize("name", ["max_trials", "min_trials"])
def test_a_trial_count_given_above_the_cap_is_refused(server, name):
    from raptor.mcp.tools_run import simulate, what_if
    _ws, mid = server(max_runs=20)
    for tool, extra in ((simulate, {}), (what_if, {"changes": ["block:A.repair_params=2,0"]})):
        result, text = _call(tool, mid, precision={name: 21}, **extra)
        assert result.is_error and f"{name}=21 exceeds the server cap of 20" in text


def test_what_if_is_held_to_the_server_cap(server):
    from raptor.mcp.tools_run import what_if
    _ws, mid = server(max_runs=20)
    result, text = _call(what_if, mid, changes=["block:A.repair_params=2,0"],
                         precision={"relative": 0.0001})
    assert not result.is_error, text
    data = result.structured_content
    assert data["trials"] == data["max_trials"] == 20 and data["max_trials_capped"]
    assert "server cap" in text


def test_a_precision_run_uses_the_run_length_and_date(server):
    from raptor.api.run import run_dir
    from raptor.mcp.tools_run import simulate
    ws, mid = server()
    fixed = {"min_trials": 5, "max_trials": 5}
    date = "2001-02-03 04:05:06"
    result, text = _call(simulate, mid, precision=fixed, run_length=100, num_runs=3, date=date)
    assert not result.is_error, text
    data = result.structured_content
    plain, _ = _call(simulate, mid, num_runs=5, run_length=100)
    assert data["runs"] == 5 and data["summary"] == plain.structured_content["summary"]
    assert not data["precision"]["max_trials_capped"]
    assert any("num_runs=3 was ignored" in w for w in data["warnings"])
    assert date in (run_dir(ws, data["run_id"]) / "end_of_run.txt").read_text()
