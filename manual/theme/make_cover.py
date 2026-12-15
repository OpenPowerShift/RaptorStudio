#!/usr/bin/env python3
"""Paint the RAPTOR Studio manual cover art.

The cover is deliberately text-free.  Asciidoctor PDF draws the title,
subtitle, author and edition as real text over it, so the title page stays
searchable and screen-reader friendly.  Run this script from anywhere:

    python3 manual/theme/make_cover.py

It writes ``cover-background.png`` and ``cover-emblem.png`` beside itself.
The palette is the OpenPowerShift/RAPTOR Studio palette in
``raptor/gui/resources/design_tokens.py``.
"""
from __future__ import annotations

import math
from pathlib import Path

from PIL import Image, ImageDraw, ImageFilter

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[1]
LOGO = REPO / "raptor" / "gui" / "resources" / "raptor_logo.png"

# A4 at 300 dpi.
W, H = 2480, 3508
NAVY = "#0B2340"
DEEP = "#07182B"
INK = "#132238"
TANGERINE = "#FB923C"
AMBER = "#F59E0B"
CORAL = "#F97362"
STEEL = "#64748B"
PALE = "#D7E0E8"


def _hex(value: str, alpha: int = 255) -> tuple[int, int, int, int]:
    value = value.lstrip("#")
    return (int(value[0:2], 16), int(value[2:4], 16),
            int(value[4:6], 16), alpha)


def _wave(draw: ImageDraw.ImageDraw, y0: float, amplitude: float,
          phase: float, colour: tuple[int, int, int, int],
          thickness: int, steps: int = 900) -> None:
    points = []
    for i in range(steps + 1):
        x = W * i / steps
        y = y0 + amplitude * math.sin(2 * math.pi * (i / steps) + phase)
        points.append((x, y))
    draw.line(points, fill=colour, width=thickness, joint="curve")


def background() -> Image.Image:
    image = Image.new("RGBA", (W, H), _hex(NAVY))
    draw = ImageDraw.Draw(image, "RGBA")

    # A soft navy-to-deep-navy vertical wash.
    top = _hex(NAVY)[:3]
    bottom = _hex(DEEP)[:3]
    for y in range(H):
        t = y / H
        colour = tuple(round(a + (b - a) * t) for a, b in zip(top, bottom))
        draw.line([(0, y), (W, y)], fill=colour)

    # A faint engineering grid: 12.5 mm squares, with a brighter major line
    # every 50 mm.  It reads as graph paper, not decoration, and stays out of
    # the way of the title text.
    minor = 148  # ~12.5 mm at 300 dpi
    major = minor * 4
    for x in range(0, W, minor):
        a = 10 if x % major else 18
        draw.line([(x, 0), (x, H)], fill=_hex("#8FB6DE", a), width=2)
    for y in range(0, H, minor):
        a = 10 if y % major else 18
        draw.line([(0, y), (W, y)], fill=_hex("#8FB6DE", a), width=2)

    # Large, very quiet contour rings in the upper right: a hint of the
    # reliability curves inside, without competing with the title.
    for radius in range(300, 1500, 90):
        draw.ellipse([W - 240 - radius, -420 - radius,
                      W - 240 + radius, -420 + radius],
                     outline=_hex("#6EA8D8", 13), width=3)

    # OpenPowerShift's three-wave mark, enlarged to a footer band.  The
    # waves are the one strong graphic; they sit under the revision line.
    _wave(draw, H - 430, 54, math.pi * 0.10, _hex(STEEL, 210), 34)
    _wave(draw, H - 340, 54, math.pi * 0.10, _hex(TANGERINE), 38)
    _wave(draw, H - 250, 54, math.pi * 0.10, _hex(PALE, 210), 34)

    # A thin tangerine rule at the very top, like a print registration mark.
    draw.rectangle([0, 0, W, 18], fill=_hex(TANGERINE))
    draw.rectangle([0, 18, W, 24], fill=_hex(AMBER))

    return image


def emblem() -> Image.Image:
    """The RAPTOR sunrise arch, cut out of the square lockup.

    The source lockup is the arch plus the wordmark below it.  The cover
    supplies the wordmark as real, selectable text, so only the arch is used
    here.  It is composited into a dark medallion: the arch keeps its own
    deep-navy sky, and the lower half of the medallion is the same ink, so
    the mark reads as one object on the cover.
    """
    source = Image.open(LOGO).convert("RGBA")
    # The arch: from the top ring to the foot of the mountains, above the
    # "RAPTOR" wordmark.
    box = (90, 55, 1164, 640)
    arch = source.crop(box)
    # Scale the arch to the medallion width, then put it at the top.
    target_w = 1200
    target_h = round(arch.height * target_w / arch.width)
    arch = arch.resize((target_w, target_h), Image.LANCZOS)

    inner = Image.new("RGBA", (1200, 1200), _hex("#05051B"))
    inner.alpha_composite(arch, (0, 0))
    mask = Image.new("L", (1200, 1200), 0)
    md = ImageDraw.Draw(mask)
    md.ellipse([8, 8, 1192, 1192], fill=255)

    out = Image.new("RGBA", (1280, 1280), (0, 0, 0, 0))
    glow = Image.new("RGBA", (1280, 1280), (0, 0, 0, 0))
    gd = ImageDraw.Draw(glow)
    gd.ellipse([20, 20, 1260, 1260], fill=_hex(TANGERINE, 65))
    glow = glow.filter(ImageFilter.GaussianBlur(20))
    out.alpha_composite(glow)
    marked = Image.new("RGBA", (1200, 1200), (0, 0, 0, 0))
    marked.paste(inner, (0, 0), mask)
    out.alpha_composite(marked, (40, 40))
    od = ImageDraw.Draw(out)
    od.ellipse([38, 38, 1242, 1242], outline=_hex(TANGERINE, 220), width=4)
    return out


def main() -> None:
    background().convert("RGB").save(HERE / "cover-background.png",
                                     optimize=True)
    emblem().save(HERE / "cover-emblem.png", optimize=True)


if __name__ == "__main__":
    main()
