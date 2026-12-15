# -*- mode: python ; coding: utf-8 -*-
# PyInstaller spec for the RAPTOR Studio installers (all three OSes).
# Built from the repo root:  pyinstaller installer/raptor.spec --noconfirm
# Produces dist/raptor-studio/ (onedir bundle) plus, on macOS,
# dist/RAPTOR Studio.app.
import glob
import importlib.metadata
import os
import re
import sys
from pathlib import Path

ROOT = Path(SPECPATH).resolve().parent

manual_pdf = ROOT / "manual" / "raptor-studio-manual.pdf"
if not manual_pdf.is_file():
    raise SystemExit(
        "manual/raptor-studio-manual.pdf is missing -- run "
        "`python tools/build_manual_pdf.py --status published` or download "
        "the manual-pdf artifact before PyInstaller; the installer must "
        "carry the manual")

datas = [
    (str(manual_pdf), "manual"),
    (str(ROOT / "new_docs" / "images"), "new_docs/images"),
    (str(ROOT / "new_docs" / "models"), "new_docs/models"),
    # The File view's example-model thumbnails.
    (str(ROOT / "raptor" / "gui" / "resources" / "examples"),
     "raptor/gui/resources/examples"),
    # Qt Linguist catalogues (UI languages).
    (str(ROOT / "raptor" / "gui" / "locale"), "raptor/gui/locale"),

    # The AsciiDoc/Markdown sources the MCP server's read_doc/search_docs
    # return. The single-page HTML copies they used to sit beside are gone;
    # Help itself is new_docs/help-site.zip.
    (str(ROOT / "docs" / "KEYBOARD_SHORTCUTS.md"), "docs"),
    (str(ROOT / "docs" / "PROJECT_HEALTH.md"), "docs"),
    (str(ROOT / "docs" / "RBDS_FORMAT.md"), "docs"),
    (str(ROOT / "docs" / "IEC61078.md"), "docs"),
    (str(ROOT / "docs" / "ANALYTICAL.md"), "docs"),
    (str(ROOT / "docs" / "MCP.md"), "docs"),
    (str(ROOT / "docs" / "MCP-reference.md"), "docs"),
    (str(ROOT / "docs" / "formulas.adoc"), "docs"),
    (str(ROOT / "new_docs" / "book.adoc"), "new_docs"),
    (str(ROOT / "new_docs" / "chapters"), "new_docs/chapters"),
    # Our licences and the third-party notices, at the bundle root.
    (str(ROOT / "LICENSE"), "."),
    (str(ROOT / "LICENSES"), "LICENSES"),
    (str(ROOT / "NOTICE.md"), "."),
    (str(ROOT / "THIRD_PARTY_NOTICES.md"), "."),
    # The GNU texts the LGPL components (Qt/PySide6 ship none in their wheels;
    # the Windows GTK runtime) are distributed under.
    (str(ROOT / "installer" / "licenses"), "third_party_licenses/GNU"),
]


def _bundled_licences(roots=("PySide6", "weasyprint", "XlsxWriter")):
    """The licence files every bundled distribution ships in its metadata,
    as (source, third_party_licenses/<name>/...) datas: the dependency closure of
    `roots`, which is what the installers carry."""
    out, seen, todo = [], set(), list(roots)
    while todo:
        name = todo.pop()
        key = re.sub(r"[-_.]+", "-", name).lower()
        if key in seen:
            continue
        seen.add(key)
        try:
            dist = importlib.metadata.distribution(name)
        except importlib.metadata.PackageNotFoundError:
            continue
        for f in dist.files or ():
            if re.search(r"(licen[cs]e|copying|notice|authors)", f.name, re.I) \
                    and ".dist-info" in str(f):
                out.append((str(f.locate()), f"third_party_licenses/{dist.metadata['Name']}"))
        for req in dist.requires or ():
            if "extra ==" not in req:
                todo.append(re.split(r"[\s;<>=!\[~(]", req, maxsplit=1)[0])
    if not out:
        raise SystemExit("no dependency licence files found -- the installer "
                         "would ship without them")
    return out


help_site = ROOT / "new_docs" / "help-site.zip"
if not help_site.is_file():
    raise SystemExit(
        "new_docs/help-site.zip is missing -- run "
        "`python tools/setup_help.py`; the installer has no legacy Help "
        "fallback")
datas.append((str(help_site), "new_docs"))

datas += _bundled_licences()

# Qt's own qtbase_<locale>.qm: standard buttons ("Cancel", "OK") and file
# dialogs. The GUI looks for them beside its own catalogue, and at Qt's
# TranslationsPath; keep the path PySide6 uses so both work.
_qt_translations = Path(importlib.metadata.distribution("PySide6").locate_file(
    "PySide6/Qt/translations"))
datas += [(str(p), "PySide6/Qt/translations")
          for p in sorted(_qt_translations.glob("qtbase_*.qm"))]
binaries = []

