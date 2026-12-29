"""Tested recommendations: proposals from causes, paired verdicts, cost, apply."""
from __future__ import annotations

import json
from pathlib import Path

import pytest

from raptor.api import build
from raptor.api.paths import PathError, cell_changes
from raptor.api.scenarios.recommend import (
    Proposal, downtime_words, proposals, recommend, text_lines,
)
from raptor.api.workspace import Workspace
from raptor.core.fileio.rbds import save_rbds


def _spec(repair: float = 20.0) -> dict:
    return {
        "blocks": [
            {"name": "Pump", "fail_dist": "Exponential", "fail_params": [50],
             "repair_dist": "Exponential", "repair_params": [repair]},
            {"name": "Valve", "fail_dist": "Exponential", "fail_params": [400],
             "repair_dist": "Exponential", "repair_params": [2]},
        ],
        "nodes": [{"name": "Start", "type": 1}, {"name": "End", "type": 3}],
        "links": [{"from": "Start", "to": "Pump"}, {"from": "Pump", "to": "Valve"},
                  {"from": "Valve", "to": "End"}],
        "experiment": {"trials": 40, "termination_type": "TimeSim",
                       "term_condition": 2000.0},
    }


def _workspace(tmp_path, spec: dict | None = None):
    rbd = build.build_from_spec(spec or _spec())
    path = tmp_path / "m.rbds"
    save_rbds(rbd, str(path))
    ws = Workspace(tmp_path / "ws")
    return ws, ws.open_model(path)["model_id"]


def _attribution(rbd, causes: dict[str, dict[str, float]]) -> dict:
    elements = []
    for row in rbd.section("BLOCK_DATA").rows:
        name = row.get("blockName")
        if name in causes:
            elements.append({"kind": "block", "id": int(row["ID"]), "name": name,
                             "dtci": {"mean": 0.9 if name == "Pump" else 0.1},
                             "causes": causes[name]})
    return {"elements": elements, "units": "hours", "runs": 10}


def test_the_main_cause_picks_the_lever_and_the_top_driver_gets_a_better_part():
    rbd = build.build_from_spec(_spec())
    found = proposals(rbd, _attribution(rbd, {"Pump": {"repair": 1.0},
                                              "Valve": {"repair": 1.0}}))
    names = [p.name for p in found]
    assert names == ["Pump: halve the repair time",
                     "Pump: a part that lasts twice as long",
                     "Valve: halve the repair time"]
    assert found[0].changes == ("block:Pump.repair_params=10,0",)
    assert found[1].changes == ("block:Pump.fail_params=100,0",)
    assert found[0].unit_cost is None and "not in the model" in found[0].cost_note


def test_a_spare_wait_offers_one_more_spare_with_its_stored_cost():
    spec = _spec()
    spec["blocks"][0].update({"spare_pool": "Shelf", "sp_type": "Pooled"})
    spec["spare_pools"] = [{"name": "Shelf", "stock": 1}]
    rbd = build.build_from_spec(spec)
    rbd.section("SPARE_POOL_DATA").rows[0]["SpCost"] = "250.00"
    found = proposals(rbd, _attribution(rbd, {"Pump": {"wait_spare": 0.7,
                                                       "repair": 0.3}}), top=1)
    spare = next(p for p in found if p.lever == "spare")
    assert spare.changes == ("pool:Shelf.stock=2",)
    assert spare.unit_cost == 250.0
    # the second cause holds 30 % (>= 25 %): it gets its own lever too
    assert any(p.lever == "repair" for p in found)


def test_identical_changes_are_proposed_once():
    rbd = build.build_from_spec(_spec())
    attribution = _attribution(rbd, {"Pump": {"repair": 1.0}})
    found = proposals(rbd, attribution, top=3)
    assert len({p.changes for p in found}) == len(found)


