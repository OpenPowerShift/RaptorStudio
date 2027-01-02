"""A plain SVG drawing of one diagram level, without Qt.

The PNG renderer (`raptor.render.worker`) builds the GUI's own canvas, so it
needs PySide6. This module draws the same level from the model alone, for a
headless install or an assistant that reads SVG text: blocks, nodes, events,
hierarchies, links and annotations, at the positions the GUI uses (the shared
`view_transform` and the GUI's element sizes). It is a sketch for checking
layout and connections, not a copy of the canvas: no fonts are measured, long
names are shortened (the full name is in each element's `<title>`), and no
state colours are drawn.

A *result layer* (`raptor.api.insight.canvas.canvas_layer`: share of downtime
or of lost capacity) draws what the canvas's Show on canvas layers draw:
each block and event filled by its band (relative to the largest share), its
share printed under it, the letter of its main cause in the corner, a dashed
ring when the runs disagree, each hierarchy oval with the sum of what is
inside it, links into capacity nodes as wide as the node's mean flow, and a
legend saying how to read it.

The Advisor layer (`raptor.api.advisor.canvas.advisor_layer`) is drawn the
same way: each element a finding is about filled by its worst severity, the
number of findings under it, the findings in its `<title>`, and each
hierarchy oval with the count of what is flagged inside it.
"""
from __future__ import annotations
from raptor.api.insight.axes import pct

import math
from dataclasses import dataclass
from typing import Any
from xml.sax.saxutils import escape, quoteattr

from raptor.core.annotations import ANNO_Z_DEFAULT
from raptor.core.fileio import view_transform
from raptor.core.images import drawable, footprint, footprint_offset, number
from raptor.core.note_text import LINE_HEIGHT, wrap_runs
from raptor.core.patterns import bus_links
from raptor.core.routing import (
    ROUTING_MODES, ObstacleIndex, Router, Run, bus_route, draw_link, overlap, path_d,
    share_gaps,
)
from raptor.core.fileio.typed import block_from_row, event_from_row, hier_from_row, link_from_row, node_from_row
from raptor.core.fileio.band_handover import (
    handover_polyline, handover_sides, infer_flow, names_beside, side_port,
)

#: Hierarchy oval and event hexagon sizes, as the GUI draws them
#: (`diagram_items._HierItem.W/H`, `_EventItem`'s `NODE_R + 2`).
HIER_W, HIER_H = 150.0, 56.0
EVENT_R = view_transform.NODE_R + 2.0
#: Annotation `font_size` is a Qt point size on the canvas; SVG lengths are
#: CSS pixels at the conventional 96 dpi. Without this conversion the same
#: note wraps to different words in the canvas and in the SVG/PDF pair.
_PT_TO_PX = 96.0 / 72.0
#: Characters of a name drawn inside a block or hierarchy.
_NAME_CHARS = {"block": 16, "hier": 20}

_THEMES = {
    "light": {"bg": "#FFFFFF", "fill": "#F4F6F8", "stroke": "#2F4858", "text": "#132238",
              "hier": "#E3ECF4", "link": "#5D7080", "highlight": "#E8590C",
              "start": "#2FB344", "end": "#E03131", "muted": "#52606D"},
    "dark": {"bg": "#1B1F24", "fill": "#2A3038", "stroke": "#A9B8C6", "text": "#E6EDF3",
             "hier": "#24313F", "link": "#8FA3B5", "highlight": "#FF922B",
             "start": "#2FB344", "end": "#E03131", "muted": "#A9B8C6"},
}

#: Band fills of a result layer (Red / Yellow / Green relative to the largest
#: share), light enough that the dark text on them stays readable.
_BANDS = {
    "light": {"high": "#FFC9C9", "mid": "#FFE8A3", "low": "#C8F0D0"},
    "dark": {"high": "#6B2424", "mid": "#5E4C14", "low": "#1F4D2B"},
}

#: The band an Advisor finding of each severity is filled with; advice and
#: notes take the "note" fill.
_SEVERITY_BAND = {"error": "high", "warning": "mid", "advice": "note", "info": "note"}
_NOTE_FILL = {"light": "#D0E4FF", "dark": "#1E3A5F"}

_NODE_LABEL = {1: "S", 3: "E", 4: "HI", 5: "HO"}
_LINE_DASH = {"dash": "8 4", "dot": "2 3", "dash-dot": "8 3 2 3", "dash-dot-dot": "8 3 2 3 2 3"}


class SvgRenderError(ValueError):
    """A level or selector that does not exist in the model."""


@dataclass
class _Shape:
    kind: str       # "block" | "node" | "event" | "hier"
    id: int
    name: str
    cx: float
    cy: float
    label: str = ""
    #: A block's parameter lines under its name, as the canvas draws them.
    sub: tuple[str, ...] = ()
    #: Where a node's name goes (`_place_names`); "" is above it.
    name_place: str = ""

    @property
    def half(self) -> tuple[float, float]:
        if self.kind == "block":
            return view_transform.BLOCK_W / 2.0, view_transform.BLOCK_H / 2.0
        if self.kind == "hier":
            return HIER_W / 2.0, HIER_H / 2.0
        if self.kind == "event":
            return EVENT_R, EVENT_R
        return float(view_transform.NODE_R), float(view_transform.NODE_R)

    def bounds(self) -> tuple[float, float, float, float]:
        """The outline's box, plus the name drawn above a node or below an event."""
        hw, hh = self.half
        above = self.kind == "node" and self.name and self.name_place != "right"
        top = self.cy - hh - (16.0 if above else 0.0)
        bottom = self.cy + hh + (14.0 if self.kind == "event" and self.name else 0.0)
        return self.cx - hw, top, self.cx + hw, bottom

    def port(self, tx: float, ty: float) -> tuple[float, float]:
        """Where a line towards `(tx, ty)` leaves this shape's outline."""
        dx, dy = tx - self.cx, ty - self.cy
        if dx == 0 and dy == 0:
            return self.cx, self.cy
        hw, hh = self.half
        if self.kind == "block":
            t = min(hw / abs(dx) if dx else math.inf, hh / abs(dy) if dy else math.inf)
        elif self.kind == "hier":
            t = 1.0 / math.hypot(dx / hw, dy / hh)
        else:
            t = hw / math.hypot(dx, dy)
        return self.cx + dx * t, self.cy + dy * t


def _rows(rbd: Any, section: str) -> list[dict]:
    sec = rbd.sections.get(section)
    return [r for r in (sec.rows if sec is not None else []) if str(r.get("ID", "0")) != "0"]


def _shorten(name: str, limit: int) -> str:
    return name if len(name) <= limit else name[:limit - 1] + "…"


def _node_shapes(rbd: Any, level: int, vt: view_transform.ViewTransform) -> list[_Shape]:
    incoming: dict[int, int] = {}
    for row in _rows(rbd, "LINK_DATA"):
        link = link_from_row(row)
        if link.connect_t_ref.endswith("Node"):
            incoming[link.connect_to_id] = incoming.get(link.connect_to_id, 0) + 1
    from raptor.gui.ui.block_labels import node_badge
    shapes = []
    for row in _rows(rbd, "NODE_DATA"):
        n = node_from_row(row)
        if n.parent_id != level:
            continue
        label = _NODE_LABEL.get(n.type_node, "")
        n_in = incoming.get(n.id, 0)
        if n.type_node == 2:                 # the canvas's k-of-n badge
            label = node_badge(n, n_in) or label
        shapes.append(_Shape("node", n.id, n.node_name or "", vt.x_to_scene(n.x_position),
                             vt.y_to_scene(n.y_position), label))
    return shapes


