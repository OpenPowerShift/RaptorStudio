"""A pause waits for the last step of the instant in hand, and a new run
starts with no hierarchy counts left over from the one before."""
from __future__ import annotations

import threading

from raptor.core.debug.advance import AdvancePolicy, advance
from raptor.core.debug.context import at_instant_end
from raptor.core.debug.step_gate import StepGate
from raptor.core.engine.runner import run_simulation_with_reports
from raptor.core.engine.step_session import StepSession
from raptor.core.fileio.rbds import load_rbds
from raptor.core.model import NodeStatus

MODEL = "new_docs/models/SolarFarm1.rbds"


def test_a_pause_lets_the_rest_of_the_instant_through():
    gate, passed = StepGate(), []
    gate.set_delay(30.0)        # a pause must not wait for this

    def work():
        for settled in (False, False, True):
            gate.pace(settled)
            passed.append(settled)
        gate.finish()

    thread = threading.Thread(target=work, daemon=True)
    thread.start()
    assert gate.begin_hold(5)       # a hold may come half-way
    gate.pause()
    assert not gate.wait_paused(0.05) and passed == []
    gate.end_hold()
    assert gate.wait_paused(5)
    assert passed == [False, False]
    gate.set_delay(0.0)
    gate.resume()
    thread.join(5)
    assert passed == [False, False, True]


def _half_way(session):
    while at_instant_end(session) or session.time == 0:
        assert session.step()


def test_pausing_continue_finishes_the_instant():
    session = StepSession(load_rbds(MODEL), num_runs=1)
    stop = threading.Event()
    stop.set()
    _half_way(session)
    time = session.time
    result = advance(session, AdvancePolicy(stop_event=stop,
                                            finish_instant=True))
    assert result.reason == "cancelled" and result.entries
    assert at_instant_end(session) and session.time == time
    _half_way(session)
    assert advance(session, AdvancePolicy(stop_event=stop)).entries == 0


def test_hierarchy_counts_start_each_run_at_nothing():
    starts, last, ended_raised = [], [None], []

    def on_event(sched, _system, _blocks, _cap, model):
        now = [(h.dsi_state, h.dsi_signal, h.dsi_blues, h.dsi_yellows,
                h.dsi_siennas, h.dsi_oranges, h.dsi_reds)
               for h in model.hiers_by_id.values()]
        if last[0] is None or sched.time < last[0][0]:
            starts.append(now)
            if last[0] is not None:
                ended_raised.append(any(sum(c[2:]) for c in last[0][1]))
        last[0] = (sched.time, now)

    run_simulation_with_reports(load_rbds(MODEL), num_runs=3, seed=12345,
                                on_event=on_event)
    assert len(starts) == 3 and any(ended_raised)
    clear = (NodeStatus.ALL_UP, NodeStatus.ALL_UP, 0, 0, 0, 0, 0)
    assert all(c == clear for run in starts for c in run)
