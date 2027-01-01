"""Print and Export PDF: the options dialog they share, and Print itself.

Both go through `_prompt_export_options` (which sections, the title block,
the page orientation) and then `report_pdf`, which makes one PDF report;
Print sends that report's pages to the printer. So a printed report and an
exported one are the same document."""
from __future__ import annotations

from pathlib import Path
from typing import Any

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QCheckBox, QComboBox, QDialog, QFormLayout, QGroupBox, QHBoxLayout, QLabel,
    QLineEdit, QPushButton, QSpinBox, QVBoxLayout)

from raptor.api.report_plan import SECTIONS, USE_CASES, use_case, use_case_of
from raptor.gui.i18n import tr
from raptor.gui.ui.modality import exec_dialog


def _default_project_name(win) -> str:
    """The open file's own name, as the title block's Project default.

    Better than a blank field (which is all this used to ever show) and
    better than a global setting, since a printout is attributable to
    the model it came from."""
    path = getattr(win, "_current_file", None)
    if path:
        stem = Path(path).stem
        if stem:
            return stem
    rbd = getattr(win, "_rbd", None)
    stem = Path(str(getattr(rbd, "file_name", "") or "")).stem
    if stem:
        return stem
    return "NewModel"


def _apply_print_title_block(win, name: str, revision: str,
                             date: str) -> None:
    """Persist the title block onto the OPEN MODEL, so a second print
    (or a colleague's print of the same file) carries the same
    attribution.

    Stored on the `RbdFile` rather than in QSettings: it describes this
    model, and two models open side by side must not overwrite each
    other's title block. It rides in `.rbds` (the `project_meta` key);
    a legacy `.rbd` has nowhere to put it, so it is simply not saved
    there -- same precedent as annotations and `display_unit`."""
    rbd = getattr(win, "_rbd", None)
    if rbd is None:
        return
    meta = {"name": name, "revision": revision, "date": date}
    if getattr(rbd, "project_meta", None) == meta:
        return
    rbd.project_meta = meta
    win._mark_dirty()


def collect_raw_report_sections(win) -> list[tuple[str, list[str], int]]:
    """`(title, lines, total_lines)` for each non-empty raw report view --
    End of Run, Final Results, Interim Cost. The text is the engine's
    report output as written, not reflowed. The one collector: the PDF
    report takes its raw reports from here. It reads `win._results`
    privates; that is the contract between the Results dock and the
    report.

    `lines` is bounded by the dock's own preview guard (the End-of-Run
    report is O(runs x elements)); `total_lines` is the report's real
    length, so the report's "first N of M lines" note is honest. A Results
    dock that predates `raw_report_lines` (tests use a stub) falls back to
    its view text, which then IS the whole section.
    """
    out = []
    # No point reading past what the report itself lays out.
    from raptor.api.report_html import RAW_LINES
    results = win._results
    views = dict(getattr(results, "_raw_views", {}) or {})
    interim = getattr(results, "_interim_cost_view", None)
    if interim is not None:
        views["Interim Cost"] = interim
    getter = getattr(results, "raw_report_lines", None)
    for name, view in views.items():
        if name != "Interim Cost" and getter is not None:
            lines, total = getter(name, max_lines=RAW_LINES)
            if lines:
                out.append((f"Raw Report — {name}", lines, total))
            continue
        text = view.toPlainText()
        if text.strip():
            lines = text.splitlines()
            out.append((f"Raw Report — {name}", lines, len(lines)))
    return out



