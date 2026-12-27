#!/usr/bin/env python3
"""Build the RAPTOR Studio brand pack and the splash logo.

    python brand/build_brand.py

Writes ``brand/svg/*.svg`` and ``brand/png/*.png``, and copies the square
logo to ``raptor/gui/resources/raptor_logo.png``, which the splash screen
and the manual cover read. Needs only PySide6, already an app dependency.

All lettering is converted to outlines, so no SVG needs a font installed.
The bird scene is drawn in the coordinates of the 1254 x 1254 square logo;
``manual/theme/make_cover.py`` crops the arch out of it, so the arch must
stay where it is. The ring covers the ragged edges of the
sky, clouds and hills, so no clip path is needed.
"""
from __future__ import annotations

import os
import shutil
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QRectF, Qt
from PySide6.QtGui import (QFont, QFontDatabase, QGuiApplication, QImage,
                           QPainter, QPainterPath)
from PySide6.QtSvg import QSvgRenderer

HERE = Path(__file__).resolve().parent
SPLASH = HERE.parent / "raptor" / "gui" / "resources" / "raptor_logo.png"

MIDNIGHT = "#05051a"
WHITE = "#ffffff"
NAVY = "#0b2340"
MUTED_DARK = "#a79fc4"    # secondary text on midnight
MUTED_LIGHT = "#5d7080"   # secondary text on white
#: Dawn gradient: the ring, "Studio" and the diagram line on dark.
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


# --- the bird scene -------------------------------------------------------

BIRD = ("M597 367H641L765.5 587.5 788 628.5 900 668 1080 603 1052 725H192"
        "L165 595 352 662.5 475 619 495 587 562 484 526 509.5 515 472"
        " 539 445.5V406.5Z")
EYE = "M585.5 405.5V427.5H565.5Z"
RING = ("M180.2 725A468 468 0 1 1 1063.8 725H1044.6"
        "A450 450 0 1 0 199.4 725Z")
#: The dark body of the arch, and the lit sky above the hills' feet.
BODY = "M190 725A459 459 0 1 1 1054 725Z"
SKY = "M163.5 592A459 459 0 1 1 1080.5 592Z"
HILLS = ("M163 549.5 277 513 495 587.5 475 619 352 662.5 163 595Z",
         "M765.5 587.5 940 532.5 1081 577 1081 603 900 668 788 628.5Z")
CLOUDS = (
    "M383 333 465 337 515 345H465L442 343Z",
    "M196 382 305 391 328 398 313 399 367 404 423 412 465 417 400 420"
    " 367 416 283 415 247 409 262 407 190 397Z",
    "M172 452 275 463 312 469 292 469 310 472 363 474 433 482 363 485"
    " 283 485 237 481 268 477 166 467Z",
    "M372 492 467 486 522 490V493L470 495Z",
    "M307 505 397 503 443 509 503 514 437 513 380 511Z",
    "M762 407 833 399 892 392 878 388 923 379 1032 361 1038 374 943 394"
    " 963 396 923 403 857 407 820 410 823 408Z",
    "M792 467 880 457 945 448 930 447 953 442 1060 429 1066 445 988 456"
    " 1003 457 967 462 923 465 857 467Z",
    "M703 478H800L813 477 837 477 853 479 927 477 1007 475 933 484 887 488"
    " 820 489 803 490 770 489 757 487 706 484Z",
    "M718 507 773 504 820 503 765 519 807 521 853 523 907 526 827 530H731Z",
)
#: Lighter haze along the horizon, behind the hills.
HAZE = ("M163 500 290 504 480 512 620 516V592H163Z",
        "M620 508 848 495 1081 487V592H620Z")

