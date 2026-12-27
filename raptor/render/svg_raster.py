"""A PNG of an SVG picture, for an image annotation with a colour effect.

Transparent colour, brightness, contrast and greyscale work on pixels, so an
SVG gets a PNG beside it while one of them is on. The SVG stays the
annotation's picture; the PNG is kept in the model so that a renderer
without Qt can draw the result.

Qt draws it. Text in an SVG needs a `QGuiApplication`, so a caller without
one (the API, the MCP server) gets the work done in a separate process, as
`raptor.api.render` does for diagrams.
"""
from __future__ import annotations

import subprocess
import sys
from pathlib import Path
from typing import Any

if __name__ == "__main__":      # run as a script: find the package
    sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from raptor.core import images as im  # noqa: E402

_TIMEOUT_S = 60


def draw(svg: bytes) -> bytes:
    """The SVG as PNG bytes. Needs a running `QGuiApplication`."""
    from PySide6.QtCore import QBuffer, QByteArray, QIODevice, QRectF
    from PySide6.QtGui import QImage, QPainter
    from PySide6.QtSvg import QSvgRenderer
    clean, width, height = im.clean_svg(svg)
    renderer = QSvgRenderer(QByteArray(clean))
    if not renderer.isValid():
        raise im.ImageError("the SVG cannot be drawn")
    k = im.RASTER_EDGE / max(width, height)
    w, h = max(1, round(width * k)), max(1, round(height * k))
    picture = QImage(w, h, QImage.Format.Format_ARGB32_Premultiplied)
    picture.fill(0)
    painter = QPainter(picture)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)
    renderer.render(painter, QRectF(0, 0, w, h))
    painter.end()
    buffer = QBuffer()
    buffer.open(QIODevice.OpenModeFlag.WriteOnly)
    picture.save(buffer, "PNG")     # type: ignore[call-overload]
    return bytes(buffer.data().data())


def _draw_anywhere(svg: bytes) -> bytes:
    module = sys.modules.get("PySide6.QtGui")
    if module is not None and module.QGuiApplication.instance() is not None:
        return draw(svg)
    from raptor.api.render import qt_available
    if not qt_available():
        raise im.ImageError(
            "colour effects on an SVG need PySide6, which is not installed")
    try:
        done = subprocess.run([sys.executable, str(Path(__file__).resolve())],
                              input=svg, capture_output=True,
                              timeout=_TIMEOUT_S, check=False)
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise im.ImageError(f"the SVG could not be drawn: {exc}") from exc
    if done.returncode or not done.stdout:
        raise im.ImageError("the SVG could not be drawn")
    return done.stdout


def sync_raster(entry: dict[str, Any], images: dict[str, Any]) -> None:
    """Give an SVG annotation the PNG its colour effects need, or take it
    away when it has none. New pictures join `images`."""
    record = images.get(str(entry.get("image") or ""))
    if not isinstance(record, dict) or record.get("type") != im.SVG \
            or not im.has_pixel_effect(entry):
        entry.pop("raster", None)
        return
    if entry.get("raster") in images:
        return
    svg = im.picture_bytes(str(entry["image"]), record)
    if svg is None:
        return
    key, made = im.import_image(_draw_anywhere(svg))
    images[key] = made
    entry["raster"] = key


def _main() -> int:
    import os
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    from PySide6.QtGui import QGuiApplication
    app = QGuiApplication(sys.argv[:1])
    try:
        sys.stdout.buffer.write(draw(sys.stdin.buffer.read()))
    except im.ImageError as exc:
        print(exc, file=sys.stderr)
        return 1
    del app
    return 0


if __name__ == "__main__":
    raise SystemExit(_main())
