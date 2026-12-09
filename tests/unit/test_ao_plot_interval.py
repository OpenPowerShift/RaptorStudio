"""Availability-plot interval column when no G/Y/R time elapsed.

A sample can land on the exact instant of a colour change. The interval's
denominator was then zero and the whole background run failed with
`ZeroDivisionError: division by zero` in `ao_plot_process`. Raptor 7
writes 1.000000 for such an interval; every zero-delay interval in the
legacy availability captures carries that value.
"""
from __future__ import annotations

import pytest

from raptor.core.engine.kickoff import _ao_interval_availability


@pytest.mark.parametrize(("d_g", "d_y", "d_r", "expected"), [
    (8.0, 2.0, 0.0, 1.0),
    (2.0, 3.0, 5.0, 0.5),
    (0.0, 0.0, 10.0, 0.0),
])
def test_interval_share_uses_the_time_since_the_last_sample(
        d_g, d_y, d_r, expected):
    assert _ao_interval_availability(d_g, d_y, d_r) == pytest.approx(expected)


def test_no_time_in_the_interval_does_not_divide_by_zero():
    assert _ao_interval_availability(0.0, 0.0, 0.0) == 1.0