SCENE_DEFS = (
    '<linearGradient id="sky" gradientUnits="userSpaceOnUse" x1="0" y1="120"'
    ' x2="0" y2="575">'
    '<stop offset="0" stop-color="#1e0b3c"/><stop offset=".176" stop-color="#2b104d"/>'
    '<stop offset=".396" stop-color="#4f1561"/><stop offset=".571" stop-color="#861f68"/>'
    '<stop offset=".725" stop-color="#be276e"/><stop offset=".835" stop-color="#de3067"/>'
    '<stop offset="1" stop-color="#f63f64"/></linearGradient>'
    '<radialGradient id="glow" gradientUnits="userSpaceOnUse" cx="0" cy="0" r="432"'
    ' gradientTransform="translate(622 600) scale(1.1 1)">'
    '<stop offset="0" stop-color="#fdd045"/><stop offset=".267" stop-color="#fbca42"/>'
    '<stop offset=".4" stop-color="#ffb336" stop-opacity=".862"/>'
    '<stop offset=".533" stop-color="#ff6a37" stop-opacity=".815"/>'
    '<stop offset=".667" stop-color="#f13b42" stop-opacity=".617"/>'
    '<stop offset=".833" stop-color="#e2275c" stop-opacity=".167"/>'
    '<stop offset="1" stop-color="#9a2488" stop-opacity="0"/></radialGradient>'
    '<radialGradient id="cloud" gradientUnits="userSpaceOnUse" cx="622" cy="560" r="450">'
    '<stop offset="0" stop-color="#ffd04a"/><stop offset=".3" stop-color="#feb03f"/>'
    '<stop offset=".55" stop-color="#ff6a4c"/><stop offset=".75" stop-color="#fa3d5c"/>'
    '<stop offset="1" stop-color="#e02a70"/></radialGradient>'
    + gradient("ring", 154, 1090, ("#e73271", "#eb3465", "#f04050", "#f65f42",
                                   "#f97b3d", "#fa8c3d", "#fa923d")))


def scene() -> str:
    """The bird at dawn, in square-logo coordinates."""
    return "".join((
        f'<path fill="{MIDNIGHT}" d="{BODY}"/>',
        f'<path fill="url(#sky)" d="{SKY}"/><path fill="url(#glow)" d="{SKY}"/>',
        *(f'<path fill="url(#cloud)" fill-opacity=".45" d="{d}"/>' for d in HAZE),
        *(f'<path fill="url(#cloud)" fill-opacity=".85" d="{d}"/>' for d in CLOUDS),
        *(f'<path fill="#150b33" d="{d}"/>' for d in HILLS),
        f'<path fill="{MIDNIGHT}" d="{BIRD}"/><path fill="#fb4557" d="{EYE}"/>',
        f'<path fill="url(#ring)" d="{RING}"/>'))


def scene_mono(colour: str) -> str:
    return (f'<path fill="{colour}" fill-rule="evenodd" d="{BIRD}{EYE}"/>'
            f'<path fill="{colour}" d="{RING}"/>')


# --- lockup parts ---------------------------------------------------------


def wordmark(size: float, ink: str, accent: str) -> tuple[str, float]:
    """"Raptor Studio" on one line, baseline y=0. Returns (svg, width)."""
    a, abox = outline("Raptor", "Bold", size, -0.025)
    b, bbox = outline("Studio", "Regular", size, -0.015)
    x = abox.width() + 0.24 * size
    return path(a, ink) + path(b, accent, x), x + bbox.width()


