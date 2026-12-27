"""The deliberate differences from Raptor 7 are listed in one place.

`raptor/core/engine/DEVIATIONS.md`, the notes in the code and the rule cases
that say Raptor 7 is wrong must all name the same issues.
"""
from __future__ import annotations

import re
from pathlib import Path

from tests.rules.cases import CASES

ENGINE = Path(__file__).resolve().parents[2] / "raptor" / "core" / "engine"


def _listed() -> dict[str, str]:
    """Issue number to the module its row names."""
    page = (ENGINE / "DEVIATIONS.md").read_text(encoding="utf-8")
    table = page.split("## Different answers")[1].split("## ")[0]
    return dict(re.findall(r"^\| \[#(\d+)\].*\| `(\w+\.py)` \|$", table, re.M))


def test_the_page_lists_every_difference_marked_in_the_code():
    marked = {}
    for path in ENGINE.glob("*.py"):
        text = path.read_text(encoding="utf-8")
        numbers = re.findall(r"DELIBERATE DIFFERENCE FROM RAPTOR 7 \(issue (\d+)\)", text)
        assert len(numbers) == text.count("DELIBERATE DIFFERENCE"), f"{path.name}: a note names no issue"
        marked |= dict.fromkeys(numbers, path.name)
    assert marked == _listed()


def test_every_difference_has_a_case_worked_by_hand():
    wrong = [case.raptor7_wrong for case in CASES if case.raptor7_wrong]
    named = [re.search(r"\(issue (\d+)\)", text) for text in wrong]
    assert all(named), "a case says that Raptor 7 is wrong but names no issue"
    assert {found.group(1) for found in named if found} == set(_listed())
