"""Event-log fidelity guard: every golden model with a capture reproduces its real
Raptor7Student `rpt_events*.txt` capture byte-for-byte (first five
tab-separated columns per line, `Begin_Run` markers dropped), every run.

Why this exists (2026-09-23): the other golden tiers compare RNG draws
(`sd_diff`) and End-of-Run / Final Results reports (`test_golden_fidelity`),
so event-log TEXT was unchecked for most fixtures -- 880 wrong
`DependenceStress=` lines in Phasing1 survived with every test green, and
two engine changes (769c9cf, 562da8a) silently CRASHED six ReleaseProbes for
weeks because their captures had never been filed. `tools/
event_log_scan.py` is the exploratory version of this. A capture may only be
left out with a stated, evidenced reason; none is.
"""
from __future__ import annotations

import sys
from pathlib import Path

import pytest

from tests.unit.golden_support import raptor7_rules
from tests.unit.log_compare import read_capture_text

from raptor.core.engine.runner import run_simulation
from raptor.core.fileio.builder import load

_REPO = Path(__file__).resolve().parent.parent.parent
sys.path.insert(0, str(_REPO / "tools"))
import golden_fixtures as gf  # noqa: E402

GOLDEN = _REPO / "tests" / "golden"

#: Every model in tests/golden with a captured event log. There is no list to add
#: a new one to, so none can be left out.
FIXTURES = sorted({path.parents[1].name for path in GOLDEN.glob("*/legacy/rpt_events*.txt*")})


def _capture(fixture: str) -> Path | None:
    """The model's event log. Two models have a second one, made in Raptor 7's
    password mode with the defer trigger on; `test_defer_trigger.py` compares it."""
    legacy = GOLDEN / fixture / "legacy"
    return (gf.single_match(legacy, f"rpt_events_{fixture}.txt")
            or gf.single_match(legacy, "rpt_events*.txt"))


def test_the_captures_are_found() -> None:
    """A wrong path would leave nothing to compare, and pass."""
    assert len(FIXTURES) >= 216


def _rows(lines):
    return [tuple(c.strip() for c in l.split("\t")[:5]) for l in lines if "\t" in l]


@pytest.mark.parametrize("fixture", FIXTURES)
def test_event_log_matches_real_capture(fixture: str) -> None:
    capture = _capture(fixture)
    rbd = gf.resolve_rbd_path(fixture)
    assert capture is not None and rbd is not None, fixture
    # Keyed by the number in `Begin_Run_N` (see event_log_scan.py): a
    # capture whose head was overwritten (PmFailResetOff) starts at
    # `Begin_Run_2`, and its leading partial run is skipped.
    real_by_num: dict[int, list] = {}
    cur = None
    for r in _rows(read_capture_text(capture).splitlines()[1:]):
        if r[2].startswith("Begin_Run"):
            cur = real_by_num.setdefault(int(r[2].rsplit("_", 1)[1]), [])
            continue
        if cur is not None:
            cur.append(r)
    nums = sorted(real_by_num)
    # A capture made with Interim Costs on (an `rpt_interim_cost_*` sibling)
    # is compared with a cost sink -- that option changes real's results
    # (see event_log_scan.py / driver.py's module docstring).
    cost_on = bool(list((GOLDEN / fixture / "legacy").glob("rpt_interim_cost*.txt")))
    with raptor7_rules(fixture):
        ours = [[r for r in _rows(run) if not r[2].startswith("Begin_Run")]
                for run in run_simulation(load(str(rbd)), num_runs=max(nums),
                                          _cost_sink=[] if cost_on else None)]
    for n in nums:
        o, r = ours[n - 1], real_by_num[n]
        if o != r:
            j = next((k for k in range(min(len(o), len(r))) if o[k] != r[k]), min(len(o), len(r)))
            pytest.fail(f"{fixture} run {n} line {j}: ours={o[j] if j < len(o) else None} "
                        f"real={r[j] if j < len(r) else None}")