def _label_units(rbd: Any) -> str:
    """The model's time units, as the canvas reads them for block labels."""
    try:
        from raptor.core.fileio.typed import system_config_from_row
        return str(system_config_from_row(rbd.sections["SYSTEM_DATA"].rows[0]).units or "")
    except (ValueError, KeyError, IndexError, AttributeError):
        return ""


def _shapes(rbd: Any, level: int, vt: view_transform.ViewTransform) -> list[_Shape]:
    # The canvas's own (Qt-free) label formatter, in its default "mean" mode:
    # the same "MTTF 1,000 hours" / "MTTR 10 hours" lines the PNG draws.
    from raptor.gui.ui.block_labels import sublabel
    units = _label_units(rbd)
    shapes: list[_Shape] = []
    for row in _rows(rbd, "BLOCK_DATA"):
        b = block_from_row(row)
        if b.parent_id == level:
            shapes.append(_Shape("block", b.id, b.name, vt.x_to_scene(b.x_position),
                                 vt.y_to_scene(b.y_position), sub=tuple(sublabel(b, units=units))))
    shapes += _node_shapes(rbd, level, vt)
    for row in _rows(rbd, "EVENT_DATA"):
        e = event_from_row(row)
        if e.parent_id == level:
            shapes.append(_Shape("event", e.id, e.name, vt.x_to_scene(e.x_position), vt.y_to_scene(e.y_position)))
    for row in _rows(rbd, "HIERARCHY_DATA"):
        h = hier_from_row(row)
        if h.parent_id == level:
            shapes.append(_Shape("hier", h.id, h.name, vt.x_to_scene(h.x_position), vt.y_to_scene(h.y_position)))
    return shapes


_KIND_OF_REF = {"Block": "block", "Node": "node", "Event": "event", "Hier": "hier"}


_Link = tuple[_Shape, _Shape, "list[tuple[float, float]]"]


def _link_points(rbd: Any, level: int) -> dict[int, list[tuple[float, float]]]:
    """The active routing points of each link at `level`, in file order.
    The GUI draws a link through them as straight segments."""
    out: dict[int, list[tuple[float, float]]] = {}
    for g in getattr(rbd, "link_grips", None) or []:
        if g.get("active", True) and int(g.get("parent", 0) or 0) == level:
            out.setdefault(int(g.get("link", 0) or 0), []).append(
                (float(g["x"]), float(g["y"])))
    return out


def _links(rbd: Any, by_key: dict[tuple[str, int], _Shape],
           level: int = 0) -> list[_Link]:
    out: list[_Link] = []
    points = _link_points(rbd, level)
    for row in _rows(rbd, "LINK_DATA"):
        link = link_from_row(row)
        src = by_key.get((_KIND_OF_REF.get(link.connect_f_ref.replace("RBD", "", 1), "node"), link.connect_from_id))
        dst = by_key.get((_KIND_OF_REF.get(link.connect_t_ref.replace("RBD", "", 1), "node"), link.connect_to_id))
        if src is not None and dst is not None:
            out.append((src, dst, points.get(int(float(row.get("ID", 0) or 0)), [])))
    return out


_SECTION_KIND = {"BLOCK_DATA": "block", "NODE_DATA": "node", "EVENT_DATA": "event", "HIERARCHY_DATA": "hier"}


def _resolve(rbd: Any, selectors: list[Any], by_key: dict[tuple[str, int], _Shape],
             what: str) -> list[_Shape]:
    from raptor.api.build import BuildError, resolve_element
    found = []
    for sel in selectors:
        try:
            section, row = resolve_element(rbd, str(sel))
        except BuildError as exc:
            raise SvgRenderError(f"{what} selector {sel!r}: {exc}") from exc
        shape = by_key.get((_SECTION_KIND.get(section, ""), int(float(row.get("ID", 0)))))
        if shape is None:
            raise SvgRenderError(f"{what} selector {sel!r} is not on the level being drawn")
        found.append(shape)
    return found


def _levels(rbd: Any) -> list[int]:
    return [0] + sorted(hier_from_row(r).id for r in _rows(rbd, "HIERARCHY_DATA"))


def _frame(boxes: list[tuple[float, float, float, float]],
           margin: float) -> tuple[float, float, float, float]:
    """`(x, y, width, height)` around `boxes`, padded by `margin`."""
    if not boxes:
        return 0.0, 0.0, 200.0, 100.0
    x0 = min(b[0] for b in boxes) - margin
    y0 = min(b[1] for b in boxes) - margin
    x1 = max(b[2] for b in boxes) + margin
    y1 = max(b[3] for b in boxes) + margin
    return x0, y0, max(x1 - x0, 1.0), max(y1 - y0, 1.0)


def _stored_flow(rbd: Any, level: int) -> str:
    return str((getattr(rbd, "flow_directions", None) or {}).get(str(level), "auto"))


def _page_flow(rbd: Any, level: int, links: list[_Link]) -> str:
    """The level's stored page flow, or the one its links plainly follow."""
    stored = _stored_flow(rbd, level)
    if stored != "auto":
        return stored
    return infer_flow(((a.cx, a.cy, *a.half), (b.cx, b.cy, *b.half))
                      for a, b, _pts in links)


def _name_width(s: _Shape) -> float:
    return 6.0 * len(_shorten(s.name, _NAME_CHARS["block"])) + 6


def _place_names(shapes: list[_Shape], direction: str) -> str:
    """Keep node names off the links of a vertical flow, as the canvas does
    (`place_node_names`). Returns `direction`."""
    if not names_beside(direction):
        return direction
    index = ObstacleIndex([(s.cx - s.half[0], s.cy - s.half[1],
                            s.cx + s.half[0], s.cy + s.half[1]) for s in shapes])
    for s in shapes:
        if s.kind == "node" and s.name:
            right = s.cx + s.half[0] + 1
            room = index.near(right, s.cy - s.half[1], right + _name_width(s),
                              s.cy + s.half[1], pad=0.0)
            s.name_place = "corner" if room else "right"
    return direction


def _sides(src: _Shape, dst: _Shape, direction: str) -> tuple[str, str]:
    """The sides a link leaves `src` and enters `dst` by. Along the page
    flow for two elements in different columns (or, in a vertical flow,
    rows); otherwise sideways when the target is more across than up/down."""
    (l0, t0, r0, b0), (l1, t1, r1, b1) = src.bounds(), dst.bounds()
    if direction in ("LR", "RL") and l1 > r0:
        return "right", "left"
    if direction in ("LR", "RL") and r1 < l0:
        return "left", "right"
    if direction == "TB" and t1 > b0:
        return "bottom", "top"
    if direction == "BT" and b1 < t0:
        return "top", "bottom"
    dx, dy = dst.cx - src.cx, dst.cy - src.cy
    if abs(dx) >= 0.5 * abs(dy):
        return ("right", "left") if dx >= 0 else ("left", "right")
    return ("bottom", "top") if dy >= 0 else ("top", "bottom")


