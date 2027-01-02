"""What an affected element is down because of, and going back a step."""
from __future__ import annotations

import random
from pathlib import Path

import pytest

from raptor.core.engine.errors import UnrunnableModel
from raptor.core.engine.fev import FevSession
from raptor.core.engine.fev_causes import FevCauses
from raptor.core.engine.fev_history import FevHistory
from raptor.core.engine.fmeca import fmeca_entries
from raptor.core.fileio.model_file import load_model_file
from raptor.core.model import BlockStatus, LinkStatus

ROOT = Path(__file__).resolve().parents[2]
SOLAR = ROOT / "new_docs" / "models" / "SolarFarm1.rbds"
MODELS = [SOLAR, *(ROOT / "tests" / "golden" / name / "input.rbd" for name in (
    "Capacity2", "FevPhasing3", "FevSpaceStation", "HierarchyExample",
    "SpaceStation", "TwoBlockRedundancy")),
          *(ROOT / "new_docs" / "models" / f"{name}.rbds"
            for name in ("WindFarm9", "SolarFarmString"))]


def _session(path: Path) -> FevSession:
    try:
        return FevSession(load_model_file(str(path)))
    except UnrunnableModel as problem:       # pragma: no cover
        pytest.skip(str(problem))


def _down(session: FevSession) -> list[tuple[str, int]]:
    lists = fmeca_entries(session)
    return [(kind, oid) for key in ("down_nodes", "down_subsystems")
            for _name, kind, oid in lists[key]]


@pytest.mark.parametrize("path", MODELS, ids=lambda p: p.parent.name + p.stem)
def test_without_its_causes_a_down_element_works(path):
    """The causes are complete: fail all but those, and it is not down. And
    they are failures: none is an element that works."""
    session = _session(path)
    causes = FevCauses(session.model)
    rng = random.Random(891)
    ids = list(session.model.blocks_by_id)
    depends = any(b.dependency_num for b in session.model.blocks_by_id.values())
    checked = 0
    for _trial in range(12):
        session.refresh_all()
        failed = [b for b in rng.sample(ids, min(len(ids), rng.randint(1, 9)))
                  if session.model.blocks_by_id[b].op_status == BlockStatus.RUNNING]
        for block in failed:
            if session.model.blocks_by_id[block].op_status == BlockStatus.RUNNING:
                session.click_block(block)
        down = {key: causes.of(*key) for key in _down(session)}
        for key, found in list(down.items())[:6]:
            assert found or depends, (key, failed)
            assert all(kind != "node" for kind, _oid in found)
            checked += bool(found)
            if depends:
                continue        # the others can bring the cause down again
            others = [b for b in failed if ("block", b) not in found]
            session.refresh_all()
            for block in others:
                if session.model.blocks_by_id[block].op_status == BlockStatus.RUNNING:
                    session.click_block(block)
            assert key not in _down(session), (key, found, failed)
    assert checked


def test_a_station_names_the_failures_inside_it():
    session = _session(SOLAR)
    session.click_block(session.block_by_name("Comb_07_01").id)
    session.click_block(session.block_by_name("Inverter_09").id)
    station = next(h.id for h in session.model.hiers_by_id.values()
                   if h.name == "Station_07")
    found = FevCauses(session.model).of("hier", station)
    assert [session.model.blocks_by_id[i].name for _kind, i in found] == ["Comb_07_01"]


@pytest.mark.parametrize("path", MODELS, ids=lambda p: p.parent.name + p.stem)
def test_going_back_restores_every_state_exactly(path):
    session = _session(path)
    history = FevHistory(session)
    rng = random.Random(891)
    ids = list(session.model.blocks_by_id)
    trail = [((), session.snapshot())]
    for _step in range(25):
        name, args = rng.choice(
            [("click_block", (rng.choice(ids),))] * 5
            + ([("next_phase", ()), ("refresh_phase", ())] if session.phased else []))
        if history.do(name, *args):
            trail.append((history.actions, session.snapshot()))
        session.capacity()
    for actions, state in reversed(trail):
        history.restore(actions)
        assert session.snapshot() == state
    before = session.snapshot()
    history.usual_flow()                     # looks, and leaves no trace
    assert session.snapshot() == before


def test_an_action_that_changes_nothing_is_not_a_step():
    session = _session(SOLAR)
    history = FevHistory(session)
    assert history.do("refresh_all") is False
    assert history.do("click_block", session.block_by_name("Comb_07_01").id)
    assert len(history.actions) == 1
    assert history.do("refresh_all") and history.actions == ()


def test_the_usual_flow_is_that_of_the_phase_with_everything_working():
    session = _session(SOLAR)
    history = FevHistory(session)
    first = history.usual_flow()
    history.do("next_phase")
    history.do("click_block", session.block_by_name("Inverter_09").id)
    state = session.snapshot()
    other = history.usual_flow()
    assert session.snapshot() == state and session.phase_number == 2
    assert other is history.usual_flow()     # worked out once for each phase
    assert first.keys() == other.keys()


def test_what_works_or_is_unknown_has_no_causes():
    session = _session(SOLAR)
    causes = FevCauses(session.model)
    station = next(iter(session.model.hiers_by_id))
    assert causes.of("hier", station) == []
    assert causes.of("hier", 999_999) == []


@pytest.mark.parametrize(("model", "dependent", "kind", "failed"), [
    ("MotorDemo", "Armature", "block", "PowerSupply"),
    ("LadL4Block", "S2B1", "block", "S1B4"),
    ("EventDepProbe", 4, "event", "GateEvt"),    # two are called "unnamed"
])
def test_an_induced_state_is_due_to_what_it_depends_on(
        model, dependent, kind, failed):
    session = _session(ROOT / "tests" / "golden" / model / "input.rbd")
    elements = (session.model.blocks_by_id if kind == "block"
                else session.model.events_by_id)
    cause = next(e for e in elements.values() if e.name == failed)
    (session.click_block if kind == "block" else session.click_event)(cause.id)
    block = (session.block_by_name(dependent) if isinstance(dependent, str)
             else session.model.blocks_by_id[dependent])
    assert block.run_state.fev_induced_by_dependency
    node = session.model.links_by_id[block.downstream_link_id].landing_node_id
    causes = FevCauses(session.model)
    assert causes.of("block", block.id) == [(kind, cause.id)]
    assert causes.of("node", node) == [(kind, cause.id)]


@pytest.mark.parametrize("path", MODELS, ids=lambda p: p.parent.name + p.stem)
def test_a_link_that_is_not_up_names_failures_only(path):
    """Of each link: nothing while it is up, and else elements that failed."""
    session = _session(path)
    model = session.model
    rng = random.Random(587)
    named = 0
    for _trial in range(6):
        session.refresh_all()
        for block in rng.sample(list(model.blocks_by_id),
                                min(2, len(model.blocks_by_id))):
            session.click_block(block)
        causes = FevCauses(model)
        for number, link in model.links_by_id.items():
            found = causes.of_link(number)
            assert len(found) == len(set(found))
            if link.status == LinkStatus.UP:
                assert found == []
            named += bool(found)
            for kind, oid in found:
                if kind == "block":
                    assert model.blocks_by_id[oid].op_status != BlockStatus.RUNNING
                else:
                    assert kind == "event"
    assert named


def test_the_link_out_of_a_failed_block_names_it():
    session = _session(SOLAR)
    block = session.block_by_name("Comb_07_01")
    session.click_block(block.id)
    assert FevCauses(session.model).of_link(block.downstream_link_id) \
        == [("block", block.id)]