def test_recommend_finds_the_repair_and_proves_it_on_paired_runs(tmp_path):
    ws, mid = _workspace(tmp_path)
    before = json.dumps(ws.get(mid).rbd.section("BLOCK_DATA").rows, sort_keys=True)
    seen: list[str] = []
    result = recommend(ws, mid, top=1, trials=40, seed=2,
                       progress=lambda done, total, label: seen.append(label))
    assert seen and seen[0] == "Finding the downtime drivers"
    best = result.rows[0]
    assert best["name"] == "Pump: halve the repair time"
    assert best["verdict"] == "clearly helps"
    # the bar is shared across the changes tested together (Bonferroni)
    assert result.bars["confidence"] == pytest.approx(1 - 0.05 / result.bars["tested"])
    assert best["gain"]["p_better"] >= result.bars["confidence"]
    assert best["gain"]["availability"] >= result.bars["min_gain"] > 0
    assert "Not priced" in best["weigh"]
    assert best["gain"]["availability"] > 0 and best["gain"]["p_better"] >= 0.95
    assert best["gain"]["downtime_avoided"] > 0
    assert best["gain"]["low"] < best["gain"]["availability"] < best["gain"]["high"]
    assert best["cost"]["unit"] is None
    assert result.attribution_run_id and result.base["availability"] is not None
    assert "Pump: halve the repair time" in result.caption
    # the open model is never modified
    assert json.dumps(ws.get(mid).rbd.section("BLOCK_DATA").rows,
                      sort_keys=True) == before
    text = "\n".join(text_lines(result))
    assert "change: block:Pump.repair_params=10,0" in text
    assert "[clearly helps]" in text and "No verdict weighs cost" in text
    assert result.to_dict()["schema"] == "raptor-recommend/1"


def test_the_base_says_it_was_run_again_from_the_given_run(tmp_path):
    """User testing G53: `base.run_id` differed from the run passed in with
    no word why. Base is always run again beside the changes (pairing);
    the payload now says so, with its trials and seed."""
    from raptor.api.run import run as run_model
    ws, mid = _workspace(tmp_path)
    given = run_model(ws, mid, num_runs=10, seed=3, attribution=True).run_id
    result = recommend(ws, mid, run_id=given, top=1, trials=10, seed=3)
    base = result.base
    assert base["run_id"] != given
    assert base["rerun"] is True and base["drivers_from"] == given
    assert base["trials"] == 10 and base["seed"] == 3
    assert f"the given run {given}" in base["note"]
    assert base["note"] in "\n".join(text_lines(result))


def test_an_extra_null_change_is_no_measurable_gain(tmp_path):
    ws, mid = _workspace(tmp_path)
    result = recommend(ws, mid, top=1, trials=10, seed=1, extra=[
        Proposal("Same model", "Pump", "other", None, ("block:Pump.name=Pump",))])
    same = next(row for row in result.rows if row["name"] == "Same model")
    assert same["verdict"] == "no measurable gain"
    assert same["gain"]["availability"] == 0


def test_a_model_without_downtime_says_so(tmp_path):
    spec = _spec()
    for block in spec["blocks"]:
        block.update({"fail_dist": "Fixed", "fail_params": [9e8, 0, 0]})
    ws, mid = _workspace(tmp_path, spec)
    result = recommend(ws, mid, trials=3, seed=1)
    assert result.rows == [] and "No system downtime" in result.caption


def test_downtime_words():
    assert downtime_words(2.194, "hours") == "2.19 hours less a run"
    assert downtime_words(-0.3, "hours") == "0.3 hours more a run"
    assert downtime_words(0.0, "hours") == "unchanged"


def test_cell_changes_names_the_cells_and_leaves_the_model_alone():
    rbd = build.build_from_spec(_spec())
    row = next(r for r in rbd.section("BLOCK_DATA").rows if r.get("blockName") == "Pump")
    before = dict(row)
    cells = cell_changes(rbd, ["block:Pump.repair_params=10"])
    assert [c["column"] for c in cells] == ["RParam1"]
    assert cells[0]["section"] == "BLOCK_DATA" and float(cells[0]["new"]) == 10
    assert row == before
    with pytest.raises(PathError):
        cell_changes(rbd, ["block:Nope.repair_params=1"])


def test_cli_recommend_json(tmp_path, capsys):
    from raptor.cli.main import main
    rbd = build.build_from_spec(_spec())
    path = tmp_path / "m.rbds"
    save_rbds(rbd, str(path))
    code = main(["recommend", str(path), "--top", "1", "-n", "20", "-f", "json"])
    out = json.loads(capsys.readouterr().out)
    assert code == 0 and out["schema"] == "raptor-recommend/1"
    assert ["block:Pump.repair_params=10,0"] in [row["changes"] for row in out["rows"]]


def test_a_real_but_small_gain_only_helps_a_little(tmp_path):
    ws, mid = _workspace(tmp_path)
    result = recommend(ws, mid, top=1, trials=40, seed=2, min_gain=0.5)
    best = next(row for row in result.rows if row["name"] == "Pump: halve the repair time")
    assert best["verdict"] == "helps a little"
    assert result.caption.startswith("No change removes")
    assert "clearly helps" not in [row["verdict"] for row in result.rows]


