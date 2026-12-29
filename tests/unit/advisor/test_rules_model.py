"""Each model rule: a model where it fires and one just on the silent side."""
from __future__ import annotations

import pytest

from raptor.api import build
from raptor.api.advisor import advise_model, fixes
from raptor.api.advisor.rules_model import spares as spares_rules
from raptor.api.advisor.stats import poisson_cdf, smallest_stock
from raptor.api.workspace import Workspace

from .helpers import RANDOM, WEAROUT, block, findings, parallel_spec, rules_fired, series_spec


def one(spec, rule):
    hits = findings(spec, rule)
    assert len(hits) == 1, [f.message for f in hits]
    return hits[0]


def apply_first_fix(tmp_path, spec, rule):
    """Apply the rule's first fix through the public path API; return the findings after."""
    ws = Workspace(tmp_path)
    info = ws.register_model(build.build_from_spec(spec), name="m")
    finding = one(spec, rule)
    fixes.apply(ws, info["model_id"], finding.fixes[0])
    return advise_model(ws.get(info["model_id"]).rbd)


# ---- structure ---------------------------------------------------------------

def _backup(dep_idle=100.0):
    return parallel_spec(block("A"), block("B", dep_type="RBDBlock", dep_num=1,
                                           dep_idle=dep_idle, dep_nothing=100.0 - dep_idle))


def test_M_STR_002_fires(tmp_path):
    f = one(_backup(), "M-STR-002")
    assert "B backs up A" in f.message and "forced idle" in f.message
    assert "no redundancy" in f.message
    assert f.targets[0].name == "B" and f.basis == "exact"
    after = apply_first_fix(tmp_path, _backup(), "M-STR-002")
    assert "M-STR-002" not in {x.rule for x in after}
    # the fixed model must still validate and run (the fix once left
    # dep_num set, a dependency of type None that validation rejects)
    from raptor.api.run import run
    from raptor.api.validate import issues
    ws = Workspace(tmp_path)
    model_id = ws.list_models()[0]["model_id"]
    errors = [i for i in issues(ws.get(model_id).rbd) if i.severity == "error"]
    assert not errors, errors
    run(ws, model_id, num_runs=2)


def test_M_STR_002_partial_dependency_keeps_the_rest_of_the_redundancy():
    """#523: a backup that idles 10 % of the times its master fails is not
    "no redundancy"."""
    f = one(_backup(dep_idle=10.0), "M-STR-002")
    assert "10 %" in f.message and "90 %" in f.message
    assert "no redundancy" not in f.message
    assert f.evidence["reacting_percent"] == 10.0


def test_M_STR_002_silent():
    assert "M-STR-002" not in rules_fired(parallel_spec(block("A"), block("B")))
    # a dependency that never reacts defeats nothing
    assert "M-STR-002" not in rules_fired(_backup(dep_idle=0.0))
    # depending on a block outside the redundant group is a different situation
    spec = parallel_spec(block("A"), block("B"))
    spec["blocks"].append(block("C", dep_type="RBDBlock", dep_num=1, dep_idle=100))
    spec["links"] = [link for link in spec["links"] if link != {"from": "Join", "to": "End"}]
    spec["links"] += [{"from": "Join", "to": "C"}, {"from": "C", "to": "End"}]
    assert "M-STR-002" not in rules_fired(spec)


def test_M_STR_003_fires(tmp_path):
    spec = parallel_spec(block("A"), block("B"), block("C"), k=3)
    f = one(spec, "M-STR-003")
    assert f.evidence == {"k": 3, "n": 3} and "all 3 of its 3" in f.message
    after = apply_first_fix(tmp_path, spec, "M-STR-003")
    assert "M-STR-003" not in {x.rule for x in after}


def test_M_STR_003_silent():
    assert "M-STR-003" not in rules_fired(parallel_spec(block("A"), block("B"), block("C"), k=2))
    assert "M-STR-003" not in rules_fired(series_spec(block("A"), block("B")))


