#!/usr/bin/env python3
"""Build the Swallowtail brand pack, the splash logo and the app icon.

    python brand/build_brand.py

Writes ``brand/svg/*.svg`` and ``brand/png/*.png``, copies the square logo to
``raptor/gui/resources/raptor_logo.png`` (the splash screen and the manual
cover read it) and the app icon to ``raptor_icon.png`` beside it. Needs only
PySide6, already an app dependency. After changing the icon, also run
``python installer/make_icons.py``.

All lettering is converted to outlines, so no SVG needs a font installed.
The scene is drawn in the coordinates of the 1254 x 1254 square logo;
``manual/theme/make_cover.py`` crops the arch out of it, so the arch must
stay where it is. The ring covers the ragged edges of the sky and hills, so
no clip path is needed.
"""
from __future__ import annotations

import os
import re
import shutil
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QRectF, Qt
from PySide6.QtGui import (QFont, QFontDatabase, QGuiApplication, QImage,
                           QPainter, QPainterPath)
from PySide6.QtSvg import QSvgRenderer

HERE = Path(__file__).resolve().parent
RESOURCES = HERE.parent / "raptor" / "gui" / "resources"
SPLASH = RESOURCES / "raptor_logo.png"
APP_ICON = RESOURCES / "raptor_icon.png"

MIDNIGHT = "#05051a"
WHITE = "#ffffff"
NAVY = "#0b2340"
MUTED_DARK = "#a79fc4"    # secondary text on midnight
MUTED_LIGHT = "#5d7080"   # secondary text on white
#: Dawn gradient: the ring, and "tail" on dark.
DAWN = ("#ea316c", "#f65943", "#fa923d")
#: The same run darkened until every stop reads on white (4.5:1).
DAWN_DEEP = ("#c2185b", "#c8372b", "#b45309")

# --- lettering ------------------------------------------------------------


def outline(text: str, weight: str, size: float, tracking: float = 0.0,
            family: str = "SpaceGrotesk") -> tuple[str, QRectF]:
    """`text` in one of the brand fonts as SVG path data with its baseline at y=0
    and its left ink edge at x=0, plus its ink box."""
    font_id = QFontDatabase.addApplicationFont(
        str(HERE / "fonts" / f"{family}-{weight}.ttf"))
    font = QFont(QFontDatabase.applicationFontFamilies(font_id)[0])
    font.setWeight({"Regular": QFont.Weight.Normal, "Medium": QFont.Weight.Medium,
                    "SemiBold": QFont.Weight.DemiBold, "Bold": QFont.Weight.Bold}[weight])
    font.setHintingPreference(QFont.HintingPreference.PreferNoHinting)
    font.setPixelSize(1000)
    font.setLetterSpacing(QFont.SpacingType.AbsoluteSpacing, tracking * 1000)
    raw = QPainterPath()
    raw.addText(0, 0, font, text)
    left, k = raw.boundingRect().left(), size / 1000
    out, i = [], 0
    while i < raw.elementCount():
        e = raw.elementAt(i)
        n = 3 if e.isCurveTo() else 1
        pts = [raw.elementAt(i + j) for j in range(n)]
        out.append(("M" if e.isMoveTo() else "C" if e.isCurveTo() else "L")
                   + " ".join(f"{(p.x - left) * k:.2f} {p.y * k:.2f}"
                              for p in pts))
        i += n
    box = raw.boundingRect()
    return "".join(out), QRectF(0, box.top() * k, box.width() * k,
                                box.height() * k)


def path(d: str, fill: str, x: float = 0, y: float = 0) -> str:
    return f'<path transform="translate({x:.2f} {y:.2f})" fill="{fill}" d="{d}"/>'


def gradient(gid: str, x1: float, x2: float, colours) -> str:
    stops = "".join(f'<stop offset="{i / (len(colours) - 1):g}" stop-color="{c}"/>'
                    for i, c in enumerate(colours))
    return (f'<linearGradient id="{gid}" gradientUnits="userSpaceOnUse" '
            f'x1="{x1:g}" y1="0" x2="{x2:g}" y2="0">{stops}</linearGradient>')


# --- the swallows at dusk ------------------------------------------------