class SectionPicker(QGroupBox):
    """What the report is for, and the sections that it has. A use case ticks
    its sections; ticking others makes it a choice of one's own."""

    def __init__(self, has_results: bool) -> None:
        super().__init__("Include")
        self._has_results = has_results
        layout = QVBoxLayout(self)
        self.use_case = QComboBox()
        self.use_case.setAccessibleName("What the report is for")
        for case in USE_CASES:
            self.use_case.addItem(tr(case.title), case.key)
        self.use_case.addItem(tr("My own choice"), "")
        row = QHBoxLayout()
        label = QLabel("Use:")
        label.setBuddy(self.use_case)
        row.addWidget(label)
        row.addWidget(self.use_case, 1)
        layout.addLayout(row)
        self.purpose = QLabel()
        self.purpose.setObjectName("SectionNote")
        self.purpose.setWordWrap(True)
        self.purpose.setMinimumWidth(400)
        layout.addWidget(self.purpose)
        self.checks: dict[str, QCheckBox] = {}
        self.tiles = QSpinBox()
        columns = QHBoxLayout()
        layout.addLayout(columns)
        half = (len(SECTIONS) + 1) // 2
        for i, section in enumerate(SECTIONS):
            if i % half == 0:
                column = QVBoxLayout()
                column.setAlignment(Qt.AlignmentFlag.AlignTop)
                columns.addLayout(column, 1)
            box = QCheckBox(tr(section.title))
            box.setEnabled(has_results or not section.needs_run)
            what = tr(section.holds)
            box.setToolTip(what[:1].upper() + what[1:] + "." if box.isEnabled()
                           else tr("Run a simulation first"))
            box.toggled.connect(self._ticked)
            column.addWidget(box)
            self.checks[section.key] = box
            if section.key == "model":
                column.addLayout(self._tiles_row(box))
        self.use_case.currentIndexChanged.connect(self._chosen)
        self.use_case.setCurrentIndex(
            0 if has_results else self.use_case.findData("describe"))
        self._chosen()

    def _tiles_row(self, box: QCheckBox) -> QHBoxLayout:
        # Raptor 7's Print Window dialog: "specify the number of pages to
        # print the window across". 1 shrinks to fit; more cuts a large
        # diagram into strips at one readable scale.
        row = QHBoxLayout()
        row.setContentsMargins(20, 0, 0, 0)
        row.addWidget(QLabel("Pages across:"))
        self.tiles.setRange(1, 20)
        self.tiles.setToolTip(
            "Tile a large diagram across this many pages, each "
            "printed at the same legible scale, instead of "
            "shrinking the whole thing onto one page")
        self.tiles.setEnabled(False)
        row.addWidget(self.tiles)
        row.addStretch(1)
        box.toggled.connect(self.tiles.setEnabled)
        return row

    def sections(self) -> list[str]:
        return [k for k, box in self.checks.items() if box.isChecked()]

    def _chosen(self) -> None:
        """A use case was picked: tick what it holds."""
        key = self.use_case.currentData()
        if key:
            case = use_case(key)
            for name, box in self.checks.items():
                box.blockSignals(True)
                box.setChecked(box.isEnabled() and name in case.sections)
                box.blockSignals(False)
            self.tiles.setEnabled(self.checks["model"].isChecked())
            self.purpose.setText(tr(case.purpose))
        else:
            self.purpose.setText(tr("The sections ticked below."))

    def _ticked(self) -> None:
        """A section was ticked: name the use case that it makes, if any."""
        key = use_case_of(self.sections(), self._has_results)
        self.use_case.blockSignals(True)
        self.use_case.setCurrentIndex(self.use_case.findData(key))
        self.use_case.blockSignals(False)
        self.purpose.setText(tr(use_case(key).purpose if key else
                                "The sections ticked below."))


