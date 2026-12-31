"""The Results panel's Phases control: All phases / Mission / Non-mission.

One control for the Overview, the Drivers and the Charts. The figures come
from real runs of two phased golden fixtures: Phasing3 (its last phase is
non-mission) and Phasing1 (every phase is a mission phase)."""
from __future__ import annotations

import csv
import os
from pathlib import Path
from types import SimpleNamespace

import pytest

pytest.importorskip("PySide6")
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication

from raptor.api import phase_scope
from raptor.api.insight import charts, drivers
from raptor.api.insight.attribution import attribute_batch
from raptor.api.presentation import probability_text
from raptor.core.engine.runner import run_simulation_with_reports
from raptor.core.fileio.rbd import load_rbd
from raptor.gui.ui import phase_scope_text
from raptor.gui.ui.results import ResultsDock
from tests.unit import phase_edge_models

GOLDEN = Path(__file__).resolve().parents[1] / "golden"
SCOPES = ("mission", "non-mission")


@pytest.fixture(scope="module")
def qapp():
    return QApplication.instance() or QApplication([])


def _run(name: str, runs: int = 4, seed: int = 3) -> SimpleNamespace:
    rbd = load_rbd(str(GOLDEN / name / "input.rbd"))
    report: list = []
    logs, eor, final = run_simulation_with_reports(
        rbd, num_runs=runs, date="fixed", report_sink=report, seed=seed)
    return SimpleNamespace(rbd=rbd, logs=logs, eor=eor, final=final, report=report)


@pytest.fixture(scope="module")
def phased():
    return _run("Phasing3")


@pytest.fixture(scope="module")
def all_mission():
    return _run("Phasing1", runs=2)


@pytest.fixture(scope="module")
def with_capacity():
    """Hierarchies, lost capacity and outages in both kinds of phase: every
    chart that follows the control has something to draw."""
    rbd = load_rbd(str(GOLDEN / "PhasingDemo" / "input.rbd"))
    report: list = []
    capacity: list = []
    logs, eor, final = run_simulation_with_reports(
        rbd, num_runs=4, date="fixed", report_sink=report, seed=3,
        capacity_sink=capacity)
    return SimpleNamespace(
        rbd=rbd, logs=logs, eor=eor, final=final, report=report,
        capacity=capacity,
        attribution=attribute_batch(rbd, logs, capacity_lines=capacity))


def _show(dock: ResultsDock, run: SimpleNamespace, run_id: str = "r_1",
          report: list | None = None) -> ResultsDock:
    dock.set_results(run.logs, run.eor, run.final,
                     report_data=run.report if report is None else report,
                     units="hours", rbd=run.rbd, manifest={"run_id": run_id},
                     attribution=getattr(run, "attribution", None),
                     cap_lines=getattr(run, "capacity", None))
    dock._refresh_drivers()
    return dock


@pytest.fixture()
def dock(qapp, phased):
    dock = _show(ResultsDock(), phased)
    dock.show()
    yield dock
    dock.close()


def _press(dock: ResultsDock, scope: str) -> None:
    dock._phase_bar.buttons[scope].click()


def _card(dock: ResultsDock, key: str) -> tuple[str, str]:
    card = dock._cards[key]
    return card._value.text(), card._caption.text()


def _mean(run, scope, name):
    values = [getattr(phase_scope.scoped_report(rd, scope), name)
              for rd in run.report]
    values = [v for v in values if v is not None]
    return sum(values) / len(values)


def test_hidden_where_there_is_nothing_to_leave_out(qapp, all_mission):
    dock = _show(ResultsDock(), all_mission)
    assert dock.attribution()["phases"]             # phased, all of them mission
    assert dock._phase_bar.isHidden()
    dock.set_phase_scope("mission")                 # nor by a call
    assert dock.shown_phases() == "all"


def test_every_page_starts_at_all_phases(dock):
    assert not dock._phase_bar.isHidden()
    assert dock._phase_bar.scope() == dock.shown_phases() == "all"
    assert dock._phase_bar.note.text() == phase_scope_text.FOLLOWS


