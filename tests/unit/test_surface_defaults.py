"""The API, the command line and the MCP server agree on what they do when an
option is left out, and give the same numbers for the same settings (#742,
#743). `test_surface_parity.py` checks only that each feature exists."""
from __future__ import annotations

import asyncio
import inspect
import json
import time
import typing

import pytest

pytest.importorskip("mcp")

from raptor.api import analyse, build, run as api_run  # noqa: E402
from raptor.api.estimate import estimate  # noqa: E402
from raptor.api.limits import (  # noqa: E402
    DEFAULT_CLI_RUN_TIMEOUT_S, DEFAULT_RUN_TIMEOUT_S, DEFAULT_STUDY_TIMEOUT_S)
from raptor.api.preflight import InvalidModelError  # noqa: E402
from raptor.api.workspace import Workspace  # noqa: E402
from raptor.cli import exitcodes as X  # noqa: E402
from raptor.cli.main import build_parser, main  # noqa: E402
from raptor.core.fileio.rbds import save_rbds  # noqa: E402
from raptor.core.run_experiment import SEED_MAX  # noqa: E402
from raptor.mcp import context, tools_model, tools_run  # noqa: E402

OWN_RUNS = 7


def _rbd(**experiment):
    return build.build_from_spec({
        "blocks": [{"name": "Pump", "fail_dist": "Weibull", "fail_params": [2, 100, 0],
                    "repair_dist": "Exponential", "repair_params": [5, 0, 0]}],
        "nodes": [{"name": "Start", "type": 1}, {"name": "End", "type": 3}],
        "links": [{"from": "Start", "to": "Pump"}, {"from": "Pump", "to": "End"}],
        "experiment": {"trials": OWN_RUNS, "termination_type": "TimeSim",
                       "term_condition": 1000, **experiment},
    })


@pytest.fixture
def ws(tmp_path):
    """The one workspace that the API and MCP calls of a test share."""
    from raptor.mcp.server import mcp
    mcp._raptor_args = type("A", (), {"workspace": str(tmp_path / "ws"),
                                      "max_runs": 50})()
    mcp._raptor_ws = None
    return context.workspace()


def _open(ws: Workspace, rbd) -> str:
    return ws.register_model(rbd, name="m")["model_id"]


def _file(tmp_path, rbd) -> str:
    path = tmp_path / "m.rbds"
    save_rbds(rbd, str(path))
    return str(path)


def _mcp(result) -> dict:
    if inspect.iscoroutine(result):
        result = asyncio.run(result)
    assert not result.is_error, result.content[0].text
    return result.structured_content


def _cli(capsys, *argv) -> dict:
    code = main(list(argv))
    out, err = capsys.readouterr()
    assert code == X.OK, err
    return json.loads(out)


def _default(function, name: str):
    return inspect.signature(function).parameters[name].default


def _cli_default(command: str, option: str):
    parser = build_parser()
    subs = next(a for a in parser._actions if getattr(a, "choices", None)
                and command in a.choices)
    return subs.choices[command].get_default(option)


# --- the defaults ---------------------------------------------------------

def test_run_count_and_seed_are_the_models_own_everywhere():
    for function in (api_run.run, estimate, analyse.sweep, analyse.compare,
                     tools_run.simulate, tools_run.start_run,
                     tools_run.estimate_runtime, tools_run.sweep_parameter,
                     tools_run.compare_models):
        assert _default(function, "num_runs") is None, function
        if function not in (estimate, tools_run.estimate_runtime):
            assert _default(function, "seed") is None, function
    for command in ("run", "sweep", "compare", "estimate"):
        assert _cli_default(command, "runs") is None, command
        assert _cli_default(command, "seed") is None, command


def test_estimate_is_for_the_models_own_runs(ws, tmp_path, capsys):
    mid = _open(ws, _rbd())
    assert estimate(ws, mid).num_runs == OWN_RUNS
    result = tools_run.estimate_runtime(mid)
    assert f"for {OWN_RUNS} runs" in result.content[0].text
    assert _cli(capsys, "estimate", _file(tmp_path, _rbd()), "-f", "json"
                )["num_runs"] == OWN_RUNS


