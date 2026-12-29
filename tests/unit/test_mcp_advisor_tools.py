"""MCP tools for the Advisor and downtime drivers, and their parity with the API."""
from __future__ import annotations

import asyncio

import pytest

pytest.importorskip("mcp")

SPEC = {
    "experiment": {"trials": 30, "termination_type": "TimeSim", "term_condition": 3000},
    "blocks": [{"name": "Pump", "fail_dist": 4, "fail_params": [300.0, 0.0],
                "repair_dist": 7, "repair_params": [10.0, 3.0]},
               {"name": "Spare", "fail_dist": 4, "fail_params": [300.0, 0.0],
                "repair_dist": 7, "repair_params": [10.0, 3.0],
                "dep_type": "RBDBlock", "dep_num": 1, "dep_idle": 100}],
    "nodes": [{"name": "Start", "type": 1}, {"name": "S", "type": 2, "k": 1},
              {"name": "J", "type": 2, "k": 1}, {"name": "End", "type": 3}],
    "links": [{"from": "Start", "to": "S"}, {"from": "S", "to": "Pump"},
              {"from": "S", "to": "Spare"}, {"from": "Pump", "to": "J"},
              {"from": "Spare", "to": "J"}, {"from": "J", "to": "End"}],
}


@pytest.fixture
def server(tmp_path):
    from raptor.mcp import server as srv
    from raptor.mcp import tools_advisor, tools_model, tools_run  # noqa: F401
    srv.mcp._raptor_args = type("A", (), {"workspace": str(tmp_path), "read_only": False})()
    srv.mcp._raptor_ws = None
    yield srv
    srv.mcp._raptor_ws = None


def call(server, tool, /, **args):
    result = asyncio.run(server.mcp.call_tool(tool, args))
    return result


def ok(result):
    text = " ".join(c.text for c in result.content if getattr(c, "type", "") == "text")
    assert not result.is_error, text
    return result.structured_content


@pytest.fixture
def model(server):
    return ok(call(server, "build_model", name="m", spec=SPEC, validate_model=False))["model_id"]


def test_advise_matches_the_api(server, model):
    from raptor.api.advisor import advise_model
    from raptor.mcp import context
    data = ok(call(server, "advise", model_id=model, min_severity="info", limit=200))
    api = [f.to_dict() for f in advise_model(context.workspace().get(model).rbd)]
    assert data["findings"] == api
    assert "M-STR-002" in {f["rule"] for f in data["findings"]}
    assert data["counts"]["warning"] >= 1 and data["truncated"] is False


def test_advise_filters_and_truncates(server, model):
    data = ok(call(server, "advise", model_id=model, only=["M-STR"], min_severity="info"))
    assert {f["rule"] for f in data["findings"]} == {"M-STR-002"}
    data = ok(call(server, "advise", model_id=model, min_severity="info", limit=1))
    assert data["shown"] == 1 and data["truncated"] is True


def test_apply_fix_then_undo(server, model):
    done = ok(call(server, "apply_fix", model_id=model, rule="M-STR-002"))
    assert done["applied"] == ["block:2.dep_type=None", "block:2.dep_num=0"] and done["remaining"] == 0
    assert "M-STR-002" not in {f["rule"] for f in ok(call(server, "advise", model_id=model))["findings"]}
    ok(call(server, "undo_last_edit", model_id=model))
    assert "M-STR-002" in {f["rule"] for f in ok(call(server, "advise", model_id=model))["findings"]}


def test_apply_fix_says_what_to_do_when_it_cannot(server, model):
    missing = call(server, "apply_fix", model_id=model, rule="M-RES-001")
    assert missing.is_error and "call advise" in missing.content[0].text
    tool_only = call(server, "apply_fix", model_id=model, rule="M-SPR-001")
    assert tool_only.is_error


