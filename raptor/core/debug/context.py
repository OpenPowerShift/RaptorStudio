"""Read-only evaluation context for expressions, logpoints and watches."""
from __future__ import annotations

from typing import Any

from raptor.core.debug.expr import (
    ExpressionError,
    display_value,
    evaluate_value,
)
from raptor.core.debug.refs import (
    ElementKind,
    ElementRef,
    StateValue,
    state_matches,
    state_value_of,
)

_NO_PHASE_NAME = ""


def _as_sv(ref: ElementRef, value: Any) -> StateValue | None:
    if value is None:
        return None
    if isinstance(value, StateValue):
        if value.kind is None:
            return StateValue(value.token, ref.kind, value.failed)
        return value
    return StateValue(str(value), ref.kind, False)


def _read_state_map(ref: ElementRef, mapping: dict | None) -> StateValue | None:
    if not mapping:
        return None
    return _as_sv(ref, mapping.get(ref.key))


def at_instant_end(session: Any) -> bool:
    """True when no further scheduler entry remains at the current time."""
    scheduler = getattr(session, "scheduler", None)
    if scheduler is None:
        return True
    try:
        nxt = scheduler.next_time()
    except Exception:
        return True
    if nxt is None:
        return True
    return float(nxt) > float(session.time)


class DebugContext:
    """Snapshot-oriented view of a stepped session for one evaluation."""

    def __init__(self, session: Any, *, previous: dict | None = None,
                 current: dict | None = None,
                 transition_comments: dict | None = None,
                 untracked_unchanged: bool = False):
        self.session = session
        self.previous = previous
        self.current = current
        self._comments = transition_comments
        #: With a partial *previous* map (a paused position), treat an
        #: element missing from it as unchanged rather than unknown.
        self.untracked_unchanged = untracked_unchanged

    # -- scalar context ------------------------------------------------
    @property
    def time(self) -> float:
        return float(getattr(self.session, "time", 0.0))

    @property
    def run(self) -> int:
        return int(getattr(self.session, "run_index", 0)) + 1

    @property
    def runs(self) -> int:
        return int(getattr(self.session, "num_runs", 1))

    @property
    def event_count(self) -> int:
        if hasattr(self.session, "entry_count"):
            return int(getattr(self.session, "entry_count", 0))
        return int(getattr(self.session, "steps_taken", 0))

    def _system_state(self) -> Any:
        cascade = getattr(self.session, "cascade", None)
        ss = getattr(cascade, "system_state", None) if cascade is not None else None
        if ss is None:
            ss = getattr(self.session, "system_state", None)
        return ss

    @property
    def system_color(self) -> str:
        ss = self._system_state()
        if ss is None:
            return "Green"
        color = getattr(ss, "color", "Green")
        return str(getattr(color, "value", color) or "Green")

    @property
    def system_mission(self) -> str:
        ss = self._system_state()
        if ss is None:
            return "Mission"
        status = getattr(ss, "mission_status", "Mission")
        return str(getattr(status, "value", status) or "Mission")

    @property
    def system_failed(self) -> int:
        ss = self._system_state()
        return int(getattr(ss, "num_currently_failed", 0) or 0) \
            if ss is not None else 0

    @property
    def phase_index(self) -> int:
        ss = self._system_state()
        if ss is None:
            return 1
        try:
            return max(1, int(getattr(ss, "current_phase", 1) or 1))
        except (TypeError, ValueError):
            return 1

    def _phase(self) -> Any:
        model = getattr(self.session, "model", None)
        phases = list(getattr(model, "phases", ()) or ())
        if not phases:
            return None
        idx = self.phase_index
        if 1 <= idx <= len(phases):
            return phases[idx - 1]
        return None

    @property
    def phase_name(self) -> str:
        phase = self._phase()
        return str(getattr(phase, "phase_name", "") or _NO_PHASE_NAME) \
            if phase is not None else _NO_PHASE_NAME

    @property
    def phase_mission(self) -> str:
        phase = self._phase()
        if phase is None:
            return "NonMission"
        return "Mission" if bool(getattr(phase, "mission", False)) \
            else "NonMission"

    # -- capacity ------------------------------------------------------
    def _capacity_state(self) -> Any:
        model = getattr(self.session, "model", None)
        if model is None or not bool(getattr(model, "capacity_analysis", False)):
            raise ExpressionError(
                "Capacity Analysis is off — enable it in Project Settings "
                "to use capacity values")
        driver = getattr(self.session, "_driver", None)
        cs = getattr(driver, "capacity_state", None) if driver is not None else None
        if cs is None:
            cascade = getattr(self.session, "cascade", None)
            cs = getattr(cascade, "capacity_state", None) \
                if cascade is not None else None
        return cs, model

    @property
    def capacity_flow(self) -> float:
        cs, model = self._capacity_state()
        start = getattr(model, "start_node_id", None)
        return float(getattr(cs, "node_flow", {}).get(start, 0)) \
            if cs is not None else 0.0

    @property
    def capacity_capacity(self) -> float:
        cs, model = self._capacity_state()
        start = getattr(model, "start_node_id", None)
        return float(getattr(cs, "node_capacity", {}).get(start, 0)) \
            if cs is not None else 0.0

    @property
    def capacity_generated(self) -> float:
        """The flow the model generates: what a percentage (capacity.lost
        > 50%) is a share of."""
        _cs, model = self._capacity_state()
        return float(getattr(model, "flow_generated", 0) or 0)

    @property
    def capacity_lost(self) -> float:
        """Flow generated minus flow delivered, as the engine's report
        defines lost flow (`ave_lost_flow`); not the spare headroom."""
        cs, model = self._capacity_state()
        if cs is None or getattr(cs, "live_ids", None) is None:
            # No flow analysis has run yet this trial (kickoff): nothing
            # has been delivered or lost.
            return 0.0
        generated = float(getattr(model, "flow_generated", 0) or 0)
        return max(0.0, generated - self.capacity_flow)

    # -- element values ------------------------------------------------
    def element_state(self, ref: ElementRef) -> StateValue | None:
        if self.current is not None and ref.key in self.current:
            return _read_state_map(ref, self.current)
        if self.session is None:
            return None
        value = state_value_of(self.session, ref)
        if value is not None and str(value) == "Done" and \
                self._comments is not None:
            return StateValue("Done", ElementKind.BLOCK,
                              self._comments.get(int(ref.id)) in (
                                  "No_repair", "No_spares"))
        return value

    def previous_state(self, ref: ElementRef) -> StateValue | None:
        if self.previous is not None:
            if ref.key in self.previous:
                return _read_state_map(ref, self.previous)
            if self.untracked_unchanged:
                return self.element_state(ref)
            return None
        return self.element_state(ref)

    def _model_obj(self, ref: ElementRef) -> Any:
        model = getattr(self.session, "model", None)
        if model is None:
            return None
        tables = {
            ElementKind.BLOCK: "blocks_by_id",
            ElementKind.NODE: "nodes_by_id",
            ElementKind.EVENT: "events_by_id",
            ElementKind.HIER: "hiers_by_id",
            ElementKind.LINK: "links_by_id",
        }
        table = getattr(model, tables.get(ref.kind, ""), None)
        return table.get(int(ref.id)) if isinstance(table, dict) else None

    def element_active(self, ref: ElementRef) -> str:
        obj = self._model_obj(ref)
        if obj is None:
            return "Active"
        if ref.kind is ElementKind.HIER:
            # The engine keeps phase Cut/Linked on the Out node.
            model = getattr(self.session, "model", None)
            out_id = getattr(obj, "out_id", 0) or 0
            out = getattr(model, "nodes_by_id", {}).get(out_id) \
                if model is not None and out_id else None
            if out is not None:
                obj = out
        status = getattr(obj, "active_status", None)
        return str(getattr(status, "value", status) or "Active")

    def element_name(self, ref: ElementRef) -> str:
        if ref.kind is ElementKind.LINK:
            return ref.label()
        obj = self._model_obj(ref)
        if obj is not None:
            for attr in ("node_name", "name", "event_name", "hierarchy_name"):
                value = getattr(obj, attr, None)
                if value:
                    return str(value)
        return ref.name or ref.label()

    def element_path(self, ref: ElementRef) -> str:
        return ref.path or self.element_name(ref)

    def hier_failed(self, ref: ElementRef) -> int:
        obj = self._model_obj(ref)
        return int(getattr(obj, "num_currently_failed", 0) or 0) \
            if obj is not None else 0

    def node_flow(self, ref: ElementRef) -> float:
        cs, _model = self._capacity_state()
        if cs is not None:
            return float(getattr(cs, "node_flow", {}).get(int(ref.id), 0))
        obj = self._model_obj(ref)
        return float(getattr(obj, "node_flow", 0) or 0) \
            if obj is not None else 0.0

    def _queues(self, kind: ElementKind) -> dict:
        prop = "resource_queues" if kind is ElementKind.RESOURCE \
            else "spare_queues"
        queues = getattr(self.session, prop, None)
        if isinstance(queues, dict):
            return queues
        driver = getattr(self.session, "_driver", None)
        if driver is not None:
            attr = "_resource_queues" if kind is ElementKind.RESOURCE \
                else "_spare_queues"
            value = getattr(driver, attr, None)
            if isinstance(value, dict):
                return value
        return {}

    def resource_value(self, ref: ElementRef, attr: str) -> float:
        queues = self._queues(ElementKind.RESOURCE)
        q = queues.get(ref.name)
        if q is None:
            raise ExpressionError(
                f"resource pool {ref.name!r} is not available")
        if attr == "available":
            return float(getattr(q, "resources", 0))
        if attr == "waiting":
            return float(len(getattr(q, "_queue", ()) or ()))
        if attr == "emergency_orders":
            return float(getattr(q, "num_emer_ordered", 0))
        if attr == "busy":
            model = getattr(self.session, "model", None)
            pools = getattr(model, "resource_pools", {}) \
                if model is not None else {}
            cfg = pools.get(ref.name)
            total = getattr(cfg, "initial_spares", None) \
                if cfg is not None else None
            if total is None:
                total = getattr(q, "init_stock", 0)
            return float(max(0, int(total or 0) - int(getattr(q, "resources", 0))))
        raise ExpressionError(f"unknown resource attribute .{attr}")

    def spare_value(self, ref: ElementRef, attr: str) -> float:
        queues = self._queues(ElementKind.SPARE_POOL)
        q = queues.get(ref.name)
        if q is None:
            raise ExpressionError(
                f"spare pool {ref.name!r} is not available")
        if attr == "stock":
            return float(getattr(q, "resources", 0))
        if attr == "on_order":
            return float(getattr(q, "num_emer_ordered", 0))
        raise ExpressionError(f"unknown spare pool attribute .{attr}")

    # -- transitions ---------------------------------------------------
    def _pair(self, ref: ElementRef) -> tuple[StateValue | None, StateValue | None]:
        return self.previous_state(ref), self.element_state(ref)

    def changed(self, ref: ElementRef) -> bool:
        prev, curr = self._pair(ref)
        if prev is None or curr is None:
            return False
        if str(prev) != str(curr):
            return True
        return bool(prev.failed) != bool(curr.failed)

    def entered(self, ref: ElementRef, kind: ElementKind | None,
                token: str) -> bool:
        prev, curr = self._pair(ref)
        if curr is None:
            return False
        match_kind = kind or ref.kind
        return (not state_matches(match_kind, prev, token)
                and state_matches(match_kind, curr, token))

    def left(self, ref: ElementRef, kind: ElementKind | None,
             token: str) -> bool:
        prev, curr = self._pair(ref)
        if prev is None:
            return False
        match_kind = kind or ref.kind
        return (state_matches(match_kind, prev, token)
                and not state_matches(match_kind, curr, token))


