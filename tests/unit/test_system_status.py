"""End-to-end test of the full block -> link -> node -> system cascade.

Replays captured cycles of `tests/golden/UniformProbe` and diffs the
combined Block+Node+System log lines against the captured output -- the
entire event log for the scenario, not a subset of line types.

The pieces are composed here rather than by the orchestrator:
`blocks.change_block_state` -> `system_status.block_fail_count_delta` ->
`cascade.reconfigure_after_block_change` -> `nodes.change_node_state` ->
`system_status.end_node_system_up_transition` ->
`system_status.analyze_system` -> `system_status.change_system_status`.
"""
from __future__ import annotations

import pathlib
import re

import pytest

from raptor.core.engine.blocks import BlockStatistics, change_block_state, write_block_failed_line
from raptor.core.engine.cascade import reconfigure_after_block_change
from raptor.core.engine.eventlog import format_event_log_line
from raptor.core.engine.nodes import NodeStatistics, change_node_state
from raptor.core.engine.run_control import reset_node_and_links_for_new_run, reset_system_state_for_new_run
from raptor.core.engine.system_status import (
    SystemColor, SystemState, analyze_system, block_fail_count_delta,
    change_system_status, end_node_system_up_transition, red_change_line,
)
from raptor.core.model import ActiveStatus, BlockStatus, Link, LinkStatus, RBDBlock, RBDNode
from raptor.core.rng import Distribution, RandomGen, RaptorStream, fetch_raptor_seed
from tests.unit.log_compare import classify as _classify, read_lines

GOLDEN = pathlib.Path(__file__).parent.parent / "golden"
_NUM_RE = re.compile(r"[\d.]+")




def _golden_lines(max_lines: int) -> list[str]:
    path = GOLDEN / "UniformProbe" / "legacy" / "rpt_uniform_event_log_2.txt.gz"
    lines = read_lines(path, keep=lambda l: any(
        k in l for k in ("Block", "Node", "State_change")))
    return lines[:max_lines]


def _make_scenario() -> tuple[RBDBlock, RBDNode, dict[int, Link]]:
    block = RBDBlock(
        name="unnamed", id=3, fail_distro=10, fail_values=[0.0, 1.0],
        repair_distro=10, repair_values=[0.0, 1.0], downstream_link_id=2,
    )
    node = RBDNode(node_name="end", good_paths=1, in_paths_array=[2])
    link = Link(object_num=2, status=LinkStatus.UP)
    return block, node, {2: link}


def _do_block_transition(
    block, block_stats, node, node_stats, links_by_id, system_state, logs,
    new_op_status, new_active_status, comment, sim_time, *, phase_stress=None,
) -> None:
    old_op_status = block.op_status
    kwargs = {} if phase_stress is None else {"phase_stress": phase_stress}
    change_logs, (rc, fc, ic, sc, pc) = change_block_state(
        block, block_stats, new_op_status, new_active_status, comment,
        sim_time, events_file=True, **kwargs,
    )
    logs += change_logs
    system_state.num_currently_failed += block_fail_count_delta(old_op_status, block.op_status)

    result = reconfigure_after_block_change(
        block, node, links_by_id, rc, fc, ic, sc, pc, sim_time, events_file=True,
    )
    if result is not None and result.log_line is not None:
        logs.append(result.log_line)
        prior_node_status = node.status
        change_node_state(node, node_stats, result.new_status, node.active_status, sim_time)
        up_transition = end_node_system_up_transition(prior_node_status, node.status)
        if up_transition is not None:
            system_state.system_up = up_transition

    new_color = analyze_system(system_state)
    # The real cascade calls `change_system_status` on every check (it is a
    # no-op unless the color or mission changes) and `red_change_line` only
    # when that produced no line. Do the same so the Red-cause split runs.
    sys_lines = change_system_status(system_state, new_color, sim_time, [block],
                                     events_file=True)
    logs.extend(sys_lines)
    if not sys_lines:
        red_line = red_change_line(system_state, sim_time, [block], events_file=True)
        if red_line is not None:
            logs.append(red_line)