def _phased_need(tmp_path, *cells):
    """Three parallel blocks whose node needs `cells` paths, one a phase."""
    ws = Workspace(tmp_path)
    spec = parallel_spec(block("A"), block("B"), block("C"), k=3, phases=[
        {"name": f"P{i}", "dist": 19, "params": (10.0, 0.0, 0.0), "mission": 1}
        for i in range(1, len(cells) + 1)])
    rbd = ws.get(ws.register_model(build.build_from_spec(spec), name="m")["model_id"]).rbd
    join = next(r for r in rbd.sections["NODE_DATA"].rows if r["Name"] == "Join")
    join["Phases"] = "1"
    join.update({f"P{i:03d}": cell for i, cell in enumerate(cells, 1)})
    return [f for f in advise_model(rbd) if f.rule == "M-STR-003"]


def test_M_STR_003_reads_the_need_of_each_phase(tmp_path):
    """#801: the node's own k is 3, but one phase needs only 1 of the 3, so
    the group is redundant there and the one-click change of k did nothing
    for the phases."""
    assert _phased_need(tmp_path / "a", "3", "1") == []
    [f] = _phased_need(tmp_path / "b", "3", "3")
    assert "in every phase" in f.message and f.fixes == ()
    assert _phased_need(tmp_path / "c", "C", "C") == []


def _switchover_spec(auto: float, manual: float, cold: int = 1,
                     prob: float = 0.97) -> dict:
    """Two sets into a cold-standby node, with the A link's switch times."""
    return {
        "blocks": [block("A"), block("B")],
        "nodes": [{"name": "Start", "type": 1},
                  {"name": "Source_Select", "type": 2, "k": 1,
                   "cold_standby": cold, "k_star": 1 if cold else 2},
                  {"name": "End", "type": 3}],
        "links": [{"from": "Start", "to": "A"},
                  {"from": "Start", "to": "B"},
                  {"from": "A", "to": "Source_Select",
                   "auto_time": auto, "man_time": manual, "a_prob": prob},
                  {"from": "B", "to": "Source_Select",
                   "auto_time": 0.5, "man_time": 1},
                  {"from": "Source_Select", "to": "End"}],
        "experiment": {"trials": 200, "termination_type": "TimeSim",
                       "term_condition": 8760},
    }


def test_M_STR_004_fires_when_automatic_start_is_slower_than_manual():
    """#763: Auto Time 10 h against Manual Time 1 h is a units slip."""
    f = one(_switchover_spec(10, 1), "M-STR-004")
    assert f.severity == "warning" and f.basis == "exact"
    assert f.targets[0].kind == "link"
    assert f.targets[0].name == "A → Source_Select"
    assert f.targets[0].path().endswith(".auto_time")
    # Show needs something selectable: the node with the switchover table
    assert [(t.kind, t.name) for t in f.targets[1:]] == [("node", "Source_Select")]
    assert "10 h automatically" in f.message and "1 h by hand" in f.message
    assert f.evidence == {"auto_time": 10.0, "manual_time": 1.0}


def test_M_STR_004_silent():
    assert "M-STR-004" not in rules_fired(_switchover_spec(0.5, 1))
    assert "M-STR-004" not in rules_fired(_switchover_spec(1, 1))
    # Manual Time 0 is an immediate manual switch (or -1 is none), not a
    # slower automatic start; only a positive manual time is compared.
    assert "M-STR-004" not in rules_fired(_switchover_spec(2, 0))
    assert "M-STR-004" not in rules_fired(_switchover_spec(2, -1))
    # The engine reads the times of a cold-standby node's paths only.
    assert "M-STR-004" not in rules_fired(_switchover_spec(10, 1, cold=0))
    # An automatic start that never fails never uses the Manual Time.
    assert "M-STR-004" not in rules_fired(_switchover_spec(10, 1, prob=1))


def test_M_STR_004_and_the_colleagues_two_unit_mistakes():
    """Chapter 20: Hospital3 has 10 s and 60 min typed in hours. The rule
    compares the two, so it is silent until Manual Time is put right."""
    from pathlib import Path
    from raptor.core.fileio.rbds import load_rbds
    path = Path(__file__).resolve().parents[3] / "new_docs" / "models" / "Hospital3.rbds"
    rbd = load_rbds(str(path))
    assert "M-STR-004" not in {f.rule for f in advise_model(rbd)}
    for row in rbd.sections["LINK_DATA"].rows:
        if float(row["ManTime"]) == 60:
            row["ManTime"] = "1"
    found = [f for f in advise_model(rbd) if f.rule == "M-STR-004"]
    assert [f.targets[0].name for f in found] == [
        "Gen_A → Source_Select", "Gen_B → Source_Select",
        "Gen_C → Source_Select"]


