"""Captions a reader can quote (#699)."""
from __future__ import annotations

from raptor.api.insight.drivers import _short_of_all
from raptor.api.insight.timecharts import _flow, capacity_band


def test_a_share_beside_a_named_rest_never_reads_as_all_of_it():
    assert _short_of_all(0.999623) == "99.96 %"
    assert _short_of_all(0.81) == "81 %"
    assert _short_of_all(1.0) == "100 %"


def test_a_large_flow_is_written_out():
    assert _flow(41780.4) == "41,780" and _flow(43200) == "43,200"
    assert _flow(12.3456) == "12.35"
    runs = [{"t": [0.0, 50.0, 100.0], "flow": [43200.0, 41000.0 + i, 43200.0]}
            for i in range(3)]
    assert "e+0" not in capacity_band(runs, generated=43200.0).caption
