"""Yes/no cells reach a `.rbd` file as 1 or 0, never as a word."""
from __future__ import annotations

import pytest

from raptor.api.build import build_from_spec
from raptor.core.fileio.rbd import render_rbd


@pytest.mark.parametrize(("mission", "cell"), [(True, "1"), (False, "0"), (1, "1"), (0, "0")])
def test_a_phase_mission_flag_is_written_as_a_number(mission, cell):
    """Real Raptor 7 stops with "Unknown distribution selected!" on a phase
    row holding `True`; the same file with `1` runs."""
    rbd = build_from_spec({
        "blocks": [{"name": "A", "fail_dist": 19, "fail_params": [50.0]}],
        "nodes": [{"name": "Start", "type": 1}, {"name": "End", "type": 3}],
        "links": [{"from": "Start", "to": "A"}, {"from": "A", "to": "End"}],
        "phases": [{"name": "One", "mission": mission, "dist": 19, "params": [40.0]}],
    })
    row = next(line for line in render_rbd(rbd).splitlines() if line.startswith("One "))
    assert row.split()[:4] == ["One", "1", cell, "19"]