def diagram_line(width: float, accent: str) -> str:
    """The brand device: a small reliability block diagram. Start node, two
    redundant blocks in parallel, one in series, end node. Centred on y=0."""
    r, bw, bh, dy = 9, 74, 22, 21
    a, b, c = 0.30 * width, 0.56 * width, 0.72 * width
    mid = (a + b) / 2
    block = "".join(
        f'<rect x="{x - bw / 2:.1f}" y="{y - bh / 2:.1f}" width="{bw}" '
        f'height="{bh}" rx="4"/>' for x, y in ((mid, -dy), (mid, dy), (c, 0)))
    return (
        f'<g fill="none" stroke="{accent}" stroke-width="5" stroke-linejoin="round">'
        f'<path d="M{2 * r + 2.5} 0H{a:.1f}M{b:.1f} 0H{c - bw / 2:.1f}'
        f'M{c + bw / 2:.1f} 0H{width - 2 * r - 2.5:.1f}'
        f'M{mid - bw / 2:.1f} {-dy}H{a:.1f}V{dy}H{mid - bw / 2:.1f}'
        f'M{mid + bw / 2:.1f} {-dy}H{b:.1f}V{dy}H{mid + bw / 2:.1f}"/>{block}'
        f'<circle cx="{r + 2.5}" cy="0" r="{r}"/>'
        f'<circle cx="{width - r - 2.5:.1f}" cy="0" r="{r}"/></g>')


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
    word, w = wordmark(150, ink, "url(#dawn)")
    left = 622 - w / 2
    end, ew = endorsement(50, ink, muted, STEEL_WAVES)
    # Studio starts part-way along, so its gradient is set on its own run.
    s_start = outline("Raptor", "Bold", 150, -0.025)[1].width() + 36
    defs = (SCENE_DEFS + gradient("dawn", 0, w - s_start, dawn)
            + gradient("line", 0, w, dawn))
    return (scene() + at(left, 868, word)
            + at(left, 968, diagram_line(w, "url(#line)"))
            + at(622 - ew / 2, 1078, end), defs)


def horizontal(ink: str, muted: str, dawn,
               end_right: bool = False) -> tuple[str, str, float]:
    """The wide lockup; `end_right` sets the endorsement flush right."""
    word, w = wordmark(210, ink, "url(#dawn)")
    end, ew = endorsement(56, ink, muted, STEEL_WAVES)
    s_start = outline("Raptor", "Bold", 210, -0.025)[1].width() + 50.4
    defs = (SCENE_DEFS + gradient("dawn", 0, w - s_start, dawn)
            + gradient("line", 0, w, dawn))
    body = (at(-96, -62, scene(), 0.74) + at(765, 235, word)
            + at(765, 345, diagram_line(w, "url(#line)"))
            + at(765 + (w - ew if end_right else 0), 455, end))
    return body, defs, 765 + w + 24


# --- app icon -------------------------------------------------------------

APP_ICON_DEFS = (
    '<linearGradient id="isky" gradientUnits="userSpaceOnUse" x1="0" y1="-64"'
    ' x2="0" y2="827"><stop offset="0" stop-color="#5a0d58"/>'
    '<stop offset=".077" stop-color="#7d104c"/><stop offset=".184" stop-color="#a61243"/>'
    '<stop offset=".285" stop-color="#c6183c"/><stop offset=".409" stop-color="#de262c"/>'
    '<stop offset=".554" stop-color="#f5421c"/><stop offset=".7" stop-color="#fc6414"/>'
    '<stop offset=".79" stop-color="#fd7e11"/><stop offset=".981" stop-color="#fdab12"/>'
    '</linearGradient>'
    '<radialGradient id="iglow" gradientUnits="userSpaceOnUse" cx="0" cy="0" r="540"'
    ' gradientTransform="translate(440 600) scale(1.35 1)">'
    '<stop offset="0" stop-color="#f5c90e" stop-opacity=".33"/>'
    '<stop offset=".4" stop-color="#f5c90e" stop-opacity=".33"/>'
    '<stop offset=".533" stop-color="#ffa000" stop-opacity=".2"/>'
    '<stop offset=".667" stop-color="#ff6109" stop-opacity=".286"/>'
    '<stop offset=".833" stop-color="#df212a" stop-opacity=".65"/>'
    '<stop offset="1" stop-color="#df212a" stop-opacity="0"/></radialGradient>')
