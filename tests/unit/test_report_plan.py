"""The report's sections and use cases, and that a reader can follow a
reference from a result to its input, in the PDF and in the workbook."""
from __future__ import annotations

import re
import zlib
from pathlib import Path

import pytest

from raptor.api.report_plan import (
    DEFAULT_USE_CASE, SECTION_KEYS, USE_CASES, chosen_sections, section_of,
    use_case_of)

MODELS = Path(__file__).resolve().parents[2] / "new_docs" / "models"


@pytest.fixture(scope="module")
def run(tmp_path_factory):
    """A stored run of a model that has hierarchies and named rates."""
    from raptor.api import run as run_api
    from raptor.cli.common import workspace_for
    with workspace_for() as ws:
        mid = ws.open_model(MODELS / "SolarFarm1.rbds")["model_id"]
        rid = run_api.run(ws, mid, num_runs=3, seed=3, attribution=True,
                          confirm_long_run=True).run_id
        yield ws, mid, rid


def test_sections_come_in_report_order_from_sections_use_cases_or_old_names():
    assert chosen_sections(["raw", "summary"]) == ("summary", "raw")
    assert chosen_sections(["decision", "basis"]) == ("summary", "charts", "basis")
    assert chosen_sections(["diagram", "story", "data_tables"]) == (
        "summary", "charts", "basis", "model", "inputs")
    with pytest.raises(ValueError, match="nope.*study"):
        chosen_sections(["nope"])


def test_a_use_case_is_known_by_its_sections():
    assert DEFAULT_USE_CASE == "study"
    for case in USE_CASES:
        assert set(case.sections) <= set(SECTION_KEYS)
        assert use_case_of(case.sections) == case.key
    assert use_case_of(["raw"]) == ""
    assert use_case_of(["basis", "model", "inputs"], has_results=False) in (
        "study", "describe")


def test_every_reference_in_the_report_leads_somewhere(run):
    from raptor.api.report import report_content
    from raptor.api.report_html import build_html
    ws, _mid, rid = run
    html = build_html(report_content(ws, rid, sections=("record",),
                                     inline_images=True))
    ids = re.findall(r'\bid="([^"]+)"', html)
    assert len(ids) == len(set(ids))
    targets = set(re.findall(r'href="#([^"]+)"', html))
    assert targets <= set(ids)
    assert any(t.startswith("ref-b") for t in targets)
    # from a result to the element, and from the element to its inputs
    drivers = html.split('<h2 id="results">')[1].split("<h2")[0]
    assert 'href="#ref-b' in drivers


def test_the_short_report_has_no_dead_links(run):
    from raptor.api.report import report_content
    from raptor.api.report_html import build_html
    ws, _mid, rid = run
    for case in USE_CASES:
        html = build_html(report_content(ws, rid, sections=(case.key,),
                                         inline_images=True))
        ids = set(re.findall(r'\bid="([^"]+)"', html))
        assert set(re.findall(r'href="#([^"]+)"', html)) <= ids, case.key


def test_the_workbook_has_the_tables_and_references_of_the_report(run):
    from raptor.api.run_tables import bundle_from_run
    from raptor.api.tables import collect_sections
    ws, mid, rid = run
    rbd, bundle = ws.get(mid).rbd, bundle_from_run(ws, rid)
    tables = collect_sections(rbd, bundle, ["record"])
    order = [SECTION_KEYS.index(section_of(t)) for t in tables]
    assert order == sorted(order)
    by = {t.key: t for t in tables}
    elements, drivers = by["model.elements"], by["results.downtime_drivers"]
    names = {r[elements.headers.index("Ref")]: r[elements.headers.index("Name")]
             for r in elements.rows}
    assert drivers.headers[-1] == "Ref"
    found = [(r[0], r[-1]) for r in drivers.rows if r[-1]]
    assert found and all(names[ref] == name for name, ref in found)
    with pytest.raises(ValueError, match="run a simulation first"):
        collect_sections(rbd, None, ["per_run"])


def _embedded(pdf: Path) -> list[bytes]:
    """The files inside a PDF."""
    data = pdf.read_bytes()
    return [zlib.decompress(m[1]) for m in re.finditer(
        rb"/EmbeddedFile\b.*?stream\r?\n(.*?)\r?\nendstream", data, re.S)]


def test_the_model_is_attached_only_when_asked(run, tmp_path):
    pytest.importorskip("weasyprint")
    from raptor.api.report import ReportError, write_report
    from raptor.core.fileio.rbds import load_rbds
    ws, _mid, rid = run
    plain = write_report(ws, rid, tmp_path / "a.pdf", sections=("describe",))
    assert not _embedded(plain)
    held = write_report(ws, rid, tmp_path / "b.pdf", sections=("describe",),
                        attach_model=True)
    (model,) = _embedded(held)
    (tmp_path / "m.rbds").write_bytes(model)
    assert load_rbds(str(tmp_path / "m.rbds")).sections
    with pytest.raises(ReportError, match="only a PDF"):
        write_report(ws, rid, tmp_path / "c.html", attach_model=True)


def test_charts_diagrams_and_tables_have_bookmarks(run):
    weasyprint = pytest.importorskip("weasyprint")
    from raptor.api.report import report_content
    from raptor.api.report_html import build_html
    ws, _mid, rid = run
    content = report_content(ws, rid, inline_images=True)

    def flat(items):
        for title, _where, children, _state in items:
            yield title
            yield from flat(children)
    marks = set(flat(weasyprint.HTML(
        string=build_html(content)).render().make_bookmark_tree()))
    drawn = {c.title for c in content.insight.charts
             if c.series or c.annotations or c.facets}
    assert drawn and drawn <= marks
    assert {lv.name for lv in content.record.level_to_draw()} <= marks
    assert {"System results", "Downtime drivers"} <= marks


def test_a_comment_reads_as_it_does_in_the_inspector():
    from raptor.api.report_model_html import comment_html
    assert comment_html("**Pump** <A>~- **Source:** OEM,~  table 4.~- Rate") == (
        "<b>Pump</b> &lt;A&gt;<br>• <b>Source:</b> OEM, table 4.<br>• Rate")


def test_a_list_of_analyses_prints_as_words(run):
    from raptor.api.report import report_content
    from raptor.api.report_html import build_html
    ws, _mid, rid = run
    html = build_html(report_content(ws, rid, sections=("basis",),
                                     inline_images=True))
    assert "cost, capacity" in html and "&quot;capacity&quot;" not in html
