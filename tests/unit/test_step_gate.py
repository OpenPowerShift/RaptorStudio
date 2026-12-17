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
