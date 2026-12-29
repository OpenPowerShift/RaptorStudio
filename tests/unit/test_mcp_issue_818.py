"""Issue #818: MCP results that hid or blurred the answer, and their wording."""
from __future__ import annotations

import asyncio

import pytest

import raptor


@pytest.fixture
def server(tmp_path):
    from raptor.mcp import server as srv
    srv.import_all_tool_modules()
    args = srv._build_parser().parse_args(["--workspace", str(tmp_path / "ws")])
    (tmp_path / "ws").mkdir()
    srv.mcp._raptor_args = args
    srv.mcp._raptor_ws = None
    yield srv
    srv.mcp._raptor_ws = None


def call(server, tool, **args):
    result = asyncio.run(server.mcp.call_tool(tool, args))
    text = "\n".join(c.text for c in result.content if hasattr(c, "text"))
    return result.structured_content, text


# ---- 1: the delivered-capacity share under the threshold ---------------------

def test_the_yearly_text_gives_the_delivered_capacity_share():
    from raptor.api.insight.drivers import period_lines
    from raptor.api.insight.periods import PeriodSpec, period_summary
    outages = {"runs": [{"start": 0.0, "end": 8760.0 * 4, "red": []}]}
    sink = {"t": [0.0, 8760.0, 17520.0, 26280.0], "flow": [99.0, 98.0, 90.0, 98.0]}
    s = period_summary(outages, PeriodSpec(8760.0), capacity_runs=[sink],
                       generated=100.0, threshold=0.97, units="hours")
    assert "0 of the 4 years (0 %) fall below 97 %" in s["sentence"]
    assert ("1 of the 4 years (25 %) deliver less than 97 % of the flow"
            in s["sentence"])
    below = [line for line in period_lines(s) if line.startswith("Below 97 %")]
    assert len(below) == 2
    # Wilson, 1 of 4: 4.56 % to 69.9 %
    assert "1 of 4 periods, 25 % (95 % interval 4.56 % to 69.9 %" in below[1]


# ---- 2: the lost-flow SE of a recommendation ----------------------------------

def _repairable(server):
    data, _ = call(server, "create_model", name="M", template="parallel", n=2)
    mid = data["model_id"]
    call(server, "configure_system", model_id=mid, run_length=2000, num_runs=6)
    return mid


def test_lost_flow_avoided_carries_the_paired_standard_error():
    from raptor.api.scenarios import recommend
    metric = {"delta": {"mean": 0.001, "sem": 0.0005}, "p_better": 0.9}
    entry = {"run_id": None, "metrics": {
        "availability": metric,
        "lost_flow": {"delta": {"mean": -21.69, "sem": 6.3}, "p_better": 0.99}}}
    row = recommend._row(
        recommend.Proposal("P", "B", "repair", "repair", ("block:B.x=1",)),
        entry, [], None, {"confidence": 0.95, "min_gain": 0.0})
    assert row["gain"]["lost_flow_avoided"] == 21.69
    assert row["gain"]["lost_flow_sem"] == 6.3


def test_the_recommendation_text_says_what_was_judged_once():
    """The ± and the measure were each said twice in one answer."""
    from raptor.api.scenarios.recommend import _basis, _note
    bars = {"metric": "capacity_weighted_availability", "min_gain": 0.01,
            "confidence": 0.975, "tested": 1, "material_share": 0.05}
    note = _note(bars)
    assert note.count("Each ± is 1 standard error") == 1
    assert note.count(_basis(bars["metric"])) == 1


def test_the_recommendation_notes_give_the_lost_flow_with_its_error():
    from types import SimpleNamespace

    from raptor.mcp.tools_run import _recommend_notes
    rows = [{"name": "Halve", "gain": {"lost_flow_avoided": 21.69, "lost_flow_sem": 6.3}},
            {"name": "Spare", "gain": {"lost_flow_avoided": 2.0, "lost_flow_sem": 6.0}}]
    text = "\n".join(_recommend_notes(SimpleNamespace(rows=rows), "availability"))
    assert "Availability counts only the time with no flow at all" in text
    assert "| Halve | +21.69 ± 6.3 | +3.4 |" in text
    text = "\n".join(_recommend_notes(SimpleNamespace(rows=rows),
                                      "capacity_weighted_availability"))
    assert "| Halve |" in text and "Availability counts" not in text
    plain = [{"name": "Halve", "gain": {"lost_flow_avoided": None}}]
    assert "lost flow" not in "\n".join(
        _recommend_notes(SimpleNamespace(rows=plain), "availability"))


