"""The PDF report's layout (`raptor.api.report_html`), without Qt: what the
cover, the contents and each section hold, which pages turn landscape,
how wide and long tables are handled, and that weasyprint makes a PDF."""
from __future__ import annotations

from pathlib import Path

from raptor.api.model_record import model_record
from raptor.api.presentation import RunInfo
from raptor.api.report_html import (
    EVENT_LOG_ROWS, Figure, LANDSCAPE_MAX_COLS, RAW_LINES, ReportContent, TOP_ROWS, TextBlock,
    build_html, write_pdf)
from raptor.api.report_plan import use_case
from raptor.api.tables import RESULTS, ResultsBundle, Table, result_tables
from raptor.core.fileio.rbd import load_rbd

GOLD = Path(__file__).resolve().parents[1] / "golden"


def _results(name="LadL7Weak"):
    lines = (GOLD / name / "ours" / "rpt_final_results_ours.txt"
             ).read_text().splitlines()
    return result_tables(ResultsBundle(final_lines=lines, units="hours"))


def _content(**kw) -> ReportContent:
    base = dict(title="Probe", revision="B", date="2026-10-21",
                info=RunInfo(model="Probe", runs=60, termination="5,000 hours",
                             units="hours"),
                results=_results())
    base.update(kw)
    return ReportContent(**base)


def test_the_cover_has_the_title_block_run_info_and_key_figures():
    html = build_html(_content())
    assert '<h1 id="top">Probe</h1>' in html
    assert "Revision B · 2026-10-21" in html
    assert "<th>Runs</th><td>60</td>" in html
    # Availability's mean, as a percentage as the Story gives it, as a card.
    assert '<div class="k">Availability</div><div class="v">96.7796 %</div>' \
        in html
    # plain words on the cover, the acronym kept small under the value
    assert '<div class="k">Time between outages</div>' in html
    assert "(MTBDE)</div>" in html and '<div class="k">MTBDE</div>' not in html


def test_colophon_names_only_this_year_and_no_port_or_licence_history():
    """A printout carries a plain copyright line. The year is read when the
    report is built, so it is the year of the print, not of the model or
    of the application's launch."""
    from datetime import datetime as real_datetime

    class _Frozen(real_datetime):
        @classmethod
        def now(cls, tz=None):
            return cls(2031, 4, 5)

    import raptor.api.report_html as report_html
    original = report_html.datetime
    report_html.datetime = _Frozen
    try:
        html = build_html(_content())
    finally:
        report_html.datetime = original
    assert ("Made with RAPTOR Studio. Copyright © 2031 OpenPowerShift."
            in html)
    assert "port of RAPTOR 7" not in html
    assert "Booz Allen Public License" not in html


def test_contents_lists_each_section_with_a_page_number():
    html = build_html(_content())
    assert '<a href="#results">System results</a>' in html
    assert '<a href="#element_results">Results for each element</a>' in html
    assert "target-counter(attr(href), page)" in html


def test_results_are_grouped_as_on_screen_with_readable_names():
    html = build_html(_content())
    for heading in ("Summary", "Logistics", "Sparing", "Cost"):
        assert f"<h3>{heading}</h3>" in html
    assert "<h4>Life-cycle cost</h4>" in html
    assert "MTBDE (hours)" in html and "Total_Cost" not in html


def test_weak_link_results_are_by_element_or_the_report_says_why_not():
    with_weak = build_html(_content())
    assert "<h4>Block availability</h4>" in with_weak
    without = build_html(_content(
        weak_link_note="It was off.",
        results=[t for t in _results() if t.section != "Weak link"]))
    assert "<p>It was off.</p>" in without


def test_a_section_with_a_wide_table_is_landscape():
    """Operating cost has ten columns: its section turns landscape as a
    whole, rather than one page at a time."""
    html = build_html(_content())
    assert '<section class="landscape"><h2 id="element_results">' in html
    narrow = [t for t in _results() if t.section == "Summary"]
    assert '<section><h2 id="results">' in build_html(_content(
        results=narrow))