@pytest.mark.parametrize("scope", SCOPES)
def test_the_cards_are_of_the_chosen_phases_and_say_so(dock, phased, scope):
    before = {key: _card(dock, key) for key in dock._cards}
    _press(dock, scope)
    value = _card(dock, "Availability")[0]
    assert value == probability_text(_mean(phased, scope, "availability"))
    assert _card(dock, "Delivered capacity fraction")[0] == probability_text(
        _mean(phased, scope, "capacity_weighted_availability"))
    for key in dock._cards:
        if key != "Reliability":
            assert scope in _card(dock, key)[1]
            assert _card(dock, key) != before[key]
    assert dock._gyr_label.text() == phase_scope_text.OVERVIEW[scope]["health"]
    assert dock._mission_gyr_container.isHidden()
    assert f"In the {scope} phases of 4 runs" in dock._summary_sentence.text()
    assert dock._runs_table.headerItem().text(1) == f"Availability ({scope})"
    rows = [dock._runs_table.topLevelItem(i).text(1) for i in range(4)]
    assert rows == [
        f"{phase_scope.scoped_report(rd, scope).availability:.9f}"
        for rd in phased.report]
    # and back: every figure as it was
    _press(dock, "all")
    assert {key: _card(dock, key) for key in dock._cards} == before
    assert not dock._mission_gyr_container.isHidden()
    assert dock._runs_table.headerItem().text(1) == "Availability"


def test_reliability_has_no_non_mission_value(dock):
    whole = _card(dock, "Reliability")
    _press(dock, "mission")
    assert _card(dock, "Reliability") == whole      # it is of the missions
    _press(dock, "non-mission")
    assert _card(dock, "Reliability") == ("N/A", phase_scope.RELIABILITY_REASON)


def test_what_covers_all_phases_is_put_away_or_marked(dock):
    assert dock._story_page.isVisibleTo(dock)
    _press(dock, "mission")
    assert dock._story_page.isHidden() and not dock._story_aside.isHidden()
    assert dock._stop_when.status.text().startswith(phase_scope_text.PRECISION_ALL)
    for page in (dock._details_holder, dock._event_page, dock._raw_page):
        dock._tabs.setCurrentWidget(page)
        assert dock._phase_bar.note.text() == phase_scope_text.ASIDE
    for page in (dock._overview_page, dock._drivers_page, dock._charts_page):
        dock._tabs.setCurrentWidget(page)
        assert "Mission phases only: excludes D301-360_Orbit" in \
            dock._phase_bar.note.text()
    _press(dock, "all")
    assert not dock._story_page.isHidden() and dock._story_aside.isHidden()


@pytest.mark.parametrize("scope", SCOPES)
def test_the_drivers_page_explains_the_chosen_downtime(dock, scope):
    _press(dock, scope)
    page = dock._drivers_page
    found = drivers.scoped(dock.attribution(), scope)
    assert page.caption.text().startswith(drivers.caption(found)[:40])
    assert f"in the {scope} phases" in page.footer.text()
    assert page.chart._attribution["phase_scope"]["scope"] == scope
    assert page.chart._rows[0]["name"] == found["elements"][0]["name"]
    # what the page is asked for stays the run's whole attribution
    assert "scopes" in dock.attribution()


@pytest.mark.parametrize("scope", SCOPES)
def test_a_chart_is_the_one_the_api_draws(dock, scope):
    page = dock._charts_page
    page.select("downtime-pareto")
    before = page.selected_spec().caption
    _press(dock, scope)
    api = charts.chart_named("downtime-pareto", attribution=dock.attribution(),
                             phase_scope=scope)
    spec = page.selected_spec()
    assert (spec.caption, spec.subtitle, spec.y_label) == (
        api.caption, api.subtitle, api.y_label)
    assert [row["name"] for row in spec.series] == [r["name"] for r in api.series]
    page.select("frequency-duration")               # the next chart keeps it
    assert f"{scope} phases only" in page.selected_spec().subtitle
    _press(dock, "all")
    page.select("downtime-pareto")
    assert page.selected_spec().caption == before