# ---- 3: the hierarchy table ---------------------------------------------------

def _attribution():
    def hier(hid, name, block, down=0.0):
        return {"id": hid, "name": name, "parent": 0, "depth": 1,
                "dtci": {"mean": down, "sem": 0.0}, "main_cause": None,
                "members": [{"kind": "block", "id": block}],
                "member_count": 1, "starter_count": 0}
    return {"capacity": {"lost_energy": {"mean": 100.0, "sem": 1.0, "n": 8},
                         "elements": [
                             {"kind": "block", "id": 1, "lost_energy": {"mean": 20.0}},
                             {"kind": "block", "id": 2, "lost_energy": {"mean": 50.0}},
                             {"kind": "block", "id": 3, "lost_energy": {"mean": 30.0}}]},
            "hierarchies": [hier(1, "T01", 1), hier(2, "T02", 2), hier(3, "T03", 3)]}


def test_hierarchies_without_downtime_are_ranked_by_lost_capacity():
    from raptor.api.insight.drivers import hierarchy_lines, ranked_hierarchies
    att = _attribution()
    rows = ranked_hierarchies(att)
    assert [r["name"] for r in rows] == ["T02", "T03", "T01"]
    assert rows[0]["lost_capacity_share"] == {"mean": 0.5, "sem": None, "n": 8}
    assert rows[0]["lost_capacity"]["mean"] == 50.0
    table = hierarchy_lines(att, 2)
    assert table[2].startswith("T02") and table[3].startswith("T03")
    # lost capacity ranks a capacity model's hierarchies, as it does its
    # elements in the Story and in Recommend, also when one stops the system
    att["hierarchies"][0]["dtci"]["mean"] = 0.4
    assert ranked_hierarchies(att)[0]["name"] == "T02"
    # and without capacity analysis the stored rows are unchanged
    assert ranked_hierarchies({"hierarchies": att["hierarchies"]}) == att["hierarchies"]


# ---- 4: the lost-capacity layer -----------------------------------------------

def _layer():
    def row(i, value, band):
        return {"kind": "block", "id": i, "name": f"B{i}", "value": value,
                "sem": None, "low": None, "high": None, "band": band,
                "main_cause": "repair", "cause_label": "Hands-on repair",
                "glyph": "R", "causes": {"repair": 1.0}, "uncertain": False}
    return {"layer": "lost-capacity", "measure": "share of the lost flow",
            "largest": 0.04, "runs": 8, "hierarchies": [], "uncertain_above": 0.5,
            "elements": [row(1, 0.04, "high"), row(2, 0.035, "high"),
                         row(3, 0.035, "high"), row(4, 0.01, "low")]}


def test_the_layer_scale_includes_what_a_hierarchy_shows():
    from raptor.api.insight.canvas import on_level
    scaled = on_level(_layer(), [0.08])
    assert scaled["largest"] == 0.08
    assert [r["band"] for r in scaled["elements"]] == ["mid", "mid", "mid", "low"]
    layer = _layer()
    assert on_level(layer, [0.03]) is layer and on_level(layer, []) is layer


def _hierarchy_model():
    from raptor.api.build import build_from_spec
    return build_from_spec({
        "system": {"run_length": 100, "num_runs": 1},
        "blocks": [{"id": i, "name": f"B{i}", "fail_dist": "Exponential",
                    "fail_params": [260000], "parent": 50 if i in (2, 3) else 0}
                   for i in (1, 2, 3, 4)],
        "hierarchies": [{"id": 50, "name": "T", "in_id": 60, "out_id": 61}],
        "nodes": [{"id": 10, "name": "S", "type": "start"},
                  {"id": 11, "name": "E", "type": "end"},
                  {"id": 60, "name": "In", "type": "in", "parent": 50},
                  {"id": 61, "name": "Out", "type": "out", "parent": 50}],
        "links": [{"from": "S", "to": "B1"}, {"from": "B1", "to": "Hier:50"},
                  {"from": "Hier:50", "to": "B4"}, {"from": "B4", "to": "E"},
                  {"from": "Node:60", "to": "B2"}, {"from": "B2", "to": "B3"},
                  {"from": "B3", "to": "Node:61"}]})