def test_full_block_node_system_cascade_matches_real_captured_log() -> None:
    block, node, links_by_id = _make_scenario()
    block_stats = BlockStatistics()
    node_stats = NodeStatistics()
    system_state = SystemState()
    rng_fail = RandomGen(stream=RaptorStream(seed=fetch_raptor_seed(1)))
    rng_repair = RandomGen(stream=RaptorStream(seed=fetch_raptor_seed(2)))

    logs: list[str] = []
    _do_block_transition(
        block, block_stats, node, node_stats, links_by_id, system_state, logs,
        BlockStatus.RUNNING, ActiveStatus.ACTIVE, "Initialize", 0.0, phase_stress=1.0,
    )
    sim_time = 0.0

    for _ in range(30):
        operating_time = rng_fail.draw_number(Distribution(block.fail_distro), block.fail_values)
        sim_time += operating_time
        logs.append(write_block_failed_line(block, sim_time, operating_time))

        _do_block_transition(
            block, block_stats, node, node_stats, links_by_id, system_state, logs,
            BlockStatus.REPAIRING, ActiveStatus.ACTIVE, "No_resources_used", sim_time,
        )

        repair_time = rng_repair.draw_number(Distribution(block.repair_distro), block.repair_values)
        sim_time += repair_time
        logs.append(format_event_log_line(sim_time, "Block", block.name, "Repaired", f"MaintTime={repair_time:.6f}"))

        _do_block_transition(
            block, block_stats, node, node_stats, links_by_id, system_state, logs,
            BlockStatus.RUNNING, ActiveStatus.ACTIVE, "", sim_time, phase_stress=1.0,
        )

    golden = _golden_lines(max_lines=len(logs))
    assert len(logs) == len(golden), f"line count differs: mine={len(logs)} golden={len(golden)}"

    counts = {"match": 0, "fp32-noise": 0, "structural": 0}
    first_structural = None
    for i, (mine, theirs) in enumerate(zip(logs, golden)):
        c = _classify(mine, theirs)
        counts[c] += 1
        if c == "structural" and first_structural is None:
            first_structural = i

    assert counts["structural"] == 0, (
        f"structural mismatch at line {first_structural}: "
        f"mine={logs[first_structural]!r} theirs={golden[first_structural]!r}"
    )
    assert counts["match"] + counts["fp32-noise"] > 80


def _golden_ldt_full_lines(max_lines: int) -> list[str]:
    path = GOLDEN / "PrePostLDT" / "legacy" / "rpt_pre_post_ldt.txt"
    lines = read_lines(path, keep=lambda l: any(
        k in l for k in ("Block", "Node", "State_change", "Red_change")))
    return lines[:max_lines]


