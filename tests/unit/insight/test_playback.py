"""The results story as a sequence (`playback`) and as a web page."""
import re

import pytest

from raptor.api.insight import charts, playback
from raptor.api.insight.story import build
from raptor.render import story_html
from raptor.render.charts_svg import render


def _rows(values):
    return [{"availability": v, "mission_time": 1000.0, "uptime": 1000.0 * v} for v in values]


VALUES = [0.95, 0.97, 0.96, 0.99, 0.94, 0.98, 0.97, 0.95, 0.96, 0.98, 0.97, 0.99]


def _scenes(values=VALUES, target=None, attribution=None):
    rows = _rows(values)
    wanted = ([{"metric": "availability", "op": ">=", "value": target}]
              if target is not None else None)
    story = build(rows, units="hours", requirements=wanted)
    return story, playback.scenes(story, rows, attribution)


def _outages():
    return {"units": "hours", "outages": {"runs": [
        {"start": 0.0, "end": 100.0, "red": [10.0, 30.0]},
        {"start": 0.0, "end": 100.0, "red": []}]}}


def test_items_draw_one_after_another_and_finish_whole():
    assert [playback.grown(0.5, i, 4) for i in range(4)] == [1.0, 1.0, 0.0, 0.0]
    assert playback.grown(0.125, 0, 4) == 0.5
    assert all(playback.grown(1.0, i, 7) == 1.0 for i in range(7))
    assert playback.grown(None, 3, 7) == 1.0


def test_a_landing_dot_never_hangs_above_a_gap():
    # sorted stacking gives the first arrival level 2; it must land on the axis
    levels = playback.landing_levels([(5.0, 2), (5.0, 0), (9.0, 0), (5.0, 1)])
    assert levels == [(5.0, 0), (5.0, 1), (9.0, 0), (5.0, 2)]


def test_the_sequence_leaves_out_what_the_results_cannot_show():
    assert [s.key for s in _scenes()[1]] == ["runs", "settle", "promise"]
    assert [s.key for s in _scenes([0.9, 0.95])[1]] == ["runs"]
    assert [s.key for s in _scenes([0.9] * 20)[1]] == ["runs"]
    assert playback.scenes(None, []) == []


def test_every_run_scene_needs_the_outage_record():
    scenes = _scenes(attribution=_outages())[1]
    lives = next(s for s in scenes if s.key == "lives")
    assert "fully down 20 % of the time" in lives.say
    assert "amber" not in lives.say


def test_dots_say_how_many_runs_they_leave_out():
    values = [0.9 + 0.0005 * (i % 100) for i in range(200)]
    chart = _scenes(values)[1][0].chart
    assert chart.series[0]["values"] == values[:playback.DOT_RUNS]
    assert "the first 60 of 200 runs" in chart.subtitle


def test_a_target_too_close_to_call_is_not_called():
    say = next(s for s in _scenes(target=0.968)[1] if s.key == "settle").say
    assert "too close to the target to call" in say
    assert "is met" not in say and "is missed" not in say
    assert "target is missed" in next(
        s for s in _scenes(target=0.999)[1] if s.key == "settle").say


def test_the_page_stands_alone_and_is_finished_without_scripts():
    story, scenes = _scenes(target=0.97, attribution=_outages())
    page = story_html.build(story, scenes, title="A <b> & c")
    assert "A &lt;b&gt; &amp; c" in page and "<b> & c" not in page
    links = re.findall(r"(?:src|href)\s*=\s*['\"]([^'\"#]+)", page)
    assert links == [], "nothing to download"
    assert page.count("<section class='scene'") == len(scenes)
    # hidden scenes only under .js, which the script adds
    assert ".js .scene{display:none" in page
    assert "opacity='0'" not in page
    ids = re.findall(r"\bid='([^']+)'", page)
    assert len(ids) == len(set(ids)), "each scene's ids are its own"
    for used in re.findall(r"url\(#([^)]+)\)", page):
        assert used in ids


def test_nothing_to_play_is_said():
    with pytest.raises(ValueError, match="no result to play"):
        story_html.build(None, [])


