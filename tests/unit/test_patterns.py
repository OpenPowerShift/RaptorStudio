"""Patterns (#759): fault isolation and common cause, built from ordinary blocks."""
from __future__ import annotations

import copy
import json
import math
from pathlib import Path

import pytest

from raptor.api import patterns as P
from raptor.api.patterns.answers import more_members
from raptor.api.patterns.commands import mean_from_rate
from raptor.core.edit.new_model import build_new_model
from raptor.core.fileio.rbd import load_rbd
from raptor.core.fileio.rbds import load_rbds, save_rbds

FAULT, CAUSE = "fault_isolation", "common_cause"
ROOT = Path(__file__).resolve().parents[2]


def _answers(kind, count=None, **answers):
    a = P.new_answers(kind, count)
    a.span = "87600"
    for name, value in answers.items():
        setattr(a, name, value)
    return a


def _place(kind, count=None, **answers):
    return P.plan(build_new_model(), _answers(kind, count, **answers))


def _rows(rbd, section):
    return {int(float(r["ID"])): r for r in rbd.sections[section].rows}


def _block(rbd, name):
    return next(r for r in rbd.sections["BLOCK_DATA"].rows if r["blockName"] == name)


def _errors(rbd):
    from raptor.api.validate import issues
    return [str(i) for i in issues(rbd) if i.severity == "error"]


# --- what is placed ---------------------------------------------------------

@pytest.mark.parametrize("own", [True, False])
@pytest.mark.parametrize("kind", [FAULT, CAUSE])
def test_a_placed_pattern_is_a_valid_model_of_ordinary_elements(kind, own):
    before = build_new_model()
    p = P.plan(before, _answers(kind, own_hierarchy=own))
    assert _errors(p.model) == [] and p.connected
    assert set(p.model.sections) == set(before.sections)
    assert p.anchor.startswith("block" if kind == CAUSE and not own else "hier")
    assert before.patterns == {} or not before.patterns     # the model is a copy


def test_each_isolation_block_depends_on_its_own_section():
    rbd = _place(FAULT, 3).model
    for n in (1, 2, 3):
        iso = _block(rbd, f"Isolate_Section_{n}")
        assert iso["DepType"] == "RBDBlock"
        assert iso["DepNum"] == _block(rbd, f"Section_{n}")["ID"]


def test_one_failure_isolates_by_itself():
    """Only the section is made to fail; the line stops with it."""
    from raptor.core.engine.fev import FevSession
    session = FevSession(_place(FAULT, 3).model)
    section = session.block_by_name("Section_2")
    session.click_block(section.id)
    down = {b.name for b in session.blocks if b.op_status.value == "Repairing"}
    assert down == {"Section_2", "Isolate_Section_2"}
    assert session.system_color.name == "RED"


def test_200_blocks():
    a = _answers(FAULT, 200, upstream="400")
    for m in a.members:
        m.flow = "2"
    p = P.plan(build_new_model(), a)
    assert _errors(p.model) == [] and p.figures.full == 400


# --- figures -----------------------------------------------------------------

@pytest.mark.slow
@pytest.mark.parametrize("kind, answers", [
    (FAULT, {}), (FAULT, {"second_feed": True}), (CAUSE, {}),
    (CAUSE, {"cause": "beta", "beta": "10"})])
def test_the_hand_figure_and_the_simulation_agree(kind, answers):
    q = P.simulate(_place(kind, **answers), runs=400)
    assert q.hand_agrees(), (q.lost, q.with_ci, q.hand)


def test_common_cause_agrees_with_the_exact_solver():
    from raptor.api.analytical import analyse_rbd
    p = _place(CAUSE, between="20000", restore="100", restore_sd="0")
    availability = analyse_rbd(p.model, mode="availability")["availability"]
    unit = 5000 / 5048
    by_hand = (1 - (1 - unit) ** 2) * 20000 / 20100
    assert availability == pytest.approx(by_hand, rel=1e-6)
    assert p.figures.hand == pytest.approx(100 * (1 - by_hand), rel=1e-6)


# --- the beta factor ------------------------------------------------------------

