"""Inspector node tabs: flow, standby, dependency and capacity settings.

Expects on `self`: the Inspector's tab layouts and the selected node."""
from __future__ import annotations

from raptor.gui.ui.inspector_common import (
    WrappingCheckBox,
    _i_raw,
    _row_float,
    _vbox,
    parse_flow_cell,
)

from raptor.gui.widgets.number_columns import align_number_columns
from raptor.gui import i18n
from raptor.gui.ui.qtcompat import req
from raptor.gui.ui.row_highlight import LinkTable, RowShows

from typing import TYPE_CHECKING, Any, NamedTuple, cast
from PySide6.QtCore import QItemSelectionModel, Qt
from PySide6.QtWidgets import (
    QAbstractItemView, QLayout, QLineEdit, QScrollArea, QLabel,
    QComboBox, QRadioButton, QButtonGroup,
    QHBoxLayout, QPushButton, QSizePolicy, QTableWidget, QTableWidgetItem,
    QWidget,
)

from raptor.core.fileio.typed import row_int, system_config_from_row
from raptor.core.model import RBDNode

if TYPE_CHECKING:
    from PySide6.QtWidgets import QWidget as _Base
    import PySide6.QtCore
    import PySide6.QtWidgets
else:
    _Base = object


class _LinkCell(NamedTuple):
    """The cell of a link table that has the keyboard focus."""
    table: str
    link: int
    column: int
    editing: bool
    #: What was typed so far in the open editor, or None.
    draft: str | None = None


