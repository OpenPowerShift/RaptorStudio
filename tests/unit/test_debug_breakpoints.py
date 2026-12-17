"""Core structured breakpoints: refs, edge firing, counters and persistence."""
from __future__ import annotations

from dataclasses import dataclass, field

from raptor.core.debug.advance import AdvancePolicy, advance
from raptor.core.debug.breakpoints import (
    BreakpointMode, BreakpointPlan, BreakpointSpec,
    runtime_for, validate_spec,
)
from raptor.core.debug.refs import ElementKind, ElementRef, canonical_state
from raptor.core.debug import store
from raptor.core.model import BlockStatus, EventStatus, NodeStatus


@dataclass
class _Block:
    id: int
    name: str
    op_status: BlockStatus = BlockStatus.RUNNING


@dataclass
class _Event:
    id: int
    name: str
    op_status: EventStatus = EventStatus.ARMED


@dataclass
class _Node:
    id: int
    node_name: str
    status: NodeStatus = NodeStatus.ALL_UP


@dataclass
class _Hier:
    id: int
    name: str
    status: NodeStatus = NodeStatus.ALL_UP


@dataclass
class _Model:
    blocks_by_id: dict[int, _Block] = field(default_factory=dict)
    nodes_by_id: dict[int, _Node] = field(default_factory=dict)
    events_by_id: dict = field(default_factory=dict)
    hiers_by_id: dict[int, _Hier] = field(default_factory=dict)
    links_by_id: dict = field(default_factory=dict)


class _Session:
    def __init__(self, model: _Model):
        self.model = model
        self.time = 0.0
        self.run_index = 0
        self.logs: list[str] = []

    def step(self):
        self.time += 1
        self.logs.append(f"{self.time}\tBlock\tA\tRunning")
        return True


def _block_ref(bid=1, name="Pump_A"):
    return ElementRef(ElementKind.BLOCK, bid, name, name)


def test_state_aliases_accept_canvas_labels():
    assert canonical_state(ElementKind.NODE, "Good") == "AllUp"
    assert canonical_state(ElementKind.NODE, "Bad") == "Down"
    assert canonical_state(ElementKind.BLOCK, "Repairing") == "Repairing"


def test_enters_fires_on_the_transition_once():
    block = _Block(1, "Pump_A")
    session = _Session(_Model(blocks_by_id={1: block}))
    spec = BreakpointSpec(
        mode=BreakpointMode.ENTERS, targets=(_block_ref(),),
        state="Repairing")
    plan = BreakpointPlan.from_specs([spec])
    runtime = runtime_for(plan)
    prev = {("block", 1): "Running"}
    block.op_status = BlockStatus.REPAIRING
    hits = plan.evaluate(session, prev, {("block", 1): "Repairing"}, runtime)
    assert [h.name for h in hits] == ["Pump_A enters Repairing"]
    hits = plan.evaluate(session, {("block", 1): "Repairing"},
                         {("block", 1): "Repairing"}, runtime)
    assert hits == []
    assert runtime[spec.id].matched == 1


def test_ignore_first_counts_matches_but_does_not_pause():
    block = _Block(1, "Pump_A")
    session = _Session(_Model(blocks_by_id={1: block}))
    spec = BreakpointSpec(
        mode=BreakpointMode.ENTERS, targets=(_block_ref(),),
        state="Repairing", ignore_first=2)
    plan = BreakpointPlan.from_specs([spec])
    runtime = runtime_for(plan)
    previous = {("block", 1): "Running"}
    for _ in range(2):
        hits = plan.evaluate(session, previous,
                             {("block", 1): "Repairing"}, runtime)
        assert hits == []
        previous = {("block", 1): "Running"}
    hits = plan.evaluate(session, previous,
                         {("block", 1): "Repairing"}, runtime)
    assert len(hits) == 1
    assert runtime[spec.id].matched == 3
    assert runtime[spec.id].paused == 1


def test_any_changes_matches_each_changed_target():
    a, b = _Block(1, "A"), _Block(2, "B")
    session = _Session(_Model(blocks_by_id={1: a, 2: b}))
    spec = BreakpointSpec(
        mode=BreakpointMode.ANY_CHANGES,
        targets=(ElementRef(ElementKind.BLOCK, 1, "A"),
                 ElementRef(ElementKind.BLOCK, 2, "B")))
    plan = BreakpointPlan.from_specs([spec])
    runtime = runtime_for(plan)
    hits = plan.evaluate(
        session, {("block", 1): "Running", ("block", 2): "Running"},
        {("block", 1): "Repairing", ("block", 2): "Running"}, runtime)
    assert hits and "A" in hits[0].name


