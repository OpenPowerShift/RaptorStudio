"""Live-simulation and result overlays for the diagram canvas: state
colours during a run, weak-link / capacity / cost / spares bands, and the
live-state cache re-applied on level changes. A mixin of `DiagramView`."""
from __future__ import annotations
from raptor.api import money
from raptor.api.insight.axes import pct

from raptor.gui.ui.qtcompat import req
from raptor.gui import i18n
from raptor.gui.ui import settings as app_settings
from collections.abc import Callable
from typing import TYPE_CHECKING, Any
from raptor.gui.resources.design_tokens import (
    APPENDIX_D_STATE_COLOURS, COLOUR, ThemeManager,
)
from raptor.gui.ui.diagram_items import (
    _LinkItem,
)


if TYPE_CHECKING:
    from raptor.gui.ui.diagram import DiagramView


def _modsim_round(value: float) -> int:
    """Modsim `ROUND` for the positive flow values here: half away from
    zero (Python's `round` is half-to-even)."""
    return int(value + 0.5) if value >= 0 else -int(-value + 0.5)


def _flow_label(flow: int) -> str:
    """Port of `RBDNodeObj.ShowFlow`'s number formatting
   : 1-9999 plain, then K/M/G with the
    source's own rounding and thresholds. Used under capacity nodes
    during the live view."""
    if flow < 10000:
        return str(flow)
    if flow < 999500:
        return f"{_modsim_round(flow / 1000)}K"
    if flow < 9950000:
        return f"{_modsim_round(flow / 100000) / 10:.1f}M"
    if flow < 999500000:
        return f"{_modsim_round(flow / 1000000)}M"
    if flow < 9950000000:
        # The source's own branch labels this M, not G.
        return f"{_modsim_round(flow / 100000000) / 10:.1f}M"
    if flow < 100000000000:
        return f"{_modsim_round(flow / 1000000000)}G"
    return str(flow)