def _beta(*lives, beta="10", **more):
    a = _answers(CAUSE, len(lives), cause="beta", beta=beta, **more)
    for m, life in zip(a.members, lives):
        m.life = life if isinstance(life, P.Law) else P.Law(4, [str(life)])
    return a


def test_beta_splits_alike_exponential_units():
    f = P.solve(_beta(5000, 5000))
    assert f.between == pytest.approx(5000 / 0.1) and f.split and not f.notes
    rbd = P.plan(build_new_model(), _beta(5000, 5000)).model
    assert float(_block(rbd, "Unit_1")["FParam1"]) == pytest.approx(5000 / 0.9)


def test_beta_uses_the_geometric_mean_for_unlike_units():
    f = P.solve(_beta(5000, 10000))
    rate = 0.1 * math.sqrt(1 / 5000 / 10000)
    assert f.between == pytest.approx(1 / rate)
    assert any("geometric mean" in n for n in f.notes)
    rbd = P.plan(build_new_model(), _beta(5000, 10000)).model
    assert float(_block(rbd, "Unit_2")["FParam1"]) == pytest.approx(
        1 / (1 / 10000 - rate), rel=1e-5)


def test_beta_leaves_other_laws_alone_and_says_so():
    a = _beta(5000, P.Law(15, ["2", "5642"]))
    p = P.plan(build_new_model(), a)
    assert not p.figures.split and any("not exponential" in n for n in p.notes)
    assert float(_block(p.model, "Unit_1")["FParam1"]) == 5000


@pytest.mark.parametrize("answers, why", [
    (_beta(1000, 20000), "too different"),
    (_beta(5000, P.Law(19, ["5000"])), "every unit needs a life"),
    (_beta(5000, 5000, beta="100"), "between 0 and 100"),
    (_beta(5000, 5000, beta="0"), "between 0 and 100")])
def test_beta_is_refused_with_the_reason(answers, why):
    with pytest.raises(P.PatternError, match=why):
        P.solve(answers)


def test_beta_and_maintenance():
    a = _beta(5000, P.Law(15, ["2", "5642"]))
    a.members[1].pm, a.members[1].pm_every, a.members[1].pm_time = True, "1000", P.time_law("8", "0")
    with pytest.raises(P.PatternError, match="planned maintenance"):
        P.solve(a)
    a.members[1].life = P.Law(4, ["5000"])
    assert P.solve(a).split


def test_taking_the_beta_factor_away_gives_the_units_their_lives_back():
    p = P.plan(build_new_model(), _beta(5000, 10000))
    a = P.read_pattern(p.model, p.anchor)
    assert [m.life.params[0] for m in a.members] == ["5000", "10000"]
    a.cause = "event"
    q = P.plan(p.model, a, anchor=p.anchor)
    assert float(_block(q.model, "Unit_1")["FParam1"]) == 5000


# --- rates -------------------------------------------------------------------------

def test_rates_stay_linked_for_failure_and_repair():
    from raptor.api.rates import propagate_rates
    rbd = build_new_model()
    rbd.rates = [{"name": "Fail", "value": 0.0002}, {"name": "Fix", "value": 0.02}]
    a = _answers(CAUSE)
    for m in a.members:
        m.life = P.Law(4, [mean_from_rate("@Fail")])
        m.repair = P.time_law(mean_from_rate("@Fix"), "0")
    p = P.plan(rbd, a)
    unit = _block(p.model, "Unit_1")
    assert float(unit["FParam1"]) == pytest.approx(5000)
    assert float(unit["RParam1"]) == pytest.approx(50)
    p.model.rates[1]["value"] = 0.04
    propagate_rates(p.model)
    assert float(_block(p.model, "Unit_1")["RParam1"]) == pytest.approx(25)
    again = P.read_pattern(p.model, p.anchor)
    assert mean_from_rate(again.members[0].repair.params[0]) == "@Fix"


# --- changing a pattern --------------------------------------------------------------

def test_edit_changes_values_and_keeps_the_rest():
    p = _place(FAULT)
    a = P.read_pattern(p.model, p.anchor)
    a.isolate = "6"
    q = P.plan(p.model, a, anchor=p.anchor)
    assert float(_block(q.model, "Isolate_Section_1")["RParam1"]) == 6
    assert len(_rows(q.model, "BLOCK_DATA")) == len(_rows(p.model, "BLOCK_DATA"))
    assert P.read_pattern(q.model, q.anchor).isolate == "6"