# Half a barn swallow from above, flying up the page, body axis on x=0.
# Beak and head / arm to wrist / hand to wing tip / trailing edge / flank /
# outer tail streamer / inner edge back to the fork.
RIGHT = [
    "C3 -134 8 -128 13 -122", "C21 -114 26 -108 29 -98", "C33 -85 44 -79 62 -80",
    "C82 -81 102 -90 126 -90", "C206 -90 270 -24 314 82",
    "C260 20 204 -8 150 -14", "C108 -19 62 0 45 44",
    "C37 66 29 92 27 118", "C25 160 58 248 90 346", "C56 262 33 200 0 170",
]
#: Shorter, thicker streamers for the icon, where fine tips disappear.
STURDY = [*RIGHT[:8], "C24 164 62 236 100 316", "C62 264 32 214 0 190"]
START = (0.0, -143.0)


def numbers(text: str) -> list[float]:
    return [float(v) for v in re.findall(r"-?\d+(?:\.\d+)?", text)]


def swallow(left: float = 1.0, right: float = 1.0, half: list[str] = RIGHT) -> str:
    """The outline; `left` and `right` foreshorten each wing, for banking."""
    def bend(x: float, k: float) -> float:
        return x if abs(x) < 40 else (40 + (abs(x) - 40) * k) * (1 if x > 0 else -1)

    segments, at = [], START
    for step in half:
        n = numbers(step)
        pts = [(n[i], n[i + 1]) for i in range(0, 6, 2)]
        segments.append((at, pts))
        at = pts[-1]
    out = [f"M{START[0]:g} {START[1]:g}"]
    for index, (_, pts) in enumerate(segments):
        k = right if 2 < index < 7 else 1
        out.append("C" + " ".join(f"{bend(x, k):.1f} {y:g}" for x, y in pts))
    for index in range(len(segments) - 1, -1, -1):
        start, (c1, c2, _) = segments[index]
        k = left if 2 < index < 7 else 1
        out.append("C" + " ".join(f"{bend(-x, k):.1f} {y:g}" for x, y in (c2, c1, start)))
    return "".join(out) + "Z"


def put(x: float, y: float, k: float, angle: float, left: float = 1, right: float = 1,
        half: list[str] = RIGHT, colour: str = MIDNIGHT) -> str:
    return (f'<path fill="{colour}" transform="translate({x:g} {y:g}) rotate({angle:g}) '
            f'scale({k:g})" d="{swallow(left, right, half)}"/>')


RING = ("M180.2 725A468 468 0 1 1 1063.8 725H1044.6"
        "A450 450 0 1 0 199.4 725Z")
#: The dark body of the arch, and the lit sky above the hills' feet.
BODY = "M190 725A459 459 0 1 1 1054 725Z"
SKY = "M163.5 592A459 459 0 1 1 1080.5 592Z"
#: Amber rather than pale yellow, so the sun sits behind the swallow.
SUN = "#ffb457"
RIDGE = "M163 566 262 538 380 572 498 588 622 562 742 587 842 544 962 580 1081 552V640H163Z"
FRONT = "M163 612 300 590 452 630 640 604 800 636 948 602 1081 620 1054 725H190Z"
#: The others: x, y, size, heading, left wing, right wing.
OTHERS = ((366, 284, .135, 46, 1, .74), (290, 366, .11, 51, .88, 1),
          (264, 458, .085, 43, .95, .85), (858, 246, .08, 39, 1, .8),
          (922, 330, .105, 47, .84, 1))
#: The near bird: x, y, size, heading, left wing, right wing.
LEAD = (650, 374, .6, 44, 1, .84)

SCENE_DEFS = (
    '<linearGradient id="sky" gradientUnits="userSpaceOnUse" x1="0" y1="120"'
    ' x2="0" y2="575">'
    '<stop offset="0" stop-color="#1e0b3c"/><stop offset=".176" stop-color="#2b104d"/>'
    '<stop offset=".396" stop-color="#4f1561"/><stop offset=".571" stop-color="#861f68"/>'
    '<stop offset=".725" stop-color="#be276e"/><stop offset=".835" stop-color="#de3067"/>'
    '<stop offset="1" stop-color="#f63f64"/></linearGradient>'
    '<radialGradient id="glow" gradientUnits="userSpaceOnUse" cx="0" cy="0" r="432"'
    ' gradientTransform="translate(622 600) scale(1.1 1)">'
    '<stop offset="0" stop-color="#ff9f40"/><stop offset=".25" stop-color="#ff8f3f"/>'
    '<stop offset=".45" stop-color="#ff683c" stop-opacity=".85"/>'
    '<stop offset=".65" stop-color="#f3404c" stop-opacity=".55"/>'
    '<stop offset=".83" stop-color="#e2275c" stop-opacity=".17"/>'
    '<stop offset="1" stop-color="#9a2488" stop-opacity="0"/></radialGradient>'
    + gradient("ring", 154, 1090, ("#e73271", "#eb3465", "#f04050", "#f65f42",
                                   "#f97b3d", "#fa8c3d", "#fa923d")))