def _runs(links: list[_Link], direction: str, laid_out: bool = False) -> list[Run]:
    """Each link as the shared routing code takes it, keyed by its place in
    `links`."""
    fans_out: dict[int, list[tuple[float, float, float, float]]] = {}
    fans_in: dict[int, list[tuple[float, float, float, float]]] = {}
    for s, d, _pts in links:
        fans_out.setdefault(id(s), []).append(d.bounds())
        fans_in.setdefault(id(d), []).append(s.bounds())
    out = []
    for i, (src, dst, _pts) in enumerate(links):
        sides = (handover_sides((src.cx, src.cy), (dst.cx, dst.cy), direction,
                                named_above=dst.kind == "node")
                 or _sides(src, dst, direction))
        out.append(Run(i, *sides,
                       side_port((src.cx, src.cy, *src.half), sides[0]),
                       side_port((dst.cx, dst.cy, *dst.half), sides[1]),
                       id(src), id(dst), fans_out[id(src)], fans_in[id(dst)],
                       laid_out, overlap(src.bounds(), dst.bounds())))
    return out


#: Same colours as the canvas (`gui/ui/diagram_out_of_service.py`).
_OOS_COLOURS = {"cut": "#c62828", "linked": "#00897b"}


def _oos_states(rbd: Any) -> dict[tuple[str, int], str]:
    from raptor.core.fileio import out_of_service as oos
    blocks, events = oos.effective(rbd)
    out = {("block", k): v for k, v in blocks.items()}
    out.update({("event", k): v for k, v in events.items()})
    out.update({("hier", k): v for k, v in oos.hierarchies(rbd).items()})
    return out


def _out_of_service_svg(rbd: Any, shapes: list[_Shape]) -> list[str]:
    """U27: a cut element inside a red dashed outline tagged CUT, a linked
    one in teal tagged LINKED, as the canvas draws them."""
    states = _oos_states(rbd)
    marked = [(s, states[(s.kind, s.id)]) for s in shapes if (s.kind, s.id) in states]
    if not marked:
        return []
    out = ['<g class="out-of-service">']
    for s, state in marked:
        x0, y0, x1, y1 = s.bounds()
        colour = _OOS_COLOURS[state]
        dim = (f'<rect x="{x0:.1f}" y="{y0:.1f}" width="{x1 - x0:.1f}" height="{y1 - y0:.1f}" '
               f'fill="#ffffff" fill-opacity="0.55"/>' if state == "cut" else "")
        out.append(f'<g id="oos-{s.kind}-{s.id}"><title>{escape(s.name)}: out of service, '
                   f'{state}</title>{dim}<rect x="{x0 - 5:.1f}" y="{y0 - 5:.1f}" '
                   f'width="{x1 - x0 + 10:.1f}" height="{y1 - y0 + 10:.1f}" rx="6" fill="none" '
                   f'stroke="{colour}" stroke-width="2" stroke-dasharray="6 4"/>'
                   f'<text x="{x1 + 5:.1f}" y="{y0 - 8:.1f}" text-anchor="end" font-size="9" '
                   f'font-weight="bold" fill="{colour}">{state.upper()}</text></g>')
    out.append("</g>")
    return out


def _links_svg(links: list[_Link], shapes: list[_Shape],
               routing: str, c: dict[str, str],
               widths: dict[int, float] | None = None,
               cut: set[tuple[str, int]] | None = None,
               direction: str = "auto",
               laid_out: bool = False,
               buses: dict[tuple[int, int], int] | None = None) -> tuple[list[str], int]:
    """The SVG for every link, and how many were drawn routed (not as a
    straight line). `widths` (capacity node id -> stroke width) draws each
    link into such a node at that width, and every other link thin."""
    router = Router(per_route_s=0.05, total_s=3.0, window_s=1e9)
    runs = _runs(links, direction, laid_out)
    handovers = {i: line for i, (src, dst, pts) in enumerate(links)
                 if not pts and src is not dst and (line := handover_polyline(
                     (src.cx, src.cy, *src.half), (dst.cx, dst.cy, *dst.half),
                     direction, named_above=dst.kind == "node")) is not None}
    lanes = share_gaps(run for i, run in enumerate(runs)
                       if i not in handovers and not links[i][2]
                       and links[i][0] is not links[i][1]
                       ) if routing == "orthogonal" else {}
    # One obstacle snapshot for the whole render: rebuilding it per link
    # made a large drawing's routing quadratic before the router's own
    # time budget could even start.
    boxes = ObstacleIndex([s.bounds() for s in shapes])
    out: list[str] = []
    routed = 0
    for i, (src, dst, pts) in enumerate(links):
        if widths is None:
            stroke = 'stroke-width="1.5" marker-end="url(#arrow)"'
        else:
            width = widths.get(dst.id, 1.0) if dst.kind == "node" else 1.0
            # a fixed-size arrowhead: the default one grows with the stroke
            stroke = f'stroke-width="{width:.2f}" marker-end="url(#arrow-fixed)"'
        if cut and ((src.kind, src.id) in cut or (dst.kind, dst.id) in cut):
            stroke += ' stroke-dasharray="6 4"'       # an end is out of service (cut)
        if pts:
            # User routing points: straight segments from the sides facing
            # the first and last point.
            a = src.port(*pts[0])
            b = dst.port(*pts[-1])
            path = " ".join(f"{x:.1f},{y:.1f}" for x, y in [a, *pts, b])
            out.append(f'<polyline points="{path}" fill="none" stroke="{c["link"]}" '
                       f'{stroke}/>')
            routed += 1
            continue
        last = ((buses or {}).get((src.id, dst.id))
                if src.kind == dst.kind == "node" else None)
        end = next((s for s in shapes if s.kind == "node" and s.id == last), None
                   ) if last is not None else None
        bus = end and bus_route(src.bounds(), dst.bounds(), end.bounds(), direction, boxes)
        if bus:
            routed += 1
            out.append(f'<path d="{path_d(bus)}" fill="none" stroke="{c["link"]}" {stroke}/>')
            continue
        route = (draw_link(routing, router, runs[i], boxes, lanes.get(i), handovers.get(i))
                 if src is not dst else None)
        if route is not None and i in handovers:
            # Band hand-over, matching the canvas (`_LinkItem._update_route`).
            # Nothing is stored in the model for it.
            path = " ".join(f"{x:.1f},{y:.1f}" for x, y in route)
            out.append(f'<polyline points="{path}" fill="none" stroke="{c["link"]}" '
                       f'{stroke}/>')
            routed += 1
            continue
        if route is not None:
            routed += 1
            out.append(f'<path d="{path_d(route)}" fill="none" stroke="{c["link"]}" '
                       f'{stroke}/>')
            continue
        ax, ay = src.port(dst.cx, dst.cy)
        bx, by = dst.port(src.cx, src.cy)
        out.append(f'<line x1="{ax:.1f}" y1="{ay:.1f}" x2="{bx:.1f}" y2="{by:.1f}" stroke="{c["link"]}" '
                   f'{stroke}/>')
    return out, routed


def _svg_defs(c: dict[str, str], widths: dict[int, float] | None) -> str:
    """Arrow marker definitions; the fixed-size one is flow-only."""
    fixed = (f'<marker id="arrow-fixed" viewBox="0 0 10 10" refX="10" refY="5" markerWidth="9" '
             f'markerHeight="9" markerUnits="userSpaceOnUse" orient="auto-start-reverse">'
             f'<path d="M0,0 L10,5 L0,10 z" fill="{c["link"]}"/></marker>') if widths else ""
    return (f'<defs><marker id="arrow" viewBox="0 0 10 10" refX="10" refY="5" markerWidth="6" '
            f'markerHeight="6" orient="auto-start-reverse"><path d="M0,0 L10,5 L0,10 z" '
            f'fill="{c["link"]}"/></marker>{fixed}</defs>')


