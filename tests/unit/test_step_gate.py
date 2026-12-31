"""StepGate: the GUI thread parks a Continue worker between steps."""
from __future__ import annotations

import sys
import threading
import time

from raptor.core.debug import step_gate
from raptor.core.debug.step_gate import StepGate


def _worker(gate: StepGate, stop: threading.Event, steps: list[int]):
    while not stop.is_set():
        gate.checkpoint()
        steps.append(1)
        time.sleep(0.0005)
    gate.finish()


def test_hold_parks_the_worker_until_released():
    gate, stop, steps = StepGate(), threading.Event(), []
    t = threading.Thread(target=_worker, args=(gate, stop, steps))
    t.start()
    try:
        time.sleep(0.02)
        with gate.hold():
            assert gate.parked
            count = len(steps)
            time.sleep(0.02)
            assert len(steps) == count, "the worker stepped while held"
            with gate.hold():           # nested holds stay parked
                assert gate.parked
        time.sleep(0.02)
        assert len(steps) > count, "the worker never resumed"
    finally:
        stop.set()
        t.join(2)


def test_hold_does_not_wait_for_a_finished_worker():
    gate = StepGate()
    gate.finish()
    start = time.monotonic()
    with gate.hold():
        pass
    assert time.monotonic() - start < 0.5


def test_fast_handoff_is_counted_and_restores_the_interval():
    before = sys.getswitchinterval()
    step_gate.begin_fast_handoff()
    step_gate.begin_fast_handoff()
    assert sys.getswitchinterval() <= step_gate.FAST_SWITCH_INTERVAL
    step_gate.end_fast_handoff()
    assert sys.getswitchinterval() <= step_gate.FAST_SWITCH_INTERVAL
    step_gate.end_fast_handoff()
    assert sys.getswitchinterval() == before
    step_gate.end_fast_handoff()        # an extra end is harmless
    assert sys.getswitchinterval() == before


def _paced(gate: StepGate, steps: list[float]):
    while not gate.stop_event.is_set():
        steps.append(time.monotonic())
        gate.pace()
    gate.finish()


def test_the_delay_between_steps_ends_at_once_on_stop():
    gate, steps = StepGate(), []
    gate.set_delay(30.0)
    t = threading.Thread(target=_paced, args=(gate, steps))
    t.start()
    time.sleep(0.05)
    started = time.monotonic()
    gate.stop_event.set()
    t.join(5)
    assert not t.is_alive() and time.monotonic() - started < 1.0
    assert len(steps) == 1


def test_a_new_delay_applies_to_the_one_in_progress():
    gate, steps = StepGate(), []
    gate.set_delay(30.0)
    t = threading.Thread(target=_paced, args=(gate, steps))
    t.start()
    try:
        time.sleep(0.05)
        assert len(steps) == 1
        gate.set_delay(0.001)
        time.sleep(0.2)
        assert len(steps) > 5
        gate.set_delay(30.0)
        time.sleep(0.05)
        count = len(steps)
        time.sleep(0.1)
        assert len(steps) == count
    finally:
        gate.stop_event.set()
        t.join(5)


def test_a_hold_does_not_wait_for_the_delay_or_lengthen_it():
    gate, steps = StepGate(), []
    gate.set_delay(0.4)
    t = threading.Thread(target=_paced, args=(gate, steps))
    t.start()
    try:
        time.sleep(0.05)
        started = time.monotonic()
        with gate.hold() as parked:
            assert parked and time.monotonic() - started < 0.2
            time.sleep(0.1)
            assert len(steps) == 1
        while len(steps) < 2 and time.monotonic() - started < 5:
            time.sleep(0.005)
        assert steps[1] - steps[0] < 0.75, "the hold was added to the delay"
    finally:
        gate.stop_event.set()
        t.join(5)


def test_a_hold_says_when_the_worker_did_not_reach_a_step():
    with StepGate().hold(timeout=0.01) as parked:
        assert not parked