# ---- data ----------------------------------------------------------------------

def test_M_DAT_001_fires_once_for_all_default_blocks():
    f = one(series_spec({"name": "A"}, {"name": "B"}, block("C")), "M-DAT-001")
    assert f.evidence == {"blocks": 2, "of": 3}
    assert [t.name for t in f.targets] == ["A", "B"]
    assert f.impact == pytest.approx(2 / 3)


def test_M_DAT_001_silent():
    assert "M-DAT-001" not in rules_fired(series_spec(block("A"), block("B")))
    # changing only the repair data is enough to count as entered
    assert "M-DAT-001" not in rules_fired(series_spec({"name": "A", "repair_params": [11, 2, 0]}))


def test_M_DAT_002_fires():
    spec = series_spec(block("A", fail_params=[10, 0, 0], repair_params=[40, 5, 0]))
    f = one(spec, "M-DAT-002")
    assert f.evidence["availability"] == pytest.approx(0.2)


def test_M_DAT_002_silent():
    spec = series_spec(block("A", fail_params=[41, 0, 0], repair_params=[40, 5, 0]))
    assert "M-DAT-002" not in rules_fired(spec)


def test_M_DAT_006_fires(tmp_path):
    spec = series_spec(block("A", fail_dist="Weibull", fail_params=[0.7, 4000, 0],
                             uses_pm=True, pm_freq=500))
    f = one(spec, "M-DAT-006")
    assert f.evidence["weibull_shape"] == pytest.approx(0.7)
    assert "M-DAT-007" not in rules_fired(spec)
    after = apply_first_fix(tmp_path, spec, "M-DAT-006")
    assert "M-DAT-006" not in {x.rule for x in after}


def test_M_DAT_006_silent():
    assert "M-DAT-006" not in rules_fired(series_spec(block("A", WEAROUT, uses_pm=True, pm_freq=500)))
    assert "M-DAT-006" not in rules_fired(
        series_spec(block("A", fail_dist="Weibull", fail_params=[0.7, 4000, 0])))


def test_M_DAT_007_fires():
    spec = series_spec(block("A", uses_pm=True, pm_freq=876, pm_params=[2, 0, 0]))
    f = one(spec, "M-DAT-007")
    assert f.evidence["pm_time_per_run"] == pytest.approx(20.0)     # 8760/876 x 2
    weibull_one = series_spec(block("A", fail_dist="Weibull", fail_params=[1.0, 4000, 0],
                                    uses_pm=True, pm_freq=500))
    assert "M-DAT-007" in rules_fired(weibull_one)


def test_M_DAT_007_silent():
    assert "M-DAT-007" not in rules_fired(series_spec(block("A", WEAROUT, uses_pm=True, pm_freq=500)))
    assert "M-DAT-007" not in rules_fired(series_spec(block("A")))


# ---- spares --------------------------------------------------------------------

def test_poisson_helpers():
    assert poisson_cdf(0, 2.0) == pytest.approx(0.1353352832)
    assert poisson_cdf(3, 2.0) == pytest.approx(0.8571234605)
    assert poisson_cdf(-1, 2.0) == 0.0 and poisson_cdf(5, 0.0) == 1.0
    assert smallest_stock(2.0, 0.05) == 5            # P(X>4)=0.0527, P(X>5)=0.0166


def test_M_SPR_001_fires_and_is_silent():
    assert "M-SPR-001" in rules_fired(series_spec(block("A"), block("B")))
    assert "M-SPR-001" not in rules_fired(
        series_spec(block("A"), block("B", sparing_type="Custom", stock=50, rso=0)))


def _own_stock(stock, **more):
    # 8760 h run, mean life 876 h -> about 10 demands
    fields = {"fail_params": [876, 0, 0], "sparing_type": "Custom", "stock": stock,
              "rso": 0, "eso": 0, **more}
    return series_spec(block("A", **fields))


def test_M_SPR_002_fires(tmp_path):
    f = one(_own_stock(4), "M-SPR-002")
    assert f.evidence["expected_demand"] == pytest.approx(10.0)
    assert f.evidence["supply"] == 4 and f.evidence["suggested_stock"] == 10
    assert f.basis == "heuristic"
    after = {x.rule for x in apply_first_fix(tmp_path, _own_stock(4), "M-SPR-002")}
    assert "M-SPR-002" not in after


