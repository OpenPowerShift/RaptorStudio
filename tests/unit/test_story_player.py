"""The story player window, and charts that draw themselves."""
import time

import pytest

pytest.importorskip("PySide6")

from PySide6.QtGui import QImage
from PySide6.QtWidgets import QApplication

from raptor.api.insight import charts, playback
from raptor.api.insight.story import build
from raptor.gui.ui import settings
from raptor.gui.ui.chart_widget import ChartWidget
from raptor.gui.ui.story_player import StoryPlayer

VALUES = [0.95, 0.97, 0.96, 0.99, 0.94, 0.98, 0.97, 0.95, 0.96, 0.98, 0.97, 0.99]
ROWS = [{"availability": v, "mission_time": 1000.0, "uptime": 1000.0 * v} for v in VALUES]


@pytest.fixture(scope="module")
def qapp():
    return QApplication.instance() or QApplication([])


@pytest.fixture
def player(qapp, monkeypatch):
    monkeypatch.setattr(settings, "get_bool", lambda *_a, **_k: False)
    story = build(ROWS, units="hours")
    window = StoryPlayer(story, playback.scenes(story, ROWS))
    window.show()
    yield window
    window.close()


def _image(widget) -> QImage:
    return widget.grab().toImage()


def _specs():
    waterfall = charts.ChartSpec(
        "waterfall", "w", "", "", "availability",
        series=[{"name": "Repair", "cause": "repair", "value": 0.02, "from": 1.0,
                 "to": 0.98},
                {"name": "Spares", "cause": "spare", "value": 0.01, "from": 0.98,
                 "to": 0.97}], provenance={"operational": 0.97})
    pareto = charts.ChartSpec(
        "pareto", "p", "", "", "share",
        series=[{"name": n, "value": v, "sem": 0.02, "causes": {"repair": 1.0}}
                for n, v in (("A", 0.6), ("B", 0.3), ("C", 0.1))],
        provenance={"format": "percent"})
    capacity = charts.ChartSpec(
        "capacity_pareto", "c", "", "", "share",
        series=[{"name": n, "value": v, "downtime": v / 2, "sem": 0.02}
                for n, v in (("A", 0.6), ("B", 0.3))])
    ribbon = charts.ensemble_ribbon({"units": "h", "outages": {"runs": [
        {"start": 0.0, "end": 100.0, "red": [10.0, 30.0]},
        {"start": 0.0, "end": 100.0, "red": [60.0, 90.0]}]}})
    story = build(ROWS, units="hours")
    dots = playback.scenes(story, ROWS)[0].chart
    return [waterfall, pareto, capacity, ribbon, dots,
            charts.convergence(ROWS, "availability")]


@pytest.mark.parametrize("spec", _specs(), ids=lambda s: s.kind)
def test_a_chart_draws_itself_and_ends_as_the_finished_chart(qapp, spec):
    chart = ChartWidget()
    chart.resize(700, 420)
    chart.set_spec(spec)
    whole = _image(chart)
    frames = []
    for at in (0.0, 0.45, 0.8):
        chart.set_reveal(at)
        frames.append(_image(chart))
    assert all(frame != whole for frame in frames)
    assert frames[0] != frames[1] != frames[2]
    chart.set_reveal(1.0)
    assert chart.reveal() is None
    assert _image(chart) == whole


def test_a_new_chart_is_shown_whole(qapp):
    specs = _specs()
    chart = ChartWidget()
    chart.set_spec(specs[0])
    chart.set_reveal(0.3)
    chart.set_spec(specs[1])
    assert chart.reveal() is None


def test_a_chart_with_no_motion_ignores_the_reveal(qapp):
    chart = ChartWidget()
    chart.set_spec(charts.ChartSpec("treemap", "t", "", "", "",
                                    series=[{"name": "A", "value": 1.0}]))
    chart.set_reveal(0.5)
    assert chart.reveal() is None