def test_a_hand_edit_is_named():
    p = _place(FAULT)
    assert P.hand_edits(p.model, p.anchor) == []
    _block(p.model, "Isolate_Section_2")["RParam1"] = "9.000000"
    assert any("Isolate_Section_2" in e for e in P.hand_edits(p.model, p.anchor))


@pytest.mark.parametrize("kind", [FAULT, CAUSE])
def test_longer_then_shorter(kind):
    p = _place(kind, 3)
    a = P.read_pattern(p.model, p.anchor)
    more_members(a, 6)
    longer = P.plan(p.model, a, anchor=p.anchor)
    assert _errors(longer.model) == []
    assert len(longer.model.patterns[p.anchor]["members"]) == 6
    a = P.read_pattern(longer.model, p.anchor)
    more_members(a, 3)
    shorter = P.plan(longer.model, a, anchor=p.anchor)
    assert _errors(shorter.model) == []
    for section in ("BLOCK_DATA", "NODE_DATA", "LINK_DATA"):
        assert len(_rows(shorter.model, section)) == len(_rows(p.model, section)), section


def _bare_feeder():
    """The User Guide's feeder without its Switching blocks."""
    rbd = load_rbds(str(ROOT / "new_docs" / "models" / "FeederRadial.rbds"))
    oval = next(int(r["ID"]) for r in rbd.sections["HIERARCHY_DATA"].rows
                if r["hierarchyName"] == "Switching")
    rbd.sections["HIERARCHY_DATA"].rows[:] = [
        r for r in rbd.sections["HIERARCHY_DATA"].rows if int(r["ID"]) != oval]
    for section, parent in (("BLOCK_DATA", "ParentId"), ("NODE_DATA", "parent"),
                            ("LINK_DATA", "pID")):
        rbd.sections[section].rows[:] = [
            r for r in rbd.sections[section].rows if int(r[parent]) != oval]
    links = rbd.sections["LINK_DATA"].rows
    into = next(r for r in links if r["ToType"].startswith("Hier"))
    out = next(r for r in links if r["FromType"].startswith("Hier"))
    into["ToType"], into["ToID"] = out["ToType"], out["ToID"]
    links.remove(out)
    return rbd, [int(_block(rbd, f"Cable_{n}")["ID"]) for n in range(1, 7)]


@pytest.mark.slow
@pytest.mark.parametrize("ring, lost_flow_model", [(False, 21581.4), (True, 21596.1)])
def test_it_reproduces_the_user_guide_feeders(ring, lost_flow_model):
    """FeederRadial and FeederRing: the same mean flow and availability."""
    from raptor.api.results import capacity_values
    from raptor.core.engine.runner import run_simulation_with_reports
    rbd, cables = _bare_feeder()
    a = P.read_selection(rbd, FAULT, cables)
    a.isolate, a.isolate_sd = "4", "1"
    # back after 8 h, give or take 2: 4 more, and the variances add up
    a.second_feed, a.extra, a.extra_sd = ring, "4", "3**0.5"
    p = P.plan(rbd, a)
    reports = []
    run_simulation_with_reports(p.model, num_runs=1000, seed=1, report_sink=reports)
    flows = [capacity_values(r)["mean_flow"] for r in reports]
    mean = sum(flows) / len(flows)
    error = math.sqrt(sum((x - mean) ** 2 for x in flows) / 999 / 1000)
    assert mean == pytest.approx(lost_flow_model, abs=4 * error)
    assert 21600 - mean == pytest.approx(p.figures.hand, abs=4 * error)


def test_existing_blocks_keep_their_own_laws():
    """A line that is already drawn: each section keeps its law."""
    rbd, cables = _bare_feeder()
    _block(rbd, "Cable_2").update({"FDist": "15", "#FParam": "3", "FParam1": "2.500000",
                                   "FParam2": "300000.000000", "FParam3": "0.000000"})
    a = P.read_selection(rbd, FAULT, reversed(cables))
    assert [m.name for m in a.members] == [f"Cable_{n}" for n in range(1, 7)]
    assert a.upstream == "21600" and a.members[0].flow == "3600"
    p = P.plan(rbd, a)
    assert _errors(p.model) == []
    assert _block(p.model, "Cable_2")["FDist"] == "15"
    for name in ("Cable_1", "Cable_2"):
        was, now = _block(rbd, name), _block(p.model, name)
        assert {k: v for k, v in was.items() if k[0] in "FR#"} == {
            k: v for k, v in now.items() if k[0] in "FR#"}