def render_svg(rbd: Any, *, level: int = 0, highlight: list[Any] | None = None,
               zoom_to: list[Any] | None = None, margin: float = 12.0, theme: str = "light",
               include_annotations: bool = True,
               notes: str = "all",
               routing: str = "straight",
               layer: dict[str, Any] | None = None,
               flow: dict[int, float] | None = None) -> tuple[str, dict[str, Any]]:
    """Draw one level of `rbd` as SVG. Returns `(svg_text, meta)`.

    `level` is 0 for the top level or a hierarchy id, as for the PNG
    renderer. `zoom_to` frames the named elements, padded by `margin` scene
    units; `highlight` outlines them. `routing` is "straight" or
    "angled" (short stubs, then a straight run) or "orthogonal" (right
    angles only, round the other elements; a link that cannot be routed
    within the time budget stays straight). Coordinates are the GUI's scene
    pixels, so annotation positions match the canvas.

    `notes` filters annotations: "all" (default), "none", or "comments"
    (only notes linked to an element's comment). `layer` is a result layer
    from `raptor.api.insight.canvas.canvas_layer`; `flow` (capacity node id
    -> mean flow) widens the links into capacity nodes. Both are optional
    and change nothing else in the drawing."""
    _check(rbd, level=level, margin=margin, theme=theme, routing=routing)
    c = _THEMES[theme]
    vt = view_transform.ensure(rbd)
    shapes = _shapes(rbd, level, vt)
    by_key = {(s.kind, s.id): s for s in shapes}
    links = _links(rbd, by_key, level)
    lit = _resolve(rbd, list(highlight or []), by_key, "highlight")
    zoomed = _resolve(rbd, list(zoom_to or []), by_key, "zoom_to")
    if notes not in ("all", "none", "comments"):
        raise ValueError(f"notes must be all, none or comments; got {notes!r}")
    annos = ([a for a in (getattr(rbd, "annotations", None) or [])
              if int(a.get("parent", 0) or 0) == level
              and (notes != "comments" or a.get("comment_of"))]
             if include_annotations and notes != "none" else [])

    direction = _place_names(shapes, _page_flow(rbd, level, links))
    layer, painted, rolled = _level_marks(rbd, layer, by_key)
    x0, y0, w, h = _frame([_marked_bounds(s, painted, rolled) for s in (zoomed or shapes)]
                          + ([] if zoomed else [_anno_bounds(a) for a in annos]), margin)
    legend: list[str] = []
    advisor = layer is not None and layer.get("layer") == "advisor"
    if layer is not None:
        legend = (_advisor_legend(layer, w) if advisor
                  else _legend_lines(layer, bool(flow), w))
        h += 16.0 * len(legend) + 10.0

    widths = _flow_widths(flow) if layer is not None and flow and not advisor else None
    out = [f'<svg xmlns="http://www.w3.org/2000/svg"{_image_namespace(annos)} viewBox="{x0:.1f} {y0:.1f} {w:.1f} {h:.1f}" '
           f'width="{w:.0f}" height="{h:.0f}" font-family="sans-serif">',
           _svg_defs(c, widths),
           f'<rect x="{x0:.1f}" y="{y0:.1f}" width="{w:.1f}" height="{h:.1f}" fill="{c["bg"]}"/>']
    # Annotations paint in the canvas's z bands (raptor.core.annotations):
    # links and hierarchy ovals sit at z -1, blocks/nodes/events at 0, so a
    # note below -1 is under the links, one in [-1, 0) is between the links
    # and the elements, and one at 0 or above is in front (ties go to the
    # annotation, which the canvas adds after the elements).
    ordered = sorted(annos, key=_anno_z)
    out.extend(_annos_svg([a for a in ordered if _anno_z(a) < -1], c, "behind-links", rbd.images))
    out.append('<g class="links">')
    link_svg, routed = _links_svg(links, shapes, routing, c, widths,
                                  {key for key, v in _oos_states(rbd).items() if v == "cut"},
                                  direction=direction,
                                  laid_out=_stored_flow(rbd, level) != "auto",
                                  buses=bus_links(rbd))
    out.extend(link_svg)
    out.append("</g>")
    out.extend(_annos_svg([a for a in ordered if -1 <= _anno_z(a) < 0], c, "behind-elements", rbd.images))
    out.append('<g class="elements">')
    bands = {**_BANDS[theme], "note": _NOTE_FILL[theme]}
    out.extend(_elements_svg(shapes, painted, rolled, layer, c, bands))
    out.append("</g>")
    out.extend(out_of_service := _out_of_service_svg(rbd, shapes))
    if advisor:
        out.extend(_advisor_svg(shapes, painted, rolled, legend, c, (x0 + margin, y0 + h - 12)))
    elif layer is not None:
        pooled = {int(row["id"]): row for row in layer.get("hierarchies") or []}
        out.extend(_layer_svg(shapes, painted, rolled, legend, c,
                              (x0 + margin, y0 + h - 12), pooled))
    if lit:
        out.append('<g class="highlights">')
        for s in lit:
            bx0, by0, bx1, by1 = s.bounds()
            out.append(f'<rect x="{bx0 - 4:.1f}" y="{by0 - 4:.1f}" width="{bx1 - bx0 + 8:.1f}" '
                       f'height="{by1 - by0 + 8:.1f}" fill="none" stroke="{c["highlight"]}" stroke-width="3"/>')
        out.append("</g>")
    out.extend(_annos_svg([a for a in ordered if _anno_z(a) >= 0], c, "front", rbd.images))
    out.append("</svg>")

    in_view = sum(1 for s in shapes
                  if s.cx >= x0 and s.cx <= x0 + w and s.cy >= y0 and s.cy <= y0 + h)
    meta = {
        "renderer": "svg", "level": level, "width": round(w), "height": round(h),
        "elements_drawn": len(shapes), "elements_in_view": in_view, "links_drawn": len(links), "routing": routing,
        "links_routed": routed,
        "annotations_drawn": len(annos), "highlighted": [s.name or f"{s.kind}:{s.id}" for s in lit],
        **({"out_of_service": sum(1 for line in out_of_service if line.startswith("<g id="))}
           if out_of_service else {}),
    }
    if layer is not None:
        meta["layer"] = _layer_meta(layer, advisor, len(painted), len(rolled), bool(widths))
    return "\n".join(out) + "\n", meta


def _layer_meta(layer: dict[str, Any], advisor: bool, marked: int, rolled: int,
                by_flow: bool) -> dict[str, Any]:
    meta: dict[str, Any] = {
        "name": layer.get("layer"),
        "measure": layer.get("measure") or ("Advisor findings" if advisor else None),
        "elements_marked": marked, "hierarchies_rolled_up": rolled, "links_by_flow": by_flow}
    if advisor:
        meta["findings"] = int(layer.get("findings") or 0)
        meta["off_canvas"] = int(layer.get("off_canvas") or 0)
    return meta


def _check(rbd: Any, *, level: int, margin: float, theme: str, routing: str) -> None:
    if theme not in _THEMES:
        raise SvgRenderError(f"theme must be 'light' or 'dark', got {theme!r}")
    if level not in _levels(rbd):
        raise SvgRenderError(f"level {level} is not 0 or a hierarchy id; available: {_levels(rbd)}")
    if not math.isfinite(float(margin)) or margin < 0:
        raise SvgRenderError(f"margin must be a finite value >= 0, got {margin}")
    if routing not in ROUTING_MODES:
        raise SvgRenderError(f"routing must be one of {ROUTING_MODES}, got {routing!r}")


