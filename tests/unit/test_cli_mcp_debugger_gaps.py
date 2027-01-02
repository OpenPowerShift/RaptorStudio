"""Cost lines as metrics and `explain --set` (#675), the `pool` spelling
(#264), and the debugger's expression errors (#638)."""
from __future__ import annotations

import json
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

from raptor.api import build, cost_lines
from raptor.api.analyse import compare, sweep
from raptor.api.run import run
from raptor.api.workspace import Workspace
from raptor.cli import exitcodes as X
from raptor.cli.main import main
from raptor.core.debug.expr import (ExpressionError, compile_expression,
                                    expression_errors)
from raptor.core.debug.model_index import ModelIndex
from raptor.core.fileio.rbd import load_rbd
from raptor.core.fileio.rbds import save_rbds

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "tools"))
from gen_mcp_output_schemas import OPT_SPEC  # noqa: E402

COST_SPEC = {
    **OPT_SPEC,
    "spare_pools": [{**OPT_SPEC["spare_pools"][0], "spare_cost": 40.0}],
    "resources": [{"name": "Crew", "num_in": 1, "spare_cost": 7.0,
                   "fixed_per_use": 11.0, "per_time_unit": 3.0}],
    "experiment": {**OPT_SPEC["experiment"], "analyses": ["cost"]},
}


@pytest.fixture(autouse=True)
def _no_user_settings(monkeypatch, tmp_path):
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "xdg"))
    for name in ("RAPTOR_CONFIG", "RAPTOR_SEED", "RAPTOR_WORKSPACE"):
        monkeypatch.delenv(name, raising=False)


def _save(spec, path):
    save_rbds(build.build_from_spec(spec), str(path))
    return str(path)


@pytest.fixture
def model(tmp_path):
    return _save(COST_SPEC, tmp_path / "opt.rbds")


@pytest.fixture
def opened(tmp_path):
    ws = Workspace(tmp_path / "ws")
    rbd = build.build_from_spec(COST_SPEC)
    return ws, ws.register_model(rbd, name="opt", source="test")["model_id"]


def _cli(capsys, *argv):
    code = main(list(argv))
    got = capsys.readouterr()
    return code, got.out, got.err


# ---- cost lines --------------------------------------------------------------

def test_cost_lines_add_up_to_the_grand_total(opened):
    ws, mid = opened
    result = run(ws, mid, num_runs=5, confirm_long_run=True)
    lines = cost_lines.read(ws, result.run_id)
    total = next(m for m in result.metrics if m.name == "Grand_Total")
    assert {(l["kind"], l["name"]) for l in lines} == {
        ("resource", "Crew"), ("spare_pool", "Seals"), ("block", "Pump")}
    assert all(l["mean"] > 0 for l in lines)
    assert sum(l["mean"] for l in lines) == pytest.approx(total.mean)


def test_cost_line_statistics_match_the_runs():
    got = cost_lines.Collector()
    for value in (2.0, 4.0, 9.0):
        row = SimpleNamespace(name="Crane", total=value)
        got.add(SimpleNamespace(resources={"Crane": row}))
    got.add(None)
    stat = next(iter(got._stats.values())).to_dict()
    assert (stat["min"], stat["mean"], stat["max"]) == (2.0, 5.0, 9.0)
    assert stat["stdev"] == pytest.approx(13 ** 0.5)
    assert stat["sem"] == pytest.approx((13 / 3) ** 0.5)


def test_run_metrics_takes_a_cost_line_in_any_case(model, capsys):
    code, out, _err = _cli(capsys, "run", model, "-n", "3", "-f", "json",
                           "--metrics", "Grand_Total,cost:crew")
    assert code == X.OK
    assert json.loads(out)["summary"]["Cost:Crew"]["mean"] > 0
    code, out, _err = _cli(capsys, "run", model, "-n", "3", "--metrics",
                           "Cost:resource:Crew")
    assert code == X.OK
    assert "Cost:resource:Crew" in out
    assert "Availability" not in out