def test_blocks_that_are_not_in_a_line_are_refused():
    rbd = _place(CAUSE).model
    ids = [int(_block(rbd, f"Unit_{n}")["ID"]) for n in (1, 2)]
    with pytest.raises(P.PatternError):
        P.read_selection(rbd, FAULT, ids)


# --- the record ----------------------------------------------------------------------

def test_the_record_survives_rbds_and_not_rbd(tmp_path):
    from raptor.core.fileio.builder import save as save_rbd
    p = _place(CAUSE, cause="beta")
    save_rbds(p.model, str(tmp_path / "m.rbds"), meta={"file_name": "m"})
    back = load_rbds(str(tmp_path / "m.rbds"))
    assert back.patterns == p.model.patterns
    assert P.hand_edits(back, p.anchor) == []
    save_rbd(back, str(tmp_path / "m.rbd"))
    assert not load_rbd(str(tmp_path / "m.rbd")).patterns


def test_a_damaged_record_costs_only_the_record(tmp_path):
    p = _place(FAULT)
    path = tmp_path / "m.rbds"
    save_rbds(p.model, str(path), meta={"file_name": "m"})
    data = json.loads(path.read_text())
    data["patterns"] = {"hier:999": data["patterns"][p.anchor], p.anchor: {"kind": "x"}}
    path.write_text(json.dumps(data))
    assert not load_rbds(str(path)).patterns


def test_a_share_safe_copy_keeps_the_blocks_and_not_the_answers():
    from raptor.core.redact import RedactOptions, declassify
    p = _place(FAULT)
    out, _report = declassify(p.model, RedactOptions())
    assert p.model.patterns and not out.patterns
    assert len(out.sections["BLOCK_DATA"].rows) == len(p.model.sections["BLOCK_DATA"].rows)


def test_the_record_does_not_change_results():
    from raptor.core.engine.runner import run_simulation_with_reports
    with_record = _place(FAULT, span="1000").model
    without = copy.deepcopy(with_record)
    without.patterns = {}
    sinks = ([], [])
    for rbd, sink in zip((with_record, without), sinks):
        run_simulation_with_reports(rbd, num_runs=3, seed=1, report_sink=sink)
    from raptor.api.results import capacity_values
    assert [capacity_values(r) for r in sinks[0]] == [capacity_values(r) for r in sinks[1]]


# --- the command line and MCP ------------------------------------------------------------

@pytest.fixture
def model_file(tmp_path):
    path = tmp_path / "model.rbds"
    save_rbds(build_new_model(), str(path), meta={"file_name": "model"})
    return path


def test_cli_places_lists_and_edits(model_file, capsys):
    from raptor.cli.main import main
    path = str(model_file)
    before = model_file.read_text()
    assert main(["pattern", path, "fault-isolation", "--count", "3"]) == 0
    assert "--in-place" in capsys.readouterr().out and model_file.read_text() == before
    assert main(["pattern", path, "fault-isolation", "--count", "3", "--flows",
                 "10,20,30", "--failure-rate", "0.00001", "--repair-rate", "0.02",
                 "--in-place", "-f", "json"]) == 0
    placed = json.loads(capsys.readouterr().out)
    assert placed["full_flow"] == 60 and placed["hand_lost_flow"] > 0
    assert main(["pattern", path, "edit", placed["name"], "--isolate", "9",
                 "--in-place"]) == 0
    capsys.readouterr()
    assert main(["pattern", path, "list", "-f", "json"]) == 0
    row, = json.loads(capsys.readouterr().out)["patterns"]
    assert row["answers"]["isolate"] == "9" and len(row["blocks"]) == 3