def _elements_svg(shapes: list[_Shape], painted: dict[tuple[str, int], dict[str, Any]],
                  rolled: dict[int, tuple[float, int, list[dict[str, Any]]]], layer: dict[str, Any] | None,
                  c: dict[str, str], bands: dict[str, str]) -> list[str]:
    """Every element, filled by its band where a result layer marks it."""
    out = []
    advisor = layer is not None and layer.get("layer") == "advisor"
    for s in shapes:
        mark = painted.get((s.kind, s.id))
        if mark is not None:
            band = _SEVERITY_BAND[mark["severity"]] if advisor else mark["band"]
            out.append(_shape_svg(s, {**c, "fill": bands[band], "hier": bands[band]}))
        elif s.kind == "hier" and s.id in rolled:
            band = (_SEVERITY_BAND[_worst(rolled[s.id][2])] if advisor
                    else _band_of(rolled[s.id][0], layer))
            out.append(_shape_svg(s, {**c, "hier": bands[band]}))
        else:
            out.append(_shape_svg(s, c))
    return out


def _layer_svg(shapes: list[_Shape], painted: dict[tuple[str, int], dict[str, Any]],
               rolled: dict[int, tuple[float, int, list[dict[str, Any]]]], legend: list[str],
               c: dict[str, str], legend_at: tuple[float, float],
               pooled: dict[int, dict[str, Any]] | None = None) -> list[str]:
    """The marks, the hierarchy totals and the legend (its last line at `legend_at`)."""
    out = ['<g class="result-layer">']
    for s in shapes:
        mark = painted.get((s.kind, s.id))
        if mark is not None:
            out.append(_mark_svg(s, mark, c))
        elif s.kind == "hier" and s.id in rolled:
            total, count, inside = rolled[s.id]
            own = (pooled or {}).get(s.id)
            spread = (f"; ±2 SE {100 * own['low']:.3g} to {pct(own['high'])}, pooled over the runs"
                      if own is not None and own.get("low") is not None else "")
            label = f"Σ {pct(total)}"
            out.append(_plate(s.cx, s.cy + HIER_H / 2 + 12, label, c))
            out.append(f'<text x="{s.cx:.1f}" y="{s.cy + HIER_H / 2 + 12:.1f}" font-size="10" '
                       f'font-weight="bold" fill="{c["text"]}" text-anchor="middle">'
                       f'<title>{escape(f"{count} element(s) inside{spread}")}</title>'
                       f'{escape(label)}</text>')
            out.extend(_scent_svg(s, inside, total, c))
    x, bottom = legend_at
    for i, line in enumerate(legend):
        out.append(f'<text x="{x:.1f}" y="{bottom - 16 * (len(legend) - 1 - i):.1f}" '
                   f'font-size="11" fill="{c["text"]}">{escape(line)}</text>')
    out.append("</g>")
    return out


def _level_marks(rbd: Any, layer: dict[str, Any] | None, by_key: Any) -> tuple[Any, Any, Any]:
    """The layer with its bands set for what this level shows (`on_level`),
    and its marks (`_layer_marks`)."""
    if layer is None:
        return None, {}, {}
    painted, rolled = _layer_marks(rbd, layer, by_key)
    if rolled and layer.get("layer") != "advisor":
        from raptor.api.insight.canvas import on_level
        layer = on_level(layer, [total for total, _count, _rows in rolled.values()])
        painted, rolled = _layer_marks(rbd, layer, by_key)
    return layer, painted, rolled


def _plate(cx: float, y: float, text: str, c: dict[str, str]) -> str:
    """A background plate for a 10 px bold label centred at `cx`, baseline
    `y`: links drawn at their mean flow are up to 10 px wide and ran through
    the numbers."""
    width = 6.4 * len(text) + 4
    return (f'<rect class="plate" x="{cx - width / 2:.1f}" y="{y - 9.5:.1f}" '
            f'width="{width:.1f}" height="12" rx="2" fill="{c["bg"]}" fill-opacity="0.9"/>')


#: Width of the bar of a hierarchy's top contributors, as on the canvas.
SCENT_W = 72.0
#: How far a hierarchy's Σ line and the bar of its top contributors
#: (`_scent_svg`) reach below the oval.
_ROLLED_BELOW = 16.0 + 5.0


def _marked_bounds(s: _Shape, painted: dict[tuple[str, int], dict[str, Any]],
                   rolled: dict[int, tuple[float, int, list[dict[str, Any]]]]
                   ) -> tuple[float, float, float, float]:
    """`s.bounds()` grown to hold what a result layer draws under it, so the
    frame -- and the legend placed under the frame -- clears it (a
    hierarchy's Σ bar used to strike through the legend's first line)."""
    x0, y0, x1, y1 = s.bounds()
    if s.name_place:
        x1 += _name_width(s)
    if s.kind == "hier" and s.id in rolled:
        y1 = s.cy + HIER_H / 2 + _ROLLED_BELOW
    elif (s.kind, s.id) in painted:
        y1 = max(y1, s.cy + s.half[1] + (24 if s.kind == "event" else 11) + 4)
    return x0, y0, x1, y1


def _scent_svg(s: _Shape, inside: list[dict[str, Any]], total: float,
               c: dict[str, str]) -> list[str]:
    """Under a hierarchy's Σ, a small bar of its top three contributors,
    each as wide as its part of the total and coloured by its main cause,
    so a problem can be followed down a level (plan 7.6.1)."""
    from raptor.api.insight import palette as _palette
    if total <= 0 or not inside:
        return []
    top3 = sorted(inside, key=lambda r: -float(r.get("value") or 0.0))[:3]
    x0, y = s.cx - SCENT_W / 2, s.cy + HIER_H / 2 + 16
    words = ", ".join(f"{r.get('name')} {pct(float(r.get('value') or 0.0) / total)}"
                      for r in top3)
    out = [f'<g class="scent"><title>{escape(f"Inside: {words} of the total; colour = main cause")}</title>',
           f'<rect x="{x0:.1f}" y="{y:.1f}" width="{SCENT_W:.1f}" height="5" fill="{c["link"]}" '
           'fill-opacity="0.25"/>']
    x = x0
    for r in top3:
        width = SCENT_W * min(1.0, max(0.0, float(r.get("value") or 0.0) / total))
        colour = _palette.colour(str(r.get("main_cause") or "other"))
        out.append(f'<rect x="{x:.1f}" y="{y:.1f}" width="{width:.1f}" height="5" fill="{colour}"/>')
        x += width
    out.append("</g>")
    return out


def _worst(rows: list[dict[str, Any]]) -> str:
    from raptor.api.advisor.finding import SEVERITY_RANK
    return max((str(r["severity"]) for r in rows), key=lambda v: SEVERITY_RANK[v])


