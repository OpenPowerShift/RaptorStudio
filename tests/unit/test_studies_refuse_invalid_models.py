"""Every study refuses a model with validation errors, on the API, the CLI
and MCP (#732). Several ran it and gave an availability of 0.0, which reads
as a real answer."""
from __future__ import annotations

import asyncio
import copy
import inspect

import pytest

from raptor.api import build
from raptor.api.preflight import InvalidModelError
from raptor.api.workspace import Workspace
from raptor.cli import exitcodes as X
from raptor.cli.main import main
from raptor.core.fileio.rbds import save_rbds

SPEC = {
    "blocks": [{"name": "Pump", "fail_dist": "Weibull", "fail_params": [2, 100, 0],
                "repair_dist": "Fixed", "repair_params": [5, 0, 0],
                "uses_pm": 1, "pm_freq": 400, "pm_dist": "Fixed", "pm_params": [2, 0, 0],
                "spare_pool": "Seals", "sp_type": "Pooled",
                "resource1_name": "Crew", "num_res": 1, "res1_rep": 1}],
    "spare_pools": [{"name": "Seals", "stock": 0, "rso": 1, "new_spares": 1,
                     "arrive_every": 200}],
    "resources": [{"name": "Crew", "num_in": 1}],
    "nodes": [{"name": "Start", "type": 1}, {"name": "End", "type": 3}],
    "links": [{"from": "Start", "to": "Pump"}, {"from": "Pump", "to": "End"}],
    "experiment": {"trials": 2, "termination_type": "TimeSim", "term_condition": 1000},
}
CHANGE = "block:Pump.repair_params=2,0,0"


def _rbd(valid: bool):
    rbd = build.build_from_spec(copy.deepcopy(SPEC))
    if not valid:
        rbd.section("LINK_DATA").rows.pop()            # nothing reaches End
    return rbd


def _tornado(ws, mid):
    from raptor.api.scenarios.sensitivity import default_inputs, tornado
    return tornado(ws, mid, default_inputs(ws.get(mid).rbd, limit=1), trials=2)


def _api_studies():
    from raptor.api import analyse, batch, run
    from raptor.api.optimise.pm import optimise_pm
    from raptor.api.optimise.resources import optimise_resources
    from raptor.api.optimise.spares import optimise_spares
    from raptor.api.scenarios import Precision, compare, run_to_precision
    from raptor.api.scenarios.marginal import marginal_value
    from raptor.api.scenarios.recommend import recommend
    return {
        "run": lambda ws, m: run.run(ws, m, num_runs=2),
        "precision": lambda ws, m: run_to_precision(
            ws, m, Precision(min_trials=2, max_trials=2)),
        "variants": lambda ws, m: batch.run_variants(
            ws, m, [{"label": "a", "assignments": []}], num_runs=2),
        "whatif": lambda ws, m: compare(
            ws, m, [{"name": "s", "changes": [CHANGE]}], trials=2),
        "sensitivity": _tornado,
        "marginal": lambda ws, m: marginal_value(ws, m, trials=2),
        "optimise-pm": lambda ws, m: optimise_pm(ws, m, trials=2),
        "optimise-spares": lambda ws, m: optimise_spares(
            ws, m, target=0.5, trials=2, max_evaluations=2),
        "optimise-resources": lambda ws, m: optimise_resources(
            ws, m, target=0.5, extra=0, trials=2),
        "recommend": lambda ws, m: recommend(ws, m, trials=2, top=1),
        "sweep": lambda ws, m: analyse.sweep(ws, m, "Pump", "pm_freq", [50], num_runs=2),
        "compare": lambda ws, m: analyse.compare(ws, [m, m], num_runs=2),
    }


@pytest.mark.parametrize("study", sorted(_api_studies()))
def test_api_studies(tmp_path, study):
    ws = Workspace(tmp_path)
    call = _api_studies()[study]
    bad = ws.register_model(_rbd(False), name="bad")["model_id"]
    with pytest.raises(InvalidModelError, match="failed validation") as caught:
        call(ws, bad)
    assert caught.value.errors
    assert not list((tmp_path / "runs").glob("*"))
    call(ws, ws.register_model(_rbd(True), name="good")["model_id"])