def test_cli_refuses_what_it_cannot_do(model_file, tmp_path, capsys):
    from raptor.cli.main import main
    path = str(model_file)
    assert main(["pattern", path, "common-cause", "--beta", "0"]) != 0
    assert "beta factor" in capsys.readouterr().err
    assert main(["pattern", path, "edit", "Nothing", "--beta", "5"]) != 0
    assert "no pattern" in capsys.readouterr().err


def test_mcp_places_edits_and_protects_hand_edits(tmp_path, monkeypatch):
    import raptor.mcp.tools_patterns as tp
    from raptor.mcp import context
    from raptor.mcp.server import mcp
    monkeypatch.setattr(mcp, "_raptor_args", type(
        "A", (), {"workspace": str(tmp_path), "read_only": False})(), raising=False)
    monkeypatch.setattr(mcp, "_raptor_ws", None, raising=False)
    mid = context.workspace().register_model(build_new_model(), name="m")["model_id"]
    seen = tp.place_pattern(mid, CAUSE, preview=True)
    assert not seen.is_error and context.workspace().get(mid).rbd.patterns == {}
    done = tp.place_pattern(mid, CAUSE, settings={"beta": 5, "needed": 1})
    assert not done.is_error, done.content
    anchor = done.structured_content["pattern"]
    assert tp.list_patterns(mid).structured_content["count"] == 1
    _block(context.workspace().get(mid).rbd, "Common_Cause")["RParam1"] = "7.000000"
    refused = tp.edit_pattern(mid, anchor, {"beta": 8})
    assert refused.is_error and "overwrite" in str(refused.content)
    assert not tp.edit_pattern(mid, anchor, {"beta": 8}, overwrite=True).is_error


# --- the isolation starts with the fault, and is not held by it -------------

def _by_hand(mttf, repair, sd, *, second=False, n=4, span=2000.0, runs=12000, seed=5):
    """The mean flow of the same line from a simulation that shares no code with
    the engine: every section ages all the time, a fault stops the line for its
    own isolation time, and the loads beyond it wait for the repair."""
    import random
    import statistics

    def time(r, mean, dev):
        if not dev:
            return mean
        v = math.log(1 + (dev / mean) ** 2)
        return r.lognormvariate(math.log(mean) - v / 2, math.sqrt(v))

    def one(r):
        t, area, down, off = 0.0, 0.0, [0.0] * n, [0.0] * n
        while t < span:
            on = all(x <= t for x in off)
            fed = sum(on and all(x <= t for x in down[:i + 1]) for i in range(n))
            live = [i for i in range(n) if down[i] <= t]
            change = min([x for x in down + off if x > t] + [span])
            fault = t + r.expovariate(len(live) / mttf) if live else math.inf
            area += 100 / n * fed * (min(fault, change) - t)
            t = min(fault, change)
            if fault < change:
                i = r.choice(live)
                off[i] = t + time(r, 4, 1)
                down[i] = t + (time(r, 8, math.hypot(1, 1)) if second
                               else time(r, repair, sd))
        return area / span
    r = random.Random(seed)
    got = [one(r) for _ in range(runs)]
    return statistics.mean(got), statistics.stdev(got) / math.sqrt(runs)


@pytest.mark.slow
@pytest.mark.parametrize("mttf,repair,sd,second", [
    (2000, 48, 24, False), (500, 48, 0, False), (300, 6, 0, False), (500, 48, 0, True)])
def test_the_flow_agrees_with_an_independent_simulation(mttf, repair, sd, second):
    a = _answers(FAULT, 4, span="2000", second_feed=second)
    for m in a.members:
        m.life.params[0] = str(mttf)
        m.repair = P.time_law(str(repair), str(sd))
    q = P.simulate(P.plan(build_new_model(), a), runs=3000)
    mean, se = _by_hand(mttf, repair, sd, second=second)
    assert abs(q.with_pattern - mean) < 4 * math.hypot(se, q.with_ci / 1.96)


def test_the_quick_simulation_says_how_far_it_is():
    told = []
    P.simulate(_place(FAULT, 3), runs=40, progress=told.append)
    assert told == sorted(told) and 0 <= told[0] < 0.5 < told[-1] <= 1


# --- names, maintenance and the drawing -------------------------------------