def _drawn_over(dock: ResultsDock, scope: str, folder: Path) -> set[str]:
    """Every chart `dock` draws over `scope`, each one checked: what it says
    under its title, in its data and in its CSV."""
    _press(dock, scope)
    page, words, drawn = dock._charts_page, f"{scope} phases only", set()
    for entry in page._catalogue():
        name = "hierarchy-treemap" if entry.key == "hierarchy-map" else entry.key
        if name not in charts.PHASE_SCOPE_CHARTS:
            assert entry.build is None, entry.key
            assert entry.missing == charts.phase_scope_reason(name)
            continue
        if entry.missing:
            continue
        page.select(entry.key)      # as the page draws it, not as listed
        spec = page.selected_spec()
        assert spec is not None, entry.key
        drawn.add(name)
        assert spec.subtitle.lower().count(words) == 1, entry.key
        assert spec.caption.count(words.capitalize()) == 1, entry.key
        assert spec.provenance["phase_scope"]["scope"] == scope, entry.key
        path = folder / f"{entry.key}.csv"
        page.save_csv(str(path))
        rows = list(csv.reader(path.open(encoding="utf-8")))
        assert rows[0][-1] == "phases", entry.key
        assert {row[-1].split(";")[0] for row in rows[1:]} <= {words}, entry.key
    return drawn


@pytest.mark.parametrize("scope", SCOPES)
def test_no_chart_shows_all_phases_under_a_scope(
        qapp, with_capacity, scope, tmp_path):
    flat = phase_edge_models.run(phase_edge_models.model(tmp_path, end=240))
    drawn = set()
    for ran in (with_capacity, flat):               # ... and one without hierarchies
        dock = _show(ResultsDock(), ran)
        dock.show()
        drawn |= _drawn_over(dock, scope, tmp_path)
        dock.close()
    assert drawn == set(charts.PHASE_SCOPE_CHARTS) - {
        "hierarchy-sunburst"}                       # the treemap's other layout


def test_the_csv_export_names_the_phases_left_out(dock, tmp_path):
    _press(dock, "mission")
    dock._charts_page.select("downtime-pareto")
    path = tmp_path / "pareto.csv"
    dock._charts_page.save_csv(str(path))
    rows = list(csv.reader(path.open(encoding="utf-8")))
    assert rows[0][-1] == "phases"
    assert rows[1][-1] == "mission phases only; excludes D301-360_Orbit"


def test_a_run_from_before_the_split_asks_for_a_re_run(qapp, phased):
    old = [SimpleNamespace(**{**vars(rd), "phase_split": None})
           for rd in phased.report]
    dock = _show(ResultsDock(), phased, report=old)
    assert not dock._phase_bar.isHidden()
    assert "run it again" in dock._phase_bar.note.text()
    assert dock._phase_bar.buttons["all"].isEnabled()
    for scope in SCOPES:
        assert not dock._phase_bar.buttons[scope].isEnabled()
        assert "run it again" in dock._phase_bar.buttons[scope].toolTip()
        dock.set_phase_scope(scope)
        assert dock.shown_phases() == "all"


def test_a_re_run_keeps_the_choice_and_another_model_does_not(dock, phased):
    _press(dock, "mission")
    dock.clear(keep_chart_state=True)
    assert dock._phase_bar.isHidden()               # the results were dropped
    dock.set_running({})
    assert not dock._phase_bar.isHidden()           # ... to run it again
    assert dock._phase_bar.scope() == "mission"
    _show(dock, phased, "r_2")
    assert dock.shown_phases() == dock._phase_bar.scope() == "mission"
    assert "mission-phase" in _card(dock, "Availability")[1]
    dock.clear()
    _show(dock, phased, "r_3")
    assert dock.shown_phases() == dock._phase_bar.scope() == "all"
    assert dock._charts_page.phase_scope() == "all"