def test_drivers_need_attribution_and_match_the_api(server, model):
    plain = ok(call(server, "simulate", model_id=model, seed=4))
    refused = call(server, "downtime_drivers", run_id=plain["run_id"])
    assert refused.is_error and "attribution" in refused.content[0].text

    run = ok(call(server, "simulate", model_id=model, seed=4, attribution=True))
    assert run["summary"] == plain["summary"]            # attribution changes no result
    data = ok(call(server, "downtime_drivers", run_id=run["run_id"], top=1, detail="full"))
    from raptor.api.insight import drivers
    from raptor.mcp import context
    api = drivers.read(context.workspace(), run["run_id"])
    assert data["system"] == api["system"] and data["causes"] == api["causes"]
    assert len(data["elements"]) == 1 and data["caption"] == drivers.caption(api)

    # the default is the summary: mean, sem and n, six figures, same numbers
    brief = ok(call(server, "downtime_drivers", run_id=run["run_id"], top=1))
    assert brief["elements"][0]["dtci"] == drivers.compact(data["elements"][0]["dtci"])
    assert set(brief["elements"][0]["dtci"]) == {"mean", "sem", "n"}
    assert brief["elements"][0]["dtci"]["mean"] == pytest.approx(
        data["elements"][0]["dtci"]["mean"], rel=1e-5)
    assert len(brief.get("sequences") or []) <= 1
    assert brief["caption"] == data["caption"]
    with pytest.raises(Exception, match="summary"):       # refused by the input schema
        call(server, "downtime_drivers", run_id=run["run_id"], detail="all")

    advised = ok(call(server, "advise", model_id=model, run_id=run["run_id"], min_severity="info",
                      limit=200, targets=[{"metric": "system.ao", "op": ">=", "value": 0.2}]))
    rules = {f["rule"] for f in advised["findings"]}
    assert {"R-DRV-001", "R-REQ-001", "M-STR-002"} <= rules


def test_rules_listing(server):
    rules = ok(call(server, "list_advisor_rules"))["rules"]
    assert {"model", "run"} == {r["phase"] for r in rules}
    assert all(r["id"] and r["title"] for r in rules)


def test_annual_availability_matches_the_api(server, model):
    from raptor.api.insight import drivers
    from raptor.mcp import context
    run = ok(call(server, "simulate", model_id=model, seed=4, attribution=True))
    data = ok(call(server, "annual_availability", run_id=run["run_id"], year_length=500.0,
                   below=0.5))
    api = drivers.periods(context.workspace(), run["run_id"], 500.0, below=0.5)
    assert data == api
    assert data["pooled"]["n"] == 30 * 6 and "p_below" in data["pooled"]


def test_run_story_returns_the_same_numbers_as_the_api(server, model):
    from raptor.api.insight.story import from_run
    from raptor.mcp import context
    run = ok(call(server, "simulate", model_id=model, seed=4, attribution=True))
    data = ok(call(server, "run_story", run_id=run["run_id"]))
    api = from_run(context.workspace(), run["run_id"]).to_dict()
    assert data["headline"] == api["headline"]
    assert data["drivers"] == api["drivers"]
    assert data["numbers"] == api["numbers"]
    assert data["provenance"]["run_id"] == run["run_id"]


def test_run_story_matches_the_api_and_needs_no_attribution(server, model):
    from raptor.api.insight.story import from_run
    from raptor.mcp import context
    plain = ok(call(server, "simulate", model_id=model, seed=4))
    data = ok(call(server, "run_story", run_id=plain["run_id"]))
    api = from_run(context.workspace(), plain["run_id"])
    assert data["headline"]["field"] == "availability"
    assert data["headline"]["value"] == pytest.approx(api.headline.value)
    assert data["dots"] == api.dots
    assert data["provenance"]["runs"] == api.provenance["runs"]
    with_attr = ok(call(server, "simulate", model_id=model, seed=4, attribution=True))
    story = ok(call(server, "run_story", run_id=with_attr["run_id"]))
    assert story["drivers_available"] is True and story["drivers"]


def test_run_chart_matches_the_api_and_renders_svg(server, model):
    from raptor.api.insight import charts
    from raptor.api.run import run_dir
    from raptor.api.run_tables import read_per_run
    from raptor.mcp import context

    run = ok(call(server, "simulate", model_id=model, seed=5, attribution=True))
    result = call(server, "run_chart", run_id=run["run_id"], chart="downtime-pareto")
    data = ok(result)
    assert "svg" not in data            # the figure only on request
    text = " ".join(c.text for c in result.content)
    top = data["series"][0]
    assert f"{top['name']}:" in text    # the numbers are in the text too
    data = ok(call(server, "run_chart", run_id=run["run_id"],
                   chart="downtime-pareto", render_svg=True))
    ws = context.workspace()
    per_run = read_per_run(run_dir(ws, run["run_id"]), run["run_id"]) or []
    from raptor.api.insight import drivers
    expected = charts.chart_named(
        "downtime-pareto", per_run=per_run,
        attribution=drivers.read(ws, run["run_id"]))
    assert data["series"] == expected.to_dict()["series"]
    assert data["svg"].startswith("<svg")
    plain = ok(call(server, "run_chart", run_id=run["run_id"],
                    chart="trial-outcome", render_svg=False))
    assert "svg" not in plain and plain["kind"] == "dot_plot"
    a3 = ok(call(server, "run_chart", run_id=run["run_id"], chart="downtime-pareto",
                 page="a3", min_share=0.5, render_svg=True))
    assert "width='420mm'" in a3["svg"]
    assert a3["provenance"].get("folded_below", 0.5) == 0.5
    bad = call(server, "run_chart", run_id=run["run_id"], chart="downtime-pareto",
               page="letter")
    assert bad.is_error