@pytest.mark.parametrize(("argv", "says"), [
    (["--metrics", "Cost:Crow"], "did you mean Crew?"),
    (["--metrics", "Cost:Zzz"], "this run has Crew, Seals, Pump"),
    (["--metrics", "Cost:Crew", "--analysis", "none"], "cost analysis was off"),
    (["--metrics", "Cost:Crew", "-f", "ndjson"], "no figure for each trial"),
])
def test_a_cost_line_that_is_not_there_says_why(model, capsys, argv, says):
    code, _out, err = _cli(capsys, "run", model, "-n", "2", *argv)
    assert code == X.USAGE
    assert says in err


def test_a_name_that_two_kinds_share_needs_the_kind(capsys, tmp_path):
    spec = {**COST_SPEC, "blocks": [{**COST_SPEC["blocks"][0], "name": "Crew"}],
            "links": [{"from": "Start", "to": "Crew"},
                      {"from": "Crew", "to": "End"}]}
    path = _save(spec, tmp_path / "twins.rbds")
    code, _out, err = _cli(capsys, "run", path, "-n", "2", "--metrics",
                           "Cost:Crew")
    assert code == X.USAGE
    assert "Cost:resource:Crew or Cost:block:Crew" in err


def test_sweep_and_compare_take_a_cost_line(model, capsys):
    code, out, _err = _cli(
        capsys, "sweep", model, "-n", "2", "--metric", "Cost:Crew", "-f",
        "json", "--vary", "resource:Crew.fixed_per_use=10,1000")
    assert code == X.OK
    low, high = (r["metrics"]["Cost:Crew"] for r in json.loads(out)["rows"])
    assert high > low
    code, out, _err = _cli(capsys, "compare", model, model, "-n", "2",
                           "--metric", "Cost:Seals", "-f", "csv")
    assert code == X.OK
    assert "Cost:Seals" in out


def test_the_api_compares_and_sweeps_a_cost_line(opened):
    ws, mid = opened
    dear = build.build_from_spec({**COST_SPEC, "resources": [
        {**COST_SPEC["resources"][0], "fixed_per_use": 1e6}]})
    other = ws.register_model(dear, name="dear", source="test")["model_id"]
    got = compare(ws, [mid, other], num_runs=5, metrics=["Cost:Crew"])
    cheap, costly = got["metrics"]["Cost:Crew"]
    assert cheap < costly
    assert got["best"]["Cost:Crew"] == "opt", "a lower cost is better"

    swept = sweep(ws, mid, "Pump", "rep_fixed_cost", [1.0, 500.0], num_runs=2,
                  metrics=["Cost:Pump", "Cost:Nobody"])
    assert swept["rows"][0]["Cost:Pump"] < swept["rows"][1]["Cost:Pump"]
    assert any("Nobody" in w for w in swept["warnings"])


# ---- explain --set -----------------------------------------------------------

def test_explain_set_changes_the_run_and_not_the_file(model, capsys, tmp_path):
    before = Path(model).read_bytes()
    code, plain, _err = _cli(capsys, "explain", model, "-n", "3", "-f", "json")
    assert code == X.OK
    changed = tmp_path / "changed.rbds"
    argv = ["explain", model, "-n", "3", "-f", "json", "--set",
            "block:Pump.repair_params=50", "--save-model", str(changed)]
    code, out, _err = _cli(capsys, *argv)
    assert code == X.OK
    assert out != plain
    assert changed.is_file()
    assert Path(model).read_bytes() == before


def test_explain_set_refuses_a_field_that_is_not_there(model, capsys):
    code, _out, err = _cli(capsys, "explain", model, "-n", "2", "--set",
                           "block:Pump.no_such_field=1")
    assert code == X.USAGE
    assert "no_such_field" in err


# ---- one name for a spare pool -----------------------------------------------