def test_M_SPR_002_counts_routine_deliveries():
    # 4 on the shelf + 1 every 1,000 h (8 deliveries) = 12 >= 10
    assert "M-SPR-002" not in rules_fired(_own_stock(4, rso=1, new_spares=1, arrive_every=1000))
    f = one(_own_stock(1, rso=1, new_spares=1, arrive_every=1000), "M-SPR-002")
    assert f.evidence["supply"] == 9 and f.evidence["deliveries"] == 8


def test_M_SPR_002_is_silent_when_shortages_are_reordered():
    """Stock-level or emergency ordering sends an order for every shortage,
    so "only 4 can arrive" is false: FactoryDemo (availability 100 %) got
    five such warnings and the fix "Set stock to 12". The lead-time risk is
    M-SPR-003's, judged against the reorder level, and it suggests a level,
    never a stock."""
    reorder = _own_stock(4, slo=1, level=1, quantity=2, slo_time=72)
    assert "M-SPR-002" not in rules_fired(reorder)
    assert "M-SPR-002" not in rules_fired(_own_stock(4, eso=1, emer_time=24))
    risky = one(_own_stock(4, slo=1, level=0, quantity=2, slo_time=500), "M-SPR-003")
    assert risky.evidence["p_stockout"] == pytest.approx(1 - poisson_cdf(0, 500 / 876))
    assert risky.fixes == ()
    assert "M-SPR-003" not in rules_fired(
        _own_stock(4, slo=1, level=6, quantity=2, slo_time=72))


def test_M_SPR_002_silent():
    assert "M-SPR-002" not in rules_fired(_own_stock(10))


def test_M_SPR_003_fires():
    f = one(_own_stock(12), "M-SPR-003")       # covers the mean, not the bad years
    assert f.evidence["p_stockout"] == pytest.approx(1 - poisson_cdf(12, 10.0))
    assert f.evidence["suggested_stock"] == smallest_stock(10.0, spares_rules.STOCKOUT_P)
    assert "M-SPR-002" not in rules_fired(_own_stock(12))


def test_M_SPR_003_silent():
    enough = smallest_stock(10.0, spares_rules.STOCKOUT_P)
    assert "M-SPR-003" not in rules_fired(_own_stock(enough))
    assert "M-SPR-003" in rules_fired(_own_stock(enough - 1))


def test_pool_demand_adds_its_blocks():
    spec = series_spec(
        block("A", fail_params=[876, 0, 0], sparing_type="Pooled", spare_pool="Seals"),
        block("B", fail_params=[876, 0, 0], sparing_type="Pooled", spare_pool="Seals"),
        spare_pools=[{"name": "Seals", "stock": 5}])
    f = one(spec, "M-SPR-002")
    assert f.evidence["expected_demand"] == pytest.approx(20.0)
    assert f.targets[0].path() == "pool:Seals.stock" and f.fixes == ()


def test_M_SPR_006_fires_and_is_silent():
    slow = _own_stock(50, rso=1, new_spares=5, arrive_every=100, eso=1, emer_time=100)
    assert one(slow, "M-SPR-006").evidence == {"emer_time": 100.0, "arrive_every": 100.0}
    fast = _own_stock(50, rso=1, new_spares=5, arrive_every=100, eso=1, emer_time=24)
    assert "M-SPR-006" not in rules_fired(fast)


def test_M_SPR_007_fires_and_is_silent():
    assert one(_own_stock(50, slo=1, level=50), "M-SPR-007").evidence == {"level": 50, "stock": 50}
    assert "M-SPR-007" not in rules_fired(_own_stock(50, slo=1, level=49))
    assert "M-SPR-007" not in rules_fired(_own_stock(50, slo=0, level=50))


def test_M_SPR_008_fires_and_is_silent():
    unused = series_spec(block("A"), spare_pools=[{"name": "Seals", "stock": 5}])
    assert "Seals" in one(unused, "M-SPR-008").message
    used = series_spec(block("A", sparing_type="Pooled", spare_pool="Seals"),
                       spare_pools=[{"name": "Seals", "stock": 500}])
    assert "M-SPR-008" not in rules_fired(used)