def test_the_drawing_colours_against_the_largest_share_it_shows():
    from raptor.render.svg import _BANDS, render_svg
    svg, _meta = render_svg(_hierarchy_model(), layer=_layer(), flow={11: 100.0})
    bands = _BANDS["light"]
    assert "Σ 7 %" in svg and "(7 %)" in svg
    block = svg.split('<g id="block-1">')[1].split("</g>")[0]
    assert bands["mid"] in block and bands["high"] not in block
    assert bands["high"] in svg              # the hierarchy itself
    # the numbers stand on a plate, not on the thick flow links
    before_total = svg.split("Σ 7 %")[0]
    assert before_total.rindex('class="plate"') > before_total.rindex("</g>")


def test_the_canvas_uses_the_same_scale():
    from PySide6.QtWidgets import QApplication
    _app = QApplication.instance() or QApplication([])
    from raptor.gui.ui.diagram import DiagramView
    view = DiagramView()
    view.load_rbd(_hierarchy_model())
    view.apply_share_layer(_layer())
    got = {getattr(item, "_hier_id", None) or item._block_id: round(f, 3)
           for item, f in view._layer_fractions.items()}
    assert max(got.values()) == 1.0
    assert sorted(got.values()) == [round(0.01 / 0.07, 3), round(0.04 / 0.07, 3), 1.0]


# ---- 5: the Story's wording ---------------------------------------------------

def test_the_story_says_how_long_a_run_is_and_what_is_counted():
    from raptor.api.insight.story import build, text_lines
    row = {"availability": 0.998, "capacity_weighted_availability": 0.9775,
           "ending_sim_time": 175200.0, "total_time": 87600.0}
    story = build([dict(row) for _ in range(3)], units="cycles", run_id="r")
    footer = text_lines(story)[-2:]
    assert "175,200 cycles each ·" in footer[0]
    assert footer[1] == "The results count the last 87,600 cycles of each run."
    assert story.provenance["run_length"] == 175200.0
    assert story.provenance["counted_length"] == 87600.0
    assert "delivered 97.75 % of demand" in " ".join(s.line for s in story.sections)
    row["ending_sim_time"] = 87600.0
    footer = text_lines(build([row, row], units="cycles"))[-1]
    assert "87,600 cycles each ·" in footer and "counted" not in footer


def test_a_delivered_share_is_not_rounded_onto_the_next_target():
    from raptor.api.advisor.text import fmt_avail
    assert fmt_avail(0.9775) == "97.75 %"
    assert fmt_avail(0.970013) == "97 %"
    assert fmt_avail(0.99993) == "99.9930 %"


# ---- 6: what_if with one scenario ---------------------------------------------

def test_one_scenario_is_not_the_least_harmful(server):
    from raptor.mcp import context
    mid = _repairable(server)
    block = context.workspace().get(mid).rbd.section("BLOCK_DATA").rows[-1]["blockName"]
    data, text = call(server, "what_if", model_id=mid, name="Data pack", trials=6,
                      changes=[f"block:{block}.fail_params=500,50"])
    assert data["seed"] == 0                  # as `simulate` gives it
    assert "least harmful" not in text and "No scenario" not in text
    assert data["caption"].startswith("Data pack ") and data["caption"] in text
    assert "Change (± 1 SE)" in text


@pytest.mark.parametrize("delta, sem, words", [
    (-0.00101, 0.000271, "lowers delivered capacity fraction by 0.101 points "
                         "(SE 0.027 points), 3.7 SE: more than"),
    (0.0001, 0.0002, "raises delivered capacity fraction by 0.01 points "
                     "(SE 0.02 points), 0.5 SE: within"),
    (0.0, 0.0, "does not change delivered capacity fraction"),
])
def test_the_caption_gives_the_direction_and_the_noise(delta, sem, words):
    from types import SimpleNamespace

    from raptor.mcp.tools_run import _what_if_caption
    key = "capacity_weighted_availability"
    comparison = SimpleNamespace(
        metric=key, cut_short=None, caption="shared",
        rows=[{"name": "Pack", "metrics": {key: {"delta": {"mean": delta, "sem": sem}}}}])
    assert words in _what_if_caption(comparison)