def test_a_very_wide_table_is_split_into_column_groups():
    headers = ["Run"] + [f"M{i}" for i in range(25)]
    t = Table("results.per_run", "Each run", RESULTS, headers,
              [[1] + [0.5] * 25])
    html = build_html(_content(results=[t]))
    groups = -(-25 // LANDSCAPE_MAX_COLS)
    assert html.count("<th class=\"l\">Run</th>") == groups
    assert f"Each run (1 of {groups})" in html


def test_long_text_and_logs_are_capped_and_say_so():
    log = Table("results.event_log", "Event log", RESULTS,
                ["Run", "Time", "Type", "Element", "State", "Detail"],
                [[1, i, "Block", "A", "Good", ""] for i in
                 range(EVENT_LOG_ROWS + 5)], text_cols={2, 3, 4, 5})
    raw = TextBlock("End of Run", [f"line {i}" for i in range(RAW_LINES + 7)],
                    where="Save it from the Raw tab.")
    html = build_html(_content(event_log=log, raw=[raw]))
    assert f"The first {EVENT_LOG_ROWS:,} of {EVENT_LOG_ROWS + 5:,} rows." \
        in html
    assert f"The first {RAW_LINES:,} of {RAW_LINES + 7:,} lines. Save it " \
        in html
    pre = html.split('<pre class="raw">')[1].split("</pre>")[0]
    assert pre.endswith(f"line {RAW_LINES - 1}")


def test_a_diagram_cut_into_strips_stays_under_one_caption():
    record = model_record(load_rbd(str(GOLD / "HierarchyExample" / "input.rbd")))
    home, other = record.level_to_draw()[:2]
    strips = [Figure("Home", f"d{i}.png", part=i, of=3, level=home.id)
              for i in (1, 2, 3)]
    html = build_html(_content(record=record, diagrams=[
        *strips, Figure(other.name, "o.png", level=other.id)]))
    assert html.count('class="strips"') == 1
    assert 'class="strips"' in html and "shown in 3 strips" in html
    assert html.count('<div class="strip">') == 3
    assert html.index('src="d3.png"') < html.index('src="o.png"')


def test_a_cut_table_says_where_the_rest_is():
    """The whole table is in another section: the note may only send the
    reader there when this report has it."""
    t = Table("results.downtime_drivers", "Downtime drivers", RESULTS,
              ["Element", "Share of downtime"],
              [[f"Pump{i}", 0.01] for i in range(TOP_ROWS + 5)])
    study = build_html(_content(results=[t], sections=use_case("study").sections))
    assert f"The first {TOP_ROWS} of {TOP_ROWS + 5} rows." in study
    assert "made without it" in study and f"Pump{TOP_ROWS}<" not in study
    full = build_html(_content(results=[t], sections=use_case("record").sections))
    assert "All of them are in the chapter" in full and f"Pump{TOP_ROWS}<" in full


def test_censored_estimates_are_marked():
    lines = (GOLD / "LadL7Cap" / "ours" / "rpt_final_results_ours.txt"
             ).read_text().splitlines()
    html = build_html(_content(results=result_tables(ResultsBundle(
        final_lines=lines, units="hours"))))
    assert "MDT (hours, 39 runs)" in html


def test_weasyprint_writes_a_pdf(tmp_path):
    out = tmp_path / "r.pdf"
    write_pdf(build_html(_content()), out, tmp_path)
    assert out.read_bytes()[:5] == b"%PDF-"


def test_the_report_opens_with_the_story_figures_and_measure_guide():
    from raptor.api.insight import charts
    from raptor.api.insight.report_section import InsightSection

    spec = charts.trial_outcome(
        [{"availability": 0.9}, {"availability": 1.0}], target=0.95)
    insight = InsightSection(
        story={"headline": {"value_text": "0.95", "label": "Availability",
                            "target_text": "Availability >= 95 %",
                            "gap_text": "met"},
               "proportion": "2 runs in 2 met the target",
               "drivers": [{"name": "Pump", "share": 0.6}],
               "findings": [{"severity": "warning", "message": "Check spare stock"}],
               "provenance": {"runs": 2, "run_id": "r_1",
                              "model_hash": "abcdef123456"}},
        charts=[spec], measure_ids=["availability"],
        findings=[{"severity": "warning", "rule": "M-SPR-001",
                   "message": "Shelf likely empty", "why": "stock is 0"}],
        suppressed=[{"rule": "M-PM-003", "reason": "planned for next outage"}])
    html = build_html(_content(insight=insight))
    assert "Availability (Ao)" in html
    assert "How to read this report" in html
    assert "<svg" in html and "Run-to-run availability" in html
    assert "Shelf likely empty" in html and "stock is 0" in html
    assert "planned for next outage" in html
    # Story and charts come before the results; checks close the report.
    assert html.index("id=\"summary\"") < html.index("id=\"results\"")
    assert html.index("id=\"checks\"") > html.index("id=\"results\"")


def test_a_lower_bound_on_the_cover_is_explained_there():
    from raptor.api import report_html as rh
    content = _content()
    summary = next(t for t in content.results if t.key == "results.summary")
    col = summary.headers.index("Mean")
    for row in summary.rows:
        if str(row[0]).startswith("MTBDE"):
            row[col] = ">4,999.0"
    html = rh._key_figures(content)
    assert '<div class="v">&gt;' in html
    assert "means at least this" in html


def test_time_between_outages_is_pooled_with_mtbde_kept_small():
    """Rare outages: Raptor's MTBDE is a per-run floor (>4,999), the pooled
    rate is what the run found; few outages are rounded and said to be so."""
    from raptor.api.presentation import OutageRate
    from raptor.api.report_html import _key_figures
    few = _key_figures(_content(outage_rate=OutageRate(outages=2, runs=200,
                                                       up_time=1_751_988.0)))
    assert '<div class="v">about 880,000</div>' in few
    assert "2 outages in 200 runs; too few for a firm figure" in few
    assert "all runs pooled" in few
    assert "MTBDE is a different estimate, the mean of each run" in few
    many = _key_figures(_content(outage_rate=OutageRate(outages=40, runs=60,
                                                        up_time=290_000.0)))
    assert "7,250" in many and "too few" not in many
    none = _key_figures(_content(outage_rate=OutageRate(outages=0, runs=60,
                                                        up_time=300_000.0)))
    assert '<div class="v">No outage</div>' in none


def test_the_cover_has_key_figures_without_the_result_tables():
    content = _content()
    summary = next(t for t in content.results if t.key == "results.summary")
    html = build_html(_content(results=[], summary=summary))
    assert '<div class="k">Availability</div>' in html
    assert "<h3>Summary</h3>" not in html
    assert "<h3>Summary</h3>" in build_html(content)  # the check can fail


def test_the_cover_lists_only_the_analyses_that_were_on():
    """A run summary keeps analyses as {name: on}; the cover named every
    key, so a model with neither said "Analyses: Capacity, Cost"."""
    import os

    from raptor.api.presentation import run_info
    from raptor.core.fileio.rbd import load_rbd
    gold = os.path.join(os.path.dirname(__file__), "..", "golden",
                        "TwoBlockRedundancy", "input.rbd")
    info = run_info(load_rbd(gold), model="m", runs=3, units="hours",
                    manifest={"analyses": {"capacity": False, "cost": True,
                                           "weak_link": False}})
    assert info.analyses == ["Cost"]
    none = run_info(load_rbd(gold), model="m", runs=3, units="hours",
                    manifest={"analyses": {"capacity": False, "cost": False}})
    assert none.analyses == []


def test_the_run_summary_line_says_what_the_pooled_rate_is():
    from raptor.api.presentation import OutageRate
    rate = OutageRate(outages=40, runs=60, up_time=290_000.0)
    assert rate.to_dict() == {"outages": 40, "runs": 60, "up_time": 290_000.0,
                              "between": 7250.0, "few": False}
    line = rate.sentence("hours")
    assert line.startswith("Time between outages, pooled: 7250 hours (40 outages in 60 runs).")
    assert "averages each run's own figure" in line
    assert "too few" in OutageRate(outages=2, runs=5, up_time=10.0).sentence()
    assert "a floor" in OutageRate(outages=0, runs=5, up_time=10.0).sentence()


def test_raptor_run_prints_and_returns_the_pooled_rate(tmp_path, capsys):
    import json

    from raptor.api import build
    from raptor.cli.main import main
    from raptor.core.fileio.rbd import save_rbd
    model = tmp_path / "m.rbd"
    save_rbd(build.build_from_spec({
        "blocks": [{"name": "Pump", "fail_dist": "Exponential", "fail_params": [50],
                    "repair_dist": "Exponential", "repair_params": [5]}],
        "nodes": [{"name": "Start", "type": 1}, {"name": "End", "type": 3}],
        "links": [{"from": "Start", "to": "Pump"}, {"from": "Pump", "to": "End"}],
        "experiment": {"trials": 4, "termination_type": "TimeSim", "term_condition": 500.0}}), str(model))
    assert main(["run", str(model), "-f", "json"]) == 0
    doc = json.loads(capsys.readouterr().out)
    outages = doc["outages"]
    assert outages["runs"] == 4
    assert outages["outages"] == sum(r["num_system_failures"] for r in doc["runs"])
    assert main(["run", str(model)]) == 0
    assert "Time between outages, pooled:" in capsys.readouterr().out


def test_the_cost_card_prints_the_model_currency():
    """C20: "TOTAL COST 131,526.98" with no currency beside "$26.3k" bars."""
    summary = Table("results.summary", "Summary", "RESULTS", ["Metric", "Mean"],
                    [["Total cost", 131526.98]], section="Summary")
    html = build_html(_content(results=[summary]))
    assert '<div class="k">Total cost</div><div class="v">$131,526.98</div>' in html
    html = build_html(_content(results=[summary], currency="€"))
    assert '<div class="v">€131,526.98</div>' in html


def test_the_cost_pareto_axis_names_the_currency():
    from raptor.api.insight import charts
    from raptor.api.insight.axes import currency
    rows = [{"name": "Pump", "total": 10.0}]
    assert charts.cost_pareto(rows).y_label == "cost ($)"
    with currency("€"):
        assert charts.cost_pareto(rows).y_label == "cost (€)"


def test_the_model_checks_rule_column_does_not_wrap():
    """User testing finding 9: "R-QUA-003" was given one character's width
    and printed as "R-" over "QUA-003"."""
    from types import SimpleNamespace

    from raptor.api.report_html import _CSS, _checks_html
    insight = SimpleNamespace(findings=[{
        "severity": "info", "rule": "R-QUA-003",
        "message": "a long finding " * 20, "why": "a long reason " * 20}],
        suppressed=[])
    html = _checks_html(insight)
    assert '<td class="nw">R-QUA-003</td>' in html
    assert '<td class="nw">info</td>' in html
    assert "table.checks td.nw { white-space: nowrap; }" in _CSS


def test_a_chart_with_nothing_to_plot_is_one_line():
    """User testing (graphics, minor): a chart with nothing to plot took a
    whole report page for its title and "nothing to show"."""
    from types import SimpleNamespace

    from raptor.api.insight.charts import ChartSpec
    from raptor.api.report_html import _charts_html
    empty = ChartSpec("pareto", "Who causes the downtime", "", "x", "y", series=[],
                      caption="The system never went down in these runs.")
    full = ChartSpec("pareto", "Full", "", "x", "y",
                     series=[{"name": "Pump", "value": 0.5}], caption="")
    html = _charts_html(SimpleNamespace(charts=[empty, full]))
    assert ('<p class="chart-empty"><strong>Who causes the downtime</strong>: '
            "The system never went down in these runs.</p>") in html
    assert html.count('<div class="chart" data-title="Full">') == 1