def test_all_state_is_edge_triggered():
    a, b = _Block(1, "A"), _Block(2, "B")
    session = _Session(_Model(blocks_by_id={1: a, 2: b}))
    spec = BreakpointSpec(
        mode=BreakpointMode.ALL_STATE,
        targets=(ElementRef(ElementKind.BLOCK, 1, "A"),
                 ElementRef(ElementKind.BLOCK, 2, "B")),
        state="Running")
    plan = BreakpointPlan.from_specs([spec])
    runtime = runtime_for(plan)
    plan.seed(session, runtime)
    current = {("block", 1): "Running", ("block", 2): "Running"}
    assert plan.evaluate(session, current, current, runtime) == []
    # A failure then repair makes the pair true again.
    runtime[spec.id].last_true = False
    hits = plan.evaluate(session, current, current, runtime)
    assert len(hits) == 1


def test_validate_rejects_mixed_state_kinds():
    spec = BreakpointSpec(
        mode=BreakpointMode.ALL_STATE,
        targets=(ElementRef(ElementKind.BLOCK, 1, "A"),
                 ElementRef(ElementKind.NODE, 2, "N")),
        state="Running")
    assert "one element kind" in (validate_spec(spec) or "")


def test_store_round_trip():
    spec = BreakpointSpec(
        mode=BreakpointMode.ENTERS, targets=(_block_ref(),),
        state="Repairing", ignore_first=2)
    raw = store.to_dict([spec], active=False)
    loaded, active = store.from_dict(raw)
    assert active is False
    assert loaded[0].mode is BreakpointMode.ENTERS
    assert loaded[0].targets[0].id == 1
    assert loaded[0].state == "Repairing"
    assert loaded[0].ignore_first == 2


def test_advance_stops_at_the_breakpoint_before_its_entry_limit():
    block = _Block(1, "Pump_A")
    session = _Session(_Model(blocks_by_id={1: block}))

    def step():
        session.time += 1
        block.op_status = BlockStatus.REPAIRING
        return True
    session.step = step
    spec = BreakpointSpec(
        mode=BreakpointMode.ENTERS, targets=(_block_ref(),),
        state="Repairing")
    plan = BreakpointPlan.from_specs([spec])
    result = advance(
        session, AdvancePolicy(plan=plan, runtime=runtime_for(plan),
                               max_entries=99))
    assert result.reason == "breakpoint"
    assert result.entries == 1
    assert result.hits[0].paused == 1


def test_advance_reports_the_entry_limit_when_no_breakpoint_fires():
    block = _Block(1, "Pump_A")
    session = _Session(_Model(blocks_by_id={1: block}))
    plan = BreakpointPlan.from_specs([BreakpointSpec(
        mode=BreakpointMode.ENTERS, targets=(_block_ref(),),
        state="Repairing")])
    result = advance(
        session, AdvancePolicy(plan=plan, runtime=runtime_for(plan),
                               max_entries=3))
    assert result.reason == "entry_limit"
    assert result.entries == 3


def test_debug_section_round_trips_through_rbds():
    from raptor.core.fileio.rbd import load_rbd
    from raptor.core.fileio.rbds import render_rbds, parse_rbds

    rbd = load_rbd("tests/golden/TwoBlockRedundancy/input.rbd")
    spec = BreakpointSpec(
        name="second block fails", mode=BreakpointMode.ENTERS,
        targets=(ElementRef(ElementKind.BLOCK, 4, "unnamed", "unnamed"),),
        state="Repairing", ignore_first=1)
    store.save(rbd, [spec], active=False)
    text = render_rbds(rbd)
    assert '"debug"' in text
    back = parse_rbds(text)
    loaded, active = store.load(back)
    assert active is False
    assert loaded[0].name == "second block fails"
    assert loaded[0].targets[0].id == 4
    assert loaded[0].ignore_first == 1


def test_plan_canonicalizes_a_user_state_alias():
    block = _Block(1, "Pump_A")
    session = _Session(_Model(blocks_by_id={1: block}))
    spec = BreakpointSpec(
        mode=BreakpointMode.ENTERS, targets=(_block_ref(),),
        state="repairing")
    plan = BreakpointPlan.from_specs([spec])
    assert plan.specs[0].state == "Repairing"
    hits = plan.evaluate(
        session, {("block", 1): "Running"},
        {("block", 1): "Repairing"}, runtime_for(plan))
    assert hits


def test_any_enters_fires_for_the_second_member_too():
    a, b = _Block(1, "A"), _Block(2, "B")
    session = _Session(_Model(blocks_by_id={1: a, 2: b}))
    spec = BreakpointSpec(
        mode=BreakpointMode.ANY_ENTERS,
        targets=(ElementRef(ElementKind.BLOCK, 1, "A"),
                 ElementRef(ElementKind.BLOCK, 2, "B")),
        state="Repairing")
    plan = BreakpointPlan.from_specs([spec])
    runtime = runtime_for(plan)
    prev = {("block", 1): "Running", ("block", 2): "Running"}
    hits = plan.evaluate(
        session, prev,
        {("block", 1): "Repairing", ("block", 2): "Running"}, runtime)
    assert len(hits) == 1
    hits = plan.evaluate(
        session,
        {("block", 1): "Repairing", ("block", 2): "Running"},
        {("block", 1): "Repairing", ("block", 2): "Repairing"}, runtime)
    assert len(hits) == 1


