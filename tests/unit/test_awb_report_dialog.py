"""The summary the window shows after an AWB import or export."""
from __future__ import annotations

import pytest

pytest.importorskip("PySide6")

from PySide6.QtWidgets import QApplication, QMessageBox, QWidget  # noqa: E402

from raptor.core.fileio.awb import AwbReport  # noqa: E402
from raptor.gui import i18n  # noqa: E402
from raptor.gui.ui.file_io_mixin import FileIoMixin  # noqa: E402

pytestmark = pytest.mark.gui


@pytest.fixture
def show(monkeypatch):
    QApplication.instance() or QApplication([])
    seen = []
    monkeypatch.setattr(i18n, "exec_translated", lambda box: seen.append(
        (box.informativeText(), box.icon())))

    class Host(QWidget):
        _awb_report_lines = staticmethod(FileIoMixin._awb_report_lines)
        _show_awb_report = FileIoMixin._show_awb_report

    host = Host()

    def run(report):
        host._show_awb_report("t", report, "a.awb", wrote=False)
        return seen.pop()
    return run


def _report():
    return AwbReport("awb-to-rbds", "a.awb", "RAPTOR model")


def test_a_rejected_sidecar_is_in_the_visible_text(show):
    report = _report()
    report.reject_sidecar("a.awb.raptor.json was not used: changed")
    text, icon = show(report)
    assert "was not used" in text and "Every feature" not in text
    assert icon == QMessageBox.Icon.Warning


def test_any_warning_is_shown_with_the_losses(show):
    report = _report()
    report.warnings.append("two links were skipped")
    report.add("fault trees", 1)
    text, icon = show(report)
    assert "two links were skipped" in text and "1 kind(s)" in text
    assert icon == QMessageBox.Icon.Warning


def test_a_clean_conversion_says_so(show):
    text, icon = show(_report())
    assert text.startswith("Every feature")
    assert icon == QMessageBox.Icon.Information