# ---- 7 is in test_api_estimate.py; 8 and 9: version and paths -----------------

def test_the_server_gives_the_version_of_the_code(server, capsys):
    assert server.mcp.version == raptor.__version__
    assert server.main(["--check"]) == 0
    assert f"version: {raptor.__version__}\n" in capsys.readouterr().out


def test_a_missing_read_folder_is_named(server, tmp_path, capsys):
    gone = str(tmp_path / "nope")
    assert server.main(["--check", "--allow-read", gone,
                        "--allow-read", str(tmp_path)]) == 0
    err = capsys.readouterr().err
    assert err.count("--allow-read folder not found") == 1 and gone in err


def test_an_absolute_path_is_told_where_relative_ones_go(server):
    _data, text = call(server, "open_model", path="/tmp/x.rbds")
    assert "--allow-read folder" in text and "absolute paths are not allowed" in text
    _data, text = call(server, "delete_file", path="/tmp/x.rbds")
    assert "--allow-read" not in text        # a write is not looked up there


# ---- 10: the docs without the authors' comments -------------------------------

def test_comments_are_stripped_and_listings_kept():
    from raptor.mcp.docs import without_comments
    text = ("== Title\n// a note\n////\n- run r_1\n----\n////\nBody\n"
            "----\n// code comment\n////\n----\n/// not a comment\nhttps://x\n")
    assert without_comments(text) == (
        "== Title\nBody\n----\n// code comment\n////\n----\n/// not a comment\n"
        "https://x\n")


def test_no_chapter_serves_a_comment_block(server):
    from raptor.mcp.docs import CHAPTERS, read_doc
    from raptor.mcp.resources import get_chapter
    raw = (CHAPTERS / "ch16-mcp.adoc").read_text(encoding="utf-8")
    assert "\n////\n" in raw
    for text in (read_doc("ch16-mcp")["text"], get_chapter("mcp-guide"),
                 get_chapter("ch16-mcp")):
        assert "////" not in text and "driven by a Python MCP client" not in text


def test_se_of_a_difference_finds_prose():
    from raptor.mcp.docs import search_chapters
    hits = search_chapters("SE of a difference", limit=5)
    assert len(hits) == 5
    assert not any("////" in h["text"] or "Checks (" in h["text"] for h in hits)
    assert "difference" in hits[0]["text"].lower()


# ---- minor --------------------------------------------------------------------

def test_block_labels_use_no_exponent_below_a_million():
    from raptor.gui.ui.block_labels import engineering
    assert engineering(260000.0) == "260,000"
    # At a rounding edge the size is that of the number shown.
    assert engineering(9999.4) == "9,999"
    assert engineering(9999.6) == engineering(10000.0) == "10,000"
    assert engineering(-9999.6) == "-10,000"
    assert engineering(999_900.0) == "999,900"
    assert engineering(999_999.5) == engineering(1e6) == "1e+06"
    assert engineering(87654.0) == "87,650"
    assert engineering(1200.0) == "1,200"
    assert engineering(0.0123) == "0.0123"


def test_reports_are_headed_with_the_file_that_was_opened(tmp_path):
    from raptor.api import run as run_api
    from raptor.api.workspace import Workspace
    from raptor.core.fileio.rbds import load_rbds
    ws = Workspace(tmp_path / "ws")
    first = ws.create_model("WindFarm9", template="series", n=2)["model_id"]
    saved = tmp_path / "Hillside.rbds"
    ws.save_model_as(first, saved)
    assert load_rbds(str(saved)).file_name == "Hillside.rbds"

    # a file that still carries another name inside (a copy, a rename)
    copy = tmp_path / "Renamed.rbds"
    copy.write_text(saved.read_text(encoding="utf-8"), encoding="utf-8")
    mid = ws.open_model(copy)["model_id"]
    run_id = run_api.run(ws, mid, num_runs=1).run_id
    text = (ws.root / "runs" / run_id / "final_results.txt").read_text()
    assert text.startswith("Final_Results_Report for Renamed.rbds")
    # and after a restart, when the workspace reads its own snapshot
    assert Workspace(tmp_path / "ws").get(mid).rbd.file_name == "Renamed.rbds"