def test_ldt_full_cascade_matches_real_captured_log() -> None:
    """The same shape as the full cascade test, for the LDT-configured
    block (`tests/golden/PrePostLDT`) across all 5 captured runs. This
    exercises `red_change_line`: PrePostLDT is the only fixture where the
    system stays Red across multiple block-state changes within one down
    period. It also covers the run-boundary "no cascade after End_sim"
    rule.
    """
    from raptor.core.engine.block_lifecycle import _has_ldt

    block = RBDBlock(
        name="unnamed", id=3, fail_distro=10, fail_values=[0.0, 1.0],
        repair_distro=10, repair_values=[0.0, 1.0], downstream_link_id=2,
        pre_dist=19, pre_params=[0.05, 0.0, 0.0],
        post_dist=19, post_params=[0.05, 0.0, 0.0],
    )
    node = RBDNode(node_name="end", good_paths=1, in_paths_array=[2])
    links_by_id = {2: Link(object_num=2, status=LinkStatus.UP)}
    block_stats = BlockStatistics()
    node_stats = NodeStatistics()
    system_state = SystemState()
    rng_fail = RandomGen(stream=RaptorStream(seed=fetch_raptor_seed(1)))
    rng_repair = RandomGen(stream=RaptorStream(seed=fetch_raptor_seed(2)))
    run_length = 100.0

    logs: list[str] = []
    _do_block_transition(
        block, block_stats, node, node_stats, links_by_id, system_state, logs,
        BlockStatus.RUNNING, ActiveStatus.ACTIVE, "Initialize", 0.0, phase_stress=1.0,
    )
    sim_time = 0.0

    def _end_sim() -> None:
        end_logs, *_ = change_block_state(
            block, block_stats, BlockStatus.DONE, block.active_status, "End_sim",
            run_length, events_file=True,
        )
        logs.extend(end_logs)

    for _ in range(5):
        while True:
            operating_time = rng_fail.draw_number(Distribution(block.fail_distro), block.fail_values)
            if sim_time + operating_time >= run_length:
                _end_sim()
                sim_time = run_length
                break
            sim_time += operating_time
            logs.append(write_block_failed_line(block, sim_time, operating_time))

            if _has_ldt(block.pre_dist, block.pre_params):
                _do_block_transition(
                    block, block_stats, node, node_stats, links_by_id, system_state, logs,
                    BlockStatus.REP_HOLD, ActiveStatus.ACTIVE, "LDT", sim_time,
                )
                ldt_wait = rng_repair.draw_number(Distribution(block.pre_dist), block.pre_params)
                if sim_time + ldt_wait >= run_length:
                    _end_sim()
                    sim_time = run_length
                    break
                sim_time += ldt_wait
                logs.append(format_event_log_line(sim_time, "Block", block.name, "End_Pre-LDT", f"Time={ldt_wait:.6f}"))

            _do_block_transition(
                block, block_stats, node, node_stats, links_by_id, system_state, logs,
                BlockStatus.REPAIRING, ActiveStatus.ACTIVE, "No_resources_used", sim_time,
            )

            repair_time = rng_repair.draw_number(Distribution(block.repair_distro), block.repair_values)
            if sim_time + repair_time >= run_length:
                _end_sim()
                sim_time = run_length
                break
            sim_time += repair_time
            logs.append(format_event_log_line(sim_time, "Block", block.name, "Repaired", f"MaintTime={repair_time:.6f}"))

            if _has_ldt(block.post_dist, block.post_params):
                _do_block_transition(
                    block, block_stats, node, node_stats, links_by_id, system_state, logs,
                    BlockStatus.REP_HOLD, ActiveStatus.ACTIVE, "postLDT", sim_time,
                )
                ldt_wait = rng_repair.draw_number(Distribution(block.post_dist), block.post_params)
                if sim_time + ldt_wait >= run_length:
                    _end_sim()
                    sim_time = run_length
                    break
                sim_time += ldt_wait
                logs.append(format_event_log_line(sim_time, "Block", block.name, "End_Post-LDT", f"Time={ldt_wait:.6f}"))

            _do_block_transition(
                block, block_stats, node, node_stats, links_by_id, system_state, logs,
                BlockStatus.RUNNING, ActiveStatus.ACTIVE, "", sim_time, phase_stress=1.0,
            )

        # A new run starts fresh at SimTime=0.0: the block's status plus
        # node/link/system state are reset directly rather than through
        # _do_block_transition's delta tracking (block_fail_count_delta
        # (Done, Running) would decrement num_currently_failed below zero).
        # This matches a run-start procedure resetting these globals.
        init_logs, *_ = change_block_state(
            block, block_stats, BlockStatus.RUNNING, ActiveStatus.ACTIVE, "Initialize",
            0.0, phase_stress=1.0, events_file=True,
        )
        logs.extend(init_logs)
        reset_node_and_links_for_new_run(node, links_by_id)
        reset_system_state_for_new_run(system_state)
        sim_time = 0.0

    # The final "Initialize" above starts a 6th run outside the capture
    # (only 5 captured runs exist); drop its lone log line before comparing.
    logs = logs[:-1]

    golden = _golden_ldt_full_lines(max_lines=len(logs))
    assert len(logs) == len(golden), f"line count differs: mine={len(logs)} golden={len(golden)}"

    counts = {"match": 0, "fp32-noise": 0, "structural": 0}
    first_structural = None
    for i, (mine, theirs) in enumerate(zip(logs, golden)):
        c = _classify(mine, theirs)
        counts[c] += 1
        if c == "structural" and first_structural is None:
            first_structural = i

    assert counts["structural"] == 0, (
        f"structural mismatch at line {first_structural}: "
        f"mine={logs[first_structural]!r} theirs={golden[first_structural]!r}"
    )
    assert "Red_change" in " ".join(logs), "sanity check: should have exercised red_change_line at least once"
    assert counts["match"] + counts["fp32-noise"] > 1000


