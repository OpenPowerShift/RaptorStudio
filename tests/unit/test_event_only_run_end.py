"""How long a run lasts when the diagram has events and no blocks.

An event happens at t = 0 and nothing else is ever scheduled. A timed run
still lasts its full length; a run that ends on a count is over at once.
Both were checked against real Raptor 7: the timed runs in full, all three
reports, and the counted one as golden `Events`.
"""
from __future__ import annotations

import pytest

from raptor.api.build import build_from_spec
from raptor.core.engine.runner import run_simulation_with_reports


def _report(chance: float, termination: str, length: float) -> dict[str, str]:
    """The End of Run report's name/value lines for Start > event > End."""
    rbd = build_from_spec({
        "system": {"run_length": length, "num_runs": 1, "termination": termination},
        "nodes": [{"name": "Start", "type": 1}, {"name": "End", "type": 3}],
        "events": [{"name": "E", "dist": 19, "failVal": chance}],
        "links": [{"from": "Start", "to": "E"}, {"from": "E", "to": "End"}],
    })
    _logs, end_of_run, _final = run_simulation_with_reports(rbd, 1, date="x")
    lines = [line for run in end_of_run
             for line in ([run] if isinstance(run, str) else run)]
    pairs = [line.split() for text in lines for line in text.split("\n")]
    return {pair[0]: pair[1] for pair in pairs if len(pair) == 2}


@pytest.mark.parametrize(("chance", "availability", "green", "red"), [
    (0.0, "0.000000000", "0.000000", "100.000000"),
    (1.0, "1.000000000", "100.000000", "0.000000"),
])
def test_a_timed_run_lasts_its_full_length(chance, availability, green, red):
    report = _report(chance, "TimeSim", 100.0)
    assert (report["EndingSimTime"], report["Availability"], report["GreenPercent"],
            report["RedPercent"]) == ("100.000000", availability, green, red)


def test_a_run_that_ends_on_a_count_is_over_at_once():
    assert _report(0.0, "FailSim", 1.0)["EndingSimTime"] == "0.000000"