# ---- logpoint message templates ------------------------------------------

def parse_log_template_spans(  # noqa: C901, PLR0912, PLR0915
        message: str) -> list[tuple[str, str, int, int]]:
    """Split a log template and keep each part's source span.

    Returns ``[(kind, payload, start, end), ...]``; text payloads are
    unescaped display text, expr payloads are stripped expressions and their
    span points at the expression inside the braces. ``{{``/``}}`` are
    literal braces; raises ValueError on unclosed/unmatched braces."""
    parts: list[tuple[str, str, int, int]] = []
    buf: list[str] = []
    buf_start = 0
    i, n = 0, len(message or "")
    while i < n:
        c = message[i]
        if c == "{" and i + 1 < n and message[i + 1] == "{":
            if not buf:
                buf_start = i
            buf.append("{")
            i += 2
            continue
        if c == "}" and i + 1 < n and message[i + 1] == "}":
            if not buf:
                buf_start = i
            buf.append("}")
            i += 2
            continue
        if c == "}":
            raise ValueError("unmatched '}' in log message; use '}}' for a "
                             "literal brace")
        if c == "{":
            if buf:
                parts.append(("text", "".join(buf), buf_start, i))
                buf = []
            j = i + 1
            depth = 1
            quote = ""
            while j < n and depth:
                ch = message[j]
                if quote:
                    if ch == "\\":
                        j += 2
                        continue
                    if ch == quote:
                        quote = ""
                elif ch in ('"', "'"):
                    quote = ch
                elif ch == "{":
                    depth += 1
                elif ch == "}":
                    depth -= 1
                    if depth == 0:
                        break
                j += 1
            if depth:
                raise ValueError("unclosed '{' in log message")
            raw = message[i + 1:j]
            expr = raw.strip()
            if not expr:
                raise ValueError("empty {...} placeholder in log message")
            leading = len(raw) - len(raw.lstrip())
            ep_start = i + 1 + leading
            parts.append(("expr", expr, ep_start, ep_start + len(expr)))
            i = j + 1
            continue
        if not buf:
            buf_start = i
        buf.append(c)
        i += 1
    if buf:
        parts.append(("text", "".join(buf), buf_start, n))
    return parts