def test_configure_sparing_takes_pool_for_spare_pool(opened, monkeypatch):
    pytest.importorskip("mcp")
    from raptor.mcp import context, tools_model
    ws, mid = opened
    monkeypatch.setattr(context, "workspace", lambda: ws)
    monkeypatch.setattr(context, "require_write", lambda: None)

    def pool_of():
        rows = ws.get(mid).rbd.sections["BLOCK_DATA"].rows
        return next(r["SparePoolName"] for r in rows if r["blockName"] == "Pump")

    build.add_spare_pool(ws, mid, "Other", stock=1)
    got = tools_model.configure_sparing(mid, "Pump", mode="pool", pool="Other")
    assert not got.is_error
    assert pool_of() == "Other"
    got = tools_model.configure_sparing(mid, "Pump", mode="pool",
                                        spare_pool="Seals", pool="Other")
    assert got.is_error
    assert "two names for one setting" in str(got.content)
    assert pool_of() == "Other"


def test_a_spec_block_takes_pool_for_spare_pool():
    block = dict(OPT_SPEC["blocks"][0])
    block["pool"] = block.pop("spare_pool")
    rbd = build.build_from_spec({**OPT_SPEC, "blocks": [block]})
    names = [r["SparePoolName"] for r in rbd.sections["BLOCK_DATA"].rows
             if r["blockName"] == "Pump"]
    assert names == ["Seals"]


# ---- debugger expressions ----------------------------------------------------

@pytest.fixture(scope="module")
def index():
    return ModelIndex.from_rbd(load_rbd("tests/golden/TwoBlockRedundancy/input.rbd"))


@pytest.mark.parametrize(("source", "suggests"), [
    ("tiem > 5", "time"),
    ("blok(4).state == Running", "block"),
    ("block(4).state == Runing", "Running"),
    ("block(4).stat == Running", "state"),
    ("system.colr == Red", "color"),
    ("system.color == Gren", "Green"),
])
def test_a_misspelt_word_gets_the_nearest_one(index, source, suggests):
    with pytest.raises(ExpressionError) as exc:
        compile_expression(source, index)
    assert f'did you mean "{suggests}"?' in exc.value.message


def test_a_misspelt_element_gets_the_nearest_name(index):
    name = index.resolve_name(next(iter(index.elements)).kind.BLOCK, 4).name
    with pytest.raises(ExpressionError) as exc:
        compile_expression(f'block("{name}x").state == Running', index)
    assert f'did you mean "{name}"?' in exc.value.message


def test_a_word_like_nothing_gets_no_suggestion(index):
    with pytest.raises(ExpressionError) as exc:
        compile_expression("qqq > 5", index)
    assert "did you mean" not in exc.value.message


@pytest.mark.parametrize(("source", "marked"), [
    ("tiem > runz", ["tiem", "runz"]),
    ('tiem + 1 > block("Nope").state', ["tiem", '"Nope"']),
    ('changed_any([block("No1"), block("No2")])', ['"No1"', '"No2"']),
    ("tiem > 1 and runz > 2", ["tiem", "runz"]),
    # the state's kind is not known, so "Runing" is not an error of its own
    ('block("Nope").state == Runing', ['"Nope"']),
    ('entered(block("Nope"), Runing)', ['"Nope"']),
    ("block(4).state == Runing", ["Runing"]),
])
def test_every_error_in_a_condition_is_marked(index, source, marked):
    found = expression_errors(source, index)
    assert [source[e.pos:e.end] for e in found] == marked


@pytest.mark.parametrize("source", [
    "capacity.lost > 150%", "150% < capacity.flow", "capacity.lost > -5%"])
def test_an_impossible_percentage_is_refused(index, source):
    with pytest.raises(ExpressionError) as exc:
        compile_expression(source, index, capacity_analysis=True)
    assert "%" in exc.value.message


@pytest.mark.parametrize("source", [
    "capacity.lost > 0%", "capacity.flow == 100%",
    # the capacity can be more than the flow generated
    "capacity.capacity > 150%"])
def test_a_possible_percentage_is_kept(index, source):
    compile_expression(source, index, capacity_analysis=True)