def _ordering_pool(**more):
    pool = {"name": "Seals", "stock": 5, "eso": 0, "emer_time": 24,
            "slo": 0, "level": 2, "quantity": 2, "slo_time": 72, **more}
    return series_spec(block("A", sparing_type="Pooled", spare_pool="Seals"),
                       spare_pools=[pool])


def test_M_SPR_009_warns_when_eso_and_slo_are_both_on():
    """#523: the two order paths run independently; stock can creep above
    the reorder level."""
    f = one(_ordering_pool(eso=1, slo=1), "M-SPR-009")
    assert f.severity == "warning" and f.basis == "exact"
    assert "Seals" in f.message and "reorder level of 2" in f.message
    assert f.evidence == {"reorder_level": 2, "order_quantity": 2}
    assert "M-SPR-009" not in rules_fired(_ordering_pool(eso=1, slo=0))
    assert "M-SPR-009" not in rules_fired(_ordering_pool(eso=0, slo=1))
    custom = _own_stock(50, eso=1, emer_time=24, slo=1, level=2,
                        quantity=2, slo_time=72)
    assert "M-SPR-009" in rules_fired(custom)


# ---- resources -----------------------------------------------------------------

def _crewed(n_blocks, crew=1, needed=1, life=100.0, repair=10.0):
    blocks = [block(f"B{i}", fail_params=[life, 0, 0], repair_params=[repair, 1, 0],
                    num_resources=1, resource_name="Crew", repair_resources_needed=needed)
              for i in range(n_blocks)]
    return series_spec(*blocks, resources=[{"name": "Crew", "num_in": crew}])


def test_M_RES_001_fires_and_is_silent():
    f = one(_crewed(1, crew=1, needed=2), "M-RES-001")
    assert f.severity == "error" and f.evidence == {"needed": 2, "available": 1}
    assert "M-RES-001" not in rules_fired(_crewed(1, crew=2, needed=2))


def test_M_RES_002_overloaded():
    f = one(_crewed(12), "M-RES-002")                 # 12 x 10/100 = 1.2 crews of work
    assert f.evidence["load"] == pytest.approx(1.2)
    assert f.evidence["suggested_units"] == 2
    assert "M-RES-003" not in rules_fired(_crewed(12))


def test_M_RES_003_busy_and_silent_below():
    f = one(_crewed(8), "M-RES-003")                  # 0.8
    assert f.severity == "advice" and f.evidence["load"] == pytest.approx(0.8)
    fired = rules_fired(_crewed(6))                   # 0.6
    assert "M-RES-003" not in fired and "M-RES-002" not in fired


def test_M_RES_005_fires_and_is_silent():
    assert "M-RES-005" in rules_fired(series_spec(block("A"), resources=[{"name": "Crew", "num_in": 1}]))
    assert "M-RES-005" not in rules_fired(_crewed(1))


# ---- preventive maintenance ----------------------------------------------------

def test_M_PM_006_fires_and_is_silent():
    triggers = [{"name": "Test_A"}]
    pm = {"uses_pm": 1, "pm_freq": 730}
    f = one(series_spec(block("A", **pm), triggers=triggers), "M-PM-006")
    assert "Test_A" in f.message and f.severity == "advice"
    used = block("A", **pm, pm_triggered=1, pm_trigger="Test_A")
    assert "M-PM-006" not in rules_fired(series_spec(used, triggers=triggers))
    # A name left on a block that is not triggered, or has no PM, is no use.
    for stale in ({**pm, "pm_triggered": 0}, {"uses_pm": 0, "pm_triggered": 1}):
        left = block("A", **stale, pm_trigger="Test_A")
        assert "M-PM-006" in rules_fired(series_spec(left, triggers=triggers))


def test_M_PM_006_finds_the_colleagues_three_triggers():
    """The Advisor and Project Health agree on the unused triggers (#763)."""
    from pathlib import Path
    from raptor.core.fileio.rbds import load_rbds
    models = Path(__file__).resolve().parents[3] / "new_docs" / "models"
    names = [[f.targets[0].name for f in advise_model(load_rbds(str(models / m)))
              if f.rule == "M-PM-006"] for m in ("Hospital3.rbds", "Hospital3Fixed.rbds")]
    assert names == [["Test_A", "Test_B", "Test_C"], []]