def _advisor_svg(shapes: list[_Shape], painted: dict[tuple[str, int], dict[str, Any]],
                 rolled: dict[int, tuple[float, int, list[dict[str, Any]]]], legend: list[str],
                 c: dict[str, str], legend_at: tuple[float, float]) -> list[str]:
    """The Advisor's marks: under each flagged element a warning sign (or a
    note sign for advice) and how many findings concern it, with the
    findings in its title; under a hierarchy the count of what is flagged
    inside it; then the legend."""
    out = ['<g class="result-layer advisor-layer">']
    for s in shapes:
        row = painted.get((s.kind, s.id))
        rows = [row] if row is not None else (rolled[s.id][2] if s.kind == "hier" and s.id in rolled
                                              else [])
        if not rows:
            continue
        worst = _worst(rows)
        count = sum(int(r.get("count") or 0) for r in rows)
        sign = "⚠" if worst in ("error", "warning") else "ⓘ"
        if row is not None:
            title = f"{row.get('name')}: {count} Advisor finding(s)\n" + "\n".join(
                f"• {f['severity']}: {f['title']} ({f['rule']})" for f in row.get("findings") or [])
            label = f"{sign} {count}"
        else:
            title = (f"{count} Advisor finding(s) about {len(rows)} element(s) inside; worst: {worst}\n"
                     + "\n".join(f"• {r.get('name')}: {r.get('count')}" for r in rows[:8]))
            label = f"Σ {sign} {count}"
        _hw, hh = s.half
        y = (s.cy + HIER_H / 2 + 12 if s.kind == "hier"
             else s.cy + hh + (24 if s.kind in ("event", "node") else 11))
        out.append(f'<g class="mark"><title>{escape(title)}</title>'
                   f'<text x="{s.cx:.1f}" y="{y:.1f}" font-size="10" font-weight="bold" '
                   f'fill="{c["text"]}" text-anchor="middle">{escape(label)}</text></g>')
    x, bottom = legend_at
    for i, line in enumerate(legend):
        out.append(f'<text x="{x:.1f}" y="{bottom - 16 * (len(legend) - 1 - i):.1f}" '
                   f'font-size="11" fill="{c["text"]}">{escape(line)}</text>')
    out.append("</g>")
    return out


def _advisor_legend(layer: dict[str, Any], width: float) -> list[str]:
    off = int(layer.get("off_canvas") or 0)
    text = ("Advisor findings: red = an error, yellow = a warning, blue = advice or a note; "
            "⚠ n / ⓘ n = how many findings concern the element (hover for them). "
            "Σ = what is flagged inside a hierarchy.")
    if off:
        text += (f" {off} finding(s) about settings rather than elements (pools, crews, "
                 "the run) are not drawn: see the Advisor's full list.")
    return _wrap(text, width)


def _band_of(value: float, layer: dict[str, Any] | None) -> str:
    largest = float((layer or {}).get("largest") or 0.0)
    fraction = value / largest if largest > 0 else 0.0
    return "high" if fraction >= 2 / 3 else "mid" if fraction >= 1 / 3 else "low"


def _layer_marks(rbd: Any, layer: dict[str, Any], by_key: dict[tuple[str, int], _Shape]
                 ) -> tuple[dict[tuple[str, int], dict[str, Any]],
                            dict[int, tuple[float, int, list[dict[str, Any]]]]]:
    """The layer's rows on this level, and each hierarchy oval on this level
    with the sum of the rows inside it (at any depth)."""
    parents: dict[tuple[str, int], int] = {}
    for row in _rows(rbd, "BLOCK_DATA"):
        b = block_from_row(row)
        parents[("block", b.id)] = b.parent_id
    for row in _rows(rbd, "EVENT_DATA"):
        e = event_from_row(row)
        parents[("event", e.id)] = e.parent_id
    for row in _rows(rbd, "NODE_DATA"):
        n = node_from_row(row)
        parents[("node", n.id)] = n.parent_id
    hier_parent = {h.id: h.parent_id for h in (hier_from_row(r) for r in _rows(rbd, "HIERARCHY_DATA"))}
    for hid, parent in hier_parent.items():
        parents[("hier", hid)] = parent
    painted: dict[tuple[str, int], dict[str, Any]] = {}
    rolled: dict[int, tuple[float, int, list[dict[str, Any]]]] = {}
    for row in layer.get("elements") or []:
        key = (str(row.get("kind")).lower(), int(row["id"]))
        if key in by_key:
            painted[key] = row
            continue
        parent = parents.get(key, 0)
        for _depth in range(16):           # the oval on this level holding it
            if not parent or ("hier", parent) in by_key:
                break
            parent = hier_parent.get(parent, 0)
        if parent and ("hier", parent) in by_key:
            total, count, rows = rolled.get(parent, (0.0, 0, []))
            rolled[parent] = (total + float(row.get("value") or 0.0), count + 1, [*rows, row])
    return painted, rolled


def _flow_widths(flow: dict[int, float]) -> dict[int, float]:
    """Stroke widths relative to the busiest node, as the canvas draws them."""
    busiest = max(flow.values(), default=0.0) or 1.0
    return {int(nid): 1.5 + 8.5 * max(0.0, float(value)) / busiest
            for nid, value in flow.items()}


def _legend_lines(layer: dict[str, Any], flow: bool, width: float) -> list[str]:
    from raptor.api.insight.canvas import CAUSE_GLYPHS
    from raptor.api.insight.attribution import CAUSE_LABELS
    largest = 100 * float(layer.get("largest") or 0.0)
    measure = str(layer.get("measure") or "share")
    lines = [f"Colour: {measure}, red from 2/3 of the largest shown ({largest:.3g} %), "
             "yellow from 1/3, green below. Σ = the elements inside a hierarchy.",
             "Letter: main cause (" + ", ".join(
                 f"{glyph} {CAUSE_LABELS.get(cause, cause).lower()}"
                 for cause, glyph in CAUSE_GLYPHS.items()) + "). "
             "Dashed ring and ±: the runs disagree; read it as rough."]
    if flow:
        lines.append("Link width: mean flow through the capacity node it feeds, "
                     "relative to the busiest node (flow is recorded per node, not per link).")
    return [part for line in lines for part in _wrap(line, width)]


def _wrap(line: str, width: float) -> list[str]:
    """`line` wrapped to the drawing's width (about 6 px a character at 11 px)."""
    out: list[str] = []
    per_line = max(40, int(width / 6.2))
    current = ""
    for word in line.split(" "):
        if current and len(current) + 1 + len(word) > per_line:
            out.append(current)
            current = word
        else:
            current = f"{current} {word}".strip()
    out.append(current)
    return out


def _mark_svg(s: _Shape, row: dict[str, Any], c: dict[str, str]) -> str:
    """The share under the element, the cause letter in its corner and the
    dashed ring of an uncertain share."""
    from raptor.api.insight import palette as _palette
    hw, hh = s.half
    value = 100 * float(row.get("value") or 0.0)
    label = f"{value:.3g} %" + (" ±" if row.get("uncertain") else "")
    spread = (f" (±2 SE {100 * row['low']:.3g} to {pct(row['high'])})"
              if row.get("low") is not None and row.get("high") is not None else "")
    title = escape(f"{row.get('name')}: {value:.4g} %{spread}; main cause "
                   f"{row.get('cause_label') or 'none recorded'}")
    y = s.cy + hh + (24 if s.kind == "event" else 11)
    out = [f'<g class="mark"><title>{title}</title>{_plate(s.cx, y, label, c)}'
           f'<text x="{s.cx:.1f}" y="{y:.1f}" font-size="10" font-weight="bold" '
           f'fill="{c["text"]}" text-anchor="middle">{escape(label)}</text>']
    glyph = str(row.get("glyph") or "")
    if glyph:
        bx, by = s.cx + hw - 1, s.cy - hh + 1
        colour = _palette.colour(str(row.get("main_cause") or "other"))
        if row.get("uncertain"):
            out.append(f'<circle cx="{bx:.1f}" cy="{by:.1f}" r="10.5" fill="none" '
                       f'stroke="{c["text"]}" stroke-width="1.2" stroke-dasharray="3 2"/>')
        out.append(f'<circle cx="{bx:.1f}" cy="{by:.1f}" r="7" fill="{colour}"/>'
                   f'<text x="{bx:.1f}" y="{by:.1f}" font-size="9" font-weight="bold" fill="#FFFFFF" '
                   f'text-anchor="middle" dominant-baseline="central">{escape(glyph)}</text>')
    out.append("</g>")
    return "".join(out)


