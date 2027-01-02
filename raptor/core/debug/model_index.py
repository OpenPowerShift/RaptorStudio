"""Static, Qt-free index of a model for expression compilation and scope."""
from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass, field
from typing import Any

from raptor.core.fileio.typed import cell_truthy
from raptor.core.debug.refs import (
    ELEMENT_KINDS,
    ElementKind,
    ElementRef,
    did_you_mean,
)

_LINK_ATTRS = ("ColdPri", "AProb", "AutoTime", "ManTime", "CapPri",
               "nomFlow", "MaxFlow")


def _int(value: Any, default: int = 0) -> int:
    try:
        number = float(str(value).strip())
        if not (number == number and abs(number) != float("inf")):
            return default
        return int(number)
    except (TypeError, ValueError, OverflowError):
        return default


def _float(value: Any, default: float = 0.0) -> float:
    try:
        return float(str(value).strip())
    except (TypeError, ValueError):
        return default


def _str(value: Any) -> str:
    return str(value or "")


def _flag(value: Any) -> bool:
    return _str(value).strip().lower() in ("1", "true", "yes", "t")


def _row_kind(value: str) -> ElementKind | None:
    low = _str(value).strip().lower().replace("rbd", "")
    return {
        "block": ElementKind.BLOCK,
        "node": ElementKind.NODE,
        "event": ElementKind.EVENT,
        "hier": ElementKind.HIER,
        "hierarchy": ElementKind.HIER,
    }.get(low)


@dataclass(frozen=True)
class DebugScope:
    """Dock-wide stop scope. Saved with the debug document."""

    mode: str = "all"          # all | current | subtree | depth
    hierarchy_id: int | None = None
    hierarchy_path: str = ""
    hierarchy_name: str = ""
    depth: int = 1

    def to_dict(self) -> dict:
        if self.mode == "subtree" and self.hierarchy_id is not None:
            return {"mode": "subtree", "hier": {
                "kind": "hier", "id": int(self.hierarchy_id),
                "path": self.hierarchy_path, "name": self.hierarchy_name}}
        if self.mode == "depth":
            return {"mode": "depth", "depth": max(1, int(self.depth))}
        if self.mode == "current":
            return {"mode": "current"}
        return {"mode": "all"}

    @classmethod
    def from_dict(cls, raw: Any) -> DebugScope:
        if not isinstance(raw, dict):
            return cls()
        mode = str(raw.get("mode", "all") or "all")
        if mode == "subtree":
            h = raw.get("hier")
            if isinstance(h, dict):
                try:
                    return cls(mode="subtree", hierarchy_id=int(h["id"]),
                               hierarchy_path=_str(h.get("path")),
                               hierarchy_name=_str(h.get("name")))
                except (KeyError, TypeError, ValueError, OverflowError):
                    return cls(mode="all")
            return cls(mode="all")
        if mode == "depth":
            return cls(mode="depth", depth=max(1, _int(raw.get("depth"), 1)))
        if mode == "current":
            return cls(mode="current")
        return cls(mode="all")


@dataclass(frozen=True)
class LinkInfo:
    ref: ElementRef
    from_key: tuple[str, int]
    to_key: tuple[str, int]
    fingerprint: str
    group_ordinal: int
    group_size: int
    call_ordinal: int
    row_index: int
    file_id: int = 0
    parent_id: int = 0