def _prompt_export_options(win, title: str, *,
                           can_attach: bool = False) -> dict | None:
    """Shared section picker for Print and Export PDF -- one place so
    both cover the same full set of result surfaces instead of drifting
    apart. Returns None on Cancel."""
    import time as _time

    has_results = bool(getattr(win._results, "_report_data", None))
    dlg = QDialog(win)
    dlg.setWindowTitle(title)
    outer = QVBoxLayout(dlg)

    picker = SectionPicker(has_results)
    outer.addWidget(picker)

    meta_box = QGroupBox("Title block")
    mform = QFormLayout(meta_box)
    # Pre-fill from the OPEN FILE, not from a global QSettings blob.
    # `project_meta` was read here and never written anywhere in the
    # tree, so Project and Revision opened blank on every launch and the
    # title block -- the thing that makes a printout attributable -- was
    # permanently missing its identifying content. The natural default
    # for "Project" is the file's own name, which we have; and the edits
    # belong with the model (see the save side in
    # `_apply_print_title_block`).
    saved = dict(getattr(win._rbd, "project_meta", None) or {})
    name_edit = QLineEdit(saved.get("name") or _default_project_name(win))
    rev_edit = QLineEdit(saved.get("revision", ""))
    date_edit = QLineEdit(saved.get("date") or _time.strftime("%Y-%m-%d"))
    mform.addRow("Project:", name_edit)
    mform.addRow("Revision:", rev_edit)
    mform.addRow("Date:", date_edit)
    outer.addWidget(meta_box)

    # The default page orientation.
    orient_box = QGroupBox("Page")
    oform = QFormLayout(orient_box)
    orient = QComboBox()
    # Portrait by default: a wide table, a diagram or report text gets a
    # landscape page of its own whichever is chosen.
    orient.addItem("Portrait", "portrait")
    orient.addItem("Landscape", "landscape")
    oform.addRow("Orientation:", orient)
    outer.addWidget(orient_box)
    attach = QCheckBox("Include the model file in the PDF")
    attach.setToolTip(
        "Whoever gets the PDF can then open the model and run it. Leave this "
        "off for a reader who may not have the model.")
    attach.setVisible(can_attach)       # paper cannot carry a file
    outer.addWidget(attach)

    buttons = QHBoxLayout()
    from raptor.gui.ui.dialog_help import add_help_button
    add_help_button(dlg, buttons)
    ok = QPushButton("OK")
    ok.setDefault(True)
    cancel = QPushButton("Cancel")
    ok.clicked.connect(dlg.accept)
    cancel.clicked.connect(dlg.reject)
    buttons.addStretch(1)
    buttons.addWidget(cancel)
    buttons.addWidget(ok)
    outer.addLayout(buttons)

    if exec_dialog(dlg) != QDialog.DialogCode.Accepted:
        return None
    opts: dict[str, Any] = {key: cb.isChecked()
                            for key, cb in picker.checks.items()}
    opts["attach_model"] = can_attach and attach.isChecked()
    opts["name"] = name_edit.text()
    opts["revision"] = rev_edit.text()
    opts["date"] = date_edit.text()
    opts["diagram_tiles"] = picker.tiles.value()
    opts["orientation"] = orient.currentData() or "portrait"
    # Write the title block back onto the model so it sticks (it was
    # read-only-from-a-key-nobody-wrote before, so it never did).
    _apply_print_title_block(win, opts["name"], opts["revision"],
                             opts["date"])
    return opts


def export_pdf(win, path: str, opts: dict) -> None:
    """Export PDF (see `report_pdf`)."""
    from raptor.gui.ui.report_pdf import export_pdf as _export
    _export(win, path, opts)


def open_print_dialog(win) -> None:
    """Ribbon "Print…" / Ctrl+P entry point: the Export PDF report, sent
    to the printer page by page (`report_pdf.print_report`)."""
    if win._rbd is None:
        return
    opts = _prompt_export_options(win, "Print")
    if opts is None:
        return
    from PySide6.QtPrintSupport import QPrintDialog, QPrinter
    printer = QPrinter(QPrinter.PrinterMode.HighResolution)
    pd = QPrintDialog(printer, win)
    pd.setWindowTitle("Print")
    if pd.exec() != QPrintDialog.DialogCode.Accepted:
        return
    win._diagram_dock.view.write_back_to_rbd(win._rbd)
    from raptor.gui.ui.export_files import try_export
    from raptor.gui.ui.report_job import ReportCancelled
    from raptor.gui.ui.report_pdf import (
        export_pdf as save_pdf, page_ranges, paper_of, print_report)
    chosen = _print_file(printer)

    def send() -> None:
        if chosen:
            # The report is a PDF already. Sent through the printer, its
            # pages became pictures: minutes of work, and hundreds of MB.
            save_pdf(win, chosen, {**opts, "paper": paper_of(printer)},
                     title="Print", pages=page_ranges(printer))
        else:
            print_report(win, printer, opts)
    try:
        if not try_export(win, chosen or printer.printerName(), send):
            return
    except ReportCancelled:
        win._statusbar.showMessage("Printing cancelled", 8000)
        return
    win._statusbar.showMessage(
        f"PDF saved: {Path(chosen).name}" if chosen else "Sent to printer",
        8000)


def _print_file(printer: Any) -> str:
    """The PDF file that "Print to file" names, or "" for a printer. On
    Windows that option writes the printer's own language, not a PDF, so
    only a name that ends in .pdf is one there."""
    import sys
    name = printer.outputFileName()
    if sys.platform == "win32" and not name.lower().endswith(".pdf"):
        return ""
    return name