def test_time_limits_come_from_one_place():
    for tool in (api_run.run, tools_run.simulate, tools_run.start_run):
        assert _default(tool, "timeout_s") == DEFAULT_RUN_TIMEOUT_S
    for tool in (analyse.sweep, analyse.compare, tools_run.sweep_parameter,
                 tools_run.compare_models, tools_run.what_if, tools_run.sensitivity):
        assert _default(tool, "timeout_s") == DEFAULT_STUDY_TIMEOUT_S
    from raptor.cli.common import parse_duration
    assert parse_duration(_cli_default("run", "timeout")) == DEFAULT_CLI_RUN_TIMEOUT_S
    assert parse_duration(_cli_default("whatif", "timeout")) == DEFAULT_STUDY_TIMEOUT_S


def test_both_delete_tools_reconnect(ws):
    assert _default(tools_model.delete_element, "reconnect") is True
    assert _default(tools_model.delete_elements, "reconnect") is True
    rbd = _rbd()
    links = []
    for delete in (lambda m: tools_model.delete_element(m, "Pump"),
                   lambda m: tools_model.delete_elements(m, ["Pump"])):
        mid = _open(ws, _rbd())
        _mcp(delete(mid))
        links.append(len(ws.get(mid).rbd.section("LINK_DATA").rows))
    assert links == [len(rbd.section("LINK_DATA").rows) - 1] * 2


def test_every_surface_sets_every_termination(ws):
    from raptor.cli.runopts import parse_stop
    hint = typing.get_type_hints(tools_model.configure_system)["termination"]
    literal = next(a for a in typing.get_args(hint) if typing.get_args(a))
    assert set(typing.get_args(literal)) == set(build._TERMINATION_TYPES)
    assert {parse_stop(t)[0] for t in ("time", "failures=2", "cycles=2")
            } == set(build._TERMINATION_TYPES)
    mid = _open(ws, _rbd())
    _mcp(tools_model.configure_system(mid, termination="FailSim", run_length=3))
    row = ws.get(mid).rbd.section("SYSTEM_DATA").rows[0]
    assert row["TerminationType"] == "FailSim" and float(row["TermCondition"]) == 3


# --- the numbers ----------------------------------------------------------

@pytest.mark.parametrize("options", [{}, {"num_runs": 4, "seed": 11}],
                         ids=["defaults", "runs-and-seed"])
def test_a_sweep_gives_the_same_numbers(ws, tmp_path, capsys, options):
    argv = [f"--{ {'num_runs': 'runs'}.get(k, k)}={v}" for k, v in options.items()]
    cli = _cli(capsys, "sweep", _file(tmp_path, _rbd()), "-f", "json",
               "--vary", "block:Pump.fail_params[1]=50,200", *argv)["rows"]
    mcp = _mcp(tools_run.sweep_parameter(
        _open(ws, _rbd()), "Pump", "fail_params[1]", [50, 200], **options))["rows"]
    want = options.get("num_runs", OWN_RUNS)
    assert [r["num_runs"] for r in cli] == [r["runs"] for r in mcp] == [want] * 2
    values = [r["Availability"] for r in mcp]
    assert values == [r["metrics"]["Availability"] for r in cli]
    assert values[0] != values[1]


@pytest.mark.parametrize("options", [{}, {"num_runs": 4, "seed": 11}],
                         ids=["defaults", "runs-and-seed"])
def test_a_comparison_gives_the_same_numbers(ws, tmp_path, capsys, options):
    argv = [f"--{ {'num_runs': 'runs'}.get(k, k)}={v}" for k, v in options.items()]
    path = _file(tmp_path, _rbd())
    cli = _cli(capsys, "compare", path, path, "-f", "json", *argv)["rows"]
    mid = _open(ws, _rbd())
    mcp = _mcp(tools_run.compare_models([mid, mid], **options))
    assert mcp["metrics"]["Availability"] == cli[0]["values"]


def test_the_server_cap_lowers_the_models_own_count_and_says_so(ws):
    mid = _open(ws, _rbd(trials=60))
    sweep = _mcp(tools_run.sweep_parameter(mid, "Pump", "fail_params[1]", [50]))
    assert sweep["rows"][0]["runs"] == 50
    compared = _mcp(tools_run.compare_models([mid, mid]))
    for data in (sweep, compared):
        assert [w for w in data["warnings"] if "60 runs; 50 were run" in w]
    refused = asyncio.run(tools_run.compare_models([mid, mid], num_runs=60))
    assert refused.is_error and "server cap" in refused.content[0].text