def test_run_chart_draws_a_chart_over_time(server, model):
    run = ok(call(server, "simulate", model_id=model, seed=5, availability_plot=True))
    data = ok(call(server, "run_chart", run_id=run["run_id"],
                   chart="availability-through-run", run=2, y_floor=0.5,
                   render_svg=True))
    assert data["kind"] == "timeline" and data["title"] == "Availability through run 2"
    assert data["provenance"]["y_range"] == [0.5, 1.0]
    assert data["svg"].startswith("<svg")
    missing = call(server, "run_chart", run_id=run["run_id"], chart="capacity-band")
    assert missing.is_error
    assert "capacity plot" in " ".join(c.text for c in missing.content)


def test_ignore_finding_hides_it_from_advise_and_restores(server, model):
    from raptor.mcp import context
    first = ok(call(server, "advise", model_id=model, min_severity="info", limit=200))
    hit = next(f for f in first["findings"] if f["rule"] == "M-STR-002")
    target = hit["targets"][0]["path"].split(".", 1)[0]
    data = ok(call(server, "ignore_finding", model_id=model, rule="M-STR-002",
                   target=target, reason="cold standby by design"))
    (entry,) = data["ignored"]
    assert data["changed"] and {k: entry[k] for k in ("rule", "target", "reason")} == {
        "rule": "M-STR-002", "target": target, "reason": "cold standby by design"}
    # by name and rule title, as the desktop app lists it
    assert entry["subject"].startswith("Block ") and entry["title"]
    after = ok(call(server, "advise", model_id=model, min_severity="info", limit=200))
    assert "M-STR-002" not in {f["rule"] for f in after["findings"]}
    assert after["ignored"] == data["ignored"]
    # the file keeps only what was decided; titles and names are worked out
    assert context.workspace().get(model).rbd.advisor["ignored"] == [
        {k: entry[k] for k in ("rule", "target", "reason")}]
    back = ok(call(server, "ignore_finding", model_id=model, rule="M-STR-002",
                   target=target, restore=True))
    assert back == {"model_id": model, "ignored": [], "changed": True}
    again = ok(call(server, "ignore_finding", model_id=model, rule="M-STR-002",
                    target=target, restore=True))
    assert again["changed"] is False


@pytest.mark.parametrize("args", [
    {"rule": "NOT-A-RULE"},
    {"rule": "M-STR-002", "reason": "x" * 501},
    {"rule": "M-STR-002", "target": "b" * 201},
])
def test_ignore_finding_refuses_bad_input(server, model, args):
    assert call(server, "ignore_finding", model_id=model, **args).is_error


def test_ignore_finding_is_refused_read_only(server, model):
    server.mcp._raptor_args.read_only = True
    try:
        assert call(server, "ignore_finding", model_id=model, rule="M-STR-002").is_error
    finally:
        server.mcp._raptor_args.read_only = False


def test_a_missing_option_names_the_switch_and_importance_draws(server, model):
    plain = ok(call(server, "simulate", model_id=model, num_runs=4, seed=1))
    refused = call(server, "downtime_drivers", run_id=plain["run_id"])
    assert refused.is_error and "simulate(attribution=true)" in refused.content[0].text
    quadrant = call(server, "run_chart", run_id=plain["run_id"], chart="importance-quadrant")
    assert quadrant.is_error and 'simulate(importance="both")' in quadrant.content[0].text
    run = ok(call(server, "simulate", model_id=model, num_runs=4, seed=1, importance="both"))
    data = ok(call(server, "run_chart", run_id=run["run_id"], chart="importance-quadrant"))
    assert data["kind"] == "quadrant" and data["title"] == "Importance on availability"