def test_a_malformed_target_entry_is_skipped_not_fatal():
    specs, active = store.from_dict({"breakpoints": [{
        "id": "x", "mode": "enters", "state": "Repairing",
        "targets": ["not a ref"]}]})
    assert active is True
    assert specs and specs[0].targets == ()


def test_failed_matches_repair_states_only():
    a, b, c = _Block(1, "A"), _Block(2, "B"), _Block(3, "C")
    session = _Session(_Model(blocks_by_id={1: a, 2: b, 3: c}))
    spec = BreakpointSpec(
        mode=BreakpointMode.ENTERS, targets=(_block_ref(),),
        state="Failed")
    plan = BreakpointPlan.from_specs([spec])
    for state in (BlockStatus.REPAIRING, BlockStatus.REP_HOLD):
        hits = plan.evaluate(
            session, {("block", 1): "Running"}, {("block", 1): state.value},
            runtime_for(plan))
        assert hits, state
    hits = plan.evaluate(
        session, {("block", 1): "Running"},
        {("block", 1): BlockStatus.DONE.value}, runtime_for(plan))
    assert hits == []


def test_multiple_states_round_trip():
    spec = BreakpointSpec(
        mode=BreakpointMode.ENTERS, targets=(_block_ref(),),
        state="Failed", states=("Failed", "Done", "Repairing"))
    raw = store.to_dict([spec], active=True)
    assert raw["breakpoints"][0]["states"] == ["Failed", "Done", "Repairing"]
    loaded, _active = store.from_dict(raw)
    assert loaded[0].effective_states() == ("Failed", "Done", "Repairing")


def test_failed_does_not_match_done():
    block = _Block(1, "ATS_A")
    session = _Session(_Model(blocks_by_id={1: block}))
    spec = BreakpointSpec(
        mode=BreakpointMode.ENTERS, targets=(_block_ref(),), state="Failed")
    plan = BreakpointPlan.from_specs([spec])
    hits = plan.evaluate(
        session, {("block", 1): "Running"}, {("block", 1): "Done"},
        runtime_for(plan))
    assert hits == []


def test_failed_matches_done_only_when_the_block_failed_without_repair():
    block = _Block(1, "Cell_Modem")
    session = _Session(_Model(blocks_by_id={1: block}))
    session.transition_comments = {1: "No_repair"}
    spec = BreakpointSpec(
        mode=BreakpointMode.ENTERS, targets=(_block_ref(),), state="Failed")
    plan = BreakpointPlan.from_specs([spec])
    hits = plan.evaluate(
        session, {("block", 1): "Running"}, {("block", 1): "Done"},
        runtime_for(plan))
    assert hits
    session.transition_comments = {1: "End_sim"}
    hits = plan.evaluate(
        session, {("block", 1): "Running"}, {("block", 1): "Done"},
        runtime_for(plan))
    assert hits == []


def test_an_any_state_event_watches_the_kickoff_failure():
    event = _Event(1, "P=0.53", EventStatus.FAILURE)
    session = _Session(_Model(events_by_id={1: event}))
    session.kickoff_previous_states = {("event", 1): "Armed"}
    spec = BreakpointSpec(
        mode=BreakpointMode.ANY_STATE,
        targets=(ElementRef(ElementKind.EVENT, 1, "P=0.53", "P=0.53"),),
        state="Failure")
    plan = BreakpointPlan.from_specs([spec])
    runtime = runtime_for(plan)
    plan.seed(session, runtime)
    hits = plan.evaluate_kickoff(session, runtime)
    assert hits and hits[0].paused == 1


def test_a_kickoff_event_can_be_checked_again_at_the_next_trial():
    event = _Event(1, "P=0.72", EventStatus.FAILURE)
    session = _Session(_Model(events_by_id={1: event}))
    session.kickoff_previous_states = {("event", 1): "Armed"}
    spec = BreakpointSpec(
        mode=BreakpointMode.ENTERS,
        targets=(ElementRef(ElementKind.EVENT, 1, "P=0.72", "P=0.72"),),
        state="Failure")
    plan = BreakpointPlan.from_specs([spec])
    runtime = runtime_for(plan)
    plan.seed(session, runtime)
    assert plan.evaluate_kickoff(session, runtime)
    assert plan.evaluate_kickoff(session, runtime) == []
    # The run loop clears this at each trial boundary before seeding again.
    runtime[spec.id].initial_checked = False
    runtime[spec.id].seeded = False
    plan.seed(session, runtime)
    assert plan.evaluate_kickoff(session, runtime)
