"""Embedded selectable-field Expression Builder pane."""
from __future__ import annotations

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QComboBox, QGridLayout, QHBoxLayout, QLabel, QLineEdit, QPushButton,
    QSpinBox, QStackedWidget, QWidget,
)

from raptor.core.debug.expr import CONTEXT_FIELDS, REF_FIELDS
from raptor.core.debug.model_index import ModelIndex
from raptor.core.debug.refs import (
    ACTIVE_STATES, MISSION_STATES, SYSTEM_COLOURS, ElementKind,
)
from raptor.gui.i18n import tr
from raptor.gui.ui.element_picker import searchable
from raptor.gui.ui.expr_editor import state_swatch_icon

_SUBJECTS = [
    ("Block", ElementKind.BLOCK), ("Node", ElementKind.NODE),
    ("Event", ElementKind.EVENT), ("Hierarchy", ElementKind.HIER),
    ("Link", ElementKind.LINK), ("Resource", ElementKind.RESOURCE),
    ("Spare pool", ElementKind.SPARE_POOL), ("System", "system"),
    ("Phase", "phase"), ("Time", "time"), ("Run", "run"),
    ("Runs", "runs"), ("Event count", "event_count"),
    ("Capacity", "capacity"),
]

# Hierarchy fields offered by the builder (property path + type).
_HIER_FIELDS = [
    ("status", "Out status", "state", ElementKind.HIER),
    ("in_status", "In status", "state", ElementKind.NODE),
    ("out_status", "Out node status", "state", ElementKind.NODE),
    ("failed", "Failed block count", "number", None),
    ("active", "Active state", "active", None),
    ("name", "Name", "text", None),
    ("path", "Path", "text", None),
]


def _as_kind(subject) -> ElementKind | None:
    if str(subject) in ("system", "phase", "capacity", "time", "run",
                        "runs", "event_count"):
        return None
    try:
        return ElementKind(str(subject))
    except ValueError:
        return None


def ref_call(ref, index: ModelIndex) -> str:
    """Readable constructor expression for one element/named ref."""
    kind = ref.kind
    if kind is ElementKind.LINK:
        from_ref = ref.from_ref
        to_ref = ref.to_ref
        if from_ref is not None and to_ref is not None:
            info = index.link_info(ref)
            ordinal = info.call_ordinal if info is not None else 0
            return (f"link({ref_call(from_ref, index)}, "
                    f"{ref_call(to_ref, index)}, {ordinal})")
    import json
    if kind in (ElementKind.RESOURCE, ElementKind.SPARE_POOL):
        return f'{kind.value}({json.dumps(ref.name)})'
    if kind is ElementKind.PHASE:
        return f"phase.index == {ref.id}"
    if kind is ElementKind.NODE and index.node_types.get(int(ref.id)) in (4, 5):
        hid = index.element_hier.get(ref.key, 0)
        h_ref = index.hierarchy_ref(hid)
        if h_ref is not None:
            hinfo = index.hiers.get(hid) or {}
            if int(ref.id) == int(hinfo.get("in_id", 0)):
                return ref_call(h_ref, index) + ".in"
            return ref_call(h_ref, index) + ".out"
    label = ref.label()
    if label in index.duplicate_labels:
        return f"{kind.value}({ref.id})"
    return f'{kind.value}({json.dumps(label)})'