def test_a_hierarchy_chart_says_attribution_is_needed(server, model):
    run = ok(call(server, "simulate", model_id=model, seed=5))
    result = call(server, "run_chart", run_id=run["run_id"],
                  chart="hierarchy-treemap")
    text = " ".join(c.text for c in result.content)
    assert result.is_error
    assert "hierarchy roll-up" in text and "attribution" in text


def test_compare_to_is_only_for_the_delta_chart(server, model):
    run = ok(call(server, "simulate", model_id=model, seed=5, attribution=True))
    result = call(server, "run_chart", run_id=run["run_id"],
                  chart="downtime-pareto", compare_to=run["run_id"])
    assert result.is_error
    assert "only used by hierarchy-delta" in " ".join(
        c.text for c in result.content)


def test_result_targets_round_trip_through_configure_system(server, model):
    from raptor.mcp import context
    done = ok(call(server, "configure_system", model_id=model,
                   availability_target=0.995, capacity_target=0.98))
    assert {"availability_target", "capacity_target"} <= set(done["applied"])
    assert context.workspace().get(model).rbd.targets == {
        "availability": 0.995, "capacity": 0.98}
    ok(call(server, "configure_system", model_id=model, capacity_target=0))
    assert context.workspace().get(model).rbd.targets == {"availability": 0.995}
    # a percentage is refused before anything is written
    bad = call(server, "configure_system", model_id=model, num_runs=7,
               availability_target=99.5)
    assert bad.is_error and "fraction" in bad.content[0].text
    assert context.workspace().get(model).rbd.targets == {"availability": 0.995}


def test_currency_is_set_through_configure_system_and_used_by_run_chart(server, model):
    from raptor.api.run import model_hash
    from raptor.mcp import context
    run = ok(call(server, "simulate", model_id=model, seed=5))
    before = model_hash(context.workspace().get(model).rbd)
    done = ok(call(server, "configure_system", model_id=model, currency="€"))
    assert done["previous"]["currency"] == "$"
    assert context.workspace().get(model).rbd.currency == "€"
    # a label, not an input: the run is not made stale
    assert model_hash(context.workspace().get(model).rbd) == before
    chart = ok(call(server, "run_chart", run_id=run["run_id"], chart="trial-outcome"))
    assert chart["provenance"]["currency"] == "€"
    ok(call(server, "configure_system", model_id=model, currency=""))
    assert context.workspace().get(model).rbd.currency == "$"


def test_run_chart_and_story_use_the_saved_target(server, model):
    from raptor.api.run import model_hash
    from raptor.mcp import context
    run = ok(call(server, "simulate", model_id=model, seed=5))
    before = model_hash(context.workspace().get(model).rbd)
    ok(call(server, "configure_system", model_id=model, availability_target=0.9))
    # a target is a reporting setting: the run is not made stale by it
    assert model_hash(context.workspace().get(model).rbd) == before
    chart = ok(call(server, "run_chart", run_id=run["run_id"], chart="trial-outcome"))
    assert {"kind": "target", "value": 0.9} in [
        {"kind": m.get("kind"), "value": m.get("value")} for m in chart["marks"]]
    explicit = ok(call(server, "run_chart", run_id=run["run_id"],
                       chart="trial-outcome", target=0.5))
    assert 0.5 in [m.get("value") for m in explicit["marks"] if m.get("kind") == "target"]
    story = ok(call(server, "run_story", run_id=run["run_id"]))
    assert story["headline"]["target"] == pytest.approx(0.9)
    assert story["headline"]["met"] is not None
    # S5: the exported report's Story follows the same rule (it ignored
    # the saved target), as does the one shared helper
    from raptor.api.insight import report_section
    from raptor.api.run_tables import resolve_targets
    ws = context.workspace()
    section = report_section.from_run(ws, run["run_id"])
    assert section.story["headline"]["target"] == pytest.approx(0.9)
    assert resolve_targets(ws, run["run_id"]) == (0.9, None)
    assert resolve_targets(ws, run["run_id"], 0.5, 0.7) == (0.5, 0.7)
    # S6: a baseline run is named by its model, the id in brackets
    from raptor.api.run_tables import run_label
    assert run_label(ws, run["run_id"]) == f"m ({run['run_id']})"


