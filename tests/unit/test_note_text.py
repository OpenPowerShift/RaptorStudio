"""#260: note wrapping and the small Markdown subset in SVG export."""
from __future__ import annotations

from raptor.api.build import build_from_spec
from raptor.core.note_text import inline_runs, wrap_note
from raptor.render.svg import render_svg


def _model():
    return build_from_spec({
        "nodes": [{"id": 1, "name": "S", "type": "start"},
                  {"id": 2, "name": "E", "type": "end"}],
        "blocks": [{"name": "A"}],
        "links": [{"from": "S", "to": "A"}, {"from": "A", "to": "E"}],
        "annotations": [{"kind": "text", "text": "x" * 120,
                         "adjacent_to": "A"}],
    })


def test_wrap_note_uses_the_box_width():
    lines = wrap_note("word " * 40, 120, 10.0)
    assert len(lines) > 2
    assert all(len(line) <= 20 for line in lines)


def test_inline_markdown_runs():
    runs = list(inline_runs("a **bold** *italic* `code`"))
    assert ("bold", True, False, False) in runs
    assert ("italic", False, True, False) in runs
    assert ("code", False, False, True) in runs


def test_note_wrapping_and_markdown_reach_svg():
    rbd = _model()
    rbd.annotations[0]["text"] = "**long** " + "word " * 40
    svg, _meta = render_svg(rbd)
    assert svg.count("<tspan") > 2
    assert "font-weight=\"bold\"" in svg
    # x/dy start a line; later inline runs continue on it.
    assert 0 < svg.count('<tspan x=') < svg.count('<tspan')


def test_notes_filter_none_and_comments():
    rbd = _model()
    none, _ = render_svg(rbd, notes="none")
    assert 'class="annotations"' not in none
    rbd.annotations[0]["comment_of"] = {"type": "block", "id": 10}
    rbd.annotations[0]["text"] = "comment note"
    rbd.annotations.append({**rbd.annotations[0], "id": 99,
                            "text": "plain note", "comment_of": None})
    comments, _ = render_svg(rbd, notes="comments")
    assert 'class="annotations"' in comments
    assert "comment note" in comments and "plain note" not in comments
    all_notes, _ = render_svg(rbd)
    assert 'class="annotations"' in all_notes