APP_ICON = (
    '<path fill="url(#isky)" d="M0-64H891V827H0Z"/>'
    '<path fill="url(#iglow)" d="M0-64H891V827H0Z"/>'
    '<g fill="#ffb01c" fill-opacity=".3">'
    '<path d="M0 209 120 230 232 240 130 246 45 253 94 267 0 264Z"/>'
    '<path d="M0 355 92 371 0 373Z"/><path d="M0 507 76 514 40 520 125 541 0 538Z"/>'
    '<path d="M0 659 135 672 0 678Z"/><path d="M891 303 720 322 891 331Z"/>'
    '<path d="M891 451 770 462 891 470Z"/><path d="M775 567H891V604L795 607Z"/></g>'
    f'<path fill="{MIDNIGHT}" d="M398 207H578L891 778V827H144L296 590 168 681 136 552'
    ' 217 464 218 340Z"/><path fill="#fb1c26" d="M373 332V407H303Z"/>')


# --- output ---------------------------------------------------------------


def build() -> dict[str, str]:
    out: dict[str, str] = {}
    name = "RAPTOR Studio"

    art, defs = stacked(WHITE, MUTED_DARK, DAWN)
    out["logo-square"] = svg(1254, 1254, name, art, defs, MIDNIGHT)
    out["logo-stacked-dark"] = svg(1000, 1040, name, art, defs, origin=(122, 80))
    art, defs = stacked(NAVY, MUTED_LIGHT, DAWN_DEEP)
    out["logo-stacked-light"] = svg(1000, 1040, name, art, defs, origin=(122, 80))

    for theme, args in (("dark", (WHITE, MUTED_DARK, DAWN)),
                        ("light", (NAVY, MUTED_LIGHT, DAWN_DEEP))):
        art, defs, w = horizontal(*args)
        out[f"logo-horizontal-{theme}"] = svg(w, 490, name, art, defs)
        word, w = wordmark(200, args[0], "url(#dawn)")
        s = outline("Raptor", "Bold", 200, -0.025)[1].width() + 48
        out[f"wordmark-{theme}"] = svg(
            w + 40, 230, name, at(20, 170, word), gradient("dawn", 0, w - s, args[2]))

    for theme, colour in (("black", "#000000"), ("white", WHITE)):
        word, w = wordmark(150, colour, colour)
        out[f"logo-mono-{theme}"] = svg(
            1000, 940, name, scene_mono(colour) + at(622 - w / 2, 868, word)
            + at(622 - w / 2, 968, diagram_line(w, colour)),
            origin=(122, 80))

    out["emblem"] = svg(960, 650, name, scene(), SCENE_DEFS, origin=(142, 90))
    out["app-icon"] = svg(891, 891, name, APP_ICON, APP_ICON_DEFS, origin=(0, -64))

    art, defs, w = horizontal(WHITE, MUTED_DARK, DAWN, end_right=True)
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
    # Both lockups share one document, so the light one needs its own ids.
    for gid in ("dawn", "line"):
        light = light.replace(f"url(#{gid})", f"url(#{gid}-l)")
    light_defs = light_defs[len(SCENE_DEFS):].replace(
        'id="dawn"', 'id="dawn-l"').replace('id="line"', 'id="line-l"')
    k = 780 / w
    body = [f'<path fill="{MIDNIGHT}" d="M0 0H920V440H0Z"/>',
            at(70, 110, dark, round(k, 4)), at(990, 110, light, round(k, 4)),
            '<path stroke="#d7e0e8" stroke-width="2" d="M0 440H1840"/>']
    body.append(label(70, 510, "Colour", 34, weight="Bold", family="SpaceGrotesk"))
    swatches = (("Midnight", MIDNIGHT), ("Dusk", "#4f1561"), ("Magenta", DAWN[0]),
                ("Ember", DAWN[1]), ("Tangerine", "#fb923c"), ("Sun", "#ffd04a"),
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
    return svg(1840, 1040, "RAPTOR Studio brand sheet", "".join(body),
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
    del app


if __name__ == "__main__":
    main()