class LiveOverlayMixin:
    """Colours the canvas items from live engine state and run results."""

    #: True while `load_rbd` places items (owned by `DiagramView`).
    _loading: bool = False

    #: Live-view block colours: Raptor's own outerColor CASE
    #: Sourced from APPENDIX_D_STATE_COLOURS
    #: (single source of truth). The extra "Done flips to LimeGreen once
    #: runCompleted" rule is not applied here: live colouring is torn
    #: down when a batch ends, so the completed-run frame is never
    #: shown.
    _LIVE_STATE_COLOURS = {
        "Running": APPENDIX_D_STATE_COLOURS["running"],
        "Repairing": APPENDIX_D_STATE_COLOURS["repairing"],
        "Done": APPENDIX_D_STATE_COLOURS["done"],
        "Idle": APPENDIX_D_STATE_COLOURS["idle"],
        "Standby": APPENDIX_D_STATE_COLOURS["warm_standby"],
        "PM": APPENDIX_D_STATE_COLOURS["maintenance"],
        "PMhold": APPENDIX_D_STATE_COLOURS["pm_hold"],
        "RepHold": APPENDIX_D_STATE_COLOURS["hold"],
    }

    #: Raptor 7 "Component Functioning State Colors" -- a phased,
    #: running component shades among three greens by its stress
    #: (nominal=1, under-stress <1, over-stress >1). `ChangeRunningColor`
    #: Running below 1 is DarkGreen, at 1 LimeGreen, above 1
    #: MediumSpringGreen -- so under-stress is the DARK green and over-stress the BRIGHT one
    #: (captured from Raptor 7 on Phasing3 2026-10-11: Thermal at stress 1.5 bright, at 0.5 dark;
    #: these two used to be the other way round). Use the shared Appendix D
    #: state tokens so the canvas, FEV and charts agree on the stress greens.
    #: A Standby block follows its standby stress the same way: 0 Blue,
    #: below 1 SkyBlue, above 1 Turquoise.
    _STRESS_COLOURS = {
        "nominal": APPENDIX_D_STATE_COLOURS["running"],
        "under": APPENDIX_D_STATE_COLOURS["understressed"],
        "over": APPENDIX_D_STATE_COLOURS["overstressed"],
    }
    _STANDBY_STRESS_COLOURS = {
        "none": APPENDIX_D_STATE_COLOURS["warm_standby"],
        "under": "#87CEEB",
        "over": "#40E0D0",
    }

    #: Hover help for each live colour (manual Appendix D categories).
    _LIVE_STATE_HELP = {
        "Running": "Running — UP: functioning normally",
        "Repairing": "Repairing — DOWN: failed, repair in progress",
        "Done": "Done — DOWN: life exhausted, awaiting replacement",
        "Idle": "Idle — DOWN: constrained by an upstream dependency",
        "Standby": "Standby — UP: reserved (warm standby)",
        "PM": "PM — DOWN: scheduled preventive maintenance",
        "PMhold": "PM hold — DOWN: waiting to start PM",
        "RepHold": "Repair hold — DOWN: waiting for repair resources",
    }

    #: Node/Hierarchy live colours (Appendix D "Node Colors"/"Hierarchy
    #: Colors" -- both use `NodeStatus`, same enum, same six states,
    #: hierarchy status being a rollup of the same vocabulary). Exact
    #: `ChangeNodeState`/`ChangeStatus` CASE colours: Degraded is
    #: Yellow, not a port-specific amber (the DSI uses the same colour).
    _NODE_STATE_COLOURS = {
        "AllUp": APPENDIX_D_STATE_COLOURS["running"],          # j==n
        "Degraded": APPENDIX_D_STATE_COLOURS["degraded"],      # Yellow
        "NodeStandby": APPENDIX_D_STATE_COLOURS["warm_standby"],
        "NodeIdle": APPENDIX_D_STATE_COLOURS["idle"],
        "NodePM": APPENDIX_D_STATE_COLOURS["maintenance"],
        "Down": APPENDIX_D_STATE_COLOURS["repairing"],
    }
    _NODE_STATE_HELP = {
        "AllUp": "Good — UP: every inbound link functional (j = n)",
        "Degraded": "Degraded — UP: enough links up (k ≤ j < n)",
        "NodeStandby": "Standby — UP: enough links in standby to switch over",
        "NodeIdle": "Idle — DOWN: constrained by an upstream dependency",
        "NodePM": "PM — DOWN: below k due to upstream preventive maintenance",
        "Down": "Bad — DOWN: below k due to failed/cut upstream links",
    }

    #: Event live colours (Appendix D "Event Colors": Success/Armed/
    #: Failed) -- an event's own draw outcome, not a block-style up/down
    #: state, so it doesn't reuse the block/node palettes directly.
    _EVENT_STATE_COLOURS = {
        "Success": APPENDIX_D_STATE_COLOURS["running"],
        "Armed": "#6080A0",     # phased, not yet fired -- pending
        "Failure": APPENDIX_D_STATE_COLOURS["repairing"],
    }
    _EVENT_STATE_HELP = {
        "Success": "Success — fired: random draw ≤ the event's p-value",
        "Armed": "Armed — phased, not yet fired",
        "Failure": "Failed — fired: random draw > the event's p-value",
    }

    #: Link live colours -- Raptor's own ChangeLinkStatus colour CASE
    #: LinkUp=Black, LinkDown=Red, LinkIdle=
    #: Sienna (brown), LinkStandby=Blue, LinkPM=Orange, LinkDone=Red.
    #: Our canvas's own default/resting pen is `COLOUR["muted"]` (dark
    #: grey) -- that is what an up link resolves to here (theme token,
    #: not hardcoded black). LinkDone is not in this map: it falls
    #: through to the muted fallback.
    _LINK_STATE_COLOURS = {
        "LinkDown": APPENDIX_D_STATE_COLOURS["repairing"],
        "LinkIdle": APPENDIX_D_STATE_COLOURS["idle"],
        "LinkStandby": APPENDIX_D_STATE_COLOURS["warm_standby"],
        "LinkPM": APPENDIX_D_STATE_COLOURS["maintenance"],
        # `ChangeLinkStatus` paints LinkDone red, like LinkDown; without this entry a Done link fell
        # through to the resting colour.
        "LinkDone": APPENDIX_D_STATE_COLOURS["repairing"],
    }
    _LINK_STATE_HELP = {
        "LinkUp": "Up — functional (the normal, resting colour)",
        "LinkDown": "Down — failed or cut (red)",
        "LinkIdle": "Idle — constrained by an upstream dependency "
                    "(sienna/brown)",
        "LinkStandby": "Standby — reserved (blue)",
        "LinkPM": "PM — endpoint undergoing preventive maintenance "
                  "(orange)",
        "LinkDone": "Done — endpoint's life exhausted this trial (red)",
    }
    #: Hover help for a hierarchy's OUTPUT boundary link, whose colour
    #: follows the oval (see the boundary loop in `update_live_states`).
    #: The words must name the colour the line actually gets: an engine
    #: `LinkUp` tooltip on a sienna line was the tooltip/colour mismatch
    #: users saw. Degraded is up-like (`ChangeNodeState`'s delta ladder
    #: treats AllUp and Degraded the same), so it keeps the resting
    #: colour, not Idle's sienna.
    _BOUNDARY_LINK_HELP = {
        "AllUp": "Up — the hierarchy is fully up "
                 "(the normal, resting colour)",
        "Degraded": "Up — the hierarchy is degraded but its output path "
                    "is still up (the normal, resting colour)",
        "NodeStandby": "Standby — the hierarchy is on standby (blue)",
        "NodeIdle": "Idle — the hierarchy is down, constrained upstream "
                    "(sienna/brown)",
        "NodePM": "PM — the hierarchy is in preventive maintenance (orange)",
        "Down": "Down — the hierarchy has failed (red)",
    }

    def update_live_states(self: DiagramView, blocks, cap_data: tuple | None = None,  # type: ignore[misc]
                           model=None, phase: int | None = None,
                           progress: Callable[[str, int, int], None] | None = None) -> None:
        """Re-colour every block/node/link/event/hierarchy item from its
        live status during a simulation (the Simulation View animation).
        `blocks` accepts either a {block_id: block} mapping or an
        iterable of block objects (the stepped debugger passes a
        list).

        `model` (the engine's live SimulationModel): the canvas's own
        blocks/nodes/links/etc. are a separate parse of the same .rbd
        rows, so node/link/event/hierarchy colours must come from the
        engine model to animate during a run. When given,
        node/link/event/hier statuses (and the capacity-restricted node
        flags below) come from the engine model; without it the view's
        own objects are used.

        `phase` (the run's current phase number, 1-based): a phased running block's stress shade is
        read from its own value for that phase, as Raptor 7's `ChangeRunningColor(phaseValue[
        phaseNumber])` does; without it the engine's last computed stress is used, which only
        catches up when the block's own process next recomputes it.

        `cap_data` (when capacity analysis is enabled): (node_flow,
        node_capacity) -- paints the live FLOW under the Start marker and
        the capacity-restricted nodes, Raptor 7 `ShowFlow` style (see its
        own number formatting). `None` clears the readouts.

        `progress(stage, done, total)`, when given, is called in slices while
        the items are painted. Failure Effects View passes it on entry so a
        very large level keeps repainting its progress window instead of
        looking frozen while every block's new colour is applied."""
        if not isinstance(blocks, dict):
            blocks = {b.id: b for b in blocks}

        total = (len(self._block_items) + len(self._node_items)
                 + len(self._hier_items) + len(self._event_items)
                 + len(getattr(self, "_links", ())))
        done = 0
        every = max(64, total // 80)

        def tick(count: int = 1) -> None:
            nonlocal done
            done += count
            if progress is not None and (done % every == 0 or done >= total):
                progress("Colouring the diagram", min(done, total), total)

        def _key(v):
            return v.value if hasattr(v, "value") else str(v)

        nodes_src: Any
        hiers_src: Any
        events_src: Any
        links_src: Any
        if model is None:
            nodes_src = self.nodes
            hiers_src = self.hiers
            events_src = getattr(self, "events", None) or {}
            links_src = self.links
        elif isinstance(model, dict):
            # Plain per-status maps (background-run worker -> main
            # thread: only plain data crosses the thread boundary).
            nodes_src = model.get("nodes") or {}
            hiers_src = model.get("hiers") or {}
            events_src = model.get("events") or {}
            links_src = model.get("links") or {}
        else:
            nodes_src = model.nodes_by_id
            hiers_src = model.hiers_by_id
            events_src = model.events_by_id
            links_src = model.links_by_id

        for bid, item in self._block_items.items():
            block = blocks.get(bid)
            if block is None:
                continue
            status = getattr(block, "op_status", None)
            key = req(status).value if hasattr(status, "value") else str(status)
            colour = self._LIVE_STATE_COLOURS.get(key, COLOUR["surface"])
            help_txt = self._LIVE_STATE_HELP.get(key, key)
            name = getattr(block, "name", "") or f"Block {bid}"
            # Raptor 7: a phased component that is functioning
            # (Running) shows one of three green shades for its stress
            # (nominal/under/over) -- "stress values only affect those
            # components that are running". Non-phased blocks (and
            # phased-but-not-Running ones) keep the plain state colour.
            stress_marker = None
            if key == "Running" and getattr(block, "uses_phasing", False):
                runtime = getattr(block, "run_state", None)
                stress = runtime.phase_stress if runtime is not None else 1.0
                values = getattr(block, "phase_value", None)
                if phase is not None and values and 1 <= phase <= len(values):
                    stress = values[phase - 1]
                if stress < 1.0:
                    colour = self._STRESS_COLOURS["under"]
                    help_txt = f"Running — under-stress (stress={stress:.3g})"
                    stress_marker = "under"
                elif stress > 1.0:
                    colour = self._STRESS_COLOURS["over"]
                    help_txt = f"Running — over-stress (stress={stress:.3g})"
                    stress_marker = "over"
                else:
                    colour = self._STRESS_COLOURS["nominal"]
                    help_txt = f"Running — nominal (stress={stress:.3g})"
            if key == "Standby":
                sb = getattr(block, "sb_stress", 0.0) or 0.0
                if sb > 1.0:
                    colour = self._STANDBY_STRESS_COLOURS["over"]
                    help_txt = f"Standby — UP: reserved (standby stress {sb:.3g}, over 1)"
                    stress_marker = "over"
                elif 0.0 < sb < 1.0:
                    colour = self._STANDBY_STRESS_COLOURS["under"]
                    help_txt = f"Standby — UP: reserved (standby stress {sb:.3g}, under 1)"
                    stress_marker = "under"
            item.set_live_fill(
                colour,
                f"{name} — {help_txt}")
            item.set_stress_marker(stress_marker)
            active = getattr(block, "active_status", None)
            active_key = req(active).value if hasattr(active, "value") else active
            item.set_link_cut(
                "linked" if active_key == "Linked" else
                "cut" if active_key == "Cut" else None)
            runtime = getattr(block, "run_state", None)
            item.set_fev_hatch(bool(getattr(runtime, "fev_induced_by_dependency", False)))
            tick()

        for nid, nitem in self._node_items.items():
            node = nodes_src.get(nid)
            if node is None:
                continue
            status = getattr(node, "status", None)
            key = _key(status)
            colour = self._NODE_STATE_COLOURS.get(key, COLOUR["surface"])
            help_txt = self._NODE_STATE_HELP.get(key, key)
            name = getattr(node, "node_name", "") or f"Node {nid}"
            nitem.set_live_fill(colour, f"{name} — {help_txt}")
            nitem.set_live_capacity_text(None)
            tick()

        for hid, hitem in self._hier_items.items():
            hier = hiers_src.get(hid)
            if hier is None:
                continue
            status = getattr(hier, "status", None)
            key = _key(status)
            colour = self._NODE_STATE_COLOURS.get(key, COLOUR["surface"])
            help_txt = self._NODE_STATE_HELP.get(key, key)
            name = getattr(hier, "name", "") or f"Hierarchy {hid}"
            hitem.set_live_fill(colour, f"{name} — {help_txt}")
            # The DSI triangles are live too. Raptor's ChangeDSIStatus
            # colours them from the descendant counters (dsiState), with
            # White/Black overriding when the out node is Linked/Cut
            out_node = nodes_src.get(getattr(hier, "out_id", 0)) \
                if hasattr(nodes_src, "get") else None
            active = getattr(out_node, "active_status", None)
            active_key = req(active).value if hasattr(active, "value") else active
            dsi_key = _key(getattr(hier, "dsi_state", status))
            info = {"state": dsi_key,
                    "nodes": 0,
                    "down": getattr(hier, "num_currently_failed", 0),
                    "degraded": getattr(hier, "dsi_yellows", 0)}
            hitem.set_dsi(info, COLOUR)
            hitem.set_link_cut(
                "linked" if active_key == "Linked" else
                "cut" if active_key == "Cut" else None)
            tick()

        for event_item in self._event_items.values():
            event = events_src.get(event_item._event_id)
            if event is None:
                continue
            status = getattr(event, "op_status", None)
            key = _key(status)
            colour = self._EVENT_STATE_COLOURS.get(key, COLOUR["surface"])
            help_txt = self._EVENT_STATE_HELP.get(key, key)
            name = getattr(event, "name", "") or f"Event {event_item._event_id}"
            event_item.set_live_fill(colour, f"{name} — {help_txt}")
            active = getattr(event, "active_status", None)
            active_key = req(active).value if hasattr(active, "value") else active
            event_item.set_link_cut(
                "linked" if active_key == "Linked" else
                "cut" if active_key == "Cut" else None)
            tick()

        # Links have no per-id item map (unlike blocks/nodes/hiers/
        # events) -- `retheme()` finds them the same way, by scanning
        # scene items, so this matches that already-accepted pattern
        # rather than adding a new persistent map for one element type.
        if isinstance(links_src, dict):
            links_by_num = dict(links_src)
        else:
            links_by_num = {source_link.object_num: source_link for source_link in links_src}
        if model is not None:
            links_by_num = self._engine_links_by_file_id(links_by_num)
        if links_by_num:
            for sitem in self._scene.items():
                if not isinstance(sitem, _LinkItem):
                    continue
                link = links_by_num.get(sitem._link_num)
                if link is None:
                    continue
                status = getattr(link, "status", None)
                key = _key(status)
                if key == "LinkUp":
                    # Raptor paints up links black -- the link's normal
                    # resting look, not a state colour (Raptor 7
                    # ChangeLinkStatus's own colour CASE). Our canvas's
                    # default/resting pen colour is the same token.
                    colour = COLOUR["muted"]
                else:
                    colour = self._LINK_STATE_COLOURS.get(
                        key, COLOUR["muted"])
                help_txt = self._LINK_STATE_HELP.get(key, key)
                sitem.set_live_fill(colour, help_txt)
                tick()

        # BOUNDARY-LINE COLOURING: the hierarchy's OUTPUT boundary
        # links have no ReconfigureNode driver in the engine (after
        # RunEFPA's fix-up no block's EFPAnode is a hierarchy's In node),
        # so colour them here at paint time, mirroring the oval: Down ->
        # LinkDown red, NodeIdle -> LinkIdle sienna, PM -> PM orange,
        # Standby -> Standby blue, AllUp/Degraded -> Up (the resting
        # muted). Degraded is UP-like in `ChangeNodeState` (the delta
        # ladder treats AllUp and Degraded alike), so it must NOT take
        # Idle's sienna: doing that painted a brown line whose engine
        # state -- and tooltip -- was Up. Engine link.status is untouched
        # -- display-only. Runs after the engine-status link loop above
        # so this wins for boundary links. Keyed by the `_key()` string
        # form (NodeStatus.value).
        boundary_map = {"Down": APPENDIX_D_STATE_COLOURS["repairing"],
                        "NodeIdle": APPENDIX_D_STATE_COLOURS["idle"],
                        "NodePM": APPENDIX_D_STATE_COLOURS["maintenance"],
                        "NodeStandby": APPENDIX_D_STATE_COLOURS["warm_standby"],
                        "AllUp": COLOUR["muted"],
                        "Degraded": COLOUR["muted"]}
        # Only the ovals ON SCREEN this level have boundary links in the
        # scene; scanning every hierarchy in the model (217 on the BESS
        # model) made each frame rescan 217 x 5,184 LINK_DATA rows.
        boundary_links = self._hier_boundary_links()
        link_items: dict[int, list[_LinkItem]] = {}
        for sitem in self._scene.items():
            if isinstance(sitem, _LinkItem) and sitem._link_num is not None:
                link_items.setdefault(sitem._link_num, []).append(sitem)
        for hid in self._hier_items:
            hier = hiers_src.get(hid)
            if hier is None:
                continue
            s_key = _key(getattr(hier, "status", None))
            colour = boundary_map.get(s_key, COLOUR["muted"])
            help_txt = self._BOUNDARY_LINK_HELP.get(s_key)
            name = getattr(hier, "name", "") or f"Hierarchy {hid}"
            for num in boundary_links.get(hid, ()):
                link = links_by_num.get(num)
                if link is None:
                    continue
                # Only override links the engine considers Up -- a
                # Down/Idle/PM engine status already paints via the
                # link loop above and wins.
                engine_key = _key(getattr(link, "status", None))
                if engine_key not in (None, "LinkUp"):
                    continue
                for link_item in link_items.get(num, ()):
                    link_item.set_live_fill(
                        colour,
                        f"{name} output — {help_txt}" if help_txt else None)

        # Live FLOW readout on the nodes (Raptor 7's `ShowFlow` /
        # `AnalyzeSystem`): the Start marker gets "Flow=26880"
        # capacity-restricted type-2 nodes get
        # the flow formatted as 1-9999 / 10K / 1.2M / 3G
        # The Out marker and ordinary nodes
        # get nothing. Raptor 7 shows FLOW only -- capacity is a
        # results-view figure, not a live label.
        if cap_data is not None:
            flow_by_id, _cap_by_id = cap_data
            for nid, nitem in self._node_items.items():
                node = nodes_src.get(nid)
                f = flow_by_id.get(nid)
                if node is None or f is None:
                    nitem.set_live_capacity_text(None)
                    continue
                node_type = getattr(node, "type_node", 0)
                if node_type == 1:
                    nitem.set_live_capacity_text(f"Flow={f}")
                elif node_type == 2 and getattr(node, "cap_node", False):
                    nitem.set_live_capacity_text(_flow_label(f))
                else:
                    nitem.set_live_capacity_text(None)

        # Link paint reads its endpoints' Linked/Cut markers (the Cut X).
        for link_item in self._links:
            link_item.update()
        if progress is not None:
            progress("Colouring the diagram", total, total)

        # Live-state retention: cache the live sources so a level change
        # (enter/go_up/go_home -- which rebuilds the scene with freshly
        # built, default-coloured items) can re-apply the run's current
        # colours to the new level's items without waiting for the next
        # engine event.
        self._live_state_cache = (blocks if isinstance(blocks, dict)
                                  else {b.id: b for b in blocks},
                                  cap_data, model, phase)
        self._sync_state_legend()

    # -- state colour legend (along the bottom of the viewport) ------------
    def state_legend_enabled(self: DiagramView) -> bool:  # type: ignore[misc]
        """View > State colour legend (a view setting, default on)."""
        return bool(app_settings.get_bool("appearance/state_legend", True))

    def set_state_legend_enabled(self: DiagramView, on: bool) -> None:  # type: ignore[misc]
        app_settings.set_value("appearance/state_legend", bool(on))
        self._sync_state_legend()

    def state_legend_shown(self: DiagramView) -> bool:  # type: ignore[misc]
        legend = getattr(self, "_state_legend", None)
        return legend is not None and not legend.isHidden()

    def _sync_state_legend(self: DiagramView) -> None:  # type: ignore[misc]
        """Show the legend while a Debug session or animated run is
        colouring blocks (the live-state cache exists) or Failure Effects
        View is open (it colours blocks with the same states), unless the
        user turned it off."""
        want = ((getattr(self, "_live_state_cache", None) is not None
                 or getattr(self, "_fev_view_open", False))
                and self.state_legend_enabled())
        legend = getattr(self, "_state_legend", None)
        if want and legend is None:
            from raptor.gui.ui.state_legend import StateLegend
            legend = self._state_legend = StateLegend(self)
        if legend is None:
            return
        if want:
            height = 0 if legend.isHidden() else legend.height()
            legend.refresh()
            if not legend.entries:       # nothing is coloured yet
                legend.hide()
                return
            legend.show()
            legend.raise_()
            if legend.height() > height:     # it has appeared, or wrapped
                self.make_room_for_legend()
        else:
            legend.hide()

    def live_link_tip(self: DiagramView, item: _LinkItem) -> str | None:  # type: ignore[misc]
        """What a link that is not up says under the pointer: its two ends,
        its state and, in Failure Effects View, the failures behind it. Worked
        out when asked, as a large level has thousands of links. None for a
        link that is up, and outside the live view."""
        cache = getattr(self, "_live_state_cache", None)
        if cache is None or item._link_num is None:
            return None
        model = cache[2]
        if model is None:
            links = {link.object_num: link for link in self.links}
            hiers: Any = self.hiers
        elif isinstance(model, dict):
            links = self._engine_links_by_file_id(dict(model.get("links") or {}))
            hiers = model.get("hiers") or {}
        else:
            links = self._engine_links_by_file_id(dict(model.links_by_id))
            hiers = model.hiers_by_id
        link = links.get(item._link_num)
        status = getattr(link, "status", None)
        key = str(getattr(status, "value", status))
        if key == "LinkUp" or key not in self._LINK_STATE_HELP:
            return None
        say = i18n.translate_source
        lines = [" → ".join(map(self._name_of_item, (item._from, item._to)))
                 + " — " + say(self._LINK_STATE_HELP[key])]
        source = hiers.get(getattr(item._from, "_hier_id", None))
        state = getattr(source, "status", None)
        if key == "LinkDown" and getattr(state, "value", state) in (
                "AllUp", "Degraded"):
            lines.append(say("The hierarchy itself is up. The path through it "
                             "is down."))
        if getattr(self, "_fev_view_open", False) \
                and hasattr(model, "links_by_id"):
            from raptor.core.engine.fev_causes import FevCauses
            from raptor.gui.ui.fev_inspector import because
            number = next(n for n, each in model.links_by_id.items()
                          if each is link)
            reason = because([(self._engine_name(model, *cause), cause)
                              for cause in FevCauses(model).of_link(number)])
            if reason:
                lines.append(say(reason))
        return "\n".join(lines)

    @staticmethod
    def _engine_name(model: Any, kind: str, oid: int) -> str:
        element = {"block": model.blocks_by_id, "event": model.events_by_id,
                   "node": model.nodes_by_id}[kind][oid]
        return str(getattr(element, "node_name", "") or element.name)

    def _name_of_item(self: DiagramView, item: Any) -> str:  # type: ignore[misc]
        elements: dict[int, Any]
        for attr, word, elements in (
                ("_block_id", "Block", self.blocks),
                ("_node_id", "Node", self.nodes),
                ("_event_id", "Event", self.events),
                ("_hier_id", "Hierarchy", self.hiers)):
            oid = getattr(item, attr, None)
            if oid is not None:
                element = elements.get(oid)
                return str(getattr(element, "node_name", "")
                           or getattr(element, "name", "") or f"{word} {oid}")
        return ""

    def _engine_links_by_file_id(self: DiagramView, by_engine_num: dict  # type: ignore[misc]
                                 ) -> dict:
        """Re-key the engine's links by their FILE id. The engine numbers
        links 1..N in file order, as Raptor 7 does on load
        (`core.engine.load`); the canvas knows each link by the id in the
        file. A model whose link ids are not 1..N (ids come from one pool
        shared with blocks and nodes, so HospitalPower's start at 18)
        painted engine link 18 -- the one into ATS_A -- on the canvas link
        with file id 18, Start -> Supply_Split."""
        rbd = getattr(self, "_rbd_ref", None)
        sec = rbd.sections.get("LINK_DATA") if rbd is not None else None
        if sec is None:
            return by_engine_num
        file_ids = getattr(self, "_link_file_ids_cache", None)
        if file_ids is None:
            file_ids = []
            for row in sec.rows:
                try:
                    file_ids.append(int(float(row.get("ID", "0"))))
                except ValueError:
                    file_ids.append(0)
            self._link_file_ids_cache = file_ids
        # The overwhelmingly common case: the file's ids ARE 1..N, so
        # the engine's own numbering already is the file numbering.
        if len(file_ids) == len(by_engine_num) and all(
                fid == n for n, fid in enumerate(file_ids, start=1)):
            return by_engine_num
        return {file_ids[n - 1]: link for n, link in by_engine_num.items()
                if 1 <= n <= len(file_ids)}

    def _invalidate_live_caches(self: DiagramView) -> None:  # type: ignore[misc]
        """A model edit can add, remove or re-endpoint a link; the
        boundary map belongs to the previous rows. `model_changed` fires
        only for real (non-layout) edits, so this stays cheap."""
        self._hier_boundary_cache = None
        self._link_file_ids_cache = None

    def _hier_boundary_links(self: DiagramView) -> dict[int, tuple[int, ...]]:  # type: ignore[misc]
        """`{hierarchy id: LINK_DATA ids leaving it}` -- built once per
        model, not once per hierarchy per frame. This is the data behind
        Raptor 7's boundary-link colouring (the links that follow the
        oval's colour). The link INTO a hierarchy does not: Raptor 7
        keeps it in its own state (black while its source is up) when the
        hierarchy goes red, checked against its Failure Effects View on
        `FevPhasing3` (a failed `650path` is red, the link into it stays
        black, the link out turns red). Engine status untouched;
        display-only. Invalidated by `DiagramView._invalidate_live_caches`
        on a model edit / new load."""
        cached = getattr(self, "_hier_boundary_cache", None)
        if cached is not None:
            return cached
        out: dict[int, list[int]] = {}
        rbd = getattr(self, "_rbd_ref", None)
        sec = rbd.sections.get("LINK_DATA") if rbd else None
        for row in (sec.rows if sec else []):
            if row.get("FromType") != "Hier":
                continue
            try:
                hid = int(float(row.get("FromID", 0) or 0))
                lid = int(float(row.get("ID", "")))
            except (TypeError, ValueError):
                continue
            out.setdefault(hid, []).append(lid)
        frozen = {hid: tuple(nums) for hid, nums in out.items()}
        self._hier_boundary_cache = frozen
        return frozen

    def _hier_boundary_link_nums(self: DiagramView, hier_id: int) -> list[int]:  # type: ignore[misc]
        """LINK_DATA ids of one hierarchy's OUTPUT boundary links (kept
        for callers/tests; the live loop uses `_hier_boundary_links` so
        it never rescans the rows)."""
        return list(self._hier_boundary_links().get(hier_id, ()))

    def _reapply_live_states(self: DiagramView) -> None:  # type: ignore[misc]
        """Re-paint the current level from the cached live state (set by
        `update_live_states` during an active run). Called by
        `_set_level` after a scene rebuild mid-simulation; a no-op when
        no live run is in progress (cache absent)."""
        cached = getattr(self, "_live_state_cache", None)
        if not cached:
            return
        self.update_live_states(cached[0], cap_data=cached[1],
                                model=cached[2], phase=cached[3])

    def clear_live_states(self: DiagramView, keep_result_visuals: bool = True):  # type: ignore[misc]
        """Restore the themed (non-simulation) appearance after the live
        run view ends -- e.g. leaving the Simulate ribbon tab.

        `keep_result_visuals` (default True): the last run's weak-link
        bands are a result view, not animation -- they must survive
        ribbon switches and level traversal while the model is
        unchanged. Only an explicit weak-colour toggle-off or a new
        model load passes False to forget them."""
        if not keep_result_visuals:
            self._last_result_visuals = None
        # The live-state cache belongs to the running animation -- a
        # finished/stopped run must not re-paint fresh items with its
        # stale end-state on the next level traversal.
        self._live_state_cache = None
        self._sync_state_legend()

        def _painted() -> bool:
            """True when any item on this level carries a live colour."""
            for items in (self._block_items, self._node_items,
                          self._event_items, self._hier_items):
                for it in items.values():
                    if (getattr(it, "_live_colour", None) is not None
                            or getattr(it, "_live_active", False)):
                        return True
            return any(getattr(li, "_live_colour", None) is not None
                       or getattr(li, "_live_active", False)
                       for li in self._links)

        def _restore():
            # Every model edit calls this (an edit discards a stepped
            # session and its colours). Re-theming every item when none of
            # them is painted cost a quarter of a second per edit on a
            # 1,000-block level, for no visible change.
            if _painted():
                self.retheme()
            # Result-overlay badges ($/!/capacity gauge) are separate,
            # explicit item-level state (not touched by `retheme()`) --
            # clear them first so a turned-off overlay doesn't leave
            # stale badges behind; if `vis` below re-applies an
            # overlay, that call's own per-item loop re-sets them
            # fresh right after, overwriting this clear correctly.
            for item in self._block_items.values():
                item.set_result_badge(None, None)
                item.set_result_ring(False)
                item.set_anal_label(None)
            for node_item in self._node_items.values():
                node_item.set_capacity_badge(None, None)
                node_item.set_live_capacity_text(None)
                node_item.set_anal_label(None)
                if hasattr(node_item, "_inner_label"):
                    node_item._inner_label.setToolTip(node_item._inner_tip())
            for event_item in self._event_items.values():
                event_item.set_anal_label(None)
            for hier_item in self._hier_items.values():
                hier_item.set_anal_label(None)
            self._reapply_result_visuals()
        self._loading = True
        try:
            _restore()
        finally:
            self._loading = False
        for item in self._block_items.values():
            item.set_link_cut(None)
            item.set_stress_marker(None)
            item.set_fev_hatch(False)
        for event_item in self._event_items.values():
            event_item.set_link_cut(None)
        for hier_item in self._hier_items.values():
            hier_item.set_link_cut(None)
        for link_item in self._links:
            link_item.update()

    def clear_result_overlays(self: DiagramView) -> None:  # type: ignore[misc]
        """Remove EVERY result overlay, atomically.

        The ribbon has one overlay slot, but the canvas used to carry
        independent item state: switching Capacity -> Cost left capacity
        gauges and node colours behind, and a silently-unchecked action
        could never clear them. Clear badges, gauges, live text and live
        fills, then restore each item's base tooltip and themed look.
        """
        self._last_result_visuals = None
        self._weak_colors_on = False
        self._layer_fractions: dict[Any, float] = {}
        for link in self._links:
            link.set_flow_width(None)
        for item in self._block_items.values():
            item.set_result_ring(False)
            item.set_result_badge(None, None)
            item.set_anal_label(None)
            if hasattr(item, "_live_colour"):
                item._live_colour = None
            item.setToolTip((getattr(item, "_dep_badge", None) or {}).get(
                "tooltip", ""))
        for node_item in self._node_items.values():
            node_item.set_capacity_badge(None, None)
            node_item.set_live_capacity_text(None)
            node_item.set_anal_label(None)
            if hasattr(node_item, "_inner_label"):
                node_item._inner_label.setToolTip(node_item._inner_tip())
            if hasattr(node_item, "_live_colour"):
                node_item._live_colour = None
            node_item.setToolTip((getattr(node_item, "_dep_badge", None) or {}).get(
                "tooltip", ""))
        for event_item in self._event_items.values():
            event_item.set_anal_label(None)
            if hasattr(event_item, "_live_colour"):
                event_item._live_colour = None
        for hier_item in self._hier_items.values():
            hier_item.set_anal_label(None)
            hier_item.set_scent(None)
            if hasattr(hier_item, "_live_colour"):
                hier_item._live_colour = None
        self.retheme()
        if getattr(self, "_focus_mode", False):
            self.set_focus_mode(True)          # back to the selection alone
        self.update()

    def _reapply_result_visuals(self: DiagramView) -> None:  # type: ignore[misc]
        """Re-apply the last run's result overlays to the items on the
        canvas now.

        One dispatch for every path that wipes or replaces the scene
        items while the model is unchanged. `retheme()` resets each
        item to its themed look, so every one of these has to put the
        overlays back or the results silently disappear:
        `_set_level` (traversal), `clear_live_states` (leaving the
        Simulate tab) and `_retheme_current` (a light/dark flip -- which
        used to lose them outright, and was the one path with no
        re-apply at all)."""
        vis = getattr(self, "_last_result_visuals", None)
        if vis:
            if vis["kind"] == "weak":
                self.apply_weak_colors(
                    vis["metric"], vis["gy"], vis["yr"],
                    metric_name=vis["metric_name"],
                    node_metric=vis.get("node_metric"),
                    event_metric=vis.get("event_metric"),
                    hier_metric=vis.get("hier_metric"),
                    digits=vis.get("digits", 3))
            elif vis["kind"] == "capacity":
                self.apply_capacity_colors(vis["usage"], vis["capability"])
            elif vis["kind"] == "cost":
                self.apply_cost_colors(vis["cost"],
                                       spread=vis.get("spread", False))
            elif vis["kind"] == "spares":
                self.apply_spares_colors(vis["exhausted_frac"],
                                         vis["sparing_cost"])
            elif vis["kind"] == "share":
                self.apply_share_layer(vis["layer"], vis.get("flow"),
                                       vis.get("generated"))
            elif vis["kind"] == "advisor":
                self.apply_advisor_layer(vis["layer"])
            elif vis["kind"] == "importance":
                # Missing branch: entering a hierarchy rebuilt the items and
                # repainted only the four kinds above, so the importance
                # markers vanished on entry; coming back out re-applied
                # nothing because this kind matched no case either.
                self.apply_importance_colors(
                    vis["values"],
                    measure=vis.get("measure", "Birnbaum"),
                    metric_name=vis.get("metric_name", "Availability"))
        last_hier_dsi = getattr(self, "_last_hier_dsi", None)
        if last_hier_dsi:
            self.apply_hier_dsi(last_hier_dsi)

    #: Last result visuals: weak-link bands and hierarchy DSI dots
    #: survive traversing in/out of levels as long as the model is
    #: unchanged -- level rebuilds re-apply them from here.
    _last_result_visuals = None
    #: Live run state cache (blocks, cap_data, model) -- see
    #: `update_live_states`'s tail and `_reapply_live_states`.
    _live_state_cache: tuple | None = None
    _state_legend: Any = None
    _hier_boundary_cache: dict[int, tuple[int, ...]] | None = None
    _link_file_ids_cache: list[int] | None = None

    def apply_weak_colors(self: DiagramView, metric: dict[int, float],  # type: ignore[misc]
                          gy: float, yr: float,
                          metric_name: str = "Availability", *,
                          node_metric: dict[int, float] | None = None,
                          event_metric: dict[int, float] | None = None,
                          hier_metric: dict[int, float] | None = None,
                          digits: int = 3):
        """Weak Link View colouring and value labels for every element.

        Raptor 7 colours blocks, nodes, events and hierarchy ovals and
        writes the selected metric under each (`ShowAnalColor`,
        `BlockAoText`/`NodeAoText`/`EventAoText`). Green >= GY, yellow
        in [YR, GY), red < YR. `digits` is the user's display precision
        (default 3, as Raptor 7's `REALTOSigFigSTR(..., 3)`).
        """
        c = ThemeManager.instance().colour
        node_metric = node_metric or {}
        event_metric = event_metric or {}
        hier_metric = hier_metric or {}
        digits = max(0, min(6, int(digits)))
        fmt = (lambda v: f"{v:.{digits}f}")
        self._last_result_visuals = {
            "kind": "weak", "metric": dict(metric),
            "node_metric": dict(node_metric),
            "event_metric": dict(event_metric),
            "hier_metric": dict(hier_metric),
            "gy": gy, "yr": yr, "metric_name": metric_name,
            "digits": digits}

        def band(v: float) -> tuple[str, str]:
            if v >= gy:
                return c["result_green"], "Green"
            if v >= yr:
                return c["result_yellow"], "Yellow"
            return c["result_red"], "Red"

        def apply(item: Any, values: dict[int, float], oid: int,
                  name: str) -> None:
            v = values.get(oid)
            if v is None:
                item.set_anal_label(None)
                if hasattr(item, "_inner_label"):
                    item._inner_label.setToolTip(item._inner_tip())
                return
            colour, label = band(v)
            item.set_live_fill(
                colour,
                f"Weak link — {name}: {metric_name} {v:.6g} → {label}\n"
                f"(bands: Green ≥ {gy:.6g}, Yellow ≥ {yr:.6g}, "
                f"Red < {yr:.6g})")
            shown = fmt(v)
            item.set_anal_label(
                shown,
                f"{metric_name} {shown} → {label} band\n"
                f"(Green ≥ {gy:.{digits}f}, Yellow ≥ {yr:.{digits}f}, "
                f"Red < {yr:.{digits}f})")
            if hasattr(item, "_inner_label"):
                # Hovering the S/E or k/n badge explains the analysis
                # value as well, since the badge sits inside the node.
                item._inner_label.setToolTip(
                    f"{name} — {metric_name} {shown} → {label} band")

        item: Any
        for bid, item in self._block_items.items():
            block = self.blocks.get(bid)
            apply(item, metric, bid,
                  getattr(block, "name", "") or f"Block {bid}")
        for nid, item in self._node_items.items():
            node = self.nodes.get(nid)
            apply(item, node_metric, nid,
                  getattr(node, "node_name", "") or f"Node {nid}")
        for eid, item in self._event_items.items():
            event = self.events.get(eid)
            apply(item, event_metric, eid,
                  getattr(event, "name", "") or f"Event {eid}")
        for hid, item in self._hier_items.items():
            hier = self.hiers.get(hid)
            apply(item, hier_metric, hid,
                  getattr(hier, "name", "") or f"Hierarchy {hid}")

    def apply_capacity_colors(self: DiagramView, usage: dict[int, float],  # type: ignore[misc]
                              capability: dict[int, float] | None = None):
        """Results Overlay: colour flow-nodes by average utilization
        (`RunReportData.capacity.nodes[nid].usage`, already
        engine-computed as ave_flow/ave_cap). Near-max usage is the
        danger reading here, so this is the one overlay where high is
        red, unlike weak-link's high-is-good bands. Threshold-free
        (fixed 70%/90% bands): utilization is already a natural 0-100%
        scale."""
        c = ThemeManager.instance().colour
        capability = capability or {}
        self._last_result_visuals = {
            "kind": "capacity", "usage": dict(usage),
            "capability": dict(capability)}
        for nid, item in self._node_items.items():
            u = usage.get(nid)
            if u is None:
                continue
            if u >= 0.9:
                colour, band = c["result_red"], "Red"
            elif u >= 0.7:
                colour, band = c["result_yellow"], "Yellow"
            else:
                colour, band = c["result_green"], "Green"
            node = self.nodes.get(nid)
            name = getattr(node, "node_name", "") or f"Node {nid}"
            cap_txt = (f", capability {capability[nid] * 100:.1f}%"
                      if nid in capability else "")
            item.set_live_fill(
                colour,
                f"Capacity — {name}: usage {u * 100:.1f}%{cap_txt} "
                f"→ {band}\n(bands: Green < 70%, Yellow < 90%, Red ≥ 90%)")
            item.set_capacity_badge(u, colour)

    def apply_cost_colors(self: DiagramView, cost_by_block: dict[int, float],  # type: ignore[misc]
                          spread: bool = False):
        """Results Overlay: colour BLOCKS by total life-cycle cost
        (`RunReportData.cost.blocks[bid].total` -- purchase+operating+
        sparing+disposal). No natural 0-100% scale for a money figure
        across arbitrary models, so bands are relative to this model's
        own most expensive block (>= 2/3 of max = Red, >= 1/3 = Yellow)
        rather than a fixed threshold that would mean nothing from one
        model to the next. `spread` bands by quartile instead -- the
        dearest quarter Red, the cheapest quarter Green -- for a model
        where one very expensive block makes every other one Green."""
        import statistics
        c = ThemeManager.instance().colour
        self._last_result_visuals = {
            "kind": "cost", "cost": dict(cost_by_block), "spread": spread}
        max_cost = max(cost_by_block.values(), default=0.0)
        shown = sorted(cost for bid, cost in cost_by_block.items()
                       if bid in self._block_items)
        spread = spread and len(shown) >= 2 and shown[0] < shown[-1]
        currency = money.model_currency(self._rbd_ref)
        if spread:
            q1, _median, q3 = statistics.quantiles(shown, n=4,
                                                   method="inclusive")
            if q1 == q3:            # most blocks tie: split at the ends
                q1, q3 = shown[0], shown[-1]
            basis = (f"(spread by quartile: Red ≥ {money.amount(q3, currency)}, "
                     f"Green ≤ {money.amount(q1, currency)})")
        else:
            basis = (f"(relative to this model's most expensive "
                     f"block, {money.amount(max_cost, currency)})")

        def band(cost: float) -> str:
            if spread:
                return ("Red" if cost >= q3 else
                        "Green" if cost <= q1 else "Yellow")
            frac = (cost / max_cost) if max_cost > 0 else 0.0
            return ("Red" if frac >= 2 / 3 else
                    "Yellow" if frac >= 1 / 3 else "Green")

        for bid, item in self._block_items.items():
            cost = cost_by_block.get(bid)
            if cost is None:
                continue
            band_name = band(cost)
            colour = c[f"result_{band_name.lower()}"]
            block = self.blocks.get(bid)
            name = getattr(block, "name", "") or f"Block {bid}"
            item.set_live_fill(
                colour,
                f"Cost — {name}: {money.amount(cost, currency)} total life-cycle cost "
                f"→ {band_name}\n{basis}")
            item.set_result_badge(money.glyph(currency), colour)
        # U14: a hierarchy shows what its blocks cost in total, banded
        # against the dearest hierarchy on this level (a sum would always
        # outrank single blocks)
        totals: dict[int, list[float]] = {}
        for bid, cost in cost_by_block.items():
            hid = self._level_hier_of("block", bid)
            if hid is not None:
                totals.setdefault(hid, []).append(cost)
        dearest = max((sum(v) for v in totals.values()), default=0.0)
        for hid, inside in totals.items():
            oval = self._hier_items[hid]
            total = sum(inside)
            frac = total / dearest if dearest > 0 else 0.0
            band_name = ("Red" if frac >= 2 / 3 else "Yellow" if frac >= 1 / 3 else "Green")
            colour = c[f"result_{band_name.lower()}"]
            name = getattr(self.hiers.get(hid), "name", "") or f"Hierarchy {hid}"
            oval.set_live_fill(
                colour,
                f"Cost — {name}: {money.amount(total, currency)} total life-cycle "
                f"cost of the {len(inside)} block(s) inside → {band_name}\n"
                f"(relative to the dearest hierarchy on this level, "
                f"{money.amount(dearest, currency)})")

    def apply_importance_colors(self: DiagramView, values: dict[int, float],  # type: ignore[misc]
                                *, measure: str = "Birnbaum",
                                metric_name: str = "Availability"):
        """Results Overlay: colour BLOCKS by an importance measure.

        This one is a RANKING, not a health reading, and the bands say so:
        red is the block with the most leverage on the system -- the one to
        fix first -- not the one that is worst today. Weak Links answers
        "what is weak now" against absolute thresholds; importance answers
        "what would improve the system most", which has no absolute scale
        at all, so the bands are relative to the largest value in this run
        (>= 2/3 Red, >= 1/3 Yellow) exactly as the Cost overlay bands
        relative to the dearest block. The rank is badged on the element
        and the value printed under it.
        """
        c = ThemeManager.instance().colour
        self._last_result_visuals = {
            "kind": "importance", "values": dict(values),
            "measure": measure, "metric_name": metric_name}
        top = max((v for v in values.values() if v is not None), default=0.0)
        ranked = sorted((v for v in values.values() if v is not None),
                        reverse=True)
        first_rank: dict[float, int] = {}
        for pos, ranked_value in enumerate(ranked, start=1):
            first_rank.setdefault(ranked_value, pos)
        for bid, item in self._block_items.items():
            v = values.get(bid)
            if v is None:
                continue
            frac = (v / top) if top > 0 else 0.0
            band = ("Red" if frac >= 2 / 3 else
                    "Yellow" if frac >= 1 / 3 else "Green")
            colour = c[f"result_{band.lower()}"]
            block = self.blocks.get(bid)
            name = getattr(block, "name", "") or f"Block {bid}"
            rank = first_rank[v]
            item.set_live_fill(
                colour,
                f"Importance — {name}: {measure} {v:.6g} on {metric_name} "
                f"(rank {rank} of {len(ranked)}) → {band}\n"
                f"{frac * 100:.0f}% of the largest value ({top:.6g}); "
                f"bands: Red >= 2/3 of the largest, Yellow >= 1/3, "
                f"Green below\n"
                f"High importance means the system follows this block — it "
                f"is not a fault reading.")
            item.set_result_badge(str(rank), colour)
            item.set_anal_label(
                f"{v:.3f}",
                f"{measure} {v:.6g} — how far the system's "
                f"{metric_name.lower()} moves with this block")

    def apply_spares_colors(self: DiagramView, exhausted_frac: dict[int, float],  # type: ignore[misc]
                            sparing_cost: dict[int, float] | None = None):
        """Results Overlay: colour blocks by the fraction of run time
        spent in `Done` status (spares/life exhausted, unable to repair
        -- `RunReportData.weak_stats[bid]["done"]`, the same per-state
        data the Weak Link breakdown table uses). Binary-ish banding (any
        exhausted time at all is a real risk signal, not a smooth
        gradient like Capacity/Cost): green at exactly 0%, red for any
        exhausted time, yellow never used here -- deliberately simpler
        than the other two bandings since "sometimes ran out of spares"
        is closer to a flag than a continuum. `sparing_cost` (optional,
        `BlockCostRow`'s sparing total) is shown in the tooltip alongside
        the time fraction so both signals are visible without a second
        overlay."""
        c = ThemeManager.instance().colour
        sparing_cost = sparing_cost or {}
        currency = money.model_currency(self._rbd_ref)
        self._last_result_visuals = {
            "kind": "spares", "exhausted_frac": dict(exhausted_frac),
            "sparing_cost": dict(sparing_cost)}
        for bid, item in self._block_items.items():
            frac = exhausted_frac.get(bid)
            if frac is None:
                continue
            colour, band = ((c["result_red"], "Red") if frac > 0.0
                            else (c["result_green"], "Green"))
            block = self.blocks.get(bid)
            name = getattr(block, "name", "") or f"Block {bid}"
            cost_txt = (f", {money.amount(sparing_cost[bid], currency)} sparing cost"
                       if bid in sparing_cost else "")
            item.set_live_fill(
                colour,
                f"Spares — {name}: {frac * 100:.2f}% of run time "
                f"spares/life exhausted{cost_txt} → {band}")
            item.set_result_badge("!" if frac > 0.0 else None, colour)
        # U14: a hierarchy is red when any block inside ran out
        inside: dict[int, list[int]] = {}
        for bid in exhausted_frac:
            hid = self._level_hier_of("block", bid)
            if hid is not None:
                inside.setdefault(hid, []).append(bid)
        for hid, bids in inside.items():
            short = [bid for bid in bids if exhausted_frac[bid] > 0.0]
            colour = c["result_red"] if short else c["result_green"]
            name = getattr(self.hiers.get(hid), "name", "") or f"Hierarchy {hid}"
            spend = sum(sparing_cost.get(bid, 0.0) for bid in bids)
            self._hier_items[hid].set_live_fill(
                colour,
                f"Spares — {name}: {len(short)} of {len(bids)} block(s) inside "
                f"had spares or life exhausted"
                + (f", {money.amount(spend, currency)} sparing cost" if spend else "")
                + f" → {'Red' if short else 'Green'}")

    def _level_hier_of(self: DiagramView, kind: str, oid: int) -> int | None:  # type: ignore[misc]
        """The hierarchy oval on this level that holds element (kind, oid)
        somewhere inside it, or None (on this level, or elsewhere)."""
        parent = 0
        if kind == "hier":
            parent = getattr(self.hiers.get(oid), "parent_id", 0) or 0
        elif kind in self._LOCATE:
            section, column, _attr = self._LOCATE[kind]
            rbd = getattr(self, "_rbd_ref", None)
            for r in getattr(getattr(rbd, "sections", {}).get(section), "rows", []):
                try:
                    if int(float(r.get("ID") or 0)) == oid:
                        parent = int(float(r.get(column) or 0))
                        break
                except (TypeError, ValueError):
                    continue
        for _depth in range(16):
            if not parent:
                return None
            if parent in self._hier_items:
                return parent
            parent = getattr(self.hiers.get(parent), "parent_id", 0) or 0
        return None

    def apply_advisor_layer(self: DiagramView, layer: dict[str, Any]) -> None:  # type: ignore[misc]
        """The Advisor's findings on the diagram (`raptor.api.advisor.canvas.
        advisor_layer`): each element a finding is about is filled by the
        worst severity (Red for an error, Yellow for a warning, the accent
        colour for advice or a note), labelled with a warning sign and how
        many findings concern it, and its tooltip lists them. A hierarchy
        holding such elements off this level shows their total."""
        c = ThemeManager.instance().colour
        self._last_result_visuals = {"kind": "advisor", "layer": layer}
        fills = {"error": c["result_red"], "warning": c["result_yellow"],
                 "advice": c["accent"], "info": c["accent"]}
        items: dict[str, dict[int, Any]] = {
            "block": self._block_items, "node": self._node_items,
            "event": self._event_items, "hier": self._hier_items}
        rolled: dict[int, list[dict[str, Any]]] = {}
        for row in layer.get("elements") or []:
            item = items[row["kind"]].get(int(row["id"])) if row["kind"] in items else None
            if item is None:
                hid = self._level_hier_of(row["kind"], int(row["id"]))
                if hid is not None:
                    rolled.setdefault(hid, []).append(row)
                continue
            lines = "\n".join(f"• {f['severity']}: {f['title']} ({f['rule']})"
                              for f in row["findings"])
            item.set_live_fill(
                fills[row["severity"]],
                f"{row['name']}: {row['count']} Advisor finding(s)\n{lines}\n"
                "Open the Advisor (View ▸ Panels ▸ Right) for the reasons and fixes.")
            self._layer_fractions[item] = 1.0      # focus keeps what is flagged
            sign = "⚠" if row["severity"] in ("error", "warning") else "ⓘ"
            item.set_anal_label(f"{sign} {row['count']}",
                                f"{row['count']} Advisor finding(s), worst: {row['severity']}")
            if hasattr(item, "set_result_badge"):
                item.set_result_badge("!", fills[row["severity"]])
        from raptor.api.advisor.finding import SEVERITY_RANK
        for hid, inside in rolled.items():
            item = self._hier_items.get(hid)
            if item is None:
                continue
            worst = max((r["severity"] for r in inside), key=lambda s: SEVERITY_RANK[s])
            count = sum(r["count"] for r in inside)
            if hid in {int(r["id"]) for r in layer.get("elements") or []
                       if r["kind"] == "hier"}:
                continue        # its own findings are shown; keep that label
            self._layer_fractions[item] = 1.0
            names = ", ".join(r["name"] for r in inside[:8]) + (" …" if len(inside) > 8 else "")
            item.set_live_fill(
                fills[worst],
                f"{getattr(self.hiers.get(hid), 'name', '') or f'Hierarchy {hid}'}: "
                f"{count} Advisor finding(s) about {len(inside)} element(s) "
                f"inside it: {names}")
            item.set_anal_label(f"Σ ⚠ {count}" if SEVERITY_RANK[worst] >= 2 else f"Σ ⓘ {count}",
                                "Advisor findings inside this hierarchy")
        if getattr(self, "_focus_mode", False):
            self.set_focus_mode(True)

    def apply_share_layer(self: DiagramView, layer: dict[str, Any],  # type: ignore[misc]
                          flow: dict[int, float] | None = None,
                          generated: float | None = None) -> None:
        """A result layer from `raptor.api.insight.canvas.canvas_layer`:
        each block and event coloured by its share (relative to the
        largest: Red from two thirds, Yellow from a third, Green below),
        the share and its ±2 SE range printed under it, the letter of the
        cause that dominates it in the corner (in that cause's colour), and
        a dashed ring round the letter when the runs disagree.

        `flow` (capacity node id -> average flow) and `generated` (the
        flow a fully working system delivers) draw each link into a
        capacity node as wide as the flow through that node: per-link flow
        is not recorded, so the width is the node's and the tooltip says
        so."""
        from raptor.api.insight.canvas import on_level
        from raptor.gui.ui.chart_theme import cause_colour
        c = ThemeManager.instance().colour
        self._last_result_visuals = {"kind": "share", "layer": layer,
                                     "flow": dict(flow or {}),
                                     "generated": generated}
        measure = str(layer.get("measure", "share"))
        bands = {"high": ("Red", c["result_red"]), "mid": ("Yellow", c["result_yellow"]),
                 "low": ("Green", c["result_green"])}
        items: dict[str, dict[int, Any]] = {"block": self._block_items,
                                            "event": self._event_items}
        parents: dict[tuple[str, int], int] | None = None

        def parent_of(kind: str, oid: int) -> int:
            # elements off this level are not parsed: read their rows once
            nonlocal parents
            if parents is None:
                parents = {}
                rbd = getattr(self, "_rbd_ref", None)
                for k in ("block", "event"):
                    section, column, _attr = self._LOCATE[k]
                    for r in getattr(getattr(rbd, "sections", {}).get(section),
                                     "rows", []):
                        try:
                            parents[(k, int(float(r.get("ID") or 0)))] = \
                                int(float(r.get(column) or 0))
                        except (TypeError, ValueError):
                            continue
            return parents.get((kind, oid), 0)

        rolled: dict[int, float] = {}
        rolled_names: dict[int, list[str]] = {}
        rolled_rows: dict[int, list[dict[str, Any]]] = {}

        def hier_on_level(parent: int) -> int | None:
            # the hierarchy oval on this level that holds `parent`, if any
            for _depth in range(16):
                if not parent:
                    return None
                if parent in self._hier_items:
                    return parent
                parent = getattr(self.hiers.get(parent), "parent_id", 0) or 0
            return None

        for row in layer.get("elements") or []:
            kind = str(row.get("kind")).lower()
            item = items.get(kind, {}).get(int(row["id"]))
            if item is None:
                hid = hier_on_level(parent_of(kind, int(row["id"])))
                if hid is not None:
                    rolled[hid] = rolled.get(hid, 0.0) + float(row["value"])
                    rolled_names.setdefault(hid, []).append(row["name"])
                    rolled_rows.setdefault(hid, []).append(row)
        # one scale for the level: a hierarchy's sum can pass the largest
        # element, and every hierarchy was then red
        layer = on_level(layer, rolled.values())
        for row in layer.get("elements") or []:
            item = items.get(str(row.get("kind")).lower(), {}).get(int(row["id"]))
            if item is None:
                continue
            band, colour = bands[row["band"]]
            value = float(row["value"])
            top = float(layer.get("largest") or 0.0)
            self._layer_fractions[item] = value / top if top > 0 else 0.0
            spread = (f" (±2 SE {100 * row['low']:.3g} to {pct(row['high'])})"
                      if row.get("low") is not None else "")
            mix = ", ".join(f"{k.replace('_', ' ')} {100 * v:.0f} %"
                            for k, v in sorted((row.get("causes") or {}).items(),
                                               key=lambda kv: -kv[1]))
            note = ("\nUncertain: the runs disagree (the range is wider than "
                    "the share itself); read the colour as rough."
                    if row.get("uncertain") else "")
            item.set_live_fill(
                colour,
                f"{row['name']}: {measure} {pct(value)}{spread} → {band}\n"
                f"Main cause: {row.get('cause_label') or 'none recorded'}"
                + (f" ({mix})" if mix else "")
                + f"\nBands: Red from ⅔ of the largest share "
                  f"({pct(float(layer.get('largest') or 0))}), Yellow from ⅓."
                + note)
            item.set_anal_label(
                f"{pct(value)}" + (" ±" if row.get("uncertain") else ""),
                f"{measure}: {100 * value:.4g} %{spread}")
            if hasattr(item, "set_result_badge"):
                item.set_result_badge(row.get("glyph") or None,
                                      cause_colour(str(row.get("main_cause") or "other")).name())
                item.set_result_ring(bool(row.get("uncertain")))
        largest = float(layer.get("largest") or 0.0)
        pooled = {int(h["id"]): h for h in layer.get("hierarchies") or []}
        for hid, total in rolled.items():
            item = self._hier_items[hid]
            fraction = total / largest if largest > 0 else 0.0
            self._layer_fractions[item] = fraction
            band, colour = bands["high" if fraction >= 2 / 3 else
                                 "mid" if fraction >= 1 / 3 else "low"]
            inside = rolled_names[hid]
            own = pooled.get(hid)
            spread = (f" (±2 SE {100 * own['low']:.3g} to {pct(own['high'])}, "
                      "pooled over the runs)"
                      if own is not None and own.get("low") is not None else "")
            item.set_live_fill(
                colour,
                f"{getattr(self.hiers.get(hid), 'name', '') or f'Hierarchy {hid}'}: "
                f"{measure} {pct(total)}{spread} from the {len(inside)} "
                f"element(s) inside it → {band}\n"
                + ", ".join(inside[:8]) + (" …" if len(inside) > 8 else "")
                + "\nShares add up: each outage counts once, against the "
                  "element that started it.")
            item.set_anal_label(f"Σ {pct(total)}",
                                f"{measure}, summed over the hierarchy's contents")
            if hasattr(item, "set_scent") and total > 0:
                # its top three contributors, so the problem can be
                # followed down a level ("scent", plan 7.6.1)
                top3 = sorted(rolled_rows[hid], key=lambda r: -float(r["value"]))[:3]
                parts = [(r["name"], float(r["value"]) / total,
                          cause_colour(str(r.get("main_cause") or "other")).name())
                         for r in top3]
                rest = 1.0 - sum(f for _n, f, _c in parts)
                item.set_scent(parts, "Inside: " + ", ".join(
                    f"{n} {pct(f)}" for n, f, _c in parts)
                    + (f", others {pct(rest)}" if rest > 0.005 else "")
                    + " of the hierarchy's total; colour = main cause.")
        if flow and generated:
            # widths relative to the busiest node, so the paths read apart
            # even when the system delivers a small part of its full flow
            busiest = max(flow.values()) or 1.0
            for link in self._links:
                node_id = getattr(link._to, "_node_id", None)
                if node_id is None or node_id not in flow:
                    link.set_flow_width(
                        1.0, "No flow recorded for what this link feeds: flow "
                             "is recorded at capacity nodes.")
                    continue
                value = float(flow[node_id])
                link.set_flow_width(
                    1.5 + 8.5 * max(0.0, value) / busiest,
                    f"The node this link feeds carries {value:.4g} on average: "
                    f"{pct(value / float(generated))} of the {generated:.4g} "
                    f"a fully working system delivers. Width is relative to "
                    f"the busiest node ({busiest:.4g}). Flow is recorded per "
                    f"node, not per link, so every link into a node is drawn "
                    f"at the node's flow.")
        if getattr(self, "_focus_mode", False):
            self.set_focus_mode(True)          # keep the shares that matter
