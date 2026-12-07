"""Dragging over a zoomable chart shades the stretch it will zoom into."""
from __future__ import annotations

import pytest

pytest.importorskip("PySide6")

from PySide6.QtCore import QPointF, Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication

from raptor.api.insight.charts import ChartSpec


def _timeline() -> ChartSpec:
    return ChartSpec(
        "timeline", "Availability through the run", "",
        "simulated time (hours)", "availability",
        series=[{"name": "Availability", "t": [0.0, 50.0, 100.0],
                 "y": [1.0, 0.96, 0.9]}],
        provenance={"format": "percent", "y_range": [0.0, 1.0],
                    "y_axis_exact": True, "time_units": "hours"})


def _ribbon() -> ChartSpec:
    rows = [{"run": 1, "start": 0.0, "end": 100.0, "span": 100.0,
             "downtime": 0.0, "red": []},
            {"run": 2, "start": 0.0, "end": 100.0, "span": 100.0,
             "downtime": 10.0, "red": [[40.0, 50.0]]}]
    return ChartSpec("ribbon", "Run-to-run system state", "", "time", "runs",
                     series=rows)


@pytest.mark.parametrize("make_spec", [_timeline, _ribbon],
                         ids=["timeline", "ribbon"])
def test_a_drag_shades_the_stretch_it_zooms_to(make_spec):
    from raptor.gui.ui.chart_widget import ChartWidget
    QApplication.instance() or QApplication([])
    widget = ChartWidget()
    widget.set_spec(make_spec())
    widget.resize(700, 300)
    before = widget.grab().toImage()          # paint once: lays out the frame
    frame = widget._zoom_frame
    assert frame is not None
    y = int(frame.rect.bottom() - 5)
    start, end = int(frame.x(20.0)), int(frame.x(60.0))
    QTest.mousePress(widget, Qt.MouseButton.LeftButton,
                     pos=QPointF(start, y).toPoint())
    QTest.mouseMove(widget, QPointF(end, y).toPoint())
    during = widget.grab().toImage()
    # the band tints the plot between the press and the pointer only
    inside = (start + end) // 2
    assert during.pixelColor(inside, y) != before.pixelColor(inside, y)
    outside = int(frame.x(90.0))
    assert during.pixelColor(outside, y) == before.pixelColor(outside, y)
    QTest.mouseRelease(widget, Qt.MouseButton.LeftButton,
                       pos=QPointF(end, y).toPoint())
    assert widget._zoom is not None