def _title(s: _Shape) -> str:
    kind = {"block": "Block", "node": "Node", "event": "Event", "hier": "Hierarchy"}[s.kind]
    return f"<title>{escape(f'{kind} {s.id}' + (f' {s.name}' if s.name else ''))}</title>"


def _shape_svg(s: _Shape, c: dict[str, str]) -> str:
    attrs = f'stroke="{c["stroke"]}" stroke-width="1.5"'
    text = f'fill="{c["text"]}" text-anchor="middle" dominant-baseline="central"'
    if s.kind == "block":
        x0, y0, _x1, _y1 = s.bounds()
        # With parameter lines the name moves to the top and the lines sit
        # under it, as on the canvas.
        name_y = y0 + 12 if s.sub else s.cy
        sub = "".join(f'<text x="{s.cx:.1f}" y="{y0 + 26 + 11 * i:.1f}" font-size="8.5" '
                      f'fill="{c["muted"]}" text-anchor="middle" dominant-baseline="central">'
                      f'{escape(line)}</text>' for i, line in enumerate(s.sub[:2]))
        return (f'<g id="block-{s.id}">{_title(s)}<rect x="{x0:.1f}" y="{y0:.1f}" '
                f'width="{view_transform.BLOCK_W}" height="{view_transform.BLOCK_H}" rx="3" fill="{c["fill"]}" {attrs}/>'
                f'<text x="{s.cx:.1f}" y="{name_y:.1f}" font-size="10" {text}>'
                f'{escape(_shorten(s.name, _NAME_CHARS["block"]))}</text>{sub}</g>')
    if s.kind == "hier":
        return (f'<g id="hier-{s.id}">{_title(s)}<ellipse cx="{s.cx:.1f}" cy="{s.cy:.1f}" rx="{HIER_W / 2}" '
                f'ry="{HIER_H / 2}" fill="{c["hier"]}" {attrs}/>'
                f'<text x="{s.cx:.1f}" y="{s.cy:.1f}" font-size="10" font-weight="bold" {text}>'
                f'{escape(_shorten(s.name, _NAME_CHARS["hier"]))}</text></g>')
    if s.kind == "event":
        r = EVENT_R
        pts = " ".join(f"{s.cx + r * math.cos(math.radians(a)):.1f},{s.cy + r * math.sin(math.radians(a)):.1f}"
                       for a in range(0, 360, 60))
        return (f'<g id="event-{s.id}">{_title(s)}<polygon points="{pts}" fill="{c["fill"]}" {attrs}/>'
                f'<text x="{s.cx:.1f}" y="{s.cy + r + 10:.1f}" font-size="9" {text}>'
                f'{escape(_shorten(s.name, _NAME_CHARS["block"]))}</text></g>')
    r = view_transform.NODE_R
    # Start and End are filled, as on the canvas; their letter is white.
    fill = {"S": c["start"], "E": c["end"]}.get(s.label, c["fill"])
    letter = 'fill="#FFFFFF"' if s.label in ("S", "E") else f'fill="{c["text"]}"'
    name_x, name_y = {"right": (s.cx + r + 5, s.cy),
                      "corner": (s.cx + 6, s.cy - r - 8)}.get(
                          s.name_place, (s.cx, s.cy - r - 8))
    if s.name_place:
        text = text.replace('text-anchor="middle"', 'text-anchor="start"')
    name = (f'<text x="{name_x:.1f}" y="{name_y:.1f}" font-size="10" {text}>'
            f'{escape(_shorten(s.name, _NAME_CHARS["block"]))}</text>' if s.name else "")
    # "k by / phase" (a phased node) takes two small lines, as on the canvas
    lines = s.label.split("\n")
    inner = escape(s.label) if len(lines) == 1 else "".join(
        f'<tspan x="{s.cx:.1f}" dy="{dy}" font-size="6.5">{escape(line)}</tspan>'
        for line, dy in zip(lines, ("-3.5", "7")))
    return (f'<g id="node-{s.id}">{_title(s)}<circle cx="{s.cx:.1f}" cy="{s.cy:.1f}" r="{r}" '
            f'fill="{fill}" {attrs}/><text x="{s.cx:.1f}" y="{s.cy:.1f}" font-size="9" '
            f'font-weight="bold" {letter} text-anchor="middle" dominant-baseline="central">'
            f'{inner}</text>{name}</g>')


def _anno_z(a: dict) -> float:
    # the canvas's rule: a missing z is the default band (behind)
    return ANNO_Z_DEFAULT if a.get("z") is None else _num(a, "z", ANNO_Z_DEFAULT)


def _annos_svg(annos: list[dict], c: dict[str, str], band: str,
               images: Any = None) -> list[str]:
    if not annos:
        return []
    return ([f'<g class="annotations" data-z-band="{band}">']
            + [_image_svg(a, c, images) if a.get("kind") == "image"
               else _anno_svg(a, c) for a in annos] + ["</g>"])


def _num(a: dict, key: str, default: float = 0.0) -> float:
    try:
        value = float(a.get(key, default) or 0.0)
    except (TypeError, ValueError):
        return default
    return value if math.isfinite(value) else default


def _anno_bounds(a: dict) -> tuple[float, float, float, float]:
    if a.get("kind") == "arrow":
        xs, ys = (_num(a, "x1"), _num(a, "x2")), (_num(a, "y1"), _num(a, "y2"))
        return min(xs), min(ys), max(xs), max(ys)
    x, y = _num(a, "x"), _num(a, "y")
    if a.get("kind") == "image":
        (w, h), (ox, oy) = footprint(a), footprint_offset(a)
        return x - ox, y - oy, x - ox + w, y - oy + h
    size = _num(a, "font_size", 10.0) * _PT_TO_PX
    w = _num(a, "w") or 8.0 * len(str(a.get("text") or "")) * size / 10.0
    h = _num(a, "h") or 1.6 * size
    return x, y, x + w, y + h


def _shape_caption(a: dict, c: dict[str, str], cx: float, cy: float,
                   width: float, height: float) -> str:
    """A rect's or ellipse's `text`, word-wrapped and centred on (cx, cy)
    inside a box of `width` x `height`: when more lines remain than fit,
    the last visible one is cut with an ellipsis, as the canvas does.
    The same inline Markdown subset the canvas draws is emitted as runs."""
    text = str(a.get("text") or "")
    if not text.strip() or width <= 6 or height <= 2:
        return ""
    size = _num(a, "font_size", 10.0) * _PT_TO_PX
    lines = wrap_runs(text, max(8.0, width - 6), size,
                      height=max(2.0, height - 2), strip_block=False)
    if not any(lines):
        return ""
    weight = ' font-weight="bold"' if a.get("font_bold") else ""
    style = ' font-style="italic"' if a.get("font_italic") else ""
    family = quoteattr(str(a.get("font_family") or "sans-serif"))
    colour = quoteattr(str(a.get("text_colour") or c["text"]))
    first = cy - (len(lines) - 1) * size * LINE_HEIGHT / 2
    texts: list[str] = []
    for i, line in enumerate(lines):
        runs = line or [("\u00a0", False, False, False)]
        spans: list[str] = []
        for run, bold, italic, code in runs:
            extra = (" font-weight=\"bold\"" if bold else "") + \
                    (" font-style=\"italic\"" if italic else "") + \
                    (' font-family="monospace"' if code else "")
            spans.append(f'<tspan{extra}>{escape(run)}</tspan>')
        # x/y belongs on <text>, not on the first <tspan>: a
        # text-anchor=middle tspan is anchored independently by
        # WeasyPrint (and ignored by Qt's SVG renderer), which stacked
        # every run at the same x in the PDF report.
        texts.append(
            f'<text x="{cx:.1f}" y="{first + i * size * LINE_HEIGHT:.1f}" '
            f'text-anchor="middle" dominant-baseline="central" '
            f'font-size="{size:g}" font-family={family} '
            f'fill={colour}{weight}{style}'
            f'>{"".join(spans)}</text>')
    return "".join(texts)


