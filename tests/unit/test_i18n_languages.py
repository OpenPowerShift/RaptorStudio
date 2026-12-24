"""The five shipped languages: fallback, sentences built at run time, layout."""
from __future__ import annotations

from pathlib import Path

import pytest
from PySide6.QtWidgets import QApplication, QLabel

from raptor.gui import i18n

LOCALE = Path(i18n.__file__).parent / "locale"
LOCALES = ("de", "es", "ja", "pt_BR", "zh_CN")


@pytest.fixture(scope="module")
def qapp():
    return QApplication.instance() or QApplication([])


@pytest.fixture
def language(qapp):
    """Install a language by code; English comes back afterwards."""
    try:
        yield lambda code: i18n.install(qapp, code)
    finally:
        i18n.install(qapp, "en")


@pytest.mark.parametrize("locale, native, expected", [
    ("de", "Deutsch", {
        ("Run", "Command"): "Ausführen", ("Model", "Page"): "Modell",
        ("Data", "Page"): "Daten", ("Preferences", "Gui"): "Einstellungen",
        ("Weak Link", "Gui"): "Schwachstelle", ("Spares", "Gui"): "Ersatzteile"}),
    ("es", "Español", {
        ("Run", "Command"): "Ejecutar", ("Model", "Page"): "Modelo",
        ("Data", "Page"): "Datos", ("Preferences", "Gui"): "Preferencias",
        ("Weak Link", "Gui"): "Eslabón débil", ("Spares", "Gui"): "Repuestos"}),
])
def test_german_and_spanish_are_shipped_and_translate_key_strings(
        language, locale, native, expected):
    assert dict(i18n.available_locales())[locale] == native
    assert language(locale) == locale
    for (source, context), text in expected.items():
        assert i18n.tr(source, context) == text
    assert i18n.tr("Not translated anywhere", "Command") == \
        "Not translated anywhere"


@pytest.mark.parametrize("system, shipped", [
    ("de_AT", "de"), ("de_CH", "de"), ("es_MX", "es"), ("es_ES", "es"),
    ("pt_PT", "pt_BR"), ("ja_JP", "ja"), ("zh_TW", "zh_CN")])
def test_a_regional_locale_uses_the_shipped_catalogue_of_its_language(
        language, system, shipped):
    assert language(system) == shipped


@pytest.mark.parametrize("locale, expected", [
    ("de", "Nicht verfügbar"), ("es", "No disponible"),
    ("pt_BR", "Indisponível"), ("zh_CN", "不可用"), ("ja", "使用不可")])
def test_a_disabled_commands_reason_is_translated(language, locale, expected):
    language(locale)
    text = i18n.translate_source(
        "Save (Ctrl+S)\n\nUnavailable: open or create a model first.")
    assert expected in text
    assert "create a model" not in text


@pytest.mark.parametrize("locale, expected", [
    ("de", "Vorgabe wiederherstellen (100%)"),
    ("es", "Restaurar el valor predeterminado (100%)")])
def test_a_template_with_its_own_brackets_is_not_a_label_with_a_unit(
        language, locale, expected):
    language(locale)
    assert i18n.translate_source("Restore the default (100%)") == expected


@pytest.mark.parametrize("locale", LOCALES)
def test_text_joined_from_sentences_is_translated_whole_or_not_at_all(
        language, locale):
    language(locale)
    known = "Save (Ctrl+S)\n\nUnavailable: open or create a model first."
    assert i18n.translate_source(known) != known
    mixed = "The model. Not a sentence the catalogue holds."
    assert i18n.translate_source(mixed) == mixed


@pytest.mark.parametrize("locale", LOCALES)
def test_every_metric_tooltip_is_translated(language, locale):
    from raptor.api.insight import palette
    language(locale)
    for text in palette.gui_texts():
        if " " in text and len(text) > 20:
            assert i18n._known("Gui", text), text


@pytest.mark.parametrize("locale", LOCALES)
def test_no_translation_invents_a_placeholder(locale):
    """An invented placeholder shows on screen as "%3"."""
    import re
    import xml.etree.ElementTree as ET
    root = ET.parse(LOCALE / f"raptor_{locale}.ts").getroot()
    marks = re.compile(r"%\d|%n|\{\w+\}")
    bad = []
    for message in root.iter("message"):
        source = message.findtext("source") or ""
        if message.get("numerus") == "yes":
            continue
        want = set(marks.findall(source))
        got = set(marks.findall(message.findtext("translation") or ""))
        if got - want:
            bad.append(source)
    assert not bad


def test_a_label_set_after_the_window_was_translated_follows_the_language(
        language, qapp):
    from PySide6.QtWidgets import QVBoxLayout, QWidget
    language("de")
    window = QWidget()
    label = QLabel("Preferences")
    QVBoxLayout(window).addWidget(label)
    i18n.translate_widgets(window)
    assert label.text() == "Einstellungen"
    label.setText("Results")
    assert label.text() == "Ergebnisse"
    window.deleteLater()


def test_ribbon_labels_widen_together_for_longer_words(language, qapp):
    from PySide6.QtWidgets import QSpinBox, QVBoxLayout, QWidget
    from raptor.gui.ui.ribbon_builders import _FieldLabel, _labeled_box
    group = QWidget()
    lay = QVBoxLayout(group)
    for text in ("Links", "Labels"):
        lay.addWidget(_labeled_box(text, QSpinBox(), 76))
    labels = group.findChildren(_FieldLabel)
    assert {label.width() for label in labels} == {76}
    labels[0].setText("A much longer label than the English one")
    assert labels[0].width() >= labels[0].sizeHint().width()
    assert labels[1].width() == labels[0].width()
    labels[0].setText("Links")
    assert {label.width() for label in labels} == {76}


def test_a_reason_joins_a_translated_tip_in_the_same_language(language, qapp):
    from PySide6.QtGui import QAction
    from raptor.gui.commands import CommandRegistry
    language("de")
    action = QAction()
    action.setToolTip("Speichern (Ctrl+S)")
    for _again in range(2):
        CommandRegistry._explain(action, False, "open or create a model first")
        assert "Unavailable" not in action.toolTip()
        assert action.toolTip().count("Nicht verfügbar") == 1
    CommandRegistry._explain(action, True, "")
    assert action.toolTip() == "Speichern (Ctrl+S)"


def test_a_numbered_name_is_not_the_start_of_a_longer_word(language):
    """ "Param%1" once read the translated "Parameter" as itself."""
    language("de")
    assert i18n.translate_source("Param2") == "Param. 2"
    assert i18n.translate_source("Parametervariation…") == "Parametervariation…"


@pytest.mark.parametrize("locale", ["ja", "zh_CN"])
def test_latin_text_keeps_its_font_in_cjk_languages(language, locale, qapp):
    """A family that is not installed is drawn by its first substitute."""
    from PySide6.QtGui import QFont, QFontInfo
    language("en")
    before = QFontInfo(QFont("sans-serif")).family()
    language(locale)
    assert QFontInfo(QFont("sans-serif")).family() == before