def parse_log_template(message: str) -> list[tuple[str, str]]:
    """Split ``Pump {block("A").state} at {time}`` into parts.

    Returns ``[("text", "..."), ("expr", "...")]``.  ``{{`` and ``}}`` are
    literal braces.  Raises ValueError on an unclosed brace.
    """
    return [(kind, payload)
            for kind, payload, _start, _end
            in parse_log_template_spans(message)]


def _time_units(ctx: DebugContext) -> str:
    """The model's time unit (hours, days…), or "" when it has none."""
    rbd = getattr(getattr(ctx, "session", None), "rbd_file", None)
    if rbd is None:
        return ""
    try:
        from raptor.core.fileio.typed import system_config_from_row
        return str(system_config_from_row(
            rbd.sections["SYSTEM_DATA"].rows[0]).units or "").strip()
    except (ValueError, KeyError, IndexError, AttributeError, TypeError):
        return ""


def render_log_template(parts: list[tuple[str, Any]], ctx: DebugContext) -> str:
    """Render parsed parts; expr parts are CompiledExpression values.

    A bare ``{time}`` carries the model's time unit ("301.02 hours")."""
    out: list[str] = []
    units: str | None = None
    for kind, payload in parts:
        if kind == "text":
            out.append(str(payload))
        else:
            # One failing placeholder must not hide the others.
            try:
                text = display_value(evaluate_value(payload, ctx))
                if str(getattr(payload, "source", "")).strip() == "time":
                    if units is None:
                        units = _time_units(ctx)
                    if units:
                        text = f"{text} {units}"
                out.append(text)
            except Exception as exc:  # noqa: BLE001 - shown inline
                text = str(getattr(exc, "message", "") or exc)
                out.append(f"⚠ {text}")
    return "".join(out)