def _image_namespace(annos: list[dict]) -> str:
    """`xlink:href` is the spelling Qt, WeasyPrint and browsers all read."""
    return (' xmlns:xlink="http://www.w3.org/1999/xlink"'
            if any(a.get("kind") == "image" for a in annos) else "")


def _image_svg(a: dict, c: dict[str, str], images: Any) -> str:
    """An image: the adjusted picture, turned about its centre, with its
    border. A missing picture is a crossed box, as on the canvas."""
    x, y, w, h = (_num(a, k) for k in ("x", "y", "w", "h"))
    cx, cy = x + w / 2, y + h / 2
    label = str(a.get("text") or "")
    title = f"<title>{escape(label)}</title>" if label else ""
    turn = number(a, "rotation") % 360
    outer = f' transform="rotate({turn:g} {cx:.2f} {cy:.2f})"' if turn else ""
    picture = drawable(a, images)
    if picture is None:
        body = (f'<path d="M{x:.1f} {y:.1f}h{w:.1f}v{h:.1f}h{-w:.1f}z'
                f'm0 0l{w:.1f} {h:.1f}m0 {-h:.1f}l{-w:.1f} {h:.1f}" fill="none" '
                f'stroke="{c["muted"]}" stroke-dasharray="4 3"/>')
    else:
        opacity = max(0.0, min(1.0, number(a, "opacity")))
        body = (f'<image x="{x:.2f}" y="{y:.2f}" width="{w:.2f}" height="{h:.2f}" '
                f'preserveAspectRatio="none" xlink:href="{picture.uri}"'
                + (f' opacity="{opacity:g}"' if opacity < 1 else "") + "/>")
        sx, sy = -1 if a.get("flip_h") else 1, -1 if a.get("flip_v") else 1
        if sx < 0 or sy < 0:
            body = (f'<g transform="translate({cx * (1 - sx):.2f} '
                    f'{cy * (1 - sy):.2f}) scale({sx} {sy})">{body}</g>')
    border, width = a.get("border_colour"), _num(a, "border_width")
    frame = ""
    if border and width > 0:
        dash = _LINE_DASH.get(str(a.get("line_style") or ""), "")
        frame = (f'<rect x="{x:.2f}" y="{y:.2f}" width="{w:.2f}" height="{h:.2f}" '
                 f'fill="none" stroke={quoteattr(str(border))} stroke-width="{width:g}"'
                 + (f' stroke-dasharray="{dash}"' if dash else "") + "/>")
    aria = f' role="img" aria-label={quoteattr(label)}' if label else ""
    return f'<g class="image"{aria}{outer}>{title}{body}{frame}</g>'


def _anno_svg(a: dict, c: dict[str, str]) -> str:
    kind = a.get("kind")
    border = a.get("border_colour")
    width = _num(a, "border_width", 2.0 if kind == "arrow" else 0.0)
    stroke = (f'stroke={quoteattr(str(border))} stroke-width="{width:g}"'
              if border and width > 0 else 'stroke="none"')
    dash = _LINE_DASH.get(str(a.get("line_style") or ""), "")
    if dash and border and width > 0:
        stroke += f' stroke-dasharray="{dash}"'
    fill = quoteattr(str(a["fill_colour"])) if a.get("fill_colour") else '"none"'
    if kind == "arrow":
        colour = quoteattr(str(border or c["link"]))
        return (f'<line x1="{_num(a, "x1"):.1f}" y1="{_num(a, "y1"):.1f}" x2="{_num(a, "x2"):.1f}" '
                f'y2="{_num(a, "y2"):.1f}" stroke={colour} stroke-width="{max(width, 1.0):g}" '
                f'marker-end="url(#arrow)"/>')
    if kind == "rect":
        w, h = _num(a, "w"), _num(a, "h")
        return (f'<g><rect x="{_num(a, "x"):.1f}" y="{_num(a, "y"):.1f}" width="{w:.1f}" '
                f'height="{h:.1f}" fill={fill} {stroke}/>'
                + _shape_caption(a, c, _num(a, "x") + w / 2, _num(a, "y") + h / 2,
                                 w, h) + "</g>")
    if kind == "ellipse":
        w, h = _num(a, "w"), _num(a, "h")
        # the text fits the rectangle inscribed in the ellipse
        return (f'<g><ellipse cx="{_num(a, "x") + w / 2:.1f}" cy="{_num(a, "y") + h / 2:.1f}" rx="{w / 2:.1f}" '
                f'ry="{h / 2:.1f}" fill={fill} {stroke}/>'
                + _shape_caption(a, c, _num(a, "x") + w / 2, _num(a, "y") + h / 2,
                                 w / math.sqrt(2), h / math.sqrt(2)) + "</g>")
    x0, y0, x1, y1 = _anno_bounds(a)
    size = _num(a, "font_size", 10.0) * _PT_TO_PX
    weight = ' font-weight="bold"' if a.get("font_bold") else ""
    style = ' font-style="italic"' if a.get("font_italic") else ""
    family = quoteattr(str(a.get("font_family") or "sans-serif"))
    lines = wrap_runs(str(a.get("text") or ""),
                      max(8.0, x1 - x0 - 8), size,
                      height=max(2.0, y1 - y0 - 8))
    colour = quoteattr(str(a.get("text_colour") or c["text"]))
    parts: list[str] = []
    for i, line in enumerate(lines):
        first = True
        # A blank line still needs its own tspan to carry the line advance;
        # SVG applies dy only to characters, so give it a no-break space.
        runs = line or [("\u00a0", False, False, False)]
        for text, bold, italic, code in runs:
            extra = (" font-weight=\"bold\"" if bold else "") + \
                    (" font-style=\"italic\"" if italic else "") + \
                    (' font-family="monospace"' if code else "")
            place = (f' x="{x0 + 4:.1f}" '
                     f'dy="{size * (1.0 if i == 0 else LINE_HEIGHT):.1f}"'
                     if first else "")
            first = False
            parts.append(f'<tspan{place}{extra}>{escape(text)}</tspan>')
    spans = "".join(parts)
    frame = (f'<rect x="{x0:.1f}" y="{y0:.1f}" width="{x1 - x0:.1f}" height="{y1 - y0:.1f}" fill={fill} {stroke}/>'
             if (a.get("fill_colour") or (border and width > 0)) else "")
    return (f'<g>{frame}<text x="{x0 + 4:.1f}" y="{y0 + 4:.1f}" '
            f'font-size="{size:g}" font-family={family} fill={colour}'
            f'{weight}{style}>{spans}</text></g>')
