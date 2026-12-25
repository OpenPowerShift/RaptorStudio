"""#260: note wrapping and the small Markdown subset in SVG export."""
from __future__ import annotations

import unicodedata

from raptor.api.build import build_from_spec
from raptor.core.note_text import (
    inline_runs, text_width, wrap_note, wrap_runs,
)
from raptor.render.svg import render_svg


def _model():
    return build_from_spec({
        "nodes": [{"id": 1, "name": "S", "type": "start"},
                  {"id": 2, "name": "E", "type": "end"}],
        "blocks": [{"name": "A"}],
        "links": [{"from": "S", "to": "A"}, {"from": "A", "to": "E"}],
        "annotations": [{"kind": "text", "text": "x" * 120,
                         "w": 200, "h": 80, "adjacent_to": "A"}],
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


def test_adjacent_runs_do_not_gain_a_space():
    """#461 review: a style boundary is not a whitespace boundary."""
    cases = {
        "**Bold**.": "Bold.",
        "use `x`.": "use x.",
        "**a**text": "atext",
        "2*3*4": "234",
    }
    for source, expected in cases.items():
        visible = "".join(
            text
            for line in wrap_note(source, 1000, 10.0)
            for text, *_ in inline_runs(line))
        assert visible == expected, source


def test_arithmetic_asterisks_are_not_italic():
    """#461: `2 * 3 * 4` is arithmetic, not an italic run."""
    assert list(inline_runs("2 * 3 * 4")) == [
        ("2 * 3 * 4", False, False, False)]
    assert list(inline_runs("a * b * c")) == [
        ("a * b * c", False, False, False)]


def test_unmatched_markers_stay_literal():
    """A malformed `** a**` must not turn into an italic run."""
    assert list(inline_runs("** a**")) == [
        ("** a**", False, False, False)]
    assert wrap_note("** a**", 1000, 10.0) == ["** a**"]


def test_bold_survives_a_wrap_without_literal_markers():
    """#461: wrapping used to split `**bold across lines**`."""
    lines = wrap_note("**bold across several words**", 60, 10.0)
    assert len(lines) > 1
    visible = []
    for line in lines:
        runs = list(inline_runs(line))
        assert not any("*" in text for text, *_ in runs), line
        visible.append("".join(text for text, *_ in runs))
    assert " ".join(visible).split() == "bold across several words".split()
    assert all(any(bold for _, bold, _, _ in inline_runs(line))
               for line in lines)


def test_wrapped_lines_fit_even_with_wide_glyphs():
    """#461: the flat 0.6-em estimate let `M`/`W` runs overflow."""
    for text in ("M" * 40, "W" * 40, "MW" * 20):
        lines = wrap_note(text, 120, 10.0)
        assert lines and all(text_width(line, 10.0) <= 120 for line in lines)


def test_wide_punctuation_and_code_are_measured_conservatively():
    """Ambiguous-wide punctuation and monospace runs are not 0.55 em."""
    assert len(wrap_note("\u2014" * 15, 120, 10.0)) > 1
    assert len(wrap_note("`" + "i" * 40 + "`", 120, 10.0)) > 1


def test_grapheme_clusters_are_not_split():
    """A combining mark, ZWJ emoji or flag pair must stay in one piece."""
    for line in wrap_note("e\u0301" * 20, 20, 10.0):
        assert not unicodedata.combining(line[0]), repr(line)
    family = "👨‍👩‍👧‍👦"
    lines = wrap_note(family * 6, 80, 10.0)
    assert all(not line.startswith("‍") for line in lines)
    assert "".join(lines) == family * 6
    for line in wrap_note("🇦🇺" * 10, 20, 10.0):
        indicators = sum("🇦" <= ch <= "🇿" for ch in line)
        assert indicators % 2 == 0, repr(line)


def test_cjk_text_is_not_under_measured():
    """Full-width glyphs are ~1 em, not the Latin default."""
    lines = wrap_note("日本語" * 10, 120, 10.0)
    assert lines and all(text_width(line, 10.0) <= 120 for line in lines)


def test_a_note_taller_than_the_box_is_elided():
    """#461: a note box cuts the text it cannot show."""
    lines = wrap_note("word " * 100, 90, 10.0, height=20)
    assert len(lines) <= 1
    assert lines[-1].endswith("\u2026")


def test_elision_keeps_the_styles_it_shows():
    lines = wrap_runs("**bold words** " + "plain " * 100, 60, 10.0,
                      height=20)
    assert any(bold for line in lines for _, bold, _, _ in line)


def test_wrap_runs_keeps_the_style_on_each_visible_run():
    """The SVG and shape-caption writers draw runs, not source markers."""
    lines = wrap_runs("**bold words here**", 60, 10.0)
    assert lines and all(not any("*" in text for text, *_ in line)
                         for line in lines)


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


#: Advance widths in em of the letters below in DejaVu Sans, a wide font that
#: many Linux viewers use for sans-serif (#461).
_DEJAVU = {"a": .613, "b": .635, "e": .615, "n": .634, "r": .411, "g": .635,
           "i": .278, " ": .318, "M": .863, "W": .989, "0": .636, "o": .612}


def test_estimated_widths_cover_a_wide_font():
    for ch, width in _DEJAVU.items():
        assert text_width(ch, 1.0) >= width - 0.002, ch


def test_a_note_that_fits_in_a_narrow_font_keeps_its_end():
    text = "bearing " * 11 + "at the end"
    lines = wrap_runs(text, 132, 10.0)
    rows = len(wrap_runs(text, 132 * 1.1, 10.0))
    assert rows < len(lines), "the wide estimate needs another line"
    height = rows * 10.0 * 1.33 + 3
    shown = wrap_runs(text, 132, 10.0, height)
    assert len(shown) == rows
    assert shown[-1][-1][0].endswith("end")