CLI = {
    "run": ["run", "MODEL"],
    "explain": ["explain", "MODEL"],
    "sensitivity": ["sensitivity", "MODEL", "--top", "1"],
    "whatif": ["whatif", "MODEL", "--change", CHANGE],
    "optimise-pm": ["optimise", "pm", "MODEL"],
    "optimise-spares": ["optimise", "spares", "MODEL", "--target", "system.ao>=0.5",
                        "--budget", "2"],
    "optimise-resources": ["optimise", "resources", "MODEL", "--target", "system.ao>=0.5",
                           "--extra", "0"],
    "recommend": ["recommend", "MODEL", "--top", "1"],
    "sweep": ["sweep", "MODEL", "--vary", "block:Pump.pm_freq=50"],
    "compare": ["compare", "MODEL", "MODEL"],
    "render-layer": ["render", "MODEL", "-o", "OUT.svg", "--layer", "downtime-share"],
}


@pytest.mark.parametrize("study", sorted(CLI))
def test_cli_studies(tmp_path, capsys, study):
    def cli(valid: bool) -> tuple[int, str]:
        path = tmp_path / f"{valid}.rbds"
        save_rbds(_rbd(valid), str(path))
        words = {"MODEL": str(path), "OUT.svg": str(tmp_path / "out.svg")}
        code = main([words.get(a, a) for a in CLI[study]])
        return code, capsys.readouterr().err

    code, err = cli(False)
    assert code == X.INVALID and "the model has" in err and "error(s):" in err
    code, err = cli(True)
    assert code == X.OK, err


MCP = {
    "simulate": {"num_runs": 2},
    "simulate-precision": {"precision": {"min_trials": 2, "max_trials": 2}},
    "start_run": {"num_runs": 2},
    "what_if": {"changes": [CHANGE], "trials": 2},
    "sensitivity": {"top": 1, "trials": 2},
    "recommend_changes": {"top": 1, "trials": 2},
    "optimise_pm": {"trials": 2},
    "optimise_spares": {"target": 0.5, "max_evaluations": 2, "trials": 2},
    "optimise_resources": {"target": 0.5, "extra": 0, "trials": 2},
    "sweep_parameter": {"selector": "Pump", "field": "pm_freq", "values": [50], "num_runs": 2},
    "compare_models": {"num_runs": 2},
}


@pytest.mark.parametrize("study", sorted(MCP))
def test_mcp_studies(tmp_path, study):
    from raptor.mcp import context, tools_optimise, tools_run
    from raptor.mcp.server import mcp
    mcp._raptor_args = type("A", (), {"workspace": str(tmp_path)})()
    mcp._raptor_ws = None
    name = study.partition("-")[0]
    tool = getattr(tools_run, name, None) or getattr(tools_optimise, name)

    def call(valid: bool):
        mid = context.workspace().register_model(_rbd(valid), name="m")["model_id"]
        which = {"models": [mid, mid]} if name == "compare_models" else {"model_id": mid}
        result = tool(**which, **MCP[study])
        return asyncio.run(result) if inspect.iscoroutine(result) else result

    refused = call(False)
    assert refused.is_error
    error = refused.structured_content["error"]
    assert error["code"] == "invalid_argument" and "failed validation" in error["message"]
    accepted = call(True)
    assert not accepted.is_error, accepted.content[0].text


def test_a_study_checks_its_model_once(tmp_path, monkeypatch):
    from raptor.api import validate
    from raptor.api.scenarios import Precision, compare
    ws = Workspace(tmp_path)
    mid = ws.register_model(_rbd(True), name="good")["model_id"]
    calls, real = [], validate.issues
    monkeypatch.setattr(validate, "issues", lambda rbd: calls.append(1) or real(rbd))
    compare(ws, mid, [{"name": "s", "changes": [CHANGE]}],
            precision=Precision(min_trials=2, max_trials=2))
    assert len(calls) == 1
