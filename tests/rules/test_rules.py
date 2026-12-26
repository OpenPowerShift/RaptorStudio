"""Every rule case, twice: against the hand answer, then against Raptor 7."""
from __future__ import annotations

import pytest

from tests.behaviour.harness import run

from . import captures
from .cases import CASES, Case
from .check import availability, figure, history

each_case = pytest.mark.parametrize("case", CASES, ids=lambda case: case.name)


@each_case
def test_the_engine_gives_the_hand_answer(case: Case):
    result = run(case.spec)
    found = {name: history(result.events, name) for name in case.expect}
    assert found == case.expect, f"{case.rule}\n{case.working}"
    assert availability(result) == pytest.approx(case.availability, abs=1e-9)
    assert {row: figure(result, row) for row in case.figures} == case.figures
    assert result.draws == 0, "a rule case uses no random numbers"


@each_case
def test_raptor_7_printed_the_same_reports(case: Case):
    """Or different ones, where the case says that Raptor 7 is wrong."""
    result = run(case.spec)
    ours = {"events": result.log, "endofrun": result.eor, "final": result.final}
    real = captures.load(case.name)
    ours = {report: captures.comparable("\n".join(lines)) for report, lines in ours.items()}
    if case.raptor7_wrong:
        assert any(lines != real[report] for report, lines in ours.items()), "Raptor 7 agrees: take the note off this case"
        return
    for report, lines in ours.items():
        assert lines == real[report], report


def test_every_case_is_small_documented_and_captured():
    names = [case.name for case in CASES]
    assert len(set(names)) == len(names)
    assert {path.stem for path in captures.HERE.glob("*.txt")} == set(names)
    for case in CASES:
        assert len(case.spec["blocks"]) <= 3, case.name
        assert case.rule.endswith(".") and case.working.endswith("."), case.name