class ExpressionBuilderPane(QWidget):
    """Choose a field, operator and value; insert into the editor."""

    insert_field = Signal(str)
    insert_condition = Signal(str)
    help_requested = Signal()

    def __init__(self, parent: QWidget | None = None):  # noqa: PLR0915
        super().__init__(parent)
        self._index: ModelIndex | None = None
        self._capacity = False
        self._field_specs: list[dict] = []
        lay = QGridLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setHorizontalSpacing(6)
        lay.setVerticalSpacing(4)
        title = QLabel(tr("Builder"))
        title.setObjectName("SectionNote")
        lay.addWidget(title, 0, 0, 1, 6)
        self.help_button = QPushButton("?")
        self.help_button.setToolTip(tr("Open Expression help (F1)"))
        self.help_button.setAccessibleName(tr("Expression help"))
        self.help_button.clicked.connect(self.help_requested)
        lay.addWidget(self.help_button, 0, 5, 1, 1, Qt.AlignmentFlag.AlignRight)

        lay.addWidget(QLabel(tr("Field:")), 1, 0)
        self.subject_combo = QComboBox()
        self.subject_combo.setAccessibleName(tr("Builder subject"))
        for label, value in _SUBJECTS:
            self.subject_combo.addItem(tr(label), value)
        lay.addWidget(self.subject_combo, 1, 1)
        self.target_combo = searchable(QComboBox())
        self.target_combo.setAccessibleName(tr("Builder target"))
        lay.addWidget(self.target_combo, 1, 2)
        self.field_combo = QComboBox()
        self.field_combo.setAccessibleName(tr("Builder property"))
        lay.addWidget(self.field_combo, 1, 3)
        self.subject_combo.currentIndexChanged.connect(self._subject_changed)
        self.target_combo.currentIndexChanged.connect(self._refresh_fields)
        self.field_combo.currentIndexChanged.connect(self._refresh_value)

        lay.addWidget(QLabel(tr("Compare:")), 2, 0)
        self.op_combo = QComboBox()
        self.op_combo.setAccessibleName(tr("Builder comparison"))
        lay.addWidget(self.op_combo, 2, 1)
        self.value_stack = QStackedWidget()
        self.combo_value = QComboBox()
        self.combo_value.setAccessibleName(tr("Builder state or option value"))
        self.number_value = QSpinBox()
        self.number_value.setRange(-1_000_000_000, 1_000_000_000)
        self.number_value.setDecimals(3) if hasattr(self.number_value, "setDecimals") else None
        self.number_edit = QLineEdit("0")
        self.number_edit.setAccessibleName(tr("Builder numeric value"))
        self.text_value = QLineEdit()
        self.text_value.setAccessibleName(tr("Builder text value"))
        self.value_stack.addWidget(self.combo_value)
        num_page = QWidget()
        nl = QHBoxLayout(num_page)
        nl.setContentsMargins(0, 0, 0, 0)
        nl.addWidget(self.number_edit)
        self.value_stack.addWidget(num_page)
        self.value_stack.addWidget(self.text_value)
        lay.addWidget(self.value_stack, 2, 2, 1, 2)

        lay.addWidget(QLabel(tr("Join:")), 3, 0)
        self.join_combo = QComboBox()
        self.join_combo.addItem("AND", "and")
        self.join_combo.addItem("OR", "or")
        self.join_combo.setAccessibleName(tr("Join with existing expression"))
        lay.addWidget(self.join_combo, 3, 1)
        self.insert_field_button = QPushButton(tr("Insert field"))
        self.insert_condition_button = QPushButton(tr("Insert condition"))
        self.insert_field_button.clicked.connect(self._emit_field)
        self.insert_condition_button.clicked.connect(self._emit_condition)
        lay.addWidget(self.insert_field_button, 3, 2)
        lay.addWidget(self.insert_condition_button, 3, 3)
        self.note = QLabel("")
        self.note.setObjectName("SectionNote")
        self.note.setWordWrap(True)
        self.note.setVisible(False)
        lay.addWidget(self.note, 4, 0, 1, 6)
        lay.setColumnStretch(2, 1)
        lay.setColumnStretch(3, 1)
        self._subject_changed()

    def set_context(self, index: ModelIndex | None,
                    capacity_analysis: bool | None = None) -> None:
        self._index = index
        self._capacity = bool(index.capacity_analysis if index is not None
                              and capacity_analysis is None
                              else capacity_analysis)
        self._subject_changed()

    # -- field selection ----------------------------------------------
    def _subject_changed(self) -> None:
        subject = _as_kind(self.subject_combo.currentData())
        idx = self._index
        self.target_combo.blockSignals(True)
        self.target_combo.clear()
        show_target = subject is not None
        self.target_combo.setVisible(show_target)
        if subject is not None and idx is not None:
            for ref in idx.kind_refs(subject):
                if subject in (ElementKind.RESOURCE, ElementKind.SPARE_POOL) \
                        or ref.key in idx.visible_keys:
                    self.target_combo.addItem(idx.label_for(ref), ref)
        self.target_combo.blockSignals(False)
        self._refresh_fields()

    def _refresh_fields(self) -> None:  # noqa: C901
        raw_subject = self.subject_combo.currentData()
        subject = _as_kind(raw_subject)
        show_key = str(raw_subject) if subject is None else None
        self.field_combo.blockSignals(True)
        self.field_combo.clear()
        self._field_specs = []
        if show_key in ("system", "phase", "capacity"):
            for name, fld in CONTEXT_FIELDS.get(show_key, {}).items():
                if show_key == "capacity" and not self._capacity:
                    continue
                self.field_combo.addItem(name, name)
                self._field_specs.append({
                    "path": name, "label": name, "type": fld.type_name.lower(),
                    "kind": None})
        elif show_key == "time":
            self.field_combo.addItem("time", "time")
            self._field_specs.append({"path": "", "label": "time",
                                      "type": "number", "kind": None})
        elif show_key in ("run", "runs", "event_count"):
            self.field_combo.addItem(show_key, show_key)
            self._field_specs.append({"path": "", "label": subject,
                                      "type": "number", "kind": None})
        elif subject is ElementKind.HIER:
            for path, label, typ, kind in _HIER_FIELDS:
                self.field_combo.addItem(tr(label), path)
                self._field_specs.append({"path": path, "label": label,
                                          "type": typ, "kind": kind})
        elif isinstance(subject, ElementKind):
            fields = dict(REF_FIELDS.get(subject, {}))
            if subject is ElementKind.NODE and not self._capacity:
                fields.pop("flow", None)
            labels = {
                "state": tr("State"), "status": tr("Status"),
                "active": tr("Active phase"), "name": tr("Name"),
                "path": tr("Path"), "flow": tr("Flow"),
                "failed": tr("Failed count"),
                "available": tr("Available"), "busy": tr("In use"),
                "waiting": tr("Waiting"),
                "emergency_orders": tr("Emergency orders"),
                "stock": tr("Stock"), "on_order": tr("On order"),
            }
            for name, fld in fields.items():
                self.field_combo.addItem(labels.get(name, name), name)
                self._field_specs.append({
                    "path": name, "label": name,
                    "type": fld.type_name.lower(),
                    "kind": None, "family": fld.type_name.lower()})
        self.field_combo.blockSignals(False)
        self._refresh_value()

    def _current(self) -> dict:
        i = self.field_combo.currentIndex()
        if 0 <= i < len(self._field_specs):
            return self._field_specs[i]
        return {"path": "", "label": "", "type": "text", "kind": None}

    def _refresh_value(self) -> None:  # noqa: C901, PLR0912
        spec = self._current()
        typ = spec.get("type", "text")
        self.op_combo.clear()
        self.combo_value.clear()
        if typ in ("state", "active", "colour", "mission", "text", "integers", "number"):
            pass
        # Normalise type names from FieldInfo ("State", "Number", "Text"…).
        raw_subject = self.subject_combo.currentData()
        subject = _as_kind(raw_subject)
        family = ""
        if typ == "state":
            if subject in (ElementKind.NODE, ElementKind.EVENT,
                           ElementKind.LINK):
                family = subject.value
            elif subject is ElementKind.HIER:
                kind = spec.get("kind")
                family = kind.value if kind is not None else "node"
            elif spec.get("kind") is not None:
                family = spec["kind"].value
            else:
                family = subject.value if subject is not None else "node"
        elif typ in ("active", "colour", "mission"):
            family = typ
        self._family = family
        self._type = typ
        if typ in ("number", "integer", "integers"):
            for label, op in (("==", "=="), ("!=", "!="), ("<", "<"),
                              ("<=", "<="), (">", ">"), (">=", ">=")):
                self.op_combo.addItem(label, op)
            self.value_stack.setCurrentIndex(1)
            if str(raw_subject) in ("run", "runs", "event_count") \
                    and self.number_edit.text().strip() in ("", "0"):
                self.number_edit.setText("1")
            self.number_edit.setVisible(True)
            self.number_value.setVisible(False)
        elif typ == "text":
            for label, op in (("is", "=="), ("is not", "!=")):
                self.op_combo.addItem(label, op)
            self.value_stack.setCurrentIndex(2)
        else:
            for label, op in (("is", "=="), ("is not", "!=")):
                self.op_combo.addItem(label, op)
            self.value_stack.setCurrentIndex(0)
            if family in ("active", "colour", "mission"):
                values = {"active": ACTIVE_STATES, "colour": SYSTEM_COLOURS,
                          "mission": MISSION_STATES}[family]
                for token in values:
                    self.combo_value.addItem(
                        state_swatch_icon(family, token), token, token)
            elif family:
                kind = ElementKind(family)
                from raptor.gui.ui.breakpoint_labels import state_pairs
                for label, token in state_pairs(kind):
                    self.combo_value.addItem(
                        state_swatch_icon(family, token), label, token)
        field_expr = self._field_expr()
        self.insert_field_button.setEnabled(field_expr is not None)
        self.insert_condition_button.setEnabled(
            field_expr is not None
            and (typ in ("text",) or self.combo_value.count() > 0
                 or typ in ("number", "integer", "integers")))
        self._sync_note(field_expr, typ)

    def _sync_note(self, field_expr: str | None, typ: str) -> None:
        if not hasattr(self, "note"):
            return
        raw_subject = self.subject_combo.currentData()
        subject = _as_kind(raw_subject)
        msg = ""
        if self._index is None:
            msg = tr("Open a model to use the Builder.")
        elif field_expr is None:
            if str(raw_subject) == "capacity" and not self._capacity:
                msg = tr("Capacity Analysis is off — enable it in Project "
                         "Settings to build capacity conditions.")
            elif subject is not None and self.target_combo.currentData() is None:
                kind_label = {
                    ElementKind.BLOCK: tr("block"),
                    ElementKind.NODE: tr("node"),
                    ElementKind.EVENT: tr("event"),
                    ElementKind.HIER: tr("hierarchy"),
                    ElementKind.LINK: tr("link"),
                    ElementKind.RESOURCE: tr("resource pool"),
                    ElementKind.SPARE_POOL: tr("spare pool"),
                    ElementKind.PHASE: tr("phase"),
                }.get(subject, subject.value)
                msg = tr("This model has no selectable {kind}.").format(
                    kind=kind_label)
            else:
                msg = tr("Choose a field and target to build a condition.")
        elif typ in ("state", "active", "colour", "mission") \
                and self.combo_value.count() == 0:
            msg = tr("No values are available for this field.")
        self.note.setText(msg)
        self.note.setVisible(bool(msg))

    # -- expression construction --------------------------------------
    def _field_expr(self) -> str | None:
        raw_subject = self.subject_combo.currentData()
        subject = _as_kind(raw_subject)
        show_key = str(raw_subject) if subject is None else None
        idx = self._index
        if idx is None:
            return None
        spec = self._current()
        path = spec.get("path", "")
        if show_key == "time":
            return "time"
        if show_key in ("run", "runs", "event_count"):
            return str(show_key)
        if show_key == "capacity":
            if not self._capacity:
                return None
            return f"capacity.{path}"
        if show_key in ("system", "phase"):
            return f"{show_key}.{path}"
        ref = self.target_combo.currentData()
        if ref is None:
            return None
        base = ref_call(ref, idx)
        if subject is ElementKind.HIER:
            mapping = {
                "status": ".status", "in_status": ".in.status",
                "out_status": ".out.status", "failed": ".failed",
                "active": ".active", "name": ".name", "path": ".path",
            }
            return base + mapping.get(path, "." + path)
        return f"{base}.{path}" if path else base

    def _value_literal(self) -> str:
        import json
        typ = getattr(self, "_type", "text")
        if typ in ("number", "integer", "integers"):
            raw = self.number_edit.text().strip()
            try:
                return str(int(float(raw))) if float(raw).is_integer() \
                    else repr(float(raw))
            except ValueError:
                return "0"
        if typ == "text":
            return json.dumps(self.text_value.text())
        token = self.combo_value.currentData()
        if token is None:
            token = self.combo_value.currentText()
        from raptor.core.debug.expr import state_literal
        return state_literal(str(token))

    def _emit_field(self) -> None:
        expr = self._field_expr()
        if expr:
            self.insert_field.emit(expr)
        else:
            self._sync_note(expr, getattr(self, "_type", "text"))

    def _emit_condition(self) -> None:
        expr = self._field_expr()
        if not expr:
            self._sync_note(expr, getattr(self, "_type", "text"))
            return
        op = self.op_combo.currentData() or "=="
        self.insert_condition.emit(f"{expr} {op} {self._value_literal()}")
