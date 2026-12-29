"""MCP tools, part 3b: a Qt-free SVG drawing of the diagram.

Registers ``render_diagram_svg``. Unlike ``render_diagram`` (a PNG from the
GUI's canvas, which needs PySide6 and a separate worker process), it draws
in-process from the model alone, so it is available on a headless install.
"""
from __future__ import annotations

import hashlib
from typing import Literal

from mcp.types import CallToolResult

from raptor.mcp import context
from raptor.mcp.result import READ_ONLY, guarded, ok
from raptor.mcp.server import mcp

#: Largest SVG returned inline in the tool result; a bigger one is only
#: written to renders/ (draw a hierarchy level or use zoom_to instead).
INLINE_SVG_BYTES = 200_000


@mcp.tool(annotations=READ_ONLY("Render diagram as SVG"))
@guarded
def render_diagram_svg(  # noqa: C901 - the layer/selector branches
    model_id: str,
    level: int = 0,
    hierarchy: str | None = None,
    zoom_to: list[str] | None = None,
    margin: float = 12.0,
    highlight: list[str] | None = None,
    theme: Literal["light", "dark"] = "light",
    include_annotations: bool = True,
    notes: Literal["all", "none", "comments"] = "all",
    routing: Literal["straight", "angled", "orthogonal"] = "straight",
    run_id: str | None = None,
    layer: Literal["downtime-share", "lost-capacity", "advisor"] | None = None,
) -> CallToolResult:
    """Draw one level of the diagram as SVG text, without Qt.

    For checking layout, connections and annotations when `render_diagram`
    (a PNG of the GUI canvas) is unavailable, or when SVG text is easier to
    read than an image. It draws blocks, nodes (S/E, HI/HO, k/n), events,
    hierarchy ovals, links with arrowheads and annotations at the GUI's
    scene positions; `routing` is 'straight' (default), 'angled' (short stubs
    then a straight run) or 'orthogonal' (right angles only, round the
    other elements). Blocks never move; an orthogonal link that cannot be
    routed quickly stays straight. It does not measure fonts (long names are shortened,
    the full name is in each element's `<title>`) or show state colours.

    `layer` with `run_id` (a run made with `attribution=True`) draws the
    run's result on the diagram, as the application's Show on canvas
    layers do: 'downtime-share' fills each block and event by its share of
    system downtime (red from 2/3 of the largest share drawn on this level,
    a hierarchy's sum included, yellow from 1/3, green below), prints the share under it, puts its main cause's letter in
    the corner with a dashed ring when the runs disagree, and sums each
    hierarchy's contents (Σ); 'lost-capacity' does the same for the share of
    lost flow and draws each link into a capacity node as wide as that
    node's mean flow. A legend under the drawing says how to read it.
    'advisor' marks what `advise` finds: each element a finding is about is
    filled by its worst severity (red error, yellow warning, blue advice or
    note) with the number of findings under it and the findings in its
    title, and each hierarchy counts what is flagged inside it; it needs no
    run, and `run_id` adds the run's findings. When the model has been
    edited since that run, the result says so (`stale: true` and a
    `stale_warning`): the layer shows the old run on the new model.

    `level` is 0 for the top level or a **hierarchy id** (not a depth).
    `hierarchy` selects one by name or id instead; give one or the other.
    `notes` filters annotations: 'all' (default), 'none', or 'comments'
    for only the notes linked to an element's comment. `zoom_to` frames
    the named elements on that level, padded by `margin` scene units;
    `highlight` outlines them. A selector is a name, a bare id or
    `"Kind:id"`.

    Returns the SVG in the text result (up to 200 KB; larger drawings are
    only written to the file) and structured {svg_path, width, height,
    elements_drawn, elements_in_view, links_drawn, annotations_drawn,
    highlighted, routing, links_routed, inline}. The file is written to renders/ in the workspace.
    """
    ws = context.workspace()
    handle = ws.get(model_id)
    if hierarchy is not None:
        if level:
            raise ValueError("give `level` or `hierarchy`, not both")
        from raptor.api.build import resolve_element
        section, row = resolve_element(handle.rbd, hierarchy)
        if section != "HIERARCHY_DATA":
            raise ValueError(f"{hierarchy!r} is not a hierarchy")
        level = int(float(row.get("ID", 0) or 0))

    from raptor.api.run import model_hash as _model_hash
    from raptor.render.svg import render_svg

    layer_data, flow = None, None
    if layer == "advisor":
        from raptor.api.advisor.canvas import workspace_advisor_layer
        layer_data = workspace_advisor_layer(ws, model_id, run_id)
    elif layer is not None:
        if not run_id:
            raise ValueError("layer needs run_id: a run made with attribution=True")
        from raptor.api.insight.canvas import run_layer
        layer_data, flow = run_layer(ws, run_id, layer)
    elif run_id:
        raise ValueError("run_id is only used with layer='downtime-share', "
                         "'lost-capacity' or 'advisor'")
    svg, meta = render_svg(handle.rbd, level=level, highlight=highlight or [],
                           zoom_to=zoom_to or [], margin=margin, theme=theme,
                           include_annotations=include_annotations,
                           notes=notes,
                           routing=routing, layer=layer_data, flow=flow)
    digest = hashlib.sha256(
        f"svg|{_model_hash(handle.rbd)}|{level}|{theme}|{margin}|{run_id}|{layer}|"
        f"{include_annotations}|{notes}|{routing}|{','.join(sorted(highlight or []))}|"
        f"{','.join(sorted(zoom_to or []))}".encode()).hexdigest()[:12]
    render_dir = ws.root / "renders"
    render_dir.mkdir(parents=True, exist_ok=True)
    path = render_dir / f"{digest}.svg"
    path.write_text(svg, encoding="utf-8")

    inline = len(svg.encode("utf-8")) <= INLINE_SVG_BYTES
    data = {"svg_path": str(path), **meta, "zoom_to": list(zoom_to or []),
            "inline": inline, "resource_link": f"file://{path}"}
    md = (f"SVG of **{handle.name}** level {level}: {meta['width']}×{meta['height']} "
          f"scene px, {meta['elements_in_view']} element(s) in view, "
          f"{meta['links_drawn']} link(s). File: `{path}`.")
    if layer == "advisor" and layer_data is not None:
        md += (f" Layer: Advisor findings ({layer_data['findings']}, "
               f"{layer_data['off_canvas']} about settings and not drawn), "
               f"{meta['layer']['elements_marked']} element(s) marked on this level.")
    elif layer_data is not None:
        md += (f" Layer: {layer_data['measure']} from run `{run_id}`, "
               f"{meta['layer']['elements_marked']} element(s) marked on this level.")
    md = _mark_stale(ws, run_id, handle.rbd, data, md)
    if inline:
        md += "\n\n```svg\n" + svg + "```"
    else:
        md += ("\n\nToo large to return inline; draw one hierarchy level, or "
               "frame part of this one with `zoom_to`.")
    return ok(data, markdown=md)


def _mark_stale(ws, run_id: str | None, rbd, data: dict, md: str) -> str:
    """Say when the run drawn as a layer is older than the model's last edit."""
    if not run_id:
        return md
    from raptor.api.run import mark_stale, run_dir
    from raptor.api.run_tables import read_summary
    return mark_stale(ws, read_summary(run_dir(ws, run_id), run_id), data, md,
                      rbd=rbd)