def scene() -> str:
    """One near swallow, others arriving, in square-logo coordinates."""
    return "".join((
        f'<path fill="{MIDNIGHT}" d="{BODY}"/>',
        f'<path fill="url(#sky)" d="{SKY}"/><path fill="url(#glow)" d="{SKY}"/>',
        f'<circle cx="636" cy="566" r="44" fill="{SUN}"/>',
        f'<path fill="#1b0e40" d="{RIDGE}"/><path fill="{MIDNIGHT}" d="{FRONT}"/>',
        *(put(*bird) for bird in (*OTHERS, LEAD)),
        f'<path fill="url(#ring)" d="{RING}"/>'))


def scene_mono(colour: str) -> str:
    return ("".join(put(*bird, colour=colour) for bird in (*OTHERS, LEAD))
            + f'<path fill="{colour}" d="{RING}"/>')


# --- lockup parts ---------------------------------------------------------


def wordmark(size: float, ink: str, accent: str = "url(#dawn)",
             dawn=DAWN) -> tuple[str, float, str]:
    """"Swallowtail" with its baseline at y=0. Returns (svg, width, gradient):
    the gradient runs over "tail" only."""
    a, abox = outline("Swallow", "Bold", size, -0.025)
    b, bbox = outline("tail", "Regular", size, -0.015)
    x = abox.width() + 0.055 * size
    return (path(a, ink) + path(b, accent, x), x + bbox.width(),
            gradient("dawn", 0, bbox.width(), dawn))


WAVES = (("M10 30Q30 20 50 30T90 30", 0), ("M10 50Q30 60 50 50T90 50", 1),
         ("M10 70Q30 60 50 70T90 70", 2))


def ops_mark(scale: float, x: float, y: float, colours) -> str:
    """OpenPowerShift's three waves, unaltered from its own brand pack."""
    return (f'<g transform="translate({x:.2f} {y:.2f}) scale({scale:g})" fill="none" '
            'stroke-width="8" stroke-linecap="round">'
            + "".join(f'<path stroke="{colours[i]}" d="{d}"/>' for d, i in WAVES)
            + "</g>")


def endorsement(size: float, ink: str, muted: str, waves) -> tuple[str, float]:
    """"from (waves) OpenPowerShift", baseline y=0."""
    a, abox = outline("from", "Regular", size)
    b, bbox = outline("OpenPowerShift", "Medium", size, -0.01)
    k = 1.7 * size / 100
    x1 = abox.width() + 0.35 * size
    x2 = x1 + 100 * k + 0.15 * size
    return (path(a, muted) + ops_mark(k, x1, -0.35 * size - 50 * k, waves)
            + path(b, ink, x2), x2 + bbox.width())


STEEL_WAVES = ("#475569", "#fb923c", "#94a3b8")


def svg(width: float, height: float, title: str, body: str, defs: str = "",
        ground: str | None = None, origin: tuple[float, float] = (0, 0)) -> str:
    x, y = origin
    rect = (f'<rect x="{x:g}" y="{y:g}" width="{width:g}" height="{height:g}" '
            f'fill="{ground}"/>' if ground else "")
    return (f'<svg xmlns="http://www.w3.org/2000/svg" role="img" '
            f'viewBox="{x:g} {y:g} {width:g} {height:g}" width="{width:g}" '
            f'height="{height:g}"><title>{title}</title><defs>{defs}</defs>'
            f'{rect}{body}</svg>\n')


def at(x: float, y: float, body: str, scale: float = 1) -> str:
    k = f" scale({scale:g})" if scale != 1 else ""
    return f'<g transform="translate({x:.2f} {y:.2f}){k}">{body}</g>'


