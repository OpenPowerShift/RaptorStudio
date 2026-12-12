"""The Blank model's own file header must agree with its rows.

It said `Links=0` over two links and spelled the hierarchy count
`Hierarchies=` where the format (and the checker) says `Hiers=`, so a
new user's first Blank model showed two "Validation warning" cards in
the Advisor, worded for a developer ("call sync_counts(rbd) ...").
"""
from __future__ import annotations

from raptor.core.edit.new_model import build_new_model
from raptor.core.fileio import builder


def test_a_blank_model_has_no_file_format_warnings():
    assert builder.validate(build_new_model("NewModel")) == []


def test_the_header_counts_are_the_rows():
    rbd = build_new_model("NewModel")
    assert rbd.counts.get("Links") == len(rbd.section("LINK_DATA").rows) == 2
    assert rbd.counts.get("Hiers") == 0


def _placed(rbd):
    """(name, x, y) for the elements a new model actually places."""
    out = []
    for section, name_col in (("BLOCK_DATA", "blockName"),
                              ("NODE_DATA", "Name")):
        for row in rbd.section(section).rows:
            if str(row.get("ID")) == "0":
                continue
            out.append((row.get(name_col), float(row["xPos"]),
                        float(row["yPos"])))
    return sorted(out, key=lambda item: item[1])


def test_a_blank_model_starts_compact_and_centred():
    """Start, one block, End: three adjacent layers, not a thin line
    stretched across Raptor's whole 150-unit canvas.

    The template used to put Start at x=5, the block at x=50 and End at
    x=95. On the fixed 72 px/unit grid that is 6,480 px wide, so File >
    New opened at 13 % zoom with the block an unreadable speck.
    """
    from raptor.core.fileio.legacy_layout import LAYER_PITCH, ROW_CENTRE
    from raptor.core.fileio.view_transform import FIXED_SCALE

    rbd = build_new_model("NewModel")
    placed = _placed(rbd)
    assert [name for name, _x, _y in placed] == ["start", "Block_1", "end"]
    xs = [x for _name, x, _y in placed]
    ys = {y for _name, _x, y in placed}
    assert xs == [1.25, 1.25 + LAYER_PITCH, 1.25 + 2 * LAYER_PITCH]
    assert ys == {ROW_CENTRE}
    # Three layers span 360 px at today's pitch: comfortably inside a
    # canvas viewport, not a 6,480 px strip.
    assert (xs[-1] - xs[0]) * FIXED_SCALE <= 400


def test_auto_layout_would_not_move_a_blank_model():
    """The seed positions are the layout the user gets from Auto Layout,
    so the first Ctrl+L is a no-op rather than a visible jump."""
    from raptor.api.fixed_grid import migrate_rbd

    rbd = build_new_model("NewModel")
    before = _placed(rbd)
    migrate_rbd(rbd, relayout=True, force=True)
    assert _placed(rbd) == before
