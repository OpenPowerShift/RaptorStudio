"""User-testing findings (2026-11-29 graphics and GUI reports) on the MCP
tools: stale runs, advise counts, get_element costs, recommend's base,
optimise_spares' stop reason, insert_assembly's links and the
capacity-sankey remedy."""
from __future__ import annotations

import asyncio
import json
from pathlib import Path

import pytest

pytest.importorskip("mcp")
jsonschema = pytest.importorskip("jsonschema")

SCHEMAS = json.loads((Path(__file__).resolve().parents[2] / "raptor" / "mcp"
                      / "output_schemas.json").read_text(encoding="utf-8"))

SPEC = {
    "experiment": {"trials": 2, "termination_type": "TimeSim",
                   "term_condition": 500.0},
    "blocks": [
        {"name": "Pump", "fail_dist": "Exponential", "fail_params": [50, 0, 0],
         "repair_dist": "Fixed", "repair_params": [5, 0, 0]},
        {"name": "Valve", "fail_dist": "Exponential", "fail_params": [80, 0, 0],
         "repair_dist": "Fixed", "repair_params": [3, 0, 0]},
    ],
    "nodes": [{"name": "Start", "type": 1}, {"name": "End", "type": 3}],
    "links": [{"from": "Start", "to": "Pump"}, {"from": "Pump", "to": "Valve"},
              {"from": "Valve", "to": "End"}],
}


@pytest.fixture
def server(tmp_path):
    from raptor.mcp import server as srv
    from raptor.mcp import (  # noqa: F401
        tools_advisor, tools_library, tools_model, tools_run, tools_svg,
        tools_tables,
    )
    srv.mcp._raptor_args = type("A", (), {"workspace": str(tmp_path),
                                          "read_only": False})()
    srv.mcp._raptor_ws = None
    yield srv
    srv.mcp._raptor_ws = None


def call(server, tool, args):
    result = asyncio.run(server.mcp.call_tool(tool, args))
    assert not result.is_error, result.content[0].text
    out = result.structured_content
    if tool in SCHEMAS:
        jsonschema.validate(out, SCHEMAS[tool])
    return out, result.content[0].text


def built(server, spec=SPEC):
    return call(server, "build_model", {"name": "m", "spec": spec})[0]["model_id"]


# ---- Finding 5: a run drawn on a model edited since -------------------------

def test_a_run_drawn_on_an_edited_model_says_it_is_stale(server):
    mid = built(server)
    ran, _ = call(server, "simulate", {"model_id": mid, "num_runs": 3,
                                       "attribution": True})
    rid = ran["run_id"]

    fresh, _ = call(server, "get_run_results", {"run_id": rid})
    assert fresh["model_hash"] == ran["model_hash"]
    assert fresh["stale"] is False and "stale_warning" not in fresh
    layer, _ = call(server, "render_diagram_svg",
                    {"model_id": mid, "run_id": rid, "layer": "downtime-share"})
    assert layer["stale"] is False

    # moving a block changes no simulated number: still current
    call(server, "update_element", {"model_id": mid, "selector": "Pump",
                                    "patch": {"xPos": 12.5}})
    assert call(server, "get_run_results", {"run_id": rid})[0]["stale"] is False

    call(server, "update_element", {"model_id": mid, "selector": "Pump",
                                    "patch": {"fail_params": [5, 0, 0]}})
    for tool, args in (
            ("get_run_results", {"run_id": rid}),
            ("render_diagram_svg", {"model_id": mid, "run_id": rid,
                                    "layer": "downtime-share"}),
            ("run_chart", {"run_id": rid, "chart": "downtime-pareto"}),
            ("export_report", {"run_id": rid, "path": "Reports/r.html"})):
        out, md = call(server, tool, args)
        assert out["stale"] is True, tool
        assert out["stale_warning"].startswith("The model has changed"), tool
        assert md.startswith("**The model has changed"), tool
    html = (Path(server.mcp._raptor_ws.root) / "Reports" / "r.html").read_text()
    assert 'class="warning">The model has changed since this run' in html


def test_a_shorter_run_length_does_not_make_the_run_stale(server):
    mid = built(server)
    ran, _ = call(server, "simulate", {"model_id": mid, "num_runs": 2,
                                       "run_length": 50})
    assert call(server, "get_run_results",
                {"run_id": ran["run_id"]})[0]["stale"] is False


# ---- S3: a hierarchy chart on a model with no hierarchies --------------------

def test_a_hierarchy_chart_names_the_missing_hierarchy_not_attribution(server):
    """The run was attributed; the model has no hierarchy. "Run again with
    attribution=True" could never work."""
    mid = built(server)
    rid = call(server, "simulate", {"model_id": mid, "num_runs": 2,
                                    "attribution": True})[0]["run_id"]
    for chart, remedy in (("capacity-sankey", "by_hierarchy=False"),
                          ("hierarchy-pareto", "add a hierarchy")):
        result = asyncio.run(server.mcp.call_tool(
            "run_chart", {"run_id": rid, "chart": chart}))
        text = result.content[0].text
        assert result.is_error
        assert "had no hierarchies when it ran" in text, text
        assert remedy in text and "attribution=True" not in text, text