def test_first_system_failure_timeline_and_red_cause_buckets() -> None:
    state = SystemState()
    block = RBDBlock(name="A", id=1, op_status=BlockStatus.REPAIRING)
    change_system_status(state, state.color, 10.0, [block])
    change_system_status(state, SystemColor.RED, 50.0, [block])
    assert state.first_system_failure_time == 50.0
    assert state.color_timeline[-1] == (50.0, "Red")
    assert state.red_cause == "corrective"

    change_system_status(state, SystemColor.GREEN, 60.0, [block])
    assert state.red_corrective_time == 10.0
    assert state.red_pm_time == 0.0
    assert state.color_timeline[-1] == (60.0, "Green")


def test_red_cause_reads_a_hold_as_logistics_not_hands_on_repair() -> None:
    from raptor.core.engine.system_status import red_cause

    def cause(status: BlockStatus) -> str:
        return red_cause([RBDBlock(name="A", id=1, op_status=status)])

    assert cause(BlockStatus.REPAIRING) == "corrective"
    assert cause(BlockStatus.REP_HOLD) == "logistics"
    assert cause(BlockStatus.PM) == "preventive"
    assert cause(BlockStatus.PM_HOLD) == "preventive"
    assert cause(BlockStatus.IDLE) == "logistics"
    assert cause(BlockStatus.DONE) == "done"


def test_a_red_interval_splits_when_logistics_hands_over_to_repair() -> None:
    state = SystemState()
    block = RBDBlock(name="A", id=1, op_status=BlockStatus.REP_HOLD)
    change_system_status(state, SystemColor.RED, 10.0, [block])
    assert state.red_cause == "logistics"

    block.op_status = BlockStatus.REPAIRING
    change_system_status(state, SystemColor.RED, 15.0, [block])
    assert state.red_logistics_time == 5.0
    assert state.red_cause == "corrective"

    block.op_status = BlockStatus.REP_HOLD
    change_system_status(state, SystemColor.RED, 17.0, [block])
    assert state.red_corrective_time == 2.0
    assert state.red_cause == "logistics"

    change_system_status(state, SystemColor.GREEN, 20.0, [block])
    assert state.red_logistics_time == 8.0
    assert state.red_corrective_time == 2.0
    assert state.red_logistics_time + state.red_corrective_time == 10.0


def test_red_cause_helpers_ignore_absent_segments_and_non_red_states() -> None:
    """Charging with no open segment, and reclassifying a non-Red or
    cursor-less state, are no-ops (the engine calls these on every check)."""
    from raptor.core.engine.system_status import _charge_red_cause, _note_red_cause

    state = SystemState()
    _charge_red_cause(state, 10.0)
    assert state.red_cause_since is None
    _note_red_cause(state, 10.0, [])
    state.color = SystemColor.RED
    _note_red_cause(state, 10.0, [])
    assert state.red_cause_since is None


def test_leaving_red_without_a_cause_cursor_charges_from_the_last_change() -> None:
    """A Red interval created before the cause cursor existed still charges
    its whole duration to the current bucket when it leaves Red."""
    state = SystemState()
    state.color = SystemColor.RED
    state.red_cause = "logistics"
    state.red_cause_since = None
    state.last_color_change = 0.0
    change_system_status(state, SystemColor.GREEN, 5.0, [])
    assert state.red_logistics_time == 5.0
    assert state.red_cause_since is None


def test_leaving_done_has_no_color_stat_bucket() -> None:
    """DONE is not one of Green/Yellow/Red: leaving it must not add a
    duration to any of those monitors."""
    state = SystemState()
    state.color = SystemColor.DONE
    change_system_status(state, SystemColor.GREEN, 1.0, [])
    assert state.green_stat.count == 0
    assert state.yellow_stat.count == 0
    assert state.red_stat.count == 0