def test_presets_include_double_spares_and_more_maintenance():
    """U25: a heavy user needs more than one more spare, and maintenance
    could only be made less frequent."""
    from raptor.api.scenarios.recommend import presets
    from raptor.core.fileio.model_file import load_model_file

    rbd = load_model_file(Path(__file__).resolve().parents[3] / "new_docs" / "models" / "DC1.rbds")
    row = next(r for r in rbd.section("BLOCK_DATA").rows if r.get("blockName") == "CRAC_A")
    row["usesPM"], row["PMFreq"] = "1", "400"
    found = dict(presets(rbd, "CRAC_A"))
    (double,) = found["double the spares (3 to 6)"]
    assert double.endswith(".stock=6")
    assert found["maintenance twice as often"] == ("block:CRAC_A.pm_freq=200",)
    assert found["maintenance half as often"] == ("block:CRAC_A.pm_freq=800",)


def _farm(tmp_path):
    """A capacity model: most faults lose some of the flow, not all of it."""
    from raptor.core.fileio.rbds import load_rbds
    rbd = load_rbds(str(Path(__file__).parents[3] / "new_docs/models/FeederRadial.rbds"))
    ws = Workspace(tmp_path / "ws")
    return ws, ws.register_model(rbd, name="farm")["model_id"]


def test_a_capacity_model_is_judged_by_its_lost_capacity(tmp_path):
    """#717: ranked by system downtime, no part of a wind turbine scored
    above 0, and every verdict was on availability."""
    ws, mid = _farm(tmp_path)
    result = recommend(ws, mid, top=2, trials=40, seed=2)
    lead = "capacity_weighted_availability"
    assert result.metric == lead and result.bars["metric"] == lead
    row = result.rows[0]
    assert row["gain"]["metric"] == lead
    compared = row["gain"]
    assert compared["low"] == pytest.approx(compared["mean"] - 2 * compared["sem"])
    # the bar is a share of the lost capacity, not of the downtime
    assert result.bars["min_gain"] == pytest.approx(0.05 * (1 - result.base["mean"]))
    assert "lost capacity" in row["why"] or "largest driver" in row["why"]
    text = "\n".join(text_lines(result))
    assert "delivered capacity fraction" in result.caption
    assert "verdicts are by lost capacity" in text and "1 standard error" in text
    assert "lost_flow_sem" in row["gain"]


def test_an_availability_model_is_still_judged_on_availability(tmp_path):
    ws, mid = _workspace(tmp_path)
    result = recommend(ws, mid, top=1, trials=20, seed=2)
    assert result.metric == "availability"
    gain = result.rows[0]["gain"]
    assert gain["mean"] == gain["availability"] and gain["sem"] == gain["availability_sem"]


def test_the_run_cost_has_its_error():
    from raptor.api.scenarios.recommend import cost_error
    assert cost_error({"run_total_sem": 84950.4}) == " ± 84,950"
    assert cost_error({"run_total_sem": None}) == ""


def test_sensitivity_picks_a_capacity_model_s_inputs_by_lost_capacity():
    """#717: at a downtime share of 0 for every part, file order chose."""
    from raptor.api.scenarios.sensitivity import default_inputs, screening
    rbd = build.build_from_spec(_spec())
    ids = {r.get("blockName"): int(r["ID"]) for r in rbd.section("BLOCK_DATA").rows}
    attribution = _attribution(rbd, {"Pump": {}, "Valve": {}})
    assert default_inputs(rbd, attribution, limit=1)[0].name == "Pump life"
    attribution["capacity"] = {"elements": [
        {"kind": "block", "id": ids[name], "name": name, "share": {"mean": share}}
        for name, share in (("Pump", 0.1), ("Valve", 0.6))]}
    inputs = default_inputs(rbd, attribution, limit=1)
    assert inputs[0].name == "Valve life"
    assert "lost capacity share" in screening(rbd, inputs, attribution)


def test_the_captions_name_the_measure_as_the_windows_do():
    from raptor.api.optimise.spares import _caption as spares
    from raptor.api.scenarios.sensitivity import _caption as sensitivity
    key = "capacity_weighted_availability"
    text = sensitivity([{"input": {"name": "A"}, "swing": 0.01, "distinguishable": True}], key, 0.9)
    assert "swing on delivered capacity fraction" in text
    text = spares({"stocks": {"Pool": 2}, "mean": 0.98, "lower": 0.97}, 0.97, key, False)
    assert "delivered capacity fraction 98 %" in text and "target of 97 %" in text


# ---- phased models: what a change can win back, and missions (#717) ------------

MODELS = Path(__file__).parents[3] / "new_docs/models"