class InspectorNodeMixin(_Base):
    """Inspector node tabs: flow, standby, dependency and capacity settings."""

    if TYPE_CHECKING:      # pragma: no cover - typing only
        # What this mixin needs from the host (checked by mypy, so a typo or a removed
        # member is an error here rather than an AttributeError at run time).
        # `x: Any  # really T | None` marks an attribute the host sets to None first and
        # fills in later: declaring it as `T` would be wrong and `T | None` would force
        # a None check at every use, so it stays Any with its real type noted.
        def _begin_populate(self) -> Any: ...
        def _clear_tab(self, scroll: Any) -> Any: ...
        def _comment_row(self, form: Any, etype: str, oid: int, name: str) -> None: ...
        def _tags_row(self, form: Any, kind: str, oid: int) -> None: ...
        def _configure_tabs(self, kind: str) -> Any: ...
        _current_block_id: int | None
        _current_node_id: int | None
        def _group(self, title: str, layout: Any) -> Any: ...
        _header: PySide6.QtWidgets.QLabel
        def _id_parent_row(self, form: Any, element_id: int, parent_id: int) -> Any: ...
        def _int_row(self, form: Any, label: str, value: int, on_commit: Any, *, minimum: int = ..., maximum: int | None = ...) -> Any: ...
        def _name_edit(self, form: Any, current_name: str, on_commit: Any) -> Any: ...
        def _phasing_group(self, layout: Any, kind: str, oid: int, phased_now: bool, entries_now: list[tuple[str, float]]) -> Any: ...
        def _raw_node_row(self, node_id: int) -> dict | None: ...
        _rbd: Any  # really raptor.core.fileio.rbd.RbdFile | None
        def _restore_tab(self) -> Any: ...
        @staticmethod
        def _row(form: Any, label: str, value: Any, tooltip: str = ...) -> Any: ...
        _scroll_costs: PySide6.QtWidgets.QScrollArea
        _scroll_deps: PySide6.QtWidgets.QScrollArea
        _scroll_failure: PySide6.QtWidgets.QScrollArea
        _scroll_general: PySide6.QtWidgets.QScrollArea
        _scroll_repair: PySide6.QtWidgets.QScrollArea
        _tabs: PySide6.QtWidgets.QTabWidget
        dependency_master_pick_requested: PySide6.QtCore.SignalInstance
        element_go_requested: PySide6.QtCore.SignalInstance
        link_row_shown: PySide6.QtCore.SignalInstance
        flow_cell_changed: PySide6.QtCore.SignalInstance
        link_standby_cell_changed: PySide6.QtCore.SignalInstance
        node_any_path_changed: PySide6.QtCore.SignalInstance
        node_check_autos_first_changed: PySide6.QtCore.SignalInstance
        node_cold_standby_changed: PySide6.QtCore.SignalInstance
        node_dep_changed: PySide6.QtCore.SignalInstance
        node_full_flow_changed: PySide6.QtCore.SignalInstance
        node_good_paths_changed: PySide6.QtCore.SignalInstance
        node_k_star_changed: PySide6.QtCore.SignalInstance
        node_priority_return_changed: PySide6.QtCore.SignalInstance
        node_renamed: PySide6.QtCore.SignalInstance
        node_report_anal_changed: PySide6.QtCore.SignalInstance
        validation_failed: PySide6.QtCore.SignalInstance

    def _populate_node(self, node: RBDNode):
        """Node properties across General/Capacity/Dependency/Advanced,
        matching the real Node Properties dialog."""
        link_cell = self._focused_link_cell(node.id)
        self._begin_populate()
        self._configure_tabs("node")
        self._header.setText(f"Node: {node.node_name}  (ID {node.id})")
        self._current_node_id = node.id
        self._current_block_id = None
        for i in range(self._tabs.count()):
            self._clear_tab(cast(QScrollArea, self._tabs.widget(i)))

        w = self._scroll_general.widget()
        layout = req(w).layout()
        self._clear_tab(self._scroll_general)

        type_names = {1: "Start", 2: "Regular", 3: "End", 4: "Hierarchy In", 5: "Hierarchy Out"}
        gb, fl = self._group("Identity", layout)
        node_id = node.id
        self._name_edit(fl, node.node_name, lambda new_name: self.node_renamed.emit(node_id, new_name))
        self._row(fl, "Type", type_names.get(node.type_node, f"Unknown ({node.type_node})"))
        self._id_parent_row(fl, node.id, node.parent_id)
        self._comment_row(fl, "node", node_id, node.node_name)
        self._tags_row(fl, "node", node_id)

        gb, fl = self._group("K-out-of-N Logic", layout)
        gb.setToolTip(
            "k-out-of-n: this node needs at least k of its n input paths "
            "working for it to count as up (k=1 is a simple OR, k=n is "
            "a simple AND).")
        # Only Regular (type 2) nodes have a real k-out-of-n threshold;
        # Start/End/Hierarchy nodes store a `k=-1` file-format sentinel
        # that `node_from_row` coerces to `good_paths=1` (see that
        # function's docstring). Editing it here for those types would
        # write back a literal 1, destroying the sentinel. Read-only for
        # anything else.
        if node.type_node == 2:
            node_id = node.id
            self._int_row(fl, "Required good (k)", node.good_paths,
                           lambda v: self.node_good_paths_changed.emit(node_id, v))
        else:
            self._row(fl, "Required good (k)", node.good_paths)
        # `n` is its own NODE_DATA column, distinct from `Out` (which
        # RBDNode.connect_out_of_num maps) and can differ from it.
        # RBDNode doesn't carry `n`, so read the raw row for it.
        raw_row = self._raw_node_row(node.id)
        if raw_row is not None and raw_row.get("n", "") != "":
            self._row(fl, "Total paths (n)", _i_raw(raw_row, "n"))
        else:
            self._row(fl, "Total paths (n)", "(not stored)")

        self._populate_node_capacity(node)
        self._populate_node_standby(node)
        self._populate_node_dependency(node)
        self._populate_node_advanced(node)
        self._restore_tab()
        self.mark_shown_link(self._shown_link)
        self._restore_link_cell(link_cell)

    #: The link highlighted on the canvas, whose row is the active one.
    _shown_link: int | None = None

    def mark_shown_link(self, link: int | None) -> None:
        """Make `link`'s row the active one in the Capacity and Standby
        tables, or no row when nothing is highlighted on the canvas."""
        self._shown_link = link
        for table in self.findChildren(LinkTable):
            table.mark_link(link)

    def _focused_link_cell(self, node_id: int) -> _LinkCell | None:
        """The link-table cell with the focus, when the same node is about
        to be shown again: every edit builds its tables anew.

        By this window's own focus, which it keeps while another window is
        the active one."""
        focus = self.window().focusWidget()
        table: QWidget | None = focus
        while table is not None and not isinstance(table, LinkTable):
            table = table.parentWidget()
        if (focus is None or table is None or self._current_node_id != node_id
                or not self.isAncestorOf(table)
                or not 0 <= table.currentRow() < len(table.link_ids)):
            return None
        # A closed editor can still have the focus of an inactive window.
        editing = table.state() == QAbstractItemView.State.EditingState
        draft = None
        if editing and isinstance(focus, QLineEdit) and focus.isModified():
            # The draft goes on in the new editor. The old one would commit
            # it, half typed, as it is taken down.
            draft = focus.text()
            table.blockSignals(True)
        return _LinkCell(table.objectName(), table.link_ids[table.currentRow()],
                         table.currentColumn(), editing, draft)

    def _restore_link_cell(self, cell: _LinkCell | None) -> None:
        """Give that cell the focus again, so that the arrow keys, or the
        edit begun in it, go on in the new table."""
        if cell is None:
            return
        table = self.findChild(LinkTable, cell.table)
        if not isinstance(table, LinkTable) or cell.link not in table.link_ids:
            return
        row = table.link_ids.index(cell.link)
        table.setCurrentCell(row, cell.column,
                             QItemSelectionModel.SelectionFlag.NoUpdate)
        table.setFocus()
        item = table.item(row, cell.column)
        if (not cell.editing or item is None or table.editTriggers()
                == QAbstractItemView.EditTrigger.NoEditTriggers):
            return
        table.editItem(item)
        editor = table.viewport().findChild(QLineEdit)
        if cell.draft is not None and editor is not None:
            # At the end and with nothing selected, or the next key typed
            # would replace the draft.
            editor.setText(cell.draft)
            editor.setModified(True)

    def _link_rows_shown(self, t: LinkTable, rows: list[dict],
                         side: str) -> None:
        """Make each row show its link, and the element at the link's
        `side` ("From" or "To"), on the canvas. By id: names can repeat."""
        t.link_ids = [row_int(row.get("ID"), 0) for row in rows]

        def target(r: int) -> tuple[str, int, int] | None:
            if not 0 <= r < len(rows):
                return None
            return (str(rows[r].get(f"{side}Type", "")).lower(),
                    row_int(rows[r].get(f"{side}ID"), 0), t.link_ids[r])

        for r in range(len(rows)):
            item, end = t.item(r, 0), target(r)
            if item is not None and end is not None:
                # A table's cells are model data, which the window-wide
                # translation leaves alone.
                item.setToolTip(i18n.translate_source(
                    f"{item.text()} (ID {end[1]}), link {end[2]}. Click to "
                    "show both on the canvas. Right-click ▸ Go to element "
                    "selects the element."))
        RowShows(t, target, lambda end: self.link_row_shown.emit(*end),
                 lambda end: self.element_go_requested.emit(end[0], end[1]))

    def _link_rows_for_node(self, node_id: int) -> tuple[list[dict], list[dict]]:
        """(incoming, outgoing) raw LINK_DATA rows touching this node --
        Flow In / Flow Out's own table source. Endpoint TYPE/ID columns
        (FromType/FromID, ToType/ToID) are shared with every other link
        use in the file, not capacity-specific."""
        sec = self._rbd.sections.get("LINK_DATA") if self._rbd else None
        if sec is None:
            return [], []
        into, out_of = [], []
        for row in sec.rows:
            try:
                if row.get("ToType") == "Node" and \
                        int(float(row.get("ToID", -1))) == node_id:
                    into.append(row)
                if row.get("FromType") == "Node" and \
                        int(float(row.get("FromID", -1))) == node_id:
                    out_of.append(row)
            except (TypeError, ValueError):
                continue
        return into, out_of

    def _link_endpoint_name(self, kind: str, oid: int) -> str:
        """Display name for a link endpoint (Block/Node/Hier), by id --
        same raw-row lookup `_raw_node_row` uses for one section, done
        for whichever section this endpoint kind actually lives in."""
        section, col = {"Block": ("BLOCK_DATA", "blockName"),
                        "Node": ("NODE_DATA", "Name"),
                        "Hier": ("HIERARCHY_DATA", "hierarchyName")}.get(
                            kind, (None, None))
        if section is None or self._rbd is None:
            return f"{kind} {oid}"
        sec = self._rbd.sections.get(section)
        if sec is None:
            return f"{kind} {oid}"
        for row in sec.rows:
            try:
                if int(float(row.get("ID", -1))) == oid:
                    return row.get(col or "", "") or f"{kind} {oid}"
            except (TypeError, ValueError):
                continue
        return f"{kind} {oid}"

    @staticmethod
    def _flow_cell_text(raw: str, sentinel_label: str, n_in: int = 1) -> str:
        """nomFlow/MaxFlow store a number or one of two sentinels, which
        Raptor 7's Node dialog shows as keywords. In the Max Flow column -1
        is "FullFlow", all of the flow generated at Start, and -2 is
        "FullFlow/N", an even share of it across the node's N incoming
        paths. In the Nominal Flow column -1 is "MaxFlow", this link's own
        Max Flow, and -2 is "MaxFlow/N", that Max Flow over N (rounded up),
        as `engine.capacity.build_capacity_graph` reads them (#646). -2
        showed as a bare "-2", which meant nothing to anyone."""
        try:
            v = int(float(raw))
        except (TypeError, ValueError):
            return str(raw)
        if v == -1:
            return sentinel_label
        if v == -2:
            return f"{sentinel_label}/{n_in}"
        return str(v)

    def _flow_table(self, layout, rows: list[dict], *, incoming: bool):
        headers = (["Link From", "Type", "Nominal Flow", "Max Flow"]
                  if incoming else ["Link To", "Type", "Priority"])
        t = LinkTable(len(rows), len(headers))
        t.setObjectName("FlowInLinks" if incoming else "FlowOutLinks")
        t.setAccessibleName("Incoming link flows" if incoming
                            else "Outgoing link priorities")
        t.setHorizontalHeaderLabels(headers)
        align_number_columns(t, range(2, len(headers)))
        t.verticalHeader().setVisible(False)
        # Editable value columns (Raptor 7's Node
        # Properties Capacity tab): Nominal Flow + Max Flow on incoming
        # links, Priority (CapPri) on outgoing links -- each commit routed
        # through the view's undoable IdCellCmd. The identity columns
        # stay read-only.
        value_cols = {2, 3} if incoming else {2}
        for r, row in enumerate(rows):
            kind = row.get("FromType" if incoming else "ToType", "")
            oid = row.get("FromID" if incoming else "ToID", "")
            try:
                oid_i = int(float(oid))
            except (TypeError, ValueError):
                oid_i = 0
            name = self._link_endpoint_name(kind, oid_i)
            cells = [name, kind]
            if incoming:
                cells.append(self._flow_cell_text(
                    row.get("nomFlow", ""), "MaxFlow", len(rows)))
                cells.append(self._flow_cell_text(
                    row.get("MaxFlow", ""), "FullFlow", len(rows)))
            else:
                cells.append(str(row.get("CapPri", "")))
            for c, text in enumerate(cells):
                item = QTableWidgetItem(text)
                if c not in value_cols:
                    item.setFlags(item.flags() & ~Qt.ItemFlag.ItemIsEditable)
                else:
                    n = len(rows)
                    flow_tip = (
                        "MaxFlow: this link's Max Flow. "
                        f"MaxFlow/{n}: this link's Max Flow divided by the "
                        f"node's {n} incoming paths (rounded up). Or a whole "
                        "number: a fixed flow, at most the Max Flow."
                        if c == 2 else
                        "FullFlow: all of the flow generated at Start "
                        f"(Project Settings). FullFlow/{n}: an even share "
                        f"of it across this node's {n} incoming paths. Or a "
                        "whole number: a fixed flow.")
                    item.setToolTip(
                        flow_tip if incoming else
                        "Capacity priority (CapPri): order this link is "
                        "served when flows compete; 1 first, 99 last.")
                t.setItem(r, c, item)
        self._link_rows_shown(t, rows, "From" if incoming else "To")
        t.cellChanged.connect(self._make_flow_commit(t, rows, incoming))
        t.resizeColumnsToContents()
        # Header names themselves must stay readable: content-hug alone
        # can size a narrow numeric column below its own header text
        # ("Nominal Flow" clipped). Width from max(cell content, header),
        # with a floor.
        header = t.horizontalHeader()
        for c, head in enumerate(headers):
            fm = t.fontMetrics()
            min_w = max(fm.horizontalAdvance(i18n.translate_source(head)) + 30,
                        t.columnWidth(c), 56)
            if t.columnWidth(c) < min_w:
                t.setColumnWidth(c, min_w)
        # Last section fills the remaining viewport width; otherwise the
        # strip right of the final column paints the table viewport's
        # default, which is black in the light theme.
        header.setStretchLastSection(True)
        t.setMaximumHeight(max(64, 28 * (len(rows) + 1) + 4))
        # insertWidget (not addWidget) -- the tab layout ends with a
        # trailing stretch item (see _group's own convention); addWidget
        # would land AFTER it, pushing the table below everything else
        # including the "Flow generated" note added later.
        layout.insertWidget(layout.count() - 1, t)

    def _make_flow_commit(self, t: QTableWidget, rows: list[dict],
                          incoming: bool):
        """cellChanged handler for an editable flow-assignment table:
        validates the number, routes ONE undoable IdCellCmd per commit
        (LINK_DATA nomFlow/MaxFlow for incoming, CapPri for outgoing),
        and reverts invalid input. `rows` are the LIVE LINK_DATA row
        dicts captured at populate time."""
        cols = (("nomFlow", "MaxFlow") if incoming else ("CapPri",))

        def commit(r: int, c: int):
            if c < 2 or r < 0 or r >= len(rows):
                return
            item = t.item(r, c)
            if item is None:
                return
            text = item.text().strip()
            row = rows[r]
            try:
                link_id = int(float(row.get("ID", "-1")))
            except (TypeError, ValueError):
                return
            col = cols[c - 2]
            if col == "CapPri":
                try:
                    new_v = int(float(text))
                except ValueError:
                    new_v = 0
                if not 1 <= new_v <= 99:
                    self.validation_failed.emit("a priority from 1 to 99")
                    item.setText(str(row.get(col, "")))
                    return
                if row.get(col, "") != str(new_v) and \
                        self.flow_cell_changed is not None:
                    self.flow_cell_changed.emit(link_id, col,
                                                row.get(col, ""), str(new_v))
                return
            label = "MaxFlow" if col == "nomFlow" else "FullFlow"
            # Each column has its own keyword ("MaxFlow" / "FullFlow"); they
            # share the stored sentinels, but accepting the wrong one made
            # the cell re-render with this column's spelling, which read as
            # "it picked the other one".
            parsed, problem = parse_flow_cell(text, label, len(rows))
            if problem is not None:
                self.validation_failed.emit(problem)
                item.setText(self._flow_cell_text(
                    row.get(col, ""), label, len(rows)))
                return
            new = str(parsed)
            if row.get(col, "") == new:
                return
            if self.flow_cell_changed is not None:
                self.flow_cell_changed.emit(link_id, col,
                                            row.get(col, ""), new)
        return commit

    def _populate_node_capacity(self, node: RBDNode):
        """Capacity tab (slot 1, reused from the block "Failure" slot):
        the two flow-routing checkboxes and the link tables the real Node
        Properties Capacity tab shows once a checkbox is unchecked. The
        identity columns are read-only; the flow/priority value columns
        are editable.
        """
        w = self._scroll_failure.widget()
        layout = req(w).layout()
        self._clear_tab(self._scroll_failure)
        node_id = node.id
        into, out_of = self._link_rows_for_node(node_id)

        _gb, fl = self._group("Flow In", layout)
        unrestricted = WrappingCheckBox("Unrestricted flow")
        unrestricted.setChecked(bool(node.full_flow))
        unrestricted.toggled.connect(
            lambda on: self.node_full_flow_changed.emit(node_id, on))
        fl.addRow(unrestricted)
        if not node.full_flow:
            self._flow_table(layout, into, incoming=True)

        _gb, fl = self._group("Flow Out", layout)
        any_path = WrappingCheckBox("Use any available path")
        any_path.setChecked(bool(node.any_path))
        any_path.toggled.connect(
            lambda on: self.node_any_path_changed.emit(node_id, on))
        fl.addRow(any_path)
        if not node.any_path:
            self._flow_table(layout, out_of, incoming=False)

        # System-wide setting (Options/System Settings,
        # "Setting the Flow Generation...") -- echoed read-only
        # here, same as Raptor 7's own Node Properties Capacity tab,
        # so a user configuring flow routing can see it without leaving
        # this dialog. Not a per-node value despite living on this tab.
        sec = self._rbd.sections.get("SYSTEM_DATA") if self._rbd else None
        if sec and sec.rows:
            cfg = system_config_from_row(sec.rows[0])
            note = QLabel(f"Flow generated = {cfg.flow_generated}")
            _vbox(layout).insertWidget(req(layout).count() - 1, note)

    def _populate_node_standby(self, node: RBDNode):
        """Standby tab (slot 2, reused from the block "Repair" slot):
        the three checkboxes and k* value from the real Node Properties
        Standby tab. The underlying fields
        (Cold/PR/Autos/k* columns) are read by `typed.py`."""
        w = self._scroll_repair.widget()
        layout = req(w).layout()
        self._clear_tab(self._scroll_repair)
        node_id = node.id

        gb, fl = self._group("Switchover", layout)
        cold_cb = WrappingCheckBox("Engage standby logic for this node")
        cold_cb.setChecked(bool(node.cold_standby))
        cold_cb.setToolTip(
            "The first checkbox, which engages the remainder of the tab.")
        cold_cb.toggled.connect(
            lambda on: self.node_cold_standby_changed.emit(node_id, on))
        fl.addRow(cold_cb)

        pr_cb = WrappingCheckBox("Return alternates to standby once the "
                          "primary is repaired")
        pr_cb.setChecked(bool(node.priority_return))
        pr_cb.setEnabled(bool(node.cold_standby))
        pr_cb.setToolTip(
            "If unchecked, an alternate that becomes a primary stays "
            "a primary until it itself fails.")
        pr_cb.toggled.connect(
            lambda on: self.node_priority_return_changed.emit(
                node_id, on))
        fl.addRow(pr_cb)

        autos_cb = WrappingCheckBox("Try automatic switchover before manual")
        autos_cb.setChecked(bool(node.check_autos_first))
        autos_cb.setEnabled(bool(node.cold_standby))
        autos_cb.toggled.connect(
            lambda on: self.node_check_autos_first_changed.emit(
                node_id, on))
        fl.addRow(autos_cb)

        gb, fl = self._group("k* Target", layout)
        gb.setToolTip(
            "The number of paths a user would DESIRE operating at any "
            "time (>= k, <= n) -- distinct from k, the minimum "
            "required. Default equals k.")
        # k* is upper-bounded by n: `n` is its own raw NODE_DATA column
        # (see "Total paths (n)" above), not
        # `RBDNode.connect_out_of_num`/"Out", which can differ. Clamp
        # only when the file actually stores one.
        raw_row = self._raw_node_row(node.id)
        n_max = None
        if raw_row is not None and raw_row.get("n", "") != "":
            n_max = _i_raw(raw_row, "n")
        # Lower bound = k (original rule: k* >= k), upper = n when the
        # file stores one.
        min_k = max(0, int(node.good_paths))
        k_star = self._int_row(
            fl, "k*", node.k_star,
            lambda v: self.node_k_star_changed.emit(node_id, v),
            minimum=min_k, maximum=n_max)
        # Only the standby logic reads it (`engine/cold_standby.py`).
        k_star.setEnabled(bool(node.cold_standby))

        # Per-incoming-link switchover table:
        # Priority / Auto Prob / Auto Time / Man Time. The columns exist
        # in LINK_DATA and the engine consumes them.
        gb, fl = self._group("Incoming link switchover", layout)
        gb.setToolTip(
            "Per incoming link: cold-standby switchover priority, "
            "automatic switchover probability and time, and the manual "
            "switchover time.")
        into, _out = self._link_rows_for_node(node.id)
        self._standby_table(fl, into, used=bool(node.cold_standby))

    def _standby_table(self, form, rows: list[dict], *, used: bool):
        headers = ["Link From", "Priority", "Auto Prob", "Auto Time",
                   "Manual Time"]
        t = LinkTable(len(rows), len(headers))
        t.setObjectName("StandbyLinks")
        t.setAccessibleName("Standby switchover by incoming link")
        t.setHorizontalHeaderLabels(headers)
        align_number_columns(t, range(1, len(headers)))
        t.verticalHeader().setVisible(False)
        for r, row in enumerate(rows):
            try:
                oid_i = int(float(row.get("FromID", "0")))
            except (TypeError, ValueError):
                oid_i = 0
            name = self._link_endpoint_name(row.get("FromType", ""), oid_i)
            cells = [name, str(row.get("ColdPri", "")),
                     f"{_row_float(row.get('AProb', '')):g}",
                     f"{_row_float(row.get('AutoTime', '')):g}",
                     str(row.get("ManTime", "")) or "N/A"]
            for c, text in enumerate(cells):
                item = QTableWidgetItem(text)
                if c == 0:
                    item.setFlags(item.flags() & ~Qt.ItemFlag.ItemIsEditable)
                t.setItem(r, c, item)
        self._link_rows_shown(t, rows, "From")
        t.cellChanged.connect(self._make_standby_commit(t, rows))
        t.resizeColumnsToContents()
        header = t.horizontalHeader()
        for c, head in enumerate(headers):
            fm = t.fontMetrics()
            min_w = max(fm.horizontalAdvance(i18n.translate_source(head)) + 30,
                        t.columnWidth(c), 56)
            if t.columnWidth(c) < min_w:
                t.setColumnWidth(c, min_w)
        header.setStretchLastSection(True)
        t.setMaximumHeight(max(64, 28 * (len(rows) + 1) + 4))
        if not used:
            t.set_unused()
            note = QLabel("Used when standby logic is engaged for this node.")
            note.setObjectName("SectionNote")
            note.setWordWrap(True)
            form.addRow(note)
        # The table belongs INSIDE the "Incoming link switchover" group,
        # not after it on the tab: `form` is that group's QFormLayout
        # (QFormLayout has no insertWidget; a widget row spans both
        # columns).
        form.addRow(t)
        if not rows:
            form.addRow(QLabel("No incoming links"))

    def _make_standby_commit(self, t: QTableWidget, rows: list[dict]):
        cols = ("ColdPri", "AProb", "AutoTime", "ManTime")

        def _reset(r: int, c: int, col: str):
            row = rows[r]
            it = t.item(r, c)
            if it is None:
                return
            if col == "ManTime":
                it.setText(str(row.get(col, "")) or "N/A")
            elif col in ("AProb", "AutoTime"):
                it.setText(f"{_row_float(row.get(col, '')):g}")
            else:
                it.setText(str(row.get(col, "")))

        def commit(r: int, c: int):
            if c < 1 or r < 0 or r >= len(rows):
                return
            item = t.item(r, c)
            if item is None:
                return
            row = rows[r]
            try:
                link_id = int(float(row.get("ID", "-1")))
            except (TypeError, ValueError):
                return
            col = cols[c - 1]
            old = row.get(col, "")
            text = item.text().strip()
            if col == "ManTime" and text.upper() in ("N/A", "NA", "NONE"):
                new = "N/A"
            elif col == "ColdPri":
                try:
                    v = int(float(text))
                except ValueError:
                    self.validation_failed.emit("not a number")
                    _reset(r, c, col)
                    return
                if not (1 <= v <= 99):
                    self.validation_failed.emit(
                        "Priority must be between 1 and 99")
                    _reset(r, c, col)
                    return
                new = str(v)
            else:
                try:
                    fv = float(text)
                except ValueError:
                    self.validation_failed.emit("not a number")
                    _reset(r, c, col)
                    return
                if col == "AProb" and not (0.0 < fv <= 1.0):
                    self.validation_failed.emit(
                        "Auto switch probability must be greater than 0 "
                        "and at most 1")
                    _reset(r, c, col)
                    return
                if col in ("AutoTime", "ManTime") and \
                        not (0.0 <= fv <= 999999999.0):
                    self.validation_failed.emit(
                        f"{col} must be between 0 and 999,999,999")
                    _reset(r, c, col)
                    return
                new = f"{fv:g}"
            if new == old:
                return
            self.link_standby_cell_changed.emit(link_id, col, old, new)
        return commit

    def _populate_node_dependency(self, node: RBDNode):
        """Dependency tab (slot 5, reused from the block "Deps" slot):
        independent / locally dependent / system dependent / dependent-
        on-a-block, matching the real Node Properties Dependency tab.
        `node.dependency_num`/`dep_type` ARE read by the engine (e.g.
        `raptor.core.engine.dependency.resolve_dependency_node_id`,
        `cold_standby.py`'s own back-flow checks), unlike a hierarchy's
        -- see `show_hier`'s docstring for why that one stays read-only/
        absent."""
        w = self._scroll_deps.widget()
        layout = req(w).layout()
        self._clear_tab(self._scroll_deps)
        self._dependency_group(layout, node.id, node.dependency_num,
                               node.dep_type)

    def _populate_node_advanced(self, node: RBDNode):
        """Advanced tab (slot 6, reused from the block "Costs" slot):
        phasing, matching the real Node Properties Advanced tab's
        "changes properties during phasing" checkbox, with the per-phase
        K/Cut/Linked editor as the fuller version of that control. Also
        the Raptor 7 dialog's other Advanced checkbox, "Include node analysis
        information..." (`repNA`/`report_node_anal`)."""
        w = self._scroll_costs.widget()
        layout = req(w).layout()
        self._clear_tab(self._scroll_costs)
        node_id = node.id
        _gb, fl = self._group("Reporting", layout)
        report_cb = WrappingCheckBox(
            "Include node analysis information for this node in the "
            "output tables and reports")
        report_cb.setChecked(bool(node.report_node_anal))
        report_cb.toggled.connect(
            lambda on: self.node_report_anal_changed.emit(node_id, on))
        fl.addRow(report_cb)
        if node.type_node == 2:
            entries = []
            for v in (node.phase or []):
                if v == -1:
                    entries.append(("C", float(v)))
                elif v == 0:
                    entries.append(("L", 0.0))
                else:
                    entries.append(("K", float(v)))
            self._phasing_group(layout, "node", node.id,
                                node.uses_phasing, entries)
        else:
            _gb, fl = self._group("Phasing", layout)
            self._row(fl, "Status",
                      "Not applicable to this node type")

    def _dependency_group(self, layout: QLayout | None, oid: int,
                          dependency_num: int, dep_type: str,
                          emit=None, kind: str = "node"):
        """Shared independent/locally-dependent/system-dependent/
        dependent-on-a-block master-element selector (Node/Block
        Properties Dependency tab -- not Hierarchy, see `show_hier`'s
        docstring for why that one stays read-only/absent). Semantics per
        `raptor.core.engine.dependency.resolve_dependency_node_id` and
        `cold_standby.py`: 0=independent, -1=locally dependent,
        -2=system dependent, >0 with dep_type=="RBDBlock"=dependent on
        that block id.

        `emit`: callable(oid, dependency_num, dep_type), defaults to
        `self.node_dep_changed.emit`. Blocks pass
        `self.block_dep_master_changed.emit`, routing the output to the
        right element kind's own signal instead of always Node's."""
        layout = _vbox(layout)
        emit = emit or self.node_dep_changed.emit
        gb, fl = self._group("Dependency", layout)
        r_indep = QRadioButton("Independent")
        r_local = QRadioButton("Locally dependent")
        r_sys = QRadioButton("System dependent")
        r_on = QRadioButton("Dependent on:")
        # Tooltips for the four dependency choices; wording follows the
        # dependency.py engine semantics cited above, plus the manual's
        # dependency chapter.
        r_indep.setToolTip(
            "Independent: answers to nothing but its own clocks. No "
            "other element's state can idle, hold or trigger it.")
        r_local.setToolTip(
            "Locally dependent: tied to this element's own downstream "
            "node. When that node's path goes down, this element is "
            "pulled into Idle (paused, failure clock stops) and resumes "
            "when the path is up again.")
        r_sys.setToolTip(
            "System dependent: tied to the whole model's up/down "
            "status (across every hierarchy). Down system = Idle here; "
            "up system = resume.")
        r_on.setToolTip(
            "Dependent on one named element (master): when THAT element "
            "goes down this element idles -- not failed, just paused, "
            "its own failure clock stops -- and it picks up where it "
            "left off when the master comes back.")
        if kind == "block":
            # A block draws its reaction from its own Effects mix
            # (`dependency.draw_dependency_action`); a node only idles.
            r_local.setToolTip(
                "Locally dependent: tied to this block's own downstream "
                "node. Each time that node goes down, the Effects (%) mix "
                "decides what happens to this block: nothing, Idle, PM or "
                "Failure. Idle pauses the block, and its failure clock "
                "stops, until the node is up again.")
            r_sys.setToolTip(
                "System dependent: tied to the whole model's up/down "
                "status (across every hierarchy). Each time the system "
                "goes down, the Effects (%) mix decides what happens to "
                "this block: nothing, Idle, PM or Failure. Idle pauses "
                "the block, and its failure clock stops, until the system "
                "is up again.")
            r_on.setToolTip(
                "Dependent on one named element (master). Each time the "
                "master goes down, the Effects (%) mix decides what happens "
                "to this block: nothing, Idle, PM or Failure. Idle pauses "
                "the block, and its failure clock stops, until the master "
                "comes back.")
        group = QButtonGroup(gb)
        for r in (r_indep, r_local, r_sys, r_on):
            group.addButton(r)
            fl.addRow(r)

        from raptor.gui.ui.element_picker import searchable
        combo = searchable(QComboBox())
        edit = combo.lineEdit()
        if edit is not None:
            edit.setPlaceholderText("Find a block…")
        blocks: list[tuple[int, str]] = []
        sec = self._rbd.sections.get("BLOCK_DATA") if self._rbd else None
        if sec is not None:
            for row in sec.rows:
                try:
                    bid = int(float(row.get("ID", "-1")))
                except (ValueError, KeyError):
                    continue
                name = row.get("blockName", "")
                # Whitespace-delimited rows can carry blank names; an
                # unnamed master is invalid input, so skip those entries.
                # ID 0 is the file's template row ("unnamed block"): as a
                # master it means "independent", so with it first in the
                # list the first click on "Dependent on:" jumped back.
                if bid <= 0 or not name or not name.strip():
                    continue
                blocks.append((bid, name))
        blocks.sort()

        def fill_combo() -> None:
            """Populate the master list on first use.

            Building ~3,500 QComboBox items is ~20-70 ms and it happened
            for every node/block selection, even though the combo is
            disabled unless "Dependent on:" is chosen (or the element
            already is). Lazy, so an independent element never pays it.
            """
            if combo.count():
                return
            for bid, name in blocks:
                label = f"{name} block - {bid:03d}"
                combo.addItem(label, bid)
                combo.setItemData(combo.count() - 1, label,
                                  Qt.ItemDataRole.ToolTipRole)

        # A saved dependency needs its current entry present immediately
        # (findData below), so only the common independent case is lazy.
        if dependency_num > 0:
            fill_combo()
        # The Inspector is narrow: let the combo take what is left after
        # the pick button instead of sizing to the longest block name.
        combo.setAccessibleName("Master block")
        combo.setSizeAdjustPolicy(
            QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        combo.setMinimumContentsLength(8)
        combo.setSizePolicy(QSizePolicy.Policy.Expanding,
                            QSizePolicy.Policy.Fixed)
        combo.currentIndexChanged.connect(
            lambda _index: combo.setToolTip(combo.currentText()))
        pick = QPushButton("Pick on canvas…")
        pick.setToolTip(
            "Choose the master block by clicking it on the canvas "
            "(Esc cancels). The list beside it still covers blocks on "
            "other levels.")
        pick.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Fixed)
        pick.clicked.connect(
            lambda _checked=False: self.dependency_master_pick_requested.emit(
                kind, oid))
        row = QWidget()
        row_layout = QHBoxLayout(row)
        row_layout.setContentsMargins(0, 0, 0, 0)
        row_layout.addWidget(combo, 1)
        row_layout.addWidget(pick)
        fl.addRow("", row)

        def populate() -> None:
            if dependency_num == -1:
                r_local.setChecked(True)
            elif dependency_num == -2:
                r_sys.setChecked(True)
            elif dependency_num > 0:
                r_on.setChecked(True)
                ci = combo.findData(dependency_num)
                if ci >= 0:
                    combo.setCurrentIndex(ci)
            else:
                r_indep.setChecked(True)
            combo.setEnabled(r_on.isChecked() and combo.count() > 0)
            combo.setToolTip(combo.currentText())

        def send() -> None:
            if r_on.isChecked():
                fill_combo()
            combo.setEnabled(r_on.isChecked() and combo.count() > 0)
            if r_indep.isChecked():
                emit(oid, 0, "")
            elif r_local.isChecked():
                emit(oid, -1, "")
            elif r_sys.isChecked():
                emit(oid, -2, "")
            elif r_on.isChecked() and combo.count():
                emit(oid, combo.currentData(), "RBDBlock")

        populate()
        for r in (r_indep, r_local, r_sys, r_on):
            r.toggled.connect(lambda checked: send() if checked else None)
        combo.activated.connect(
            lambda _i: send() if r_on.isChecked() else None)
        if not blocks:
            r_on.setEnabled(False)
            r_on.setToolTip("No blocks in this model")