@dataclass
class ModelIndex:
    """Everything the compiler, picker and scope filter need from a model."""

    rbd: Any
    elements: list[ElementRef] = field(default_factory=list)
    by_key: dict[tuple[str, int], ElementRef] = field(default_factory=dict)
    visible_keys: set[tuple[str, int]] = field(default_factory=set)
    refs_by_kind: dict[ElementKind, list[ElementRef]] = field(
        default_factory=dict)
    duplicate_labels: set[str] = field(default_factory=set)
    hiers: dict[int, dict[str, Any]] = field(default_factory=dict)
    element_hier: dict[tuple[str, int], int] = field(default_factory=dict)
    element_depth: dict[tuple[str, int], int] = field(default_factory=dict)
    node_types: dict[int, int] = field(default_factory=dict)
    links: dict[int, LinkInfo] = field(default_factory=dict)
    link_endpoints: dict[tuple[tuple[str, int], tuple[str, int]],
                         list[LinkInfo]] = field(default_factory=dict)
    resources: list[ElementRef] = field(default_factory=list)
    spare_pools: list[ElementRef] = field(default_factory=list)
    phases: list[ElementRef] = field(default_factory=list)
    phase_rows: list[dict[str, Any]] = field(default_factory=list)
    capacity_analysis: bool = False
    num_runs: int = 1
    run_length: float = 0.0
    termination_type: str = "TimeSim"
    units: str = "hours"

    # -- construction --------------------------------------------------
    @classmethod
    def from_rbd(cls, rbd: Any) -> ModelIndex:
        index = cls(rbd=rbd)
        index._build()
        return index

    def _add(self, ref: ElementRef, *, visible: bool = True) -> None:
        self.by_key[ref.key] = ref
        if visible:
            self.elements.append(ref)
            self.visible_keys.add(ref.key)
        self.refs_by_kind.setdefault(ref.kind, []).append(ref)

    def _build(self) -> None:  # noqa: C901, PLR0912, PLR0915 - one linear index pass
        sections = getattr(self.rbd, "sections", {}) if self.rbd else {}

        def rows(name: str) -> list[dict[str, str]]:
            sec = sections.get(name)
            return list(sec.rows) if sec is not None else []

        # System configuration.
        sys_rows = rows("SYSTEM_DATA")
        if sys_rows:
            row = sys_rows[0]
            self.capacity_analysis = _flag(row.get("capacityAnalysis"))
            self.num_runs = max(1, _int(row.get("NumRuns"), 1))
            self.run_length = _float(row.get("TermCondition"), 0.0)
            self.termination_type = _str(row.get("TerminationType"))
            self.units = _str(row.get("units")) or "units"

        # Hierarchies first: paths/depths depend on their parents.
        hier_raw: dict[int, dict[str, Any]] = {}
        for row in rows("HIERARCHY_DATA"):
            hid = _int(row.get("ID"), 0)
            if not hid:
                continue
            hier_raw[hid] = {
                "id": hid, "name": _str(row.get("hierarchyName")),
                "parent": _int(row.get("Parent"), 0),
                "in_id": _int(row.get("in"), 0),
                "out_id": _int(row.get("out"), 0),
            }
        for hid, info in hier_raw.items():
            chain: list[int] = []
            at = int(info["parent"])
            seen: set[int] = set()
            while at and at in hier_raw and at not in seen:
                seen.add(at)
                chain.append(at)
                at = int(hier_raw[at]["parent"])
            parent_parts = [hier_raw[x]["name"] for x in reversed(chain)]
            path = " / ".join([*parent_parts, info["name"]]) if info["name"] \
                else " / ".join(parent_parts)
            info["path"] = path
            info["depth"] = len(chain) + 1
            self.hiers[hid] = info
            self.element_hier[("hier", hid)] = int(info["parent"]) or 0
            self.element_depth[("hier", hid)] = int(info["depth"])
            self._add(ElementRef(ElementKind.HIER, hid, path,
                                 str(info["name"])))

        def parent_path(pid: int) -> str:
            info = self.hiers.get(pid)
            return _str(info["path"]) if info else ""

        def add_flat(section: str, kind: ElementKind, name_key: str,
                     parent_key: str) -> None:
            for row in rows(section):
                eid = _int(row.get("ID"), 0)
                if eid == 0 and kind is not ElementKind.NODE:
                    continue
                name = _str(row.get(name_key))
                pid = _int(row.get(parent_key), 0)
                where = parent_path(pid) if pid in self.hiers else ""
                path = f"{where} / {name}" if where else name
                ref = ElementRef(kind, eid, path, name)
                self._add(ref)
                self.element_hier[ref.key] = pid if pid in self.hiers else 0
                if pid in self.hiers:
                    self.element_depth[ref.key] = int(
                        self.hiers[pid]["depth"]) + 1
                else:
                    self.element_depth[ref.key] = 1

        add_flat("BLOCK_DATA", ElementKind.BLOCK, "blockName", "ParentId")
        add_flat("EVENT_DATA", ElementKind.EVENT, "eventName", "ParentId")

        # Nodes: all are indexed, regular type-2 nodes are user-visible.
        for row in rows("NODE_DATA"):
            eid = _int(row.get("ID"), 0)
            name = _str(row.get("Name"))
            pid = _int(row.get("parent"), 0)
            typ = _int(row.get("Type"), 0)
            self.node_types[eid] = typ
            where = parent_path(pid) if pid in self.hiers else ""
            path = f"{where} / {name}" if where else name
            ref = ElementRef(ElementKind.NODE, eid, path, name)
            self._add(ref, visible=(typ not in (4, 5)))
            self.element_hier[ref.key] = pid if pid in self.hiers else 0
            if pid in self.hiers:
                self.element_depth[ref.key] = int(
                    self.hiers[pid]["depth"]) + 1
            else:
                self.element_depth[ref.key] = 1

        # Links: engine ids are 1..N in file order.
        raw_links: list[dict[str, Any]] = []
        for row_index, row in enumerate(rows("LINK_DATA")):
            new_id = row_index + 1
            fk = _row_kind(_str(row.get("FromType")))
            tk = _row_kind(_str(row.get("ToType")))
            fid, tid = _int(row.get("FromID")), _int(row.get("ToID"))
            from_key = (fk.value, fid) if fk is not None else ("", fid)
            to_key = (tk.value, tid) if tk is not None else ("", tid)
            attrs = {a: _str(row.get(a)) for a in _LINK_ATTRS}
            payload = json.dumps(
                [fk.value if fk else "", fid, tk.value if tk else "", tid,
                 attrs], sort_keys=True, separators=(",", ":"))
            fp = hashlib.sha1(payload.encode("utf-8")).hexdigest()[:16]
            raw_links.append({
                "id": new_id, "from_key": from_key, "to_key": to_key,
                "fingerprint": fp, "row_index": row_index,
                "file_id": _int(row.get("ID"), 0),
                "parent_id": _int(row.get("pID"), 0),
            })
        # Endpoint-level parallel lists (call ordinal).
        endpoint_lists: dict[tuple, list[dict[str, Any]]] = {}
        for item in raw_links:
            endpoint_lists.setdefault(
                (item["from_key"], item["to_key"]), []).append(item)
        # Fingerprint groups (group ordinal / size).
        fp_groups: dict[tuple, list[dict[str, Any]]] = {}
        for item in raw_links:
            fp_groups.setdefault(
                (item["from_key"], item["to_key"], item["fingerprint"]),
                []).append(item)
        for endpoints, items in endpoint_lists.items():
            for call_ordinal, item in enumerate(items):
                group = fp_groups[(item["from_key"], item["to_key"],
                                   item["fingerprint"])]
                group_ordinal = next(
                    i for i, g in enumerate(group) if g["id"] == item["id"])
                from_ref = self.by_key.get(item["from_key"])
                to_ref = self.by_key.get(item["to_key"])
                ref = self._link_ref(
                    item, from_ref, to_ref, group_ordinal, len(group))
                link_info = LinkInfo(
                    ref=ref, from_key=item["from_key"],
                    to_key=item["to_key"], fingerprint=item["fingerprint"],
                    group_ordinal=group_ordinal, group_size=len(group),
                    call_ordinal=call_ordinal,
                    row_index=int(item["row_index"]),
                    file_id=int(item.get("file_id", 0) or 0),
                    parent_id=int(item.get("parent_id", 0) or 0))
                self.links[item["id"]] = link_info
                self.link_endpoints.setdefault(endpoints, []).append(link_info)
                self._add(ref, visible=True)
                fk, tk = item["from_key"], item["to_key"]
                depths = [self._key_depth(k) for k in (fk, tk)
                          if k in self.by_key]
                self.element_depth[ref.key] = max(depths) if depths else 1
                # A link is inside the hierarchy its endpoints are inside;
                # when endpoints differ, treat it as home-level unless both
                # agree (scope handles links via their endpoints directly).
                h1 = self.element_hier.get(fk, 0)
                h2 = self.element_hier.get(tk, 0)
                self.element_hier[ref.key] = h1 if h1 == h2 else 0

        # Resource pools, spare pools, phases.
        for row in rows("RESOURCE_DATA"):
            name = _str(row.get("PoolName"))
            if not name:
                continue
            ref = ElementRef(ElementKind.RESOURCE, len(self.resources) + 1,
                             name, name)
            self.resources.append(ref)
            self._add(ref, visible=False)
        for row in rows("SPARE_POOL_DATA"):
            name = _str(row.get("PoolName"))
            if not name:
                continue
            ref = ElementRef(ElementKind.SPARE_POOL, len(self.spare_pools) + 1,
                             name, name)
            self.spare_pools.append(ref)
            self._add(ref, visible=False)
        for i, row in enumerate(rows("PHASES")):
            name = _str(row.get("PhaseName")) or f"Phase {i + 1}"
            pid = _int(row.get("Num"), i + 1)
            ref = ElementRef(ElementKind.PHASE, pid, name, name)
            self.phases.append(ref)
            self.phase_rows.append({
                "index": i + 1, "id": pid, "name": name,
                "mission": cell_truthy(row.get("Mission"))})
            self._add(ref, visible=False)

        # Duplicate visible labels get a disambiguating id in the picker.
        counts: dict[str, int] = {}
        for ref in self.elements:
            counts[ref.label()] = counts.get(ref.label(), 0) + 1
        self.duplicate_labels = {
            label for label, n in counts.items() if n > 1}
        self.elements.sort(
            key=lambda r: (r.kind.value, r.label().casefold(), r.id))
        for kind in list(self.refs_by_kind):
            self.refs_by_kind[kind].sort(
                key=lambda r: (r.label().casefold(), r.id))

    def _link_ref(self, item: dict[str, Any],
                  from_ref: ElementRef | None, to_ref: ElementRef | None,
                  ordinal: int, group_size: int) -> ElementRef:
        ref = ElementRef(
            ElementKind.LINK, int(item["id"]), "", "",
            from_ref=from_ref, to_ref=to_ref, ordinal=ordinal,
            fingerprint=str(item["fingerprint"]), group_size=group_size)
        # path is not used by label() for links, but keep it readable.
        object.__setattr__(ref, "path", ref.label())
        return ref

    # -- lookup --------------------------------------------------------
    def _key_depth(self, key: tuple[str, int]) -> int:
        return int(self.element_depth.get(key, 1))

    def kind_refs(self, kind: ElementKind) -> list[ElementRef]:
        return list(self.refs_by_kind.get(kind, ()))

    def label_for(self, ref: ElementRef) -> str:
        """Picker label; duplicate paths carry their numeric id."""
        text = ref.label()
        return f"{text} [{ref.id}]" if text in self.duplicate_labels else text

    def resolve_name(self, kind: ElementKind, value: Any) -> ElementRef:  # noqa: C901
        """Resolve block("Name"), block("Path"), block(12) and siblings."""
        if isinstance(value, bool):
            raise ValueError(f"{kind.value} expects a name or id, not a boolean")
        if isinstance(value, int):
            ref = self.by_key.get((kind.value, int(value)))
            if ref is None or (kind in ELEMENT_KINDS
                               and ref.key not in self.visible_keys
                               and kind is ElementKind.NODE):
                raise ValueError(
                    f"{kind.value} {value} is not in this model")
            return ref
        if isinstance(value, float):
            if value.is_integer():
                return self.resolve_name(kind, int(value))
            raise ValueError(f"{kind.value} expects a name or integer id")
        text = _str(value).strip()
        if not text:
            raise ValueError(f"{kind.value} name cannot be empty")
        candidates = [r for r in self.kind_refs(kind)
                      if r.key in self.visible_keys or kind not in ELEMENT_KINDS]
        exact = [r for r in candidates
                 if r.label() == text or r.name == text]
        if not exact:
            folded = text.casefold()
            exact = [r for r in candidates
                     if r.label().casefold() == folded
                     or r.name.casefold() == folded]
        if len(exact) == 1:
            return exact[0]
        if len(exact) > 1:
            labels = {r.label() for r in exact}
            if len(labels) > 1:
                hints = ", ".join(f'"{r.label()}"' for r in exact[:3])
                advice = f"use a path such as {hints}"
            else:
                hints = ", ".join(f"{kind.value}({r.id})" for r in exact[:3])
                advice = f"use the id fallback {hints}"
            raise ValueError(
                f'"{text}" matches more than one {kind.value}; {advice}')
        near = did_you_mean(text, [r.label() for r in candidates]
                            + [r.name for r in candidates])
        raise ValueError(f'{kind.value} "{text}" is not in this model{near}')

    def resolve_link(self, from_ref: ElementRef, to_ref: ElementRef,
                     ordinal: int) -> ElementRef:
        if isinstance(ordinal, bool) or not isinstance(ordinal, int):
            raise ValueError("link ordinal must be an integer")
        if ordinal < 0:
            raise ValueError("link ordinal cannot be negative")
        key = (from_ref.key, to_ref.key)
        items = self.link_endpoints.get(key, [])
        if not items:
            raise ValueError(
                f"there is no link from {from_ref.label()} to "
                f"{to_ref.label()}")
        if ordinal >= len(items):
            count = len(items)
            noun = "link" if count == 1 else "links"
            raise ValueError(
                f"link ordinal {ordinal} is out of range for "
                f"{from_ref.label()} → {to_ref.label()} ({count} parallel "
                f"{noun}; ordinals start at 0)")
        return items[ordinal].ref

    @staticmethod
    def _identity_issue(saved: ElementRef, live: ElementRef) -> str:
        """Saved label/path identity must still describe the live element.

        A reused id (or renamed element) is a different element and must not
        silently receive an old breakpoint."""
        if saved.name and live.name and saved.name != live.name:
            return (f"element changed: {saved.label()} is now "
                    f"{live.label()}")
        if saved.path and live.path and saved.path != live.path:
            return (f"element changed: {saved.label()} is now "
                    f"{live.label()}")
        return ""

    def resolve_saved_ref(self, saved: ElementRef, *,
                          strict_identity: bool = False
                          ) -> tuple[ElementRef, str]:
        """Reattach one saved ref. Returns (live_ref, issue); issue empty ok.

        Normal load treats a matching id as the same element and refreshes
        its display metadata after a rename (issue #589). Import uses
        ``strict_identity=True`` so a colliding id/name from another model
        is invalid instead of silently retargeted."""
        if saved.kind is ElementKind.LINK:
            return self._resolve_saved_link(saved,
                                            strict_identity=strict_identity)
        if saved.kind in (ElementKind.RESOURCE, ElementKind.SPARE_POOL,
                          ElementKind.PHASE):
            # Named targets are synthetic/positional ids: resolve by name so
            # deleting an earlier pool does not invalidate the remaining one.
            if saved.name:
                matches = [r for r in self.kind_refs(saved.kind)
                           if r.name == saved.name]
                if len(matches) == 1:
                    return matches[0], ""
                return saved, f"missing {saved.kind.value}: {saved.name}"
        live = self.by_key.get(saved.key)
        if live is None:
            return saved, f"missing element: {saved.label()}"
        if strict_identity:
            identity = self._identity_issue(saved, live)
            if identity:
                return saved, identity
        return live, ""

    def _resolve_saved_link(self, saved: ElementRef, *,
                            strict_identity: bool = False
                            ) -> tuple[ElementRef, str]:
        if saved.from_ref is None or saved.to_ref is None:
            return saved, f"link reference is incomplete: {saved.label()}"
        from_live = self.by_key.get(saved.from_ref.key)
        to_live = self.by_key.get(saved.to_ref.key)
        if from_live is None or to_live is None:
            missing = saved.from_ref if from_live is None else saved.to_ref
            return saved, (f"missing link endpoint: "
                           f"{missing.label()} ({saved.label()})")
        if strict_identity:
            for endpoint_saved, endpoint_live in (
                    (saved.from_ref, from_live), (saved.to_ref, to_live)):
                issue = self._identity_issue(endpoint_saved, endpoint_live)
                if issue:
                    return saved, f"{issue} ({saved.label()})"
        items = self.link_endpoints.get((from_live.key, to_live.key), [])
        group = [li for li in items if li.fingerprint == saved.fingerprint]
        if not group:
            return saved, f"link changed or is gone: {saved.label()}"
        if saved.group_size and len(group) != saved.group_size:
            return saved, (
                f"parallel links changed for {saved.label()} "
                f"(was {saved.group_size}, now {len(group)})")
        if saved.ordinal < 0 or saved.ordinal >= len(group):
            return saved, f"link changed or is gone: {saved.label()}"
        live = group[saved.ordinal].ref
        return live, ""

    def link_info(self, ref: ElementRef) -> LinkInfo | None:
        return self.links.get(int(ref.id))

    # -- scope ---------------------------------------------------------
    def _normal_key_in_scope(self, key: tuple[str, int], scope: DebugScope,  # noqa: C901
                             current_hier_id: int | None) -> bool:
        mode = scope.mode
        if mode == "all" or not scope or not mode:
            return True
        if mode == "current":
            if current_hier_id is None:
                return False
            # The hierarchy itself counts as the current hierarchy focus.
            return key == (ElementKind.HIER.value, int(current_hier_id)) or \
                self.element_hier.get(key, 0) == int(current_hier_id)
        if mode == "subtree":
            hid = scope.hierarchy_id
            if hid is None:
                return False
            target = (ElementKind.HIER.value, int(hid))
            if key == target:
                return True
            at = int(self.element_hier.get(key, 0))
            seen: set[int] = set()
            while at and at not in seen:
                if at == int(hid):
                    return True
                seen.add(at)
                info = self.hiers.get(at)
                if info is None:
                    break
                at = int(info["parent"])
            return False
        if mode == "depth":
            return self._key_depth(key) <= max(1, int(scope.depth))
        return True

    def key_in_scope(self, key: tuple[str, int], scope: DebugScope | None,
                     current_hier_id: int | None = None) -> bool:
        if scope is None or scope.mode in ("", "all"):
            return True
        kind, ident = key
        if kind not in {k.value for k in ELEMENT_KINDS}:
            return True      # global/named targets are not level-scoped
        if kind == ElementKind.LINK.value:
            info = self.links.get(int(ident))
            if info is None:
                return False
            return (self._normal_key_in_scope(info.from_key, scope,
                                              current_hier_id)
                    and self._normal_key_in_scope(info.to_key, scope,
                                                  current_hier_id))
        return self._normal_key_in_scope(key, scope, current_hier_id)

    def refs_in_scope(self, refs: Any, scope: DebugScope | None,
                      current_hier_id: int | None = None) -> bool:
        element_refs = [r for r in refs if r.kind in ELEMENT_KINDS]
        if not element_refs:
            return True           # global-only conditions always run
        return all(self.key_in_scope(r.key, scope, current_hier_id)
                   for r in element_refs)

    def hierarchy_ref(self, hid: int | None) -> ElementRef | None:
        if hid is None:
            return None
        return self.by_key.get((ElementKind.HIER.value, int(hid)))