def test_flow_lost_in_a_phase_that_delivers_none_is_no_blocks_loss(tmp_path):
    """The panels are washed at night: ranked by lost capacity, the washing
    came first, for energy no change can win back."""
    from raptor.api.insight import drivers
    from raptor.api.run import run
    from raptor.api.scenarios.recommend import _reach, proposals
    from raptor.api.scenarios.sensitivity import default_inputs
    ws = Workspace(tmp_path / "ws")
    mid = ws.open_model(MODELS / "SolarFarm1.rbds")["model_id"]
    result = run(ws, mid, num_runs=4, attribution=True, confirm_long_run=True)
    attribution = drivers.read(ws, result.run_id)
    capacity = attribution["capacity"]
    lost, beyond = (capacity[k]["mean"] for k in ("lost_energy", "unreachable_energy"))
    half = capacity["generated"] * 8760 / 2           # every night of the year
    assert beyond == pytest.approx(half, rel=1e-6) and lost > beyond
    assert sum(row["share"]["mean"] for row in capacity["elements"]) == pytest.approx(1)
    top = [row["name"] for row in capacity["elements"] if row["kind"] == "block"][:3]
    assert not any(name.startswith("Soil") for name in top)
    rbd = ws.get(mid).rbd
    assert proposals(rbd, attribution, top=1)[0].element == top[0]
    assert default_inputs(rbd, attribution, limit=1)[0].name.startswith(top[0])
    # and the Advisor names no night as an element that loses capacity
    from raptor.api.advisor import advise_stored_run
    said = {f.rule: f.message for f in advise_stored_run(ws, result.run_id)}
    assert f"{top[0]} loses the most capacity" in said["R-CAP-101"]
    assert "R-CAP-102" not in said
    # 5 % of what a change can win back, not of the nights
    assert _reach(attribution, "capacity_weighted_availability") == pytest.approx(
        1 - beyond / lost)


def test_the_bar_is_a_share_of_what_can_be_won_back():
    from raptor.api.scenarios.recommend import _note, _reach
    lead = "capacity_weighted_availability"
    attribution = {"capacity": {"lost_energy": {"mean": 100.0},
                                "unreachable_energy": {"mean": 98.0}}}
    assert _reach(attribution, lead) == pytest.approx(0.02)
    assert _reach(attribution, "reliability") == 1.0
    assert _reach({"capacity": {"lost_energy": {"mean": 5.0}}}, lead) == 1.0
    note = _note({"metric": lead, "min_gain": 0.0005, "confidence": 0.975, "tested": 1,
                  "material_share": 0.05, "out_of_reach": 0.98})
    assert "5 % of the lost capacity that a change could win back (0.05 " in note
    assert "98 % of the lost capacity is lost with every element up" in note


def test_a_model_with_mission_phases_is_judged_on_its_missions():
    from raptor.api.scenarios.recommend import _basis, proposals
    spec = _spec()
    spec["phases"] = [
        {"name": "Fly", "dist": 19, "params": (8.0, 0.0, 0.0), "mission": 1},
        {"name": "Park", "dist": 19, "params": (16.0, 0.0, 0.0), "mission": 0}]
    rbd = build.build_from_spec(spec)
    attribution = _attribution(rbd, {"Pump": {"repair": 1.0}, "Valve": {"repair": 1.0}})
    # Pump leads by downtime, over all time and while the missions are flown;
    # Valve starts more of the outages there, and an outage fails a mission
    mission = _attribution(rbd, {"Valve": {"repair": 1.0}, "Pump": {"repair": 1.0}})
    for row in mission["elements"]:
        row["deci"] = {"mean": 0.7 if row["name"] == "Valve" else 0.3}
    attribution["mission"] = {"elements": mission["elements"]}
    found = proposals(rbd, attribution, top=1)
    assert found[0].element == "Valve"
    assert "downtime in the mission phases" in found[0].why
    assert "Reliability" in _basis("reliability")


def test_recommend_leads_with_the_measure_what_if_leads_with(tmp_path):
    spec = _spec()
    spec["phases"] = [
        {"name": "Fly", "dist": 19, "params": (8.0, 0.0, 0.0), "mission": 1},
        {"name": "Park", "dist": 19, "params": (16.0, 0.0, 0.0), "mission": 0}]
    ws = Workspace(tmp_path / "ws")
    mid = ws.register_model(build.build_from_spec(spec), name="m")["model_id"]
    result = recommend(ws, mid, top=1, trials=10, seed=2)
    assert result.metric == "reliability"
    assert result.rows[0]["gain"]["metric"] == "reliability"
    assert result.bars["min_gain"] == pytest.approx(0.05 * (1 - result.base["mean"]))
    assert "failed missions" in result.note
