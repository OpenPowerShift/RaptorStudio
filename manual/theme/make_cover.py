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
#: Draw at 3x and downsample with LANCZOS: Pillow's lines and ellipses are
#: raster only, so supersampling is what makes the waves, grid and contour
#: rings smooth at print resolution.
SUPERSAMPLE = 3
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
          thickness: int, steps: int = 900, scale: int = 1) -> None:
    points = []
    for i in range(steps + 1):
        x = W * scale * i / steps
        y = (y0 + amplitude * math.sin(2 * math.pi * (i / steps) + phase)) * scale
        points.append((x, y))
    width = max(1, thickness * scale)
    draw.line(points, fill=colour, width=width, joint="curve")
    # Round the two ends so the thick wave stroke has no square butt caps.
    r = width / 2.0
    for x, y in (points[0], points[-1]):
        draw.ellipse([x - r, y - r, x + r, y + r], fill=colour)


def background(scale: int = SUPERSAMPLE) -> Image.Image:
    sw, sh = W * scale, H * scale
    image = Image.new("RGBA", (sw, sh), _hex(NAVY))
    draw = ImageDraw.Draw(image, "RGBA")

    # A soft navy-to-deep-navy vertical wash.
    top = _hex(NAVY)[:3]
    bottom = _hex(DEEP)[:3]
    for y in range(sh):
        t = y / sh
        colour = tuple(round(a + (b - a) * t) for a, b in zip(top, bottom))
        draw.line([(0, y), (sw, y)], fill=colour)

    # A faint engineering grid: 12.5 mm squares, with a brighter major line
    # every 50 mm.  It reads as graph paper, not decoration, and stays out of
    # the way of the title text.
    minor = 148  # ~12.5 mm at 300 dpi
    major = minor * 4
    for x in range(0, sw, minor * scale):
        a = 10 if x % (major * scale) else 18
        draw.line([(x, 0), (x, sh)], fill=_hex("#8FB6DE", a),
                  width=max(1, 2 * scale))
    for y in range(0, sh, minor * scale):
        a = 10 if y % (major * scale) else 18
        draw.line([(0, y), (sw, y)], fill=_hex("#8FB6DE", a),
                  width=max(1, 2 * scale))

    # Large, very quiet contour rings in the upper right: a hint of the
    # reliability curves inside, without competing with the title.
    for radius in range(300, 1500, 90):
        r = radius * scale
        cx, cy = (W - 240) * scale, -420 * scale
        draw.ellipse([cx - r, cy - r, cx + r, cy + r],
                     outline=_hex("#6EA8D8", 13), width=max(1, 3 * scale))

    # OpenPowerShift's three-wave mark, enlarged to a footer band.  The
    # waves are the one strong graphic; they sit under the revision line.
    _wave(draw, H - 430, 54, math.pi * 0.10, _hex(STEEL, 210), 34,
          scale=scale)
    _wave(draw, H - 340, 54, math.pi * 0.10, _hex(TANGERINE), 38,
          scale=scale)
    _wave(draw, H - 250, 54, math.pi * 0.10, _hex(PALE, 210), 34,
          scale=scale)

    # A thin tangerine rule at the very top, like a print registration mark.
    draw.rectangle([0, 0, sw, 18 * scale], fill=_hex(TANGERINE))
    draw.rectangle([0, 18 * scale, sw, 24 * scale], fill=_hex(AMBER))

    if scale != 1:
        image = image.resize((W, H), Image.Resampling.LANCZOS)
    return image


def emblem(scale: int = SUPERSAMPLE) -> Image.Image:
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
    target_w = 1200 * scale
    target_h = round(arch.height * target_w / arch.width)
    arch = arch.resize((target_w, target_h), Image.Resampling.LANCZOS)

    inner_size = 1200 * scale
    inner = Image.new("RGBA", (inner_size, inner_size), _hex("#05051B"))
    inner.alpha_composite(arch, (0, 0))
    mask = Image.new("L", (inner_size, inner_size), 0)
    md = ImageDraw.Draw(mask)
    inset = 8 * scale
    md.ellipse([inset, inset, inner_size - inset, inner_size - inset],
               fill=255)

    out_size = 1280 * scale
    out = Image.new("RGBA", (out_size, out_size), (0, 0, 0, 0))
    glow = Image.new("RGBA", (out_size, out_size), (0, 0, 0, 0))
    gd = ImageDraw.Draw(glow)
    gd.ellipse([20 * scale, 20 * scale, out_size - 20 * scale,
                out_size - 20 * scale], fill=_hex(TANGERINE, 65))
    glow = glow.filter(ImageFilter.GaussianBlur(20 * scale))
    out.alpha_composite(glow)
    marked = Image.new("RGBA", (inner_size, inner_size), (0, 0, 0, 0))
    marked.paste(inner, (0, 0), mask)
    out.alpha_composite(marked, (40 * scale, 40 * scale))
    od = ImageDraw.Draw(out)
    od.ellipse([38 * scale, 38 * scale, 1242 * scale, 1242 * scale],
               outline=_hex(TANGERINE, 220), width=max(1, 4 * scale))
    if scale != 1:
        out = out.resize((1280, 1280), Image.Resampling.LANCZOS)
    return out


def main() -> None:
    background().convert("RGB").save(HERE / "cover-background.png",
                                     optimize=True)
    emblem().save(HERE / "cover-emblem.png", optimize=True)


if __name__ == "__main__":
    main()