def test_play_runs_through_the_scenes_and_stops_at_the_end(qapp, player, monkeypatch):
    monkeypatch.setattr(playback, "draw_seconds", lambda _s: 0.05)
    monkeypatch.setattr(playback.Scene, "hold_seconds", property(lambda _s: 0.02))
    player.start()
    assert player.is_playing() and player.play_button.text() == "Pause"
    end = time.monotonic() + 8
    while player.is_playing() and time.monotonic() < end:
        qapp.processEvents()
    assert player.index() == len(player._scenes) - 1
    assert player.chart.reveal() is None
    assert player.play_button.text() == "Replay"
    player.toggle()
    assert player.index() == 0 and player.is_playing()


def test_stepping_shows_finished_charts(player):
    player.next()
    assert player.index() == 1 and player.chart.reveal() is None
    assert player.back_button.isEnabled()
    player.back()
    assert player.index() == 0 and not player.back_button.isEnabled()


def test_scrubbing_pauses_there_and_play_goes_on_from_there(player):
    player.start()
    player._scrub(500)
    assert not player.is_playing()
    assert player.chart.reveal() == pytest.approx(0.5)
    player.toggle()
    assert player.is_playing() and player.chart.reveal() >= 0.5
    player.close()
    assert not player._clock.is_running() and not player.is_playing()


def test_reduced_motion_never_moves(player, monkeypatch):
    monkeypatch.setattr(settings, "get_bool", lambda *_a, **_k: True)
    player.start()
    assert not player.is_playing() and player.chart.reveal() is None
    assert not player.play_button.isEnabled()
    player.next()
    assert player.index() == 1


def test_the_story_saves_as_a_web_page(player, tmp_path):
    path = tmp_path / "story.html"
    player.save_web_page(str(path))
    text = path.read_text(encoding="utf-8")
    assert text.startswith("<!DOCTYPE html>")
    assert text.count("<section class='scene'") == len(player._scenes)


def test_saving_asks_for_a_name_pauses_and_reports_a_failure(player, tmp_path, monkeypatch):
    from raptor.gui.ui import filedialogs, msgbox
    asked = {"path": ""}
    monkeypatch.setattr(filedialogs, "getSaveFileName", lambda *_a, **_k: (asked["path"], ""))
    warned = []
    monkeypatch.setattr(msgbox, "warning", lambda *a, **_k: warned.append(a[-1]))
    player.start()
    player._ask_save()                       # cancelled: nothing written
    assert not player.is_playing() and not list(tmp_path.iterdir())
    asked["path"] = str(tmp_path / "story")
    player._ask_save()
    assert (tmp_path / "story.html").read_text(encoding="utf-8").startswith("<!DOCTYPE html>")
    asked["path"] = str(tmp_path / "missing" / "story.html")
    player._ask_save()
    assert len(warned) == 1 and "Could not save" in warned[0]


def test_two_curves_draw_both_and_read_both(qapp):
    from raptor.api.insight.change_story import Change, scenes
    change = Change("Pump: one more spare", "availability", tuple(VALUES),
                    tuple(v + 0.005 for v in VALUES))
    chart = next(s for s in scenes([change]) if s.key == "promise").chart
    widget = ChartWidget()
    widget.resize(700, 420)
    widget.set_spec(chart)
    both = _image(widget)
    frame, read = widget._probe
    texts = [text for _point, text in read(frame.x(0.5))]
    assert [t.split(":")[0] for t in texts] == ["with the change", "today"]
    widget.set_spec(charts.ChartSpec(**{**vars(chart), "series": chart.series[:1]}))
    assert _image(widget) != both


def test_the_no_change_line_is_in_view(qapp):
    from raptor.api.insight.change_story import Change, scenes
    change = Change("x", "availability", tuple(VALUES),
                    tuple(v + 0.005 + 1e-5 * (i % 2) for i, v in enumerate(VALUES)))
    chart = next(s for s in scenes([change]) if s.key == "gain").chart
    widget = ChartWidget()
    widget.resize(700, 420)
    widget.set_spec(chart)
    _image(widget)
    frame, _read = widget._probe
    assert frame.rect.top() <= frame.y(0.0) <= frame.rect.bottom()
