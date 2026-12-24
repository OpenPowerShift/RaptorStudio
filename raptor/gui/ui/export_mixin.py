"""Exports from the main window: PDF, workbook, SVG and bitmap, clipboard copy.

Expects on `self`: the window's docks, `_rbd` and `_statusbar`."""
from __future__ import annotations


from raptor.gui.ui import msgbox
from raptor.gui.ui.qtcompat import req
import os
from typing import TYPE_CHECKING, Any
from pathlib import Path
from PySide6.QtCore import (QSize, Qt)
from PySide6.QtGui import (QPainter, QPixmap)
from PySide6.QtCore import QRectF
from PySide6.QtWidgets import (
    QApplication, QFileDialog,
)

from raptor.gui.ui import filedialogs as fdg
from raptor.gui.ui.export_files import qt_file, replacing, try_export




if TYPE_CHECKING:
    from PySide6.QtWidgets import QMainWindow as _Base
    import PySide6.QtWidgets
    import raptor.gui.ui.diagram
    import raptor.gui.ui.results
else:
    _Base = object


class ExportMixin(_Base):
    """Exports from the main window: PDF, workbook, SVG and bitmap, clipboard copy."""

    if TYPE_CHECKING:      # pragma: no cover - typing only
        # What this mixin needs from the host (checked by mypy, so a typo or a removed
        # member is an error here rather than an AttributeError at run time).
        # `x: Any  # really T | None` marks an attribute the host sets to None first and
        # fills in later: declaring it as `T` would be wrong and `T | None` would force
        # a None check at every use, so it stays Any with its real type noted.
        _BITMAP_SCALE: int
        _current_file: str | None
        def _default_save_path(self, file_name: str) -> str: ...
        _diagram_dock: raptor.gui.ui.diagram.DiagramDock
        _export_in_progress: bool
        _rbd: Any  # really raptor.core.fileio.rbd.RbdFile | None
        _results: raptor.gui.ui.results.ResultsDock
        _statusbar: PySide6.QtWidgets.QStatusBar

    #: The one Export window's file types (U22): the label, the handler, and
    #: the extension. Export Tables (pick which tables) keeps its own window.
    EXPORT_TYPES: tuple[tuple[str, str, str], ...] = (
        ("PDF report (*.pdf)", "_export_pdf", ".pdf"),
        ("Excel workbook of the tables (*.xlsx)", "_export_workbook_xlsx", ".xlsx"),
        ("OpenDocument spreadsheet of the tables (*.ods)", "_export_workbook_ods", ".ods"),
        ("Diagram as SVG (*.svg)", "_export_diagram_svg", ".svg"),
        ("Diagram as PNG (*.png)", "_export_bitmap", ".png"),
    )

    def _export_any(self) -> None:
        """File ▸ Export…: one save window; the file type chosen (or the
        name's extension) says what is written."""
        if self._rbd is None:
            return
        filters = ";;".join(label for label, _h, _e in self.EXPORT_TYPES)
        path, chosen = fdg.getSaveFileName(
            self, "Export", self._default_save_path(".pdf"), filters)
        if not path:
            return
        handler, ext = export_choice(self.EXPORT_TYPES, path, chosen)
        if not path.lower().endswith(ext):
            path += ext
        getattr(self, handler)(path=path)

    def _export_pdf(self, path: str | None = None):
        if self._rbd is None:
            return
        from raptor.gui.ui.printing import _prompt_export_options
        # The report (`report_pdf`, laid out by `raptor.api.report_html`);
        # Print sends the same report to the printer. Same section picker.
        from raptor.gui.ui.report_pdf import export_pdf
        opts = _prompt_export_options(self, "Export PDF")
        if opts is None:
            return
        default = self._default_save_path(".pdf")
        if path is None:
            path, _ = fdg.getSaveFileName(
                self, "Export PDF", default, "PDF files (*.pdf)")
        if not path:
            return
        QApplication.setOverrideCursor(Qt.CursorShape.WaitCursor)
        self._export_in_progress = True
        try:
            self._diagram_dock.view.write_back_to_rbd(self._rbd)
            export_pdf(self, path, opts)
        except Exception as e:
            # Export drives weasyprint + file I/O; without this
            # handler a failure produced no dialog and, crossing the Qt
            # slot boundary, could take the process (and the unsaved
            # model) down with no trace.
            msgbox.critical(
                self, "Export PDF Failed",
                f"Could not export the PDF:\n\n{e}")
            self._statusbar.showMessage("PDF export failed", 8000)
            return
        finally:
            self._export_in_progress = False
            QApplication.restoreOverrideCursor()
        self._statusbar.showMessage(f"PDF saved: {Path(path).name}",
                                    6000)

    def _export_tables(self):
        """File > Export > Export Tables...: the model's tables and a run's
        result tables as CSV, text or a spreadsheet."""
        from raptor.gui.ui.tables_dialog import open_export_tables_dialog
        open_export_tables_dialog(self)

    def _export_awb(self, path: str | None = None, *, dry_run: bool = False):
        """File ▸ Export to Availability Workbench…: write/preview .awb."""
        if self._rbd is None:
            return
        stem = Path(self._current_file).stem if self._current_file else "model"
        if path is None and dry_run:
            path = str(Path(self._current_file).with_suffix(".awb")) \
                if self._current_file else stem + ".awb"
        elif path is None:
            path, _ = fdg.getSaveFileName(
                self, "Export Availability Workbench Project",
                self._default_save_path(".awb"), "Availability Workbench projects (*.awb)")
        if not path:
            return
        if not str(path).lower().endswith(".awb"):
            path += ".awb"
        from raptor.api import awb as awb_api
        QApplication.setOverrideCursor(Qt.CursorShape.WaitCursor)
        self._export_in_progress = True
        try:
            self._diagram_dock.view.write_back_to_rbd(self._rbd)
            report = awb_api.export(
                req(self._rbd), path, source=self._current_file or "",
                write=not dry_run)
        except Exception as exc:  # noqa: BLE001 - report the file, not a crash
            msgbox.critical(
                self, "Export Failed",
                f"Could not write the Availability Workbench project:\n\n{exc}")
            self._statusbar.showMessage("AWB export failed", 8000)
            return
        finally:
            self._export_in_progress = False
            QApplication.restoreOverrideCursor()
        show = getattr(self, "_show_awb_report", None)
        if show is not None:
            show("Availability Workbench export", report, path,
                 wrote=not dry_run)
        self._statusbar.showMessage(
            "AWB export preview" if dry_run
            else f"AWB project saved: {Path(path).name}", 8000)

    def _preview_awb(self):
        """File ▸ Check Availability Workbench export…: report only."""
        self._export_awb(dry_run=True)

    def _export_awb_normalized(self):
        """File ▸ Export Reduced AWB Model…: matched RAPTOR + AWB pair."""
        if self._rbd is None:
            return
        path, _ = fdg.getSaveFileName(
            self, "Save Reduced RAPTOR Model",
            self._default_save_path(".awb.rbds"),
            "RAPTOR Studio Models (*.rbds)")
        if not path:
            return
        norm = Path(path if str(path).lower().endswith(".rbds")
                    else path + ".rbds")
        awb = norm.with_name(norm.name[:-5] + ".awb")
        from raptor.api import awb as awb_api
        QApplication.setOverrideCursor(Qt.CursorShape.WaitCursor)
        self._export_in_progress = True
        try:
            self._diagram_dock.view.write_back_to_rbd(self._rbd)
            reduced, actions = awb_api.normalize(req(self._rbd))
            awb_api.save_normalized(reduced, norm)
            report = awb_api.export(reduced, awb,
                                    source=self._current_file or "")
        except Exception as exc:  # noqa: BLE001
            msgbox.critical(self, "Export Failed",
                            f"Could not write the reduced AWB pair:\n\n{exc}")
            self._statusbar.showMessage("AWB normalized export failed", 8000)
            return
        finally:
            self._export_in_progress = False
            QApplication.restoreOverrideCursor()
        report.notes.extend(f"normalized: {a}" for a in actions)
        show = getattr(self, "_show_awb_report", None)
        if show is not None:
            show("Reduced AWB model export", report, str(awb), wrote=True)
        self._statusbar.showMessage(f"Reduced AWB pair saved: {awb.name}", 8000)

    def _export_workbook_xlsx(self, path: str | None = None):
        """File > Export Excel Workbook...: one .xlsx of the default tables."""
        self._export_workbook(".xlsx", path)

    def _export_workbook_ods(self, path: str | None = None):
        """File > Export OpenDocument Spreadsheet...: the same as .ods."""
        self._export_workbook(".ods", path)

    def _export_workbook(self, ext: str, path: str | None = None):
        """The model's tables and the latest run's result tables (the Export
        Tables dialog's default choice) as ONE workbook, after a Save dialog.
        The file-type list offers both types, starting on `ext`."""
        if self._rbd is None:
            return
        from raptor.api.table_export import safe_stem, write_tables_workbook
        from raptor.api.tables import catalogue, collect
        from raptor.gui.ui.tables_dialog import gather
        rbd, bundle, model_path, name = gather(self)
        keys = [i.key for i in catalogue(rbd, bundle)
                if i.default and i.available]
        start = (str(Path(model_path).parent) if model_path
                 else os.getcwd())
        default = os.path.join(start, f"{safe_stem(name)}_tables{ext}")
        if path is None:
            path = fdg.ask_spreadsheet_path(
                self, "Export Excel Workbook" if ext == ".xlsx"
                else "Export OpenDocument Spreadsheet", default)
        if not path:
            return
        QApplication.setOverrideCursor(Qt.CursorShape.WaitCursor)
        try:
            info = (self._results.run_info(rbd, model=name,
                                           file=model_path or "")
                    if bundle is not None else None)
            with replacing(path) as part:
                write_tables_workbook(collect(rbd, bundle, keys), part,
                                      model_name=name, info=info)
        except Exception as e:      # file I/O: never let it cross the slot
            msgbox.critical(self, "Export Failed",
                            f"Could not write the workbook:\n\n{e}")
            self._statusbar.showMessage("Workbook export failed", 8000)
            return
        finally:
            QApplication.restoreOverrideCursor()
        self._statusbar.showMessage(f"Saved {path}", 8000)

    def _export_diagram_svg(self, path: str | None = None):
        """Export the CURRENTLY DISPLAYED hierarchy level as a scalable
        vector file -- reuses the exact same content-rect measurement
        and QPainter render call the PDF report uses for its diagram
        pages (`report_pdf.py`), just targeting a `QSvgGenerator` paint
        device instead of an image. No
        options dialog (unlike Print/Export PDF): a diagram export has
        exactly one sensible output, the view as it stands, no
        section-picker/title-block choices to make."""
        if self._rbd is None:
            return
        from PySide6.QtSvg import QSvgGenerator
        default = self._default_save_path(".svg")
        if path is None:
            path, _ = fdg.getSaveFileName(
                self, "Export Diagram SVG", default, "SVG files (*.svg)")
        if not path:
            return
        v = self._diagram_dock.view
        # Measure the content rect live from the scene's own items: the
        # cached `_content_rect` is only refreshed on a full scene rebuild
        # and goes stale after ad hoc drags (its own docstring), which
        # would render exported elements off-centre inside the viewBox
        # and could crop links.
        src = v.export_rect()
        w = max(int(src.width()), 1)
        h = max(int(src.height()), 1)
        gen = QSvgGenerator()
        gen.setSize(QSize(w, h))
        gen.setViewBox(QRectF(0, 0, w, h))
        gen.setTitle(Path(self._current_file).stem
                    if self._current_file else "RAPTOR Studio diagram")
        painter = QPainter()
        try:
            with qt_file(path) as device:
                gen.setOutputDevice(device)
                if not painter.begin(gen):
                    raise OSError(device.errorString())
                try:
                    # No grid: `QGraphicsScene.render` paints everything in
                    # the scene and has no item filter, so the world-sized
                    # `_GridBackground` -- an on-screen editing aid -- was
                    # baked into every exported SVG.
                    with v.labels_forced(), v.grid_hidden():
                        v.scene().render(
                            painter, QRectF(0, 0, w, h), QRectF(src),
                            Qt.AspectRatioMode.IgnoreAspectRatio)
                finally:
                    painter.end()
        except OSError:
            # Report the failure instead of silently producing no file.
            msgbox.critical(
                self, "Export Diagram Failed",
                f"Could not write the SVG to:\n\n{path}")
            self._statusbar.showMessage("Diagram SVG export failed", 8000)
            return
        except Exception as e:
            msgbox.critical(
                self, "Export Diagram Failed",
                f"Could not render the diagram:\n\n{e}")
            self._statusbar.showMessage("Diagram SVG export failed", 8000)
            return
        self._statusbar.showMessage(
            f"Diagram SVG saved: {Path(path).name}", 6000)

    def _render_scene_png(self, rect: QRectF, scale: int | None = None) \
            -> QPixmap:
        """Render `rect` of the diagram scene into a supersampled QPixmap.

        DELEGATED to `raptor.render.scene_pixmap`, which the headless
        render worker also calls. The two copies had diverged in three
        ways that all changed the output image, most importantly semantic
        zoom: this version forced labels, the worker's did not, so the same
        diagram could export with or without element labels depending on
        which door rendered it.

        The shared helper also applies the worker's edge cap, which this
        version lacked -- that cap is what stops a large `itemsBoundingRect()`
        (the canvas is infinite) from trying to allocate a multi-gigabyte
        pixmap.

        Background prefers the view's `backgroundBrush()`, which is how the
        grid and themed background are actually installed, falling back to
        the viewport palette."""
        from raptor.render.scene_pixmap import render_scene_to_pixmap
        return render_scene_to_pixmap(
            self._diagram_dock.view, rect,
            scale=(scale or self._BITMAP_SCALE))

    def _export_bitmap(self, path: str | None = None):
        if self._rbd is None:
            return
        if path is None:
            from raptor.gui.i18n import tr
            dlg = QFileDialog(self, tr("Save Diagram as PNG", "Gui"))
            dlg.setAcceptMode(QFileDialog.AcceptMode.AcceptSave)
            dlg.setOption(QFileDialog.Option.DontUseNativeDialog, True)
            fdg.theme_file_dialog(dlg)
            dlg.setNameFilter("PNG Images (*.png)")
            dlg.selectFile("diagram.png")
            if not dlg.exec() or not dlg.selectedFiles():
                return
            path = dlg.selectedFiles()[0]
        if not path:
            return
        # Full model rect (content), supersampled — never the
        # infinite-canvas world sceneRect (multi-GB pixmap -> OOM).
        view = self._diagram_dock.view
        # measured now: the cached `_content_rect` predates the notes and
        # any edit since the level was opened
        # no editing grid, as the SVG export
        with view.grid_hidden():
            pm = self._render_scene_png(view.export_rect())

        def write() -> None:
            with qt_file(path) as device:
                if not pm.save(device, "PNG"):  # type: ignore[call-overload]
                    raise OSError(device.errorString())
        if not try_export(self, path, write):
            return
        self._statusbar.showMessage(
            f"Saved diagram bitmap ({pm.width()}×{pm.height()}) — {path}")

    def _copy_view_to_clipboard(self):
        """Copy the CURRENT VIEWPORT (what you see) to the clipboard as
        a high-resolution PNG."""
        if self._rbd is None:
            return
        view = self._diagram_dock.view
        source = view.mapToScene(view.viewport().rect()).boundingRect()
        pm = self._render_scene_png(source)
        QApplication.clipboard().setPixmap(pm)
        self._statusbar.showMessage(
            f"Copied view to clipboard ({pm.width()}×{pm.height()} px)")


def export_choice(types: tuple[tuple[str, str, str], ...], path: str,
                  chosen: str) -> tuple[str, str]:
    """(handler, extension) for a name typed in the Export window: the
    name's own extension wins (typing report.xlsx means a workbook), else
    the file type picked in the list, else the first type."""
    lower = path.lower()
    for _label, handler, ext in types:
        if lower.endswith(ext):
            return handler, ext
    for label, handler, ext in types:
        if label == chosen:
            return handler, ext
    return types[0][1], types[0][2]