def stacked(ink: str, muted: str, dawn) -> tuple[str, str]:
    """The square lockup's artwork and gradient definitions."""
    word, w, tail = wordmark(170, ink, dawn=dawn)
    end, ew = endorsement(50, ink, muted, STEEL_WAVES)
    return (scene() + at(622 - w / 2, 890, word) + at(622 - ew / 2, 1020, end),
            SCENE_DEFS + tail)


def horizontal(ink: str, muted: str, dawn) -> tuple[str, str, float]:
    """The wide lockup, with the endorsement flush right."""
    word, w, tail = wordmark(210, ink, dawn=dawn)
    end, ew = endorsement(62, ink, muted, STEEL_WAVES)
    body = (at(-96, -62, scene(), 0.74) + at(765, 285, word)
            + at(765 + w - ew, 412, end))
    return body, SCENE_DEFS + tail, 765 + w + 24


# --- app icon -------------------------------------------------------------

#: The dawn colours faded, so the dark swallow is what you see first.
ICON_DEFS = (
    '<linearGradient id="dawn-pale" gradientUnits="userSpaceOnUse" x1="0" y1="130"'
    ' x2="0" y2="890">'
    '<stop offset="0" stop-color="#e58aa6"/><stop offset=".5" stop-color="#f7a68c"/>'
    '<stop offset="1" stop-color="#ffcf94"/></linearGradient>'
    '<radialGradient id="haze" gradientUnits="userSpaceOnUse" cx="622" cy="510" r="520">'
    '<stop offset="0" stop-color="#fff" stop-opacity=".55"/>'
    '<stop offset="1" stop-color="#fff" stop-opacity="0"/></radialGradient>')


def app_icon() -> str:
    """One swallow filling a pale square: no sun, hills, ring or lettering, so it
    still reads at 16 px. Its place is between the centre of its outline and the
    centre of its mass, which is up and to the right."""
    box = "M242 130H1002V890H242Z"
    return (f'<path fill="url(#dawn-pale)" d="{box}"/><path fill="url(#haze)" d="{box}"/>'
            + put(694, 446, 1.39, 44, 1, .84, STURDY))


# --- output ---------------------------------------------------------------


def build() -> dict[str, str]:
    out: dict[str, str] = {}
    name = "Swallowtail"

    art, defs = stacked(WHITE, MUTED_DARK, DAWN)
    out["logo-square"] = svg(1254, 1254, name, art, defs, MIDNIGHT)
    out["logo-stacked-dark"] = svg(1000, 990, name, art, defs, origin=(122, 80))
    art, defs = stacked(NAVY, MUTED_LIGHT, DAWN_DEEP)
    out["logo-stacked-light"] = svg(1000, 990, name, art, defs, origin=(122, 80))

    for theme, args in (("dark", (WHITE, MUTED_DARK, DAWN)),
                        ("light", (NAVY, MUTED_LIGHT, DAWN_DEEP))):
        art, defs, w = horizontal(*args)
        out[f"logo-horizontal-{theme}"] = svg(w, 490, name, art, defs)
        word, w, tail = wordmark(200, args[0], dawn=args[2])
        out[f"wordmark-{theme}"] = svg(w + 40, 210, name, at(20, 170, word), tail)

    for theme, colour in (("black", "#000000"), ("white", WHITE)):
        word, w, _ = wordmark(170, colour, colour)
        out[f"logo-mono-{theme}"] = svg(
            1000, 850, name, scene_mono(colour) + at(622 - w / 2, 890, word),
            origin=(122, 80))

    out["emblem"] = svg(960, 650, name, scene(), SCENE_DEFS, origin=(142, 90))
    out["app-icon"] = svg(760, 760, name, app_icon(), ICON_DEFS, origin=(242, 130))

    art, defs, w = horizontal(WHITE, MUTED_DARK, DAWN)
    k = 1080 / w
    tag, tbox = outline("Find what drives the downtime. Test the fix.",
                        "Regular", 40)
    out["social-preview"] = svg(
        1280, 640, name, at(100, 110, art, round(k, 4))
        + path(tag, MUTED_DARK, 640 - tbox.width() / 2, 545), defs, MIDNIGHT)
    out["brand-sheet"] = sheet()
    return out