@pytest.mark.parametrize("spec", [
    charts.convergence(_rows(VALUES), "availability", target=0.97),
    charts.ensemble_ribbon(_outages()),
])
def test_an_animated_drawing_is_the_same_drawing(spec):
    plain, moving = render(spec), render(spec, animated=True)
    assert "sweep" not in plain and "<!--plot" not in plain + moving
    stripped = re.sub(r"<clipPath id='pat-sweep'>.*?</clipPath>\s*", "", moving,
                      flags=re.S)
    assert (re.findall(r"<(?:rect|path|line|text|poly\w+)[^>]*>", stripped)
            == re.findall(r"<(?:rect|path|line|text|poly\w+)[^>]*>", plain))


def test_the_saved_ribbon_weighs_outages_by_time_and_draws_amber():
    from raptor.render.charts_svg import DEGRADED, DOWN, UP
    spec = charts.ensemble_ribbon(
        {"units": "h", "outages": {"runs": [
            {"start": 0.0, "end": 100.0, "red": [80.0, 100.0]}]}},
        per_run=[{"color_timeline": [(0.0, "Green"), (40.0, "Yellow"),
                                     (80.0, "Red")]}])
    fills = re.findall(r"<rect[^>]*fill='(#\w+)'", render(spec))
    assert {DEGRADED.lower(), DOWN.lower()} <= {fill.lower() for fill in fills}
    # one hour in 100,000: about a hundredth of a pixel, not a red bar
    sliver = render(charts.ensemble_ribbon({"units": "h", "outages": {"runs": [
        {"start": 0.0, "end": 100000.0, "red": [500.0, 501.0]}]}}))
    from raptor.render.charts_svg import _Box, _ribbon_cells
    cells = _ribbon_cells({"red": [[500.0, 501.0]]}, _Box(0, 0, 700, 100),
                          0.0, 100000.0)
    assert len(cells) == 1
    assert cells[0][2].lower() not in (DOWN.lower(), UP.lower())
    assert cells[0][2] in sliver


def test_partly_down_time_the_record_lacks_is_not_called_working():
    rows = [{**row, "yellow_percent": 0.2} for row in _rows(VALUES)]
    story = build(rows, units="hours")
    lives = next(s for s in playback.scenes(story, rows, _outages())
                 if s.key == "lives")
    assert "at full or reduced output" in lives.say


def test_the_words_do_not_rank_what_the_chart_calls_a_tie(monkeypatch):
    from types import SimpleNamespace

    story = SimpleNamespace(
        drivers_measure="downtime", hierarchies=[],
        drivers=[SimpleNamespace(name="A", share=0.41, causes={"repair": 1.0})])
    chart = charts.ChartSpec("pareto", "", "", "", "", series=[
        {"name": "A", "value": 0.41, "sem": 0.05},
        {"name": "B", "value": 0.39, "sem": 0.05}])
    monkeypatch.setattr(charts, "downtime_pareto", lambda *_a, **_k: chart)
    say = playback._who_scene(story, {}).say
    assert say.startswith("A and B share the lead")


def test_a_saved_dot_plot_knows_which_side_of_the_target_is_good():
    from raptor.render.charts_svg import ACCENT, STOP
    spec = charts.ChartSpec(
        "dot_plot", "Cost", "", "cost", "runs",
        series=[{"name": "runs", "values": [1.0, 2.0, 9.0],
                 "dots": [{"value": v, "count": 1} for v in (1.0, 2.0, 9.0)]}],
        marks=[{"kind": "target", "value": 5.0}],
        provenance={"higher_is_better": False})
    circles = re.findall(r"<circle[^>]*>", render(spec))
    assert sum(f"fill='{ACCENT}'" in c for c in circles) == 2
    assert sum(f"stroke='{STOP}'" in c for c in circles) == 1


def test_the_command_line_writes_the_page(tmp_path, capsys):
    from raptor.cli.main import main
    path = tmp_path / "story.html"
    assert main(["explain", "new_docs/models/WaterTreatment.rbds", "-n", "12",
                 "--play", str(path), "--progress", "none"]) == 0
    text = path.read_text(encoding="utf-8")
    assert "Every run, side by side" in text      # the outage record is read
    assert main(["explain", "new_docs/models/WaterTreatment.rbds", "-n", "12",
                 "--play", str(tmp_path / "story.gif")]) == 2
    assert "ending in .html" in capsys.readouterr().err
