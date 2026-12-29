"""A tested change as a story (`change_story`): what it may and may not claim."""
import re

import pytest

from raptor.api.insight import change_story
from raptor.api.insight.change_story import Change
from raptor.render import story_html
from raptor.render.charts_svg import render

BEFORE = tuple(0.90 + 0.01 * (i % 5) for i in range(40))


def _change(shift, wobble=0.0, **kwargs):
    after = tuple(b + shift + wobble * (-1) ** i for i, b in enumerate(BEFORE))
    return Change("Pump: halve the repair time", "availability", BEFORE, after, **kwargs)


def _scene(change, key):
    return next(s for s in change_story.scenes([change]) if s.key == key)


def test_one_change_plays_today_then_the_change_on_the_same_axis():
    scenes = change_story.scenes([_change(0.02, 0.005)])
    assert [s.key for s in scenes] == ["today", "after", "gain", "promise"]
    today, after = scenes[0].chart, scenes[1].chart
    assert today.provenance["x_range"] == after.provenance["x_range"]
    assert today.marks == after.marks       # today's average, in both


@pytest.mark.parametrize("shift, wobble, verdict, title", [
    (0.02, 0.005, "better", "The gain is real"),
    (-0.02, 0.005, "worse", "It makes things worse"),
    (0.001, 0.02, "unsure", "Too close to call")])
def test_the_verdict_follows_the_band(shift, wobble, verdict, title):
    change = _change(shift, wobble)
    assert change.verdict() == verdict
    assert _scene(change, "gain").title == title


def test_a_gain_found_among_many_changes_needs_a_higher_bar():
    # 2.3 standard errors: real alone, not when 20 changes were tried
    alone, crowd = _change(0.00182, 0.005), _change(0.00182, 0.005, tested=20)
    assert 2 < alone.gain()[0] / alone.gain()[1] < 2.5
    assert alone.verdict() == "better" and crowd.verdict() == "unsure"
    assert "20 changes were tested together" in _scene(crowd, "gain").say


def test_the_average_shows_the_decimals_a_small_gain_needs():
    say = _scene(_change(0.00067, 0.0001), "after").say
    before, after = re.search(r"from ([\d.]+) % to ([\d.]+) %", say).groups()
    assert float(after) - float(before) == pytest.approx(0.067, abs=0.006)


def test_the_zero_line_is_always_on_the_gain_chart():
    svg = render(_scene(_change(0.05, 0.0001), "gain").chart, width=800, height=400)
    assert "no change" in svg and "average gain (points)" in svg


def test_both_curves_are_drawn_and_named():
    chart = _scene(_change(0.02, 0.005), "promise").chart
    svg = render(chart, width=800, height=400)
    assert "with the change" in svg and "today" in svg
    single = render(type(chart)(**{**vars(chart), "series": chart.series[:1]}),
                    width=800, height=400)
    assert svg.count("<path") == single.count("<path") + 1


def test_cost_is_quoted_only_when_it_clearly_moves():
    assert "costs $1.20k more" in _scene(_change(0.02, cost=(1200.0, 10.0)), "gain").say
    assert "does not clearly change" in _scene(_change(0.02, cost=(5.0, 10.0)), "gain").say
    assert "cost" not in _scene(_change(0.02), "gain").say


def test_several_changes_share_one_today_and_name_themselves():
    first = _change(0.02, 0.005)
    second = Change("Valve: one more spare", "availability", BEFORE, BEFORE[::-1])
    scenes = change_story.scenes([first, second])
    assert [s.key for s in scenes].count("today") == 1
    assert sum(s.title.startswith("Valve: one more spare: ") for s in scenes) == 3


def test_rows_with_nothing_to_show_are_left_out():
    base = [{"availability": v} for v in BEFORE]
    better = [{"availability": v + 0.01, "capacity_weighted_availability": v} for v in BEFORE]
    assert change_story._change("same", base, base, 1) is None
    assert change_story._change("failed", base, [], 1) is None
    lead = "capacity_weighted_availability"
    assert change_story._change("base lacks capacity", base, better, 1, lead) is None
    assert change_story._change("both", better, [
        {**r, lead: 0.99} for r in better], 1, lead).field == lead
    assert change_story.scenes([]) == []


def test_a_shorter_outage_is_the_better_one_and_has_its_unit():
    base = [{"mdt": 10.0 + i % 4} for i in range(30)] + [{"mdt": None}] * 5
    other = [{"mdt": 8.0 + i % 4 + 0.01 * (i % 2)} for i in range(30)] + [{"mdt": 9.0}] * 5
    change = change_story._change("Pump: faster", base, other, 1, "mdt", 0.975, "hours")
    assert change.verdict() == "better" and len(change.before) == 30
    say = " ".join(s.say for s in change_story.scenes([change]))
    assert "hours" in say and "points" not in say and " %" in say
    assert "at most" in say and "at least" not in say
    dots = _scene(change, "after").chart
    assert dots.provenance["higher_is_better"] is False
    assert "above it" in dots.caption
    worse = change_story._change("Pump: slower", other, base, 1, "mdt", 0.975, "hours")
    assert worse.verdict() == "worse" and "stays above zero" in _scene(worse, "gain").say


def test_the_verdict_is_the_one_in_the_table():
    """The story had its own bar: What If called a change clear and the
    story of the same change was too close to call."""
    from raptor.api.scenarios.runner import _compared, _is_clear
    base = [{"availability": v} for v in BEFORE]
    other = [{"availability": v + 0.00182 + 0.005 * (-1) ** i} for i, v in enumerate(BEFORE)]
    delta, chance, _paired = _compared(base, other, "availability")
    row = {"metrics": {"availability": {"delta": delta, "p_better": chance}}}
    change = change_story._change("S", base, other, 20, "availability", 0.975)
    assert _is_clear(row, "availability") and change.verdict() == "better"
    assert change.gain() == pytest.approx((delta["mean"], delta["sem"]))


def test_the_page_says_the_runs_are_of_each_design():
    changes = [_change(0.02, 0.005)]
    page = story_html.build(change_story.story_for(changes, "Plant.rbds"),
                            change_story.scenes(changes))
    assert "40 runs of each design" in page and "Plant.rbds" in page