def test_a_run_is_compared_with_the_one_before_over_the_same_phases(
        qapp, phased):
    dock = _show(ResultsDock(), phased, "r_1")
    dock.clear(keep_chart_state=True)
    _show(dock, _run("Phasing3", seed=9), "r_2")
    seen = {}
    for scope in ("all", *SCOPES):
        dock.set_phase_scope(scope)
        seen[scope] = dock._cards["Availability"].change_text()
        assert probability_text(_mean(phased, scope, "availability")) in seen[scope]
    assert len(set(seen.values())) == 3


def test_the_live_overview_follows_the_choice(dock, phased):
    _press(dock, "mission")
    dock.clear(keep_chart_state=True)
    dock.set_running({})
    dock._tabs.show()
    dock._tabs.setCurrentWidget(dock._overview_page)
    QTest.qWait(20)
    dock.show_live_overview(phased.report[:2], 4, "hours")
    assert not dock._phase_bar.isHidden()
    assert "mission-phase" in _card(dock, "Availability")[1]
    _press(dock, "non-mission")                     # while the batch runs
    assert "non-mission-phase" in _card(dock, "Availability")[1]


def test_a_saved_result_opens_with_its_split(dock, phased, tmp_path):
    import json

    from raptor.core.fileio import rbdz
    archive = tmp_path / "phased.rbdz"
    rbdz.write_archive(archive, "model placeholder", results=dock.archive_payload())
    files, _ = rbdz.extract_results(archive, tmp_path / "extracted")
    saved = ResultsDock()
    assert saved.set_archive_results(
        files, json.loads(files["summary.json"].read_text()), rbd=phased.rbd)
    for scope in SCOPES:
        for shown in (dock, saved):
            _press(shown, scope)
        for key in dock._cards:
            assert _card(saved, key) == _card(dock, key)
        assert saved._drivers_page.caption.text() == dock._drivers_page.caption.text()


# -- outages that cross a phase change, and phases no run reached ----------

@pytest.fixture()
def edge(qapp, tmp_path):
    """Results of a model worked out by hand, that ends at `end`."""
    docks = []

    def make(end: float) -> ResultsDock:
        ran = phase_edge_models.run(phase_edge_models.model(tmp_path, end=end))
        docks.append(_show(ResultsDock(), ran))
        docks[-1].show()
        return docks[-1]
    yield make
    for dock in docks:
        dock.close()


def test_down_without_an_outage_of_its_own_is_said(edge, monkeypatch):
    dock = edge(24)                                 # one outage, 10 h to 15 h
    _press(dock, "non-mission")
    said = dock._summary_sentence.text()
    assert phase_scope_text.OVERVIEW["non-mission"]["none_started"] in said
    assert "never went" not in said
    _press(dock, "mission")
    assert "No outage started" not in dock._summary_sentence.text()
    # ... and the outage that did start by day is only partly there
    chart, headings = dock._drivers_page.chart, []
    real = chart._heading
    monkeypatch.setattr(chart, "_heading", lambda *a: headings.append(a) or real(*a))
    chart.resize(900, 1200)
    chart.grab()
    assert any("ran on into a non-mission phase" in str(text)
               for heading in headings for text in heading)


def test_phases_no_run_reached_have_no_figures(edge, tmp_path):
    def dock_model(end):
        return phase_edge_models.model(tmp_path, end=end)
    dock = edge(11)                                 # before the first night
    _press(dock, "non-mission")
    said = phase_scope_text.OVERVIEW["non-mission"]["not_reached"]
    assert dock._summary_sentence.text() == said
    assert dock._drivers_page.caption.text() == said
    assert dock._gyr_label.isHidden() and dock._gyr_holder.isHidden()
    for key in ("Availability", "System_Failures", "Reliability"):
        assert _card(dock, key)[0] == "N/A", key
    # ... nor a comparison with the run before
    dock.clear(keep_chart_state=True)
    _show(dock, phase_edge_models.run(dock_model(11)), "r_2")
    _press(dock, "non-mission")
    assert not any(card.change_text() for card in dock._cards.values())
    assert dock._runs_table.topLevelItem(0).text(1) == "N/A"
    _press(dock, "mission")
    assert not dock._gyr_holder.isHidden()
    assert _card(dock, "System_Failures")[0] != "N/A"