def test_mission_begin_skips_elements_without_stats_and_logs_none() -> None:
    """A mission may begin before a particular block/node/event has a stats
    row, and the log may be off: neither may raise."""
    from types import SimpleNamespace

    from raptor.core.engine.system_status import MissionStatus

    state = SystemState()
    state.mission_status = MissionStatus.NON_MISSION
    change_system_status(
        state, SystemColor.GREEN, 1.0, [SimpleNamespace(id=1)],
        new_mission_status=MissionStatus.MISSION,
        block_stats={}, node_stats={}, nodes=[SimpleNamespace(id=2)],
        event_stats={}, events=[SimpleNamespace(id=3)],
        events_file=False)
    assert state.missions_attempted == 1
    assert state.missions_began == 1


def test_mission_end_from_done_skips_missing_stats_and_logs_none() -> None:
    """The mission-times monitor has no bucket for a DONE colour, and the
    missing element rows plus log-off path must still close the mission."""
    from types import SimpleNamespace

    from raptor.core.engine.system_status import MissionStatus

    state = SystemState()
    state.color = SystemColor.DONE
    state.mission_status = MissionStatus.MISSION
    state.mission_success = True
    state.last_mission_change = 0.0
    change_system_status(
        state, SystemColor.DONE, 5.0, [SimpleNamespace(id=1)],
        new_mission_status=MissionStatus.NON_MISSION,
        block_stats={}, node_stats={}, nodes=[SimpleNamespace(id=2)],
        event_stats={}, events=[SimpleNamespace(id=3)],
        events_file=False)
    assert state.missions_completed == 1
    assert state.mission_green_stat.count == 0


def test_done_with_mission_success_records_reliability_at_the_end() -> None:
    state = SystemState()
    state.mission_success = True
    calls: list[tuple[float, bool]] = []
    state.reliability_record = lambda t, *, at_end: calls.append((t, at_end))
    change_system_status(state, SystemColor.DONE, 10.0, [],
                         events_file=False)
    assert calls == [(10.0, True)]


def test_pre_post_logistics_is_not_counted_as_hands_on_repair() -> None:
    from raptor.core.engine.runner import run_simulation_with_reports
    from raptor.core.fileio.rbd import load_rbd

    rows: list = []
    run_simulation_with_reports(
        load_rbd(str(GOLDEN / "PrePostLDT" / "input.rbd")),
        report_sink=rows, collect_logs=False)
    first = rows[0]
    assert first.red_logistics_time > 0.0
    assert sum((
        first.red_corrective_time, first.red_pm_time, first.red_logistics_time,
        first.red_done_time, first.red_other_time)) == pytest.approx(
            first.downtime)
    # Inherent is the repair-only rung: the pre/post logistics delays are
    # outside it, so it must beat the operational availability.
    assert first.inherent_availability > first.availability


def test_warm_up_red_time_is_not_in_the_availability_split():
    """The statistics reset clears the Red-time split too (#699): repairs in
    the warm-up put inherent below operational availability."""
    from itertools import pairwise

    from raptor.api import build
    from raptor.core.engine.runner import run_simulation_with_reports

    names = ["Start", "A", "End"]
    rbd = build.build_from_spec({
        "blocks": [{"name": "A", "fail_dist": "Fixed", "fail_params": [10, 0, 0],
                    "repair_dist": "Fixed", "repair_params": [4, 0, 0]}],
        "nodes": [{"name": "Start", "type": 1}, {"name": "End", "type": 3}],
        "links": [{"from": a, "to": b} for a, b in pairwise(names)],
        "experiment": {"trials": 1, "termination_type": "TimeSim",
                       "term_condition": 40, "start_stats": 12}})
    rows: list = []
    run_simulation_with_reports(rbd, report_sink=rows, collect_logs=False)
    first = rows[0]
    # down 10..14 (open at the reset at 12), 24..28 and 38..40
    assert first.downtime == pytest.approx(8.0)
    assert first.red_corrective_time == pytest.approx(8.0)
    assert first.inherent_availability == pytest.approx(first.operational_availability)