def test_run_chart_takes_the_charts_tabs_fold_presets(server, model):
    run = ok(call(server, "simulate", model_id=model, seed=5, attribution=True))
    from raptor.api.insight import charts, drivers
    from raptor.mcp import context
    plain = ok(call(server, "run_chart", run_id=run["run_id"], chart="downtime-pareto"))
    tail = ok(call(server, "run_chart", run_id=run["run_id"],
                   chart="downtime-pareto", fold="tail:0.5"))
    # the tool folds exactly as the Charts tab's preset does
    spec = charts.chart_named("downtime-pareto", attribution=drivers.read(
        context.workspace(), run["run_id"]))
    assert tail["series"] == charts.fold_small(
        spec, **charts.parse_fold("tail:0.5")).to_dict()["series"]
    assert plain["series"] == spec.to_dict()["series"]
    for args in ({"fold": "top:0"}, {"fold": "top:2", "min_share": 0.1},
                 {"by_hierarchy": False}):
        bad = call(server, "run_chart", run_id=run["run_id"],
                   chart="downtime-pareto", **args)
        assert bad.is_error, args


def test_the_command_line_chart_options_match_the_tool(server, model):
    """`raptor explain`'s chart builder takes the same fold presets, Sankey
    switches and saved target as `run_chart`."""
    from raptor.cli.cmd_advise import _chart_for
    from raptor.cli.common import CliError
    from raptor.cli.main import build_parser
    from raptor.mcp import context
    args = build_parser().parse_args(["explain", "m.rbds", "--chart", "capacity-sankey",
                                      "--chart-fold", "top:10", "--sankey", "cause",
                                      "--no-delivered"])
    assert (args.chart_fold, args.sankey, args.no_delivered) == ("top:10", "cause", True)
    run = ok(call(server, "simulate", model_id=model, seed=5, attribution=True))
    ws = context.workspace()
    from raptor.api.insight import drivers
    attribution = drivers.read(ws, run["run_id"])
    cli = _chart_for(ws, run["run_id"], "downtime-pareto", attribution, fold="tail:0.5")
    tool = ok(call(server, "run_chart", run_id=run["run_id"],
                   chart="downtime-pareto", fold="tail:0.5"))
    assert cli.to_dict()["series"] == tool["series"]
    with pytest.raises(CliError):
        _chart_for(ws, run["run_id"], "downtime-pareto", attribution, fold="top:0")
    ok(call(server, "configure_system", model_id=model, availability_target=0.8))
    outcome = _chart_for(ws, run["run_id"], "trial-outcome", attribution)
    assert 0.8 in [m.get("value") for m in outcome.marks if m.get("kind") == "target"]


def test_advise_counts_describe_what_it_returns(server, model):
    """User testing: `counts` said {info: 1} over an empty list with
    truncated false. Counts now describe the returned set, and what
    `min_severity` hid is named in `suppressed`."""
    everything = ok(call(server, "advise", model_id=model,
                         min_severity="info", limit=200))
    errors = ok(call(server, "advise", model_id=model, min_severity="error",
                     limit=200))
    assert sum(errors["counts"].values()) == len(errors["findings"])
    hidden = {level: n for level, n in everything["counts"].items()
              if level != "error" and n}
    assert hidden and errors["suppressed"] == hidden
    text = " ".join(c.text for c in call(server, "advise", model_id=model,
                                         min_severity="error").content)
    assert "below min_severity and not shown" in text
    assert everything["suppressed"] == {}


def test_validate_model_lists_ignored_warnings_apart(server):
    """#776: a warning the model ignores is not one of `warnings`."""
    spec = {"blocks": [{"name": "Battery", "fail_dist": "Fixed", "fail_params": [3, 0, 0],
                        "repair_dist": "Fixed", "repair_params": [48, 0, 0]}],
            "nodes": [{"name": "Start", "type": 1}, {"name": "End", "type": 3}],
            "links": [{"from": "Start", "to": "Battery"}, {"from": "Battery", "to": "End"}]}
    mid = ok(call(server, "build_model", name="battery", spec=spec))["model_id"]
    before = ok(call(server, "validate_model", model_id=mid))
    assert len(before["warnings"]) == 1 and before["ignored"] == []
    ok(call(server, "ignore_finding", model_id=mid, rule="M-VAL-000", target="block:1",
            reason="autonomy"))
    after = ok(call(server, "validate_model", model_id=mid))
    assert after["warnings"] == [] and after["ignored"] == before["warnings"]
    assert after["runnable"] is True