# Windows only: WeasyPrint's PDF export needs the Pango/GLib stack that
# pip does not carry. The CI runner installs tschoonj's GTK3 runtime
# (64-bit, see release.yml); its DLLs are bundled into _gtk/ and registered by
# installer/entry.py at startup.
if sys.platform == "win32":
    gtk_dirs = [
        r"C:\Program Files\GTK3-Runtime Win64\bin",
        r"C:\Program Files (x86)\GTK3-Runtime Win64\bin",
    ]
    gtk_dlls = []
    for d in gtk_dirs:
        gtk_dlls += glob.glob(os.path.join(d, "*.dll"))
    if not gtk_dlls:
        raise SystemExit(
            "GTK3 runtime (64-bit) not found -- install gtk3-runtime-*-win64.exe from "
            "github.com/tschoonj/GTK-for-Windows-Runtime-Environment-Installer")
    # Analysis takes (source, destination folder) pairs.
    binaries += [(p, "_gtk") for p in gtk_dlls]
    # The GTK runtime's own licence texts, when the installer provides them.
    for d in gtk_dirs:
        share = Path(d).parent / "share" / "licenses"
        if share.is_dir():
            datas.append((str(share), "third_party_licenses/gtk-runtime"))

a = Analysis(
    [str(ROOT / "installer" / "entry.py")],
    pathex=[str(ROOT)],
    binaries=binaries,
    datas=datas,
    hiddenimports=["weasyprint"],
    # Qt modules the app does not use; keep QtWebEngine's deps
    # (QtQuick/QtQml/QtWebChannel/QtNetwork/QtPositioning/QtOpenGL).
    excludes=[
        "PySide6.Qt3DAnimation", "PySide6.Qt3DCore", "PySide6.Qt3DExtras",
        "PySide6.Qt3DInput", "PySide6.Qt3DLogic", "PySide6.Qt3DRender",
        "PySide6.QtBluetooth", "PySide6.QtCharts",
        "PySide6.QtDataVisualization", "PySide6.QtGraphs",
        "PySide6.QtGraphsWidgets", "PySide6.QtHelp",
        "PySide6.QtHttpServer", "PySide6.QtMultimedia",
        "PySide6.QtMultimediaWidgets", "PySide6.QtNetworkAuth",
        # QtPdf stays: Print renders the PDF report's pages with it.
        "PySide6.QtNfc", "PySide6.QtOpcUa",
        "PySide6.QtPdfWidgets", "PySide6.QtQuick3D",
        "PySide6.QtRemoteObjects", "PySide6.QtScxml", "PySide6.QtSensors",
        "PySide6.QtSerialBus", "PySide6.QtSerialPort",
        "PySide6.QtSpatialAudio", "PySide6.QtSql",
        "PySide6.QtStateMachine", "PySide6.QtTest",
        "PySide6.QtTextToSpeech", "PySide6.QtUiTools",
        "PySide6.QtVirtualKeyboard", "PySide6.QtWebSockets",
        "PySide6.QtXml",
    ],
    noarchive=False,
)
pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    exclude_binaries=True,
    name="raptor-studio",
    debug=False,
    strip=False,
    upx=False,
    console=False,
    # A startup failure shows a short error dialog, not a full traceback.
    # The release smoke bounds its wait, so a dialog cannot hang the job.
    disable_windowed_traceback=True,
    # Embedded in raptor-studio.exe; the installer's file-type entries point
    # at it too. Regenerate with installer/make_icons.py.
    icon=str(ROOT / "installer" / "raptor-studio.ico")
    if sys.platform == "win32" else None,
)

coll = COLLECT(
    exe,
    a.binaries,
    a.datas,
    strip=False,
    upx=False,
    name="raptor-studio",
)

if sys.platform == "darwin":
    app = BUNDLE(
        coll,
        name="RAPTOR Studio.app",
        icon=str(ROOT / "installer" / "raptor-studio.icns"),
        bundle_identifier="org.openpowershift.raptor-studio",
        info_plist={
            "NSHighResolutionCapable": True,
            "CFBundleDisplayName": "RAPTOR Studio",
            "LSMinimumSystemVersion": "13.0",
            # Finder's double-click / "Open with" for the two model formats.
            "CFBundleDocumentTypes": [
                {
                    "CFBundleTypeName": "RAPTOR Studio model",
                    "CFBundleTypeRole": "Editor",
                    "LSHandlerRank": "Owner",
                    "LSItemContentTypes": [
                        "org.openpowershift.raptor-studio.rbds"],
                },
                {
                    "CFBundleTypeName": "Raptor 7 model",
                    "CFBundleTypeRole": "Editor",
                    # Alternate: leave Raptor 7's claim on .rbd alone.
                    "LSHandlerRank": "Alternate",
                    "LSItemContentTypes": [
                        "org.openpowershift.raptor-studio.rbd"],
                },
            ],
            "UTExportedTypeDeclarations": [
                {
                    "UTTypeIdentifier": "org.openpowershift.raptor-studio.rbds",
                    "UTTypeDescription": "RAPTOR Studio model",
                    "UTTypeConformsTo": ["public.json", "public.data"],
                    "UTTypeTagSpecification": {
                        "public.filename-extension": ["rbds"]},
                },
                {
                    "UTTypeIdentifier": "org.openpowershift.raptor-studio.rbd",
                    "UTTypeDescription": "Raptor 7 model",
                    "UTTypeConformsTo": ["public.data"],
                    "UTTypeTagSpecification": {
                        "public.filename-extension": ["rbd"]},
                },
            ],
        },
    )