def test_new_blocks_and_nodes_take_the_names_given(tmp_path):
    from raptor.api.patterns.commands import apply_settings
    a = P.new_answers(FAULT, 2, name="Pipe")
    apply_settings(a, {"node_name": "Tap"}, new=True)
    p = P.plan(build_new_model(), a)
    names = {r["blockName"] for r in p.model.sections["BLOCK_DATA"].rows}
    nodes = {r["Name"] for r in p.model.sections["NODE_DATA"].rows}
    assert {"Pipe_1", "Pipe_2", "Isolate_Pipe_1"} <= names and {"Tap_1", "Tap_2"} <= nodes
    again = P.read_pattern(p.model, p.anchor)      # and so do later ones
    more_members(again, 3)
    grown = P.plan(p.model, again, anchor=p.anchor).model
    assert "Pipe_3" in {r["blockName"] for r in grown.sections["BLOCK_DATA"].rows}
    assert "Tap_3" in {r["Name"] for r in grown.sections["NODE_DATA"].rows}


def test_maintenance_keeps_its_law_and_its_rate():
    from raptor.api.patterns.answers import Law
    rbd = build_new_model()
    rbd.rates = [{"name": "Service", "value": 500.0}]
    a = _answers(FAULT, 2)
    m = a.members[0]
    m.pm, m.pm_every, m.pm_elapsed = True, "@Service", "100"
    m.pm_time = Law(14, ["2", "4", "9"])           # Triangular
    p = P.plan(rbd, a)
    got = P.read_pattern(p.model, p.anchor).members[0]
    assert (got.pm_every, got.pm_elapsed) == ("@Service", "100")
    assert (got.pm_time.code, [float(x) for x in got.pm_time.params]) == (14, [2, 4, 9])
    assert P.hand_edits(p.model, p.anchor) == []


def _positions(model, level):
    return {(s[:5], int(r["ID"])): (float(r["xPos"]), float(r["yPos"]))
            for s in ("BLOCK_DATA", "NODE_DATA", "HIERARCHY_DATA")
            for r in model.sections[s].rows if str(r.get("ParentId")) == str(level)}


@pytest.mark.parametrize("count", [2, 4, 24, 60])
def test_the_line_is_drawn_in_even_rows_with_its_end_past_them(count):
    p = _place(FAULT, count)
    level = int(p.anchor.split(":")[1])
    at = _positions(p.model, level)
    assert len(set(at.values())) == len(at)                      # none on another
    rows = {}
    for key in p.record["members"]:
        x, y = at["BLOCK", key]
        rows.setdefault(y, []).append(x)
    sizes = [len(r) for r in rows.values()]
    assert max(sizes) - min(sizes) <= 2
    outlet = next(r for r in p.model.sections["NODE_DATA"].rows
                  if r["Name"] == "Outlet")
    assert float(outlet["xPos"]) > max(x for r in rows.values() for x in r)


def test_the_links_of_the_loads_share_one_row():
    from raptor.core.patterns import bus_links
    from raptor.render.svg import render_svg
    p = _place(FAULT, 4)
    level = int(p.anchor.split(":")[1])
    assert len(bus_links(p.model)) == 4
    assert bus_links(build_new_model()) == {}
    import re
    svg = render_svg(p.model, level=level)
    paths = re.findall(r'<path d="M([^"]+)" fill="none"', svg[0])
    buses = [q for q in paths if q.count("L") == 3]
    assert len(buses) == 4
    assert len({q.split("L")[-1].split(",")[1] for q in buses}) == 1


def test_the_isolation_ends_by_hand_while_its_section_stays_failed():
    """#899: in Failure Effects View the isolation can be repaired alone, and
    the line then works up to the failed section."""
    from raptor.core.engine.fev import FevSession
    session = FevSession(_place(FAULT, 3).model)
    section = session.block_by_name("Section_2")
    session.click_block(section.id)
    assert session.capacity()["delivered"] == 0
    session.repair_block(session.block_by_name("Isolate_Section_2").id)
    down = {b.name for b in session.blocks if b.op_status.value == "Repairing"}
    assert down == {"Section_2"}
    assert 0 < session.capacity()["delivered"] < session.capacity()["flow_generated"]