def test_M_PM_001_fires_and_is_silent():
    f = one(series_spec(block("A", WEAROUT, uses_pm=True, pm_freq=10000)), "M-PM-001")
    assert f.evidence == {"first_pm": 10000.0, "run_length": 8760.0}
    staggered = series_spec(block("A", WEAROUT, uses_pm=True, pm_freq=10000, pm_stagger_time=2000))
    assert "M-PM-001" not in rules_fired(staggered)
    assert "M-PM-001" not in rules_fired(series_spec(block("A", WEAROUT)))


def _pm_pair(stagger_b=0.0, k=1):
    return parallel_spec(block("A", WEAROUT, uses_pm=True, pm_freq=1000),
                         block("B", WEAROUT, uses_pm=True, pm_freq=1000, pm_stagger_time=stagger_b),
                         k=k)


def test_M_PM_003_fires(tmp_path):
    f = one(_pm_pair(), "M-PM-003")
    assert "A and B" in f.message and "goes down during maintenance" in f.message
    assert f.fixes[0].assignments == ("block:2.pm_stagger_time=500",)
    after = {x.rule for x in apply_first_fix(tmp_path, _pm_pair(), "M-PM-003")}
    assert "M-PM-003" not in after


def test_M_PM_003_silent():
    assert "M-PM-003" not in rules_fired(_pm_pair(stagger_b=500))
    assert "M-PM-003" not in rules_fired(_pm_pair(k=2))        # no redundancy to lose
    series = series_spec(block("A", WEAROUT, uses_pm=True, pm_freq=1000),
                         block("B", WEAROUT, uses_pm=True, pm_freq=1000))
    assert "M-PM-003" not in rules_fired(series)


def test_M_PM_004_fires_and_is_silent():
    life = build_mean = 4000 * 0.8872638175            # Weibull(2.5, 4000) mean
    assert build_mean > 0
    late = series_spec(block("A", WEAROUT, uses_pm=True, pm_freq=3.1 * life,
                             pm_stagger_time=3.1 * life - 100))
    assert one(late, "M-PM-004").evidence["mean_life"] == pytest.approx(life, rel=1e-6)
    soon = series_spec(block("A", WEAROUT, uses_pm=True, pm_freq=2.9 * life))
    assert "M-PM-004" not in rules_fired(soon)
    random_block = series_spec(block("A", RANDOM, uses_pm=True, pm_freq=50000,
                                     pm_stagger_time=49000))
    assert "M-PM-004" not in rules_fired(random_block)


def _pm_cold(stress=0.0, *, k=1, k_star=1):
    spec = parallel_spec(
        block("A", WEAROUT, uses_pm=True, pm_freq=1000,
              standby_stress=stress),
        block("B", WEAROUT))
    join = next(n for n in spec["nodes"] if n["name"] == "Join")
    join.update({"cold": 1, "k": k, "k_star": k_star})
    return spec


def test_M_PM_005_fires_on_an_unstressed_standby_unit():
    f = one(_pm_cold(), "M-PM-005")
    assert f.targets[0].name == "A"
    assert f.targets[0].field == "standby_stress"
    assert f.evidence["pm_freq"] == 1000.0
    assert f.evidence["standby_stress"] == 0.0
    assert f.basis == "exact" and f.severity == "warning"
    assert "maintenance clock does not advance" in f.message
    assert f.fixes[0].assignments == ("block:1.standby_stress=0.001",)


def test_M_PM_005_silent_when_the_clock_can_advance():
    assert "M-PM-005" not in rules_fired(_pm_cold(stress=0.001))
    assert "M-PM-005" not in rules_fired(_pm_cold(k=2, k_star=2))
    assert "M-PM-005" not in rules_fired(_pm_cold(k_star=2))
    no_pm = _pm_cold()
    no_pm["blocks"][0]["uses_pm"] = False
    assert "M-PM-005" not in rules_fired(no_pm)
    hot = _pm_cold()
    next(n for n in hot["nodes"] if n["name"] == "Join")["cold"] = 0
    assert "M-PM-005" not in rules_fired(hot)


def test_M_PM_005_fix_clears_it(tmp_path):
    after = apply_first_fix(tmp_path, _pm_cold(), "M-PM-005")
    assert "M-PM-005" not in {x.rule for x in after}


# ---- set-up --------------------------------------------------------------------

def _runs(n):
    return series_spec(block("A"), experiment={"trials": n, "termination_type": "TimeSim",
                                               "term_condition": 8760})


