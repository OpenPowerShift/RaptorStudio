"""`distro_sigma` agrees with the engine's `ComputeStats` standard deviation.

The canvas block labels read `distro_sigma`; the Inspector reads
`compute_stats`. A Weibull label showed only the mean because the sigma
branch raised `UnboundLocalError` on an undefined `k`.
"""
from __future__ import annotations

import pytest

from raptor.core.distro_rules import distro_sigma
from raptor.core.engine.diststats import compute_stats


@pytest.mark.parametrize(("shape", "scale", "shift", "want"), [
    (0.04, 100.0, 0.0, None),       # below Raptor's sentinel shape
    (1.0, 100.0, 5.0, 100.0),       # exponential special case
    (1.5, 100.0, 0.0, None),        # general Weibull (value checked below)
    (2.0, 100.0, 25.0, None),
    (2e7, 100.0, 5.0, 0.0),         # degenerate point distribution
])
def test_weibull_sigma_matches_compute_stats(shape, scale, shift, want):
    params = [shape, scale, shift]
    sigma = distro_sigma(15, params)
    if shape in (0.04, 1.0, 2e7):
        assert sigma == want
    else:
        assert sigma is not None
        assert sigma > 0.0
    stats = compute_stats(15, params)
    if sigma is None:
        assert stats[1] == "Undefined"
    else:
        assert sigma == pytest.approx(stats[1], rel=1e-12)


def test_weibull_canvas_spread_label_shows_std_dev():
    from types import SimpleNamespace

    from raptor.gui.ui import block_labels

    block = SimpleNamespace(
        fail_distro=15, fail_values=[1.5, 322.0, 0.0],
        repair_distro=4, repair_values=[5.0, 0.0, 0.0],
        uses_phasing=False, phase_type=[], phase_value=[])
    lines = block_labels.sublabel(block, mode="spread", units="hours")
    assert "±" in lines[0]
    assert "290.7" in lines[0] and "197.4" in lines[0]
