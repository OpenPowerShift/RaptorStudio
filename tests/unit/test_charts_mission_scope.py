"""The Charts page's Phases control: All / Mission only (graphics finding C4).

The mission-only attribution comes from real runs of two phased golden
fixtures: Phasing3 (its last phase is non-mission) and Phasing1 (every
phase is a mission phase)."""
from __future__ import annotations

import csv
import os
import tempfile
from pathlib import Path

import pytest

pytest.importorskip("PySide6")
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication

from raptor.api.insight import charts, drivers
from raptor.api.insight.attribution import attribute_logs
from raptor.gui.ui.charts_page import ChartsPage
from tests.unit.insight.test_attribution import _two_block_log

GOLDEN = Path(__file__).resolve().parents[1] / "golden"


@pytest.fixture(scope="module")
def qapp():
    return QApplication.instance() or QApplication([])


def _run(name: str) -> tuple[list[dict], dict]:
    from raptor.api import run as run_api
    from raptor.api.run import _rd_to_dict, run_dir
    from raptor.api.run_tables import read_per_run
    from raptor.api.workspace import Workspace
    ws = Workspace(tempfile.mkdtemp())
    mid = ws.open_model(GOLDEN / name / "input.rbd")["model_id"]
    result = run_api.run(ws, mid, num_runs=4, attribution=True,
                         confirm_long_run=True)
    per_run = read_per_run(run_dir(ws, result.run_id), result.run_id) or []
    per_run = [row if isinstance(row, dict) else _rd_to_dict(row) for row in per_run]
    return per_run, drivers.read(ws, result.run_id)


@pytest.fixture(scope="module")
def nonmission():
    """Phasing3: four mission phases and D301-360_Orbit, a non-mission one."""
    return _run("Phasing3")


@pytest.fixture(scope="module")
def all_mission():
    """Phasing1: phased, every phase a mission phase."""
    return _run("Phasing1")


def _page(per_run, attribution, run_id="r_1") -> ChartsPage:
    page = ChartsPage()
    page.set_inputs(per_run=per_run, attribution=attribution, units="hours",
                    run_id=run_id)
    page.select("downtime-pareto")
    return page


def _mission(page: ChartsPage) -> None:
    page.phases_box.setCurrentIndex(page.phases_box.findData("mission"))


def test_hidden_for_an_unphased_model(qapp):
    attribution = attribute_logs([_two_block_log(), _two_block_log()])
    page = _page([{"availability": 0.6, "total_time": 30.0}] * 2, attribution)
    assert page.phases_box.isHidden()


def test_hidden_for_a_phased_model_with_no_non_mission_phase(qapp, all_mission):
    per_run, attribution = all_mission
    assert attribution.get("phases")             # phased ...
    page = _page(per_run, attribution)
    assert page.phases_box.isHidden()            # ... but nothing to leave out


def test_mission_only_redraws_the_chart_with_the_api_data_and_caption(
        qapp, nonmission):
    per_run, attribution = nonmission
    page = _page(per_run, attribution)
    assert not page.phases_box.isHidden() and page.phases_box.isEnabled()
    before = page.selected_spec()
    assert "Mission phases only" not in before.caption
    _mission(page)
    after = page.selected_spec()
    # the same figure run_chart(scope="mission") draws
    api = charts.chart_named("downtime-pareto", attribution=attribution,
                             phase_scope="mission")
    assert after.caption == api.caption
    assert "Mission phases only: excludes D301-360_Orbit" in after.caption
    assert "mission phases only" in after.subtitle
    assert [row["name"] for row in after.series] == [row["name"] for row in api.series]
    # the waterfall steps down to the mission phases' own availability
    page.select("downtime-waterfall")
    scoped = drivers.scoped(attribution, "mission")
    assert page.selected_spec().marks[0]["value"] == pytest.approx(
        scoped["phase_scope"]["availability"])


def test_the_csv_export_names_the_phases_left_out(qapp, nonmission, tmp_path):
    per_run, attribution = nonmission
    page = _page(per_run, attribution)
    _mission(page)
    path = tmp_path / "pareto.csv"
    page.save_csv(str(path))
    rows = list(csv.reader(path.open(encoding="utf-8")))
    assert rows[0][-1] == "phases"
    assert rows[1][-1] == "mission phases only; excludes D301-360_Orbit"


def test_greyed_out_with_the_api_reason_on_outage_anatomy(qapp, nonmission):
    per_run, attribution = nonmission
    page = _page(per_run, attribution)
    _mission(page)
    page.select("outage-anatomy")
    reason = charts.mission_scope_refusal("outage-anatomy")
    assert reason and "not split by phase" in reason
    assert not page.phases_box.isHidden() and not page.phases_box.isEnabled()
    assert page.phases_box.toolTip() == reason
    assert page.phases_box.accessibleDescription() == reason
    assert "Mission phases only" not in page.selected_spec().caption
    with pytest.raises(ValueError, match=reason.split(":")[0]):
        charts.chart_named("outage-anatomy", attribution=attribution,
                           phase_scope="mission")


def test_a_run_from_before_the_mission_view_asks_for_a_re_run(qapp, nonmission):
    per_run, attribution = nonmission
    old = {key: value for key, value in attribution.items() if key != "mission"}
    page = _page(per_run, old)
    assert not page.phases_box.isHidden() and not page.phases_box.isEnabled()
    with pytest.raises(drivers.NoAttribution) as api:
        drivers.scoped(old, "mission")
    text = str(api.value)
    assert page.phases_box.toolTip() == text[:1].upper() + text[1:] + "."
    assert "run it again" in page.phases_box.toolTip()


def test_a_hierarchy_scope_greys_it_out(qapp, nonmission):
    per_run, attribution = nonmission
    hid = next((row["id"] for row in attribution.get("hierarchies") or []), None)
    if hid is None:
        pytest.skip("Phasing3 has no hierarchy")
    page = _page(per_run, attribution)
    _mission(page)
    page.set_scope(hid, follow=False)
    assert not page.phases_box.isEnabled()
    assert "Scope to System" in page.phases_box.toolTip()


def test_the_choice_carries_across_charts_and_resets_for_a_new_result(
        qapp, nonmission):
    per_run, attribution = nonmission
    page = _page(per_run, attribution)
    _mission(page)
    page.select("frequency-duration")
    assert page.phases_box.currentData() == "mission"
    assert "Mission phases only" in page.selected_spec().caption
    page.select("downtime-treemap")
    assert "Mission phases only" in page.selected_spec().caption
    # the same run again (the drivers landing, a partial update) keeps it
    page.set_inputs(per_run=per_run, attribution=attribution, units="hours",
                    run_id="r_1")
    assert page.phases_box.currentData() == "mission"
    # another run resets it
    page.set_inputs(per_run=per_run, attribution=attribution, units="hours",
                    run_id="r_2")
    page.select("downtime-pareto")
    assert page.phases_box.currentData() == "all"
    assert "Mission phases only" not in page.selected_spec().caption
    # and so does a cleared dock (a re-run of the same model)
    _mission(page)
    page.set_inputs()
    page.set_inputs(per_run=per_run, attribution=attribution, units="hours",
                    run_id="r_2")
    assert page.phases_box.currentData() == "all"