def test_M_EXP_001_and_002(tmp_path):
    assert one(_runs(9), "M-EXP-001").severity == "warning"
    assert one(_runs(10), "M-EXP-002").severity == "advice"
    assert one(_runs(29), "M-EXP-002").evidence == {"runs": 29}
    fired = rules_fired(_runs(30))
    assert "M-EXP-001" not in fired and "M-EXP-002" not in fired
    after = {x.rule for x in apply_first_fix(tmp_path, _runs(3), "M-EXP-001")}
    assert not after & {"M-EXP-001", "M-EXP-002"}


def test_M_CAP_001_fires_and_is_silent():
    exp = {"trials": 200, "termination_type": "TimeSim", "term_condition": 8760,
           "analyses": ["capacity"]}
    no_flow = series_spec(block("A"), experiment=exp, system={"flow_generated": 0})
    assert "M-CAP-001" in rules_fired(no_flow)
    flow = series_spec(block("A"), experiment=exp, system={"flow_generated": 100})
    assert "M-CAP-001" not in rules_fired(flow)
    off = series_spec(block("A"), system={"flow_generated": 0})
    assert "M-CAP-001" not in rules_fired(off)


# ---- the whole catalogue -------------------------------------------------------

def test_a_sound_model_is_quiet():
    spec = parallel_spec(block("A", WEAROUT, uses_pm=True, pm_freq=2000),
                         block("B", WEAROUT, uses_pm=True, pm_freq=2000, pm_stagger_time=1000))
    assert rules_fired(spec) == {"M-SPR-001"}


def test_validation_issues_are_carried_over():
    spec = series_spec(block("A", fail_dist="Weibull", fail_params=[-1, 100, 0]))
    try:
        rbd = build.build_from_spec(spec)
    except Exception:  # noqa: BLE001 - the builder may refuse the bad value outright
        pytest.skip("builder refuses the invalid parameter before validation")
    hits = [f for f in advise_model(rbd) if f.rule == "M-VAL-000"]
    assert hits and hits[0].severity == "error" and hits[0].targets[0].name == "A"


def test_blocks_that_share_a_name_are_told_apart():
    """G16: two unnamed blocks gave two identical Advisor lines."""
    from pathlib import Path

    from raptor.api.advisor import advise_model
    from raptor.api.advisor.context import _distinct_names
    from raptor.core.fileio.rbd import load_rbd

    rows = _distinct_names([{"id": 3, "name": None}, {"id": 4, "name": "Pump"},
                            {"id": 5, "name": "Pump"}, {"id": 6, "name": "Valve"}], "block")
    assert [r["name"] for r in rows] == ["block 3", "Pump (block 4)", "Pump (block 5)", "Valve"]
    gold = Path(__file__).resolve().parents[2] / "golden" / "TwoBlockRedundancy" / "input.rbd"
    messages = [f.message for f in advise_model(load_rbd(str(gold)))]
    assert len(messages) == len(set(messages))


def test_unlimited_spares_are_not_noted_when_no_block_is_repaired():
    """U29: Lantern1's blocks are never repaired, so they draw no spare."""
    from pathlib import Path

    from raptor.api.advisor import advise_model as advise
    from raptor.core.fileio.model_file import load_model_file

    models = Path(__file__).resolve().parents[3] / "new_docs" / "models"
    rules = {f.rule for f in advise(load_model_file(models / "Lantern1.rbds"))}
    assert "M-SPR-001" not in rules
    assert "M-SPR-001" in {f.rule for f in advise(load_model_file(models / "Van1.rbds"))}


def test_a_validation_finding_about_any_element_can_be_shown():
    """U30: only blocks got a target, so overlapping nodes or events had no
    Show and could not be found one after another."""
    from raptor.api.advisor.context import ModelContext
    from raptor.api.advisor.rules_model.legacy_validate import validation
    from raptor.api.validate import Issue

    issues = [Issue("warning", "Node 7 'Vote'", "is drawn on top of Block 'A', hiding it; "
                    "move one of them apart or run Auto Layout."),
              Issue("warning", "Event 3 'Storm'", "has no failure probability")]
    found = list(validation(ModelContext(object(), validation=issues)))
    assert [(f.targets[0].kind, f.targets[0].id) for f in found] == [("node", 7), ("event", 3)]
    assert found[0].title == "Elements on top of each other"
    assert found[1].title == "Validation warning"