# -- the parts that do not follow, or must not lag -------------------------

def test_a_chart_without_a_view_offers_all_phases(dock):
    _press(dock, "mission")
    page = dock._charts_page
    page.select("reliability-curve")
    entry = page._entries["reliability-curve"]
    assert entry.action == "Show all phases"
    assert not page.missing_action.isHidden()
    assert page.missing_action.text() == "Show all phases"
    page.missing_action.click()
    assert dock.shown_phases() == dock._phase_bar.scope() == "all"
    assert page.selected_key() == "reliability-curve"


def test_no_picture_of_other_phases_is_kept(dock, monkeypatch):
    page = dock._charts_page
    page.select("downtime-pareto")
    assert page.chart.spec() is not None
    page._thumbs["downtime-pareto"] = (None, (), None, 0.0)
    blanked = []
    monkeypatch.setattr(page.overview, "forget_pictures",
                        lambda: blanked.append(True))
    monkeypatch.setattr(page, "_rebuild", lambda *a, **k: None)
    page.set_phase_scope("mission")
    assert page.chart.spec() is None and not page._thumbs and blanked


def test_a_target_waits_for_all_phases(dock):
    page = dock._charts_page
    page.select("ecdf")
    page.set_target(0.95)
    marks = [m.get("kind") for m in page.selected_spec().marks]
    assert not page.target_button.isHidden()
    _press(dock, "mission")
    assert page.target == 0.95                      # kept for all phases
    assert page.target_button.isHidden()
    assert len(page.selected_spec().marks) < len(marks)
    assert "target" not in page.selected_spec().caption.lower()
    _press(dock, "all")
    assert [m.get("kind") for m in page.selected_spec().marks] == marks


def test_the_explainer_defines_a_measure_over_the_phases_shown(dock):
    _press(dock, "mission")
    dock._explain_measure("Availability")
    assert "time in the mission phases" in dock._explainer._body.text()
    # the Tables cover all phases, whatever the control says
    dock._explain_measure("Availability", phase_scope.ALL)
    assert "simulated time" in dock._explainer._body.text()
    assert "mission phases" not in dock._explainer._title.text()


def test_the_control_has_a_name_for_screen_readers(dock):
    assert dock._phase_bar.accessibleName() == "Phases"


def test_the_status_bar_says_it_covers_all_phases(qapp, phased):
    from raptor.gui.ui.main_window import MainWindow
    window = MainWindow()
    try:
        _show(window._results, phased)
        window._update_status_summary(phased.report, "hours")
        assert window._summary_phases.isHidden()
        plain = window._summary_labels["Ao"].toolTip()
        _press(window._results, "mission")
        assert not window._summary_phases.isHidden()
        assert window._summary_phases.text() == phase_scope_text.STATUS_ALL
        assert phase_scope_text.STATUS_TIP in window._summary_labels["Ao"].toolTip()
        window._hide_summary_while_stepping(True)   # no readouts to speak of
        assert window._summary_phases.isHidden()
        window._hide_summary_while_stepping(False)
        assert not window._summary_phases.isHidden()
        _press(window._results, "all")
        assert window._summary_phases.isHidden()
        assert window._summary_labels["Ao"].toolTip() == plain
    finally:
        window._dirty = False
        window.close()
        window.deleteLater()


@pytest.mark.parametrize("lang", ("de", "es", "ja", "pt_BR", "zh_CN"))
def test_downtime_of_the_system_and_of_its_phases_are_two_texts(lang):
    import json
    texts = json.loads((GOLDEN.parents[1] / "tools" / f"locale_{lang}.json")
                       .read_text(encoding="utf-8"))
    by_design = ("%1 of {} downtime is time in a non-mission phase (%2), counted "
                 "as down by design, not a failure.")
    assert (texts[by_design.format("system")]
            != texts[by_design.format("non-mission-phase")])
