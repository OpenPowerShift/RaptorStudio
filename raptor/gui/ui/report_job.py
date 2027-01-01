"""The progress window of Print and Export PDF, and the work behind it.

A large model's report takes a minute. What needs the window (drawing the
diagrams, sending pages to the printer) is done a piece at a time here, and
the window repaints between the pieces; the rest runs on a worker thread,
or, for the PDF itself, in a process of its own, which gives its memory back
when it ends.
"""
from __future__ import annotations

from collections.abc import Callable, Sequence
from pathlib import Path
from typing import Any

from PySide6.QtCore import QCoreApplication, QEventLoop, Qt, QTimer
from PySide6.QtWidgets import QProgressDialog, QWidget

from raptor.gui import i18n

#: How often a waiting job looks for Cancel and for the end of the work.
_POLL_MS = 50


class ReportCancelled(Exception):
    """Cancel was pressed: nothing was written or printed after it."""


class ReportJob:
    """One Print or Export PDF, from the first step to the last.

    Use it as a context manager. Each method raises `ReportCancelled` once
    Cancel has been pressed. The window is application modal: the model must
    stay as it is until the report is made."""

    def __init__(self, parent: QWidget | None, title: str) -> None:
        self._dialog = QProgressDialog(parent)
        self._dialog.setWindowTitle(i18n.tr(title))
        self._dialog.setCancelButtonText(i18n.tr("Cancel"))
        self._dialog.setRange(0, 0)
        self._dialog.setMinimumWidth(420)
        self._dialog.setMinimumDuration(0)
        self._dialog.setAutoClose(False)
        self._dialog.setAutoReset(False)
        self._dialog.setWindowModality(Qt.WindowModality.ApplicationModal)

    def __enter__(self) -> ReportJob:
        self._dialog.show()
        return self

    def __exit__(self, *_exc: object) -> None:
        self._dialog.close()
        self._dialog.deleteLater()

    def step(self, text: str, done: int = 0, total: int = 0) -> None:
        """Say what is being done: piece `done` of `total`, or a moving bar
        when the length is not known. The window repaints."""
        label = i18n.tr(text)
        if total:
            label = f"{label} {done:,} / {total:,}"
        self._dialog.setLabelText(label)
        self._dialog.setRange(0, total)
        self._dialog.setValue(done)
        QCoreApplication.processEvents()
        self._check()

    def _check(self) -> None:
        if self._dialog.wasCanceled():
            raise ReportCancelled

    def _wait(self, finished: Callable[[], bool]) -> None:
        loop = QEventLoop(self._dialog)
        timer = QTimer(loop)
        timer.setInterval(_POLL_MS)
        timer.timeout.connect(
            lambda: loop.quit()
            if finished() or self._dialog.wasCanceled() else None)
        timer.start()
        if not finished():
            loop.exec()
        timer.stop()
        loop.deleteLater()

    def in_thread(self, work: Callable[[], Any]) -> Any:
        """What `work` returns; it runs off the GUI thread and must not use
        Qt. After Cancel its result is dropped."""
        from raptor.gui.ui.window_support import WorkerThread
        out: dict[str, Any] = {}

        def run() -> None:
            try:
                out["result"] = work()
            except BaseException as exc:  # noqa: BLE001 - raised below
                out["error"] = exc
        thread = WorkerThread(target=run, daemon=True, name="report")
        thread.start()
        self._wait(lambda: not thread.is_alive())
        # It reads the model, which may change once this job has ended.
        thread.join()
        self._check()
        if "error" in out:
            raise out["error"]
        return out["result"]

    def write_pdf(self, document: str, path: str | Path, folder: str | Path,
                  pages: Sequence[tuple[int, int]] | None = None) -> None:
        """`report_html.write_pdf` in its own process. Cancel stops it."""
        import multiprocessing
        from raptor.api.report_html import write_pdf_process
        from raptor.core.engine.runner import MP_CONTEXT
        source = Path(folder) / "report.html"
        source.write_text(document, encoding="utf-8")
        context: Any = multiprocessing.get_context(MP_CONTEXT)
        ours, theirs = context.Pipe(duplex=False)
        worker = context.Process(
            target=write_pdf_process, daemon=True, name="report-pdf",
            args=(str(source), str(path), str(folder), pages, theirs))
        worker.start()
        theirs.close()              # so a dead worker reads as the end
        try:
            self._wait(lambda: not worker.is_alive() or ours.poll())
            self._check()
            try:
                problem = ours.recv()
            except EOFError:
                worker.join()
                problem = f"the PDF writer stopped (code {worker.exitcode})"
            if problem:
                raise OSError(problem)
            # The file is complete. The process is ended below, not waited
            # for: giving back its memory took it seconds.
        finally:
            if worker.is_alive():
                worker.terminate()
                worker.join()
            ours.close()