def test_a_sweep_that_runs_out_of_time_keeps_what_it_measured(ws, monkeypatch):
    from raptor.api import batch
    real = batch.api_run

    def slow(*args, **kwargs):
        result = real(*args, **kwargs)
        time.sleep(kwargs["timeout_s"])
        return result
    monkeypatch.setattr(batch, "api_run", slow)
    data = analyse.sweep(ws, _open(ws, _rbd()), "Pump", "fail_params[1]",
                         [50, 200], timeout_s=2.0)
    assert [r["runs"] for r in data["rows"]] == [OWN_RUNS, 0]
    assert any("did not run" in w for w in data["warnings"])


# --- the saved "New each run" seed ----------------------------------------

def test_new_each_run_draws_a_seed_and_reports_it(ws, tmp_path, capsys):
    rbd = _rbd()
    rbd.experiment = {**(rbd.experiment or {}), "seed_mode": "new"}
    path = _file(tmp_path, rbd)
    seeds = []
    for _ in range(2):
        assert main(["run", path, "--json", "-", "-f", "none"]) == X.OK
        out, err = capsys.readouterr()
        doc = json.loads(out)
        seeds.append(doc["options"]["seed"])
        assert f"--seed {seeds[-1]}" in err
    assert len(set(seeds)) == 2 and all(0 < s <= SEED_MAX for s in seeds)
    again = _cli(capsys, "run", path, "--json", "-", "-f", "none",
                 "--seed", str(seeds[-1]))
    assert again["summary"] == doc["summary"]

    mid = _open(ws, rbd)
    first, second = (_mcp(tools_run.simulate(mid)) for _ in range(2))
    assert first["seed"] and first["seed"] != second["seed"]
    assert _mcp(tools_run.simulate(mid, seed=first["seed"]))["summary"] == first["summary"]
    assert _mcp(tools_run.start_run(mid))["seed"] > 0
    # a study is one experiment, to be repeated: it keeps the fixed seeds
    sweeps = [_mcp(tools_run.sweep_parameter(mid, "Pump", "fail_params[1]", [50]))
              ["rows"][0]["Availability"] for _ in range(2)]
    assert sweeps[0] == sweeps[1]


# --- what is refused ------------------------------------------------------

@pytest.mark.parametrize(("argument", "message"), [
    ({"num_runs": 0}, "at least 1"), ({"num_runs": -3}, "at least 1"),
    ({"capacity_rule": "mine"}, "capacity_rule must be one of"),
    ({"seed": -1}, "non-negative"), ({"seed": SEED_MAX + 1}, str(SEED_MAX)),
])
def test_run_refuses_bad_arguments(ws, argument, message):
    mid = _open(ws, _rbd())
    with pytest.raises(ValueError, match=message):
        api_run.run(ws, mid, **argument)
    assert not list(ws.root.glob("runs/*"))


def test_the_seed_limit_is_the_same_everywhere(ws, tmp_path, capsys):
    mid = _open(ws, _rbd())
    assert api_run.run(ws, mid, seed=SEED_MAX, num_runs=1).seed == SEED_MAX
    for tool in (tools_run.simulate, tools_run.start_run):
        result = tool(mid, seed=SEED_MAX + 1)
        result = asyncio.run(result) if inspect.iscoroutine(result) else result
        assert result.is_error and str(SEED_MAX) in result.content[0].text
    with pytest.raises(SystemExit) as stopped:
        main(["run", _file(tmp_path, _rbd()), "--seed", str(SEED_MAX + 1)])
    assert stopped.value.code == X.USAGE and str(SEED_MAX) in capsys.readouterr().err


def test_estimate_and_single_points_refuse_an_invalid_model(ws):
    rbd = _rbd()
    rbd.section("LINK_DATA").rows.pop()                 # nothing reaches End
    mid = _open(ws, rbd)
    for call in (estimate, analyse.single_point_failures):
        with pytest.raises(InvalidModelError):
            call(ws, mid)
    for tool in (tools_run.estimate_runtime, tools_run.single_point_failures):
        result = tool(mid)
        assert result.is_error and "failed validation" in result.content[0].text