def sheet() -> str:
    """One-page summary: logos, colours and type."""
    def label(x: float, y: float, text: str, size: float = 22, colour: str = NAVY,
              weight: str = "Regular", family: str = "IBMPlexSans") -> str:
        return path(outline(text, weight, size, family=family)[0], colour, x, y)

    dark, defs, w = horizontal(WHITE, MUTED_DARK, DAWN)
    light, light_defs, _ = horizontal(NAVY, MUTED_LIGHT, DAWN_DEEP)
    # Both lockups share one document, so the light one needs its own id.
    light = light.replace("url(#dawn)", "url(#dawn-l)")
    light_defs = light_defs[len(SCENE_DEFS):].replace('id="dawn"', 'id="dawn-l"')
    k = 780 / w
    body = [f'<path fill="{MIDNIGHT}" d="M0 0H920V440H0Z"/>',
            at(70, 110, dark, round(k, 4)), at(990, 110, light, round(k, 4)),
            '<path stroke="#d7e0e8" stroke-width="2" d="M0 440H1840"/>']
    body.append(label(70, 510, "Colour", 34, weight="Bold", family="SpaceGrotesk"))
    swatches = (("Midnight", MIDNIGHT), ("Dusk", "#4f1561"), ("Magenta", DAWN[0]),
                ("Ember", DAWN[1]), ("Tangerine", "#fb923c"), ("Sun", SUN),
                ("Navy", NAVY), ("Blue", "#1371bb"), ("Mist", "#edf2f7"))
    for i, (name, colour) in enumerate(swatches):
        x = 70 + i * 190
        body.append(f'<rect x="{x}" y="540" width="170" height="110" rx="8" '
                    f'fill="{colour}" stroke="#d7e0e8"/>'
                    + label(x, 682, name, 22, weight="SemiBold")
                    + label(x, 710, colour.upper(), 18, MUTED_LIGHT, family="IBMPlexMono"))
    body.append(label(70, 800, "Type", 34, weight="Bold", family="SpaceGrotesk"))
    for x, family, weight, name, role in (
            (70, "SpaceGrotesk", "Bold", "Space Grotesk", "Logo, headings, large numbers"),
            (690, "IBMPlexSans", "Regular", "IBM Plex Sans", "Body text, captions, tables"),
            (1270, "IBMPlexMono", "Regular", "IBM Plex Mono", "Code, commands, file names")):
        body.append(label(x, 890, name, 58, weight=weight, family=family)
                    + label(x, 935, "ABCDEFGHIJKLM abcdefghijklm 0123456789", 22,
                            weight=weight, family=family)
                    + label(x, 975, role, 20, MUTED_LIGHT))
    return svg(1840, 1040, "Swallowtail brand sheet", "".join(body),
               defs + light_defs, WHITE)


#: PNG exports: name -> pixel width.
PNGS = {"logo-square": 1254, "logo-stacked-dark": 1000, "logo-stacked-light": 1000,
        "logo-horizontal-dark": 1600, "logo-horizontal-light": 1600,
        "emblem": 960, "app-icon": 1024, "social-preview": 1280, "brand-sheet": 1840}


def render(source: Path, target: Path, width: int, scale: int = 2) -> None:
    """Render at `scale` times the size and shrink, for clean edges."""
    renderer = QSvgRenderer(str(source))
    if not renderer.isValid():
        raise SystemExit(f"Qt cannot draw {source}")
    size = renderer.defaultSize()
    height = round(width * size.height() / size.width())
    image = QImage(width * scale, height * scale, QImage.Format.Format_ARGB32_Premultiplied)
    image.fill(0)
    painter = QPainter(image)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)
    renderer.render(painter)
    painter.end()
    image = image.scaled(width, height, Qt.AspectRatioMode.IgnoreAspectRatio,
                         Qt.TransformationMode.SmoothTransformation)
    if not image.save(str(target)):
        raise SystemExit(f"cannot write {target}")


def main() -> None:
    app = QGuiApplication.instance() or QGuiApplication([])
    for folder in ("svg", "png"):
        (HERE / folder).mkdir(exist_ok=True)
    for name, text in build().items():
        (HERE / "svg" / f"{name}.svg").write_text(text, encoding="utf-8")
    for name, width in PNGS.items():
        render(HERE / "svg" / f"{name}.svg", HERE / "png" / f"{name}.png", width)
    shutil.copyfile(HERE / "png" / "logo-square.png", SPLASH)
    shutil.copyfile(HERE / "png" / "app-icon.png", APP_ICON)
    del app


if __name__ == "__main__":
    main()
