"""Pictures used by image annotations: import, clean, adjust. No Qt.

A picture is stored once per model in `RbdFile.images`, keyed by the SHA-256
of its bytes, as ``{"type", "width", "height", "data"}`` (base64). An image
annotation refers to it by that key and carries its own crop, colours and
rotation, so the imported picture is never changed by an edit.

Every renderer (canvas, SVG export, PDF report, headless PNG) draws what
`drawable` returns. The pixel work is done here because SVG filters are not
portable: Qt's SVG renderer and WeasyPrint both ignore
``feComponentTransfer`` without a message.

Picture files, and the pictures inside a model file, are untrusted input:
sizes are checked before decoding, and an SVG is rebuilt without scripts,
event handlers or references to anything outside itself.
"""
from __future__ import annotations

import base64
import binascii
import gzip
import hashlib
import io
import math
import re
import zlib
from collections.abc import Iterable
from dataclasses import dataclass
from functools import lru_cache
from typing import Any, cast
from xml.etree import ElementTree as ET
from xml.parsers import expat

#: Pictures longer than this on either side are shrunk on import.
MAX_EDGE = 4096
#: Largest stored picture (bytes, before base64).
MAX_IMAGE_BYTES = 5 * 1024 * 1024
#: Largest file or clipboard picture read at all.
MAX_SOURCE_BYTES = 64 * 1024 * 1024
#: Refuse to decode more pixels than this (a decompression bomb).
MAX_PIXELS = 100_000_000
#: Above this much picture data in one model the app says so.
WARN_TOTAL_BYTES = 25 * 1024 * 1024
#: Long side of the PNG made from an SVG that has a colour effect.
RASTER_EDGE = 2048

PNG, JPEG, SVG = "image/png", "image/jpeg", "image/svg+xml"
STORED_TYPES = (PNG, JPEG, SVG)
#: File name patterns for an Open dialog.
FILE_PATTERNS = ("*.png", "*.jpg", "*.jpeg", "*.svg", "*.svgz", "*.gif",
                 "*.webp", "*.bmp", "*.tif", "*.tiff")
_RASTER_FORMATS = ("PNG", "JPEG", "GIF", "WEBP", "BMP", "TIFF")

#: What an image annotation has beyond the shared annotation fields.
IMAGE_DEFAULTS: dict[str, Any] = {
    "image": "",
    "raster": None,             # PNG of an SVG, while a colour effect is on
    "crop": [0.0, 0.0, 0.0, 0.0],   # left, top, right, bottom fractions
    "lock_aspect": True,
    "rotation": 0.0,            # degrees clockwise about the centre
    "flip_h": False,
    "flip_v": False,
    "opacity": 1.0,
    "transparent_colour": None,
    "transparent_tolerance": 10.0,  # percent of the full colour range
    "brightness": 0.0,          # -100..100
    "contrast": 0.0,            # -100..100
    "greyscale": False,
}
#: The effects that change pixels, so an SVG needs a PNG for them.
PIXEL_EFFECTS = ("transparent_colour", "brightness", "contrast", "greyscale")
#: The least of a picture's width or height a crop must leave.
MIN_CROP_LEFT = 0.01

_SVG_NS = "http://www.w3.org/2000/svg"
_XLINK_NS = "http://www.w3.org/1999/xlink"
ET.register_namespace("", _SVG_NS)
ET.register_namespace("xlink", _XLINK_NS)


class ImageError(ValueError):
    """A picture cannot be used; the message says why."""


# ---------------------------------------------------------------------------
# import
# ---------------------------------------------------------------------------

def import_image(data: bytes) -> tuple[str, dict[str, Any]]:
    """``(key, record)`` for a picture file's bytes, or `ImageError`.

    The content decides the type, never the file name. Photos are turned the
    right way up and lose their metadata (which can hold a GPS position)."""
    if not data:
        raise ImageError("the picture is empty")
    if len(data) > MAX_SOURCE_BYTES:
        raise ImageError(f"the picture is larger than "
                         f"{MAX_SOURCE_BYTES // (1024 * 1024)} MB")
    if _looks_like_svg(data):
        clean, width, height = clean_svg(data)
        if len(clean) > MAX_IMAGE_BYTES:
            raise ImageError(f"the SVG is larger than "
                             f"{MAX_IMAGE_BYTES // (1024 * 1024)} MB")
        return make_record(SVG, clean, width, height)
    return _import_raster(data)


def make_record(mime: str, data: bytes, width: float, height: float
                ) -> tuple[str, dict[str, Any]]:
    return hashlib.sha256(data).hexdigest(), {
        "type": mime, "width": round(width, 2), "height": round(height, 2),
        "data": base64.b64encode(data).decode("ascii")}


def _open_raster(data: bytes) -> Any:
    from PIL import Image, UnidentifiedImageError
    try:
        picture = Image.open(io.BytesIO(data), formats=_RASTER_FORMATS)
        width, height = picture.size
        if width * height > MAX_PIXELS:
            raise ImageError(f"the picture is too large to open "
                             f"({width} x {height} pixels)")
        picture.load()
    except ImageError:
        raise
    except UnidentifiedImageError:
        raise ImageError("not a supported picture (PNG, JPEG, SVG, GIF, WebP, "
                         "BMP or TIFF)") from None
    except Exception as exc:  # noqa: BLE001 - Pillow raises many types on damage
        raise ImageError(f"the picture is damaged: {exc}") from exc
    return picture


def _import_raster(data: bytes) -> tuple[str, dict[str, Any]]:
    from PIL import Image, ImageOps
    picture = _open_raster(data)
    source = picture.format
    picture = ImageOps.exif_transpose(picture)
    if picture.mode in ("I", "F") or picture.mode.startswith("I;16"):
        # 16-bit grey: scale to 8 bits rather than clip to white
        low, high = (float(v) for v in cast(tuple[float, float],
                                            picture.getextrema()))
        span = (high - low) or 1
        picture = picture.convert("F").point(
            lambda v: (v - low) * (255.0 / span)).convert("L")
    alpha = picture.mode in ("RGBA", "LA", "PA") or "transparency" in picture.info
    picture = picture.convert("RGBA" if alpha else "RGB")
    if alpha and picture.getchannel("A").getextrema()[0] == 255:
        picture, alpha = picture.convert("RGB"), False
    if max(picture.size) > MAX_EDGE:
        picture.thumbnail((MAX_EDGE, MAX_EDGE), Image.Resampling.LANCZOS)

    while True:
        out = _encode(picture, jpeg=source == "JPEG" and not alpha)
        if len(out) > MAX_IMAGE_BYTES and not alpha and source != "JPEG":
            out = _encode(picture, jpeg=True)
        if len(out) <= MAX_IMAGE_BYTES:
            break
        picture = picture.resize((max(1, picture.width * 3 // 4),
                                  max(1, picture.height * 3 // 4)),
                                 Image.Resampling.LANCZOS)
    mime = JPEG if out[:2] == b"\xff\xd8" else PNG
    return make_record(mime, out, picture.width, picture.height)


def _encode(picture: Any, *, jpeg: bool) -> bytes:
    # A fresh picture from the pixels alone: no EXIF, comment or profile.
    from PIL import Image
    bare = Image.new(picture.mode, picture.size)
    bare.paste(picture)
    out = io.BytesIO()
    if jpeg:
        bare.save(out, "JPEG", quality=92, subsampling=0)
    else:
        bare.save(out, "PNG", optimize=bare.width * bare.height < 4_000_000)
    return out.getvalue()


# ---------------------------------------------------------------------------
# SVG
# ---------------------------------------------------------------------------

def _looks_like_svg(data: bytes) -> bool:
    if data[:2] == b"\x1f\x8b":
        return True
    head = data[:4096].replace(b"\x00", b"").lstrip(b"\xef\xbb\xbf\xff\xfe \t\r\n")
    return head.startswith(b"<") and (b"<svg" in data[:200_000].replace(b"\x00", b"")
                                      or b":svg" in head)


#: Elements that run, load or embed something, or change a link over time.
_SVG_DROP = frozenset({"script", "foreignobject", "iframe", "object", "embed",
                       "audio", "video", "set", "animate", "animatemotion",
                       "animatetransform", "handler", "listener", "metadata"})
_DATA_PICTURE = re.compile(r"\s*data:image/(png|jpe?g|gif|webp)[;,]", re.I)
_CSS_URL = re.compile(r"url\(\s*(['\"]?)\s*(?!#)[^)]*\)?", re.I)
_CSS_IMPORT = re.compile(r"@import[^;]*;?", re.I)
_LENGTH = re.compile(r"\s*([0-9.eE+-]+)\s*(px|pt|pc|mm|cm|in|em|ex)?\s*$")
_UNIT_PX = {None: 1.0, "px": 1.0, "pt": 4 / 3, "pc": 16.0, "mm": 96 / 25.4,
            "cm": 96 / 2.54, "in": 96.0, "em": 16.0, "ex": 8.0}


def _clean_css(text: str) -> str:
    # An escape can spell `url(` or `@import` in a way the patterns miss.
    if "\\" in text:
        return ""
    text = re.sub(r"/\*.*?\*/", "", text, flags=re.S)
    return _CSS_URL.sub("none", _CSS_IMPORT.sub("", text))


def _length(value: str | None) -> float | None:
    found = _LENGTH.match(value or "")
    if not found:
        return None
    try:
        px = float(found[1]) * _UNIT_PX[found[2]]
    except ValueError:
        return None
    return px if math.isfinite(px) and px > 0 else None


def _view_box(root: ET.Element) -> tuple[float, float, float, float] | None:
    try:
        x, y, w, h = (float(v) for v in re.split(
            r"[\s,]+", (root.get("viewBox") or "").strip()))
    except ValueError:
        return None
    ok = all(map(math.isfinite, (x, y, w, h))) and w > 0 and h > 0
    return (x, y, w, h) if ok else None


def _refuse_entities(data: bytes) -> None:
    def refuse(*_args: Any) -> None:
        raise ImageError("the SVG declares XML entities, which are not allowed")
    parser = expat.ParserCreate()
    parser.EntityDeclHandler = refuse
    try:
        parser.Parse(data, True)
    except expat.ExpatError as exc:
        raise ImageError(f"the SVG is damaged: {exc}") from exc


def _gunzip(data: bytes) -> bytes:
    try:
        with gzip.GzipFile(fileobj=io.BytesIO(data)) as packed:
            out = packed.read(MAX_SOURCE_BYTES + 1)
    except (OSError, EOFError, zlib.error) as exc:
        raise ImageError(f"the compressed SVG is damaged: {exc}") from exc
    if len(out) > MAX_SOURCE_BYTES:
        raise ImageError("the compressed SVG is too large")
    return out


def clean_svg(data: bytes) -> tuple[bytes, float, float]:
    """``(svg, width, height)``: the drawing alone, with nothing that runs
    or that points outside the file, and with a `viewBox` and a size."""
    if data[:2] == b"\x1f\x8b":
        data = _gunzip(data)
    _refuse_entities(data)
    root = ET.fromstring(data)
    if root.tag == "svg":           # no namespace: browsers draw it, Qt may not
        for node in root.iter():
            if isinstance(node.tag, str) and not node.tag.startswith("{"):
                node.tag = f"{{{_SVG_NS}}}{node.tag}"
    if root.tag != f"{{{_SVG_NS}}}svg":
        raise ImageError("the file is not an SVG picture")
    _clean_tree(root)
    box = _view_box(root)
    width, height = _length(root.get("width")), _length(root.get("height"))
    if box is None:
        box = (0.0, 0.0, width or 300.0, height or 150.0)
    if width is None and height is None:
        width, height = box[2], box[3]
    elif width is None:
        width = (height or 1.0) * box[2] / box[3]
    elif height is None:
        height = width * box[3] / box[2]
    assert width is not None and height is not None
    root.set("viewBox", " ".join(f"{v:g}" for v in box))
    root.set("width", f"{width:g}")
    root.set("height", f"{height:g}")
    return ET.tostring(root, encoding="utf-8"), width, height


def _clean_tree(root: ET.Element) -> None:
    stack = [root]
    while stack:
        node = stack.pop()
        for name in list(node.attrib):
            value = node.attrib[name]
            space, _, local = name.rpartition("}")
            local = local.lower()
            if (local.startswith("on")
                    or space not in ("", "{" + _XLINK_NS,
                                     "{http://www.w3.org/XML/1998/namespace")
                    or (space and local == "base")
                    or (local == "href" and not value.strip().startswith("#")
                        and not _DATA_PICTURE.match(value))
                    or local == "src"):
                del node.attrib[name]
            elif "(" in value or "\\" in value:
                node.attrib[name] = _clean_css(value)
        if node.tag == f"{{{_SVG_NS}}}style":
            node.text = _clean_css(node.text or "")
        for child in list(node):
            space, _, local = (child.tag.rpartition("}")
                               if isinstance(child.tag, str) else ("", "", ""))
            if space != "{" + _SVG_NS or local.lower() in _SVG_DROP:
                node.remove(child)
            else:
                stack.append(child)


def _crop_svg(data: bytes, crop: tuple[float, float, float, float]) -> bytes:
    root = ET.fromstring(data)
    x, y, w, h = _view_box(root) or (0.0, 0.0, 300.0, 150.0)
    left, top, right, bottom = crop
    root.set("viewBox", f"{x + w * left:g} {y + h * top:g} "
                        f"{w * (1 - left - right):g} {h * (1 - top - bottom):g}")
    # Fill the annotation's box exactly, as a bitmap does.
    root.set("preserveAspectRatio", "none")
    root.set("width", f"{float(root.get('width') or w) * (1 - left - right):g}")
    root.set("height", f"{float(root.get('height') or h) * (1 - top - bottom):g}")
    return ET.tostring(root, encoding="utf-8")


# ---------------------------------------------------------------------------
# the store
# ---------------------------------------------------------------------------

def image_keys(annotations: Iterable[Any] | None) -> set[str]:
    """Every picture the annotations refer to."""
    out: set[str] = set()
    for entry in annotations or []:
        if isinstance(entry, dict) and entry.get("kind") == "image":
            out |= {str(entry[k]) for k in ("image", "raster") if entry.get(k)}
    return out


def used_images(annotations: Iterable[Any] | None, images: Any) -> dict[str, Any]:
    """The part of `images` the annotations use, in a stable order."""
    if not isinstance(images, dict) or not images:
        return {}
    return {key: images[key] for key in sorted(image_keys(annotations))
            if key in images}


def stored_bytes(images: Any) -> int:
    """How much of a file the picture data takes (base64 characters)."""
    if not isinstance(images, dict):
        return 0
    return sum(len(r["data"]) for r in images.values()
               if isinstance(r, dict) and isinstance(r.get("data"), str))


#: Where a copied annotation carries its pictures between models.
CARRIED = "image_data"


def carry(entry: dict[str, Any], images: Any) -> dict[str, Any]:
    """A copy of an annotation that brings its pictures with it."""
    found = used_images([entry], images)
    return {**entry, CARRIED: found} if found else dict(entry)


def unpack(entry: dict[str, Any], images: dict[str, Any]) -> dict[str, Any]:
    """The annotation without its carried pictures, which join `images`.
    The clipboard is not ours: a picture that does not check out is left."""
    out = dict(entry)
    for key, record in (out.pop(CARRIED, None) or {}).items():
        if key not in images and picture_bytes(key, record) is not None:
            images[key] = dict(record)
    return out


def picture_bytes(key: str, record: Any) -> bytes | None:
    """A stored picture's bytes when they are a type we store and match
    their key, else None. An SVG is cleaned again: a model file can come
    from anywhere."""
    if not isinstance(record, dict) or record.get("type") not in STORED_TYPES \
            or not isinstance(record.get("data"), str):
        return None
    return _checked(str(key), record["type"], record["data"])


@lru_cache(maxsize=64)
def _checked(key: str, mime: str, text: str) -> bytes | None:
    if len(text) > MAX_IMAGE_BYTES * 2:
        return None
    try:
        data = base64.b64decode(text, validate=True)
    except (binascii.Error, ValueError):
        return None
    if hashlib.sha256(data).hexdigest() != key:
        return None
    try:
        if mime == SVG:
            return clean_svg(data)[0]
        _open_raster(data)
    except ImageError:
        return None
    return data


# ---------------------------------------------------------------------------
# drawing
# ---------------------------------------------------------------------------

@dataclass(frozen=True)
class Drawable:
    """What a renderer draws: a cropped, adjusted picture."""
    mime: str
    data: bytes

    @property
    def uri(self) -> str:
        return f"data:{self.mime};base64,{base64.b64encode(self.data).decode('ascii')}"


def number(entry: dict[str, Any], key: str) -> float:
    """A numeric image field, or its default when it is not a number."""
    try:
        value = float(entry.get(key, IMAGE_DEFAULTS[key]))
    except (TypeError, ValueError):
        return float(IMAGE_DEFAULTS[key])
    return value if math.isfinite(value) else float(IMAGE_DEFAULTS[key])


def crop_of(entry: dict[str, Any]) -> tuple[float, float, float, float]:
    """The crop fractions, always leaving something to draw."""
    try:
        left, top, right, bottom = (min(1.0, max(0.0, float(v)))
                                    for v in entry.get("crop") or (0, 0, 0, 0))
    except (TypeError, ValueError):
        return 0.0, 0.0, 0.0, 0.0
    if not left + right <= 1 - MIN_CROP_LEFT:
        left = right = 0.0
    if not top + bottom <= 1 - MIN_CROP_LEFT:
        top = bottom = 0.0
    return left, top, right, bottom


def has_pixel_effect(entry: dict[str, Any]) -> bool:
    return bool(entry.get("transparent_colour") or entry.get("greyscale")
                or number(entry, "brightness") or number(entry, "contrast"))


def drawable(entry: dict[str, Any], images: Any) -> Drawable | None:
    """The picture to draw for an image annotation, or None when it is
    missing or damaged (the renderer draws a placeholder box)."""
    if not isinstance(images, dict):
        return None
    key = str(entry.get("image") or "")
    record = images.get(key)
    effect = has_pixel_effect(entry)
    if effect and isinstance(record, dict) and record.get("type") == SVG:
        raster = str(entry.get("raster") or "")
        if raster in images:
            key, record = raster, images[raster]
    data = picture_bytes(key, record)
    if data is None or record is None:
        return None
    colour = _rgb(entry.get("transparent_colour"))
    return _drawable(
        data, record["type"], crop_of(entry), colour,
        number(entry, "transparent_tolerance") if colour else 0.0,
        number(entry, "brightness"), number(entry, "contrast"),
        bool(entry.get("greyscale")))


@lru_cache(maxsize=32)
def _drawable(data: bytes, mime: str, crop: tuple[float, float, float, float],
              colour: tuple[int, int, int] | None, tolerance: float,
              brightness: float, contrast: float, grey: bool) -> Drawable | None:
    if mime == SVG:
        return Drawable(SVG, _crop_svg(data, crop))
    effect = colour is not None or brightness or contrast or grey
    if not effect and not any(crop):
        return Drawable(mime, data)
    picture = _open_raster(data)
    width, height = picture.size
    left, top = int(width * crop[0]), int(height * crop[1])
    picture = picture.crop((left, top,
                            max(left + 1, round(width * (1 - crop[2]))),
                            max(top + 1, round(height * (1 - crop[3])))))
    if effect:
        picture = _adjust(picture, colour, tolerance, brightness, contrast, grey)
    out = io.BytesIO()
    if mime == JPEG and picture.mode == "RGB":
        picture.save(out, "JPEG", quality=92, subsampling=0)
        return Drawable(JPEG, out.getvalue())
    picture.save(out, "PNG", compress_level=3)
    return Drawable(PNG, out.getvalue())


def _rgb(colour: Any) -> tuple[int, int, int] | None:
    found = re.fullmatch(r"#([0-9a-fA-F]{6})", str(colour or ""))
    if not found:
        return None
    value = int(found[1], 16)
    return value >> 16, value >> 8 & 255, value & 255


def _adjust(picture: Any, colour: tuple[int, int, int] | None, tolerance: float,
            brightness: float, contrast: float, grey: bool) -> Any:
    """The picture with its effects, in the order the user meets them: the
    transparent colour is matched on the original colours."""
    import numpy as np
    from PIL import Image
    pixels = np.asarray(picture.convert("RGBA"))
    rgb: Any = pixels[..., :3].astype(np.float32)
    alpha = pixels[..., 3].copy()
    if colour is not None:
        away = np.abs(rgb - np.array(colour, dtype=np.float32)).max(axis=2)
        alpha[away <= max(0.0, min(100.0, tolerance)) * 2.55] = 0
    if brightness:
        rgb += max(-100.0, min(100.0, brightness)) * 2.55
    if contrast:
        c = max(-100.0, min(100.0, contrast)) * 2.55
        rgb = (rgb - 128.0) * (259.0 * (c + 255.0)) / (255.0 * (259.0 - c)) + 128.0
    if grey:
        rgb = np.repeat((rgb @ np.array([0.299, 0.587, 0.114], dtype=np.float32)
                         )[..., None], 3, axis=2)
    out = np.dstack([np.clip(np.rint(rgb), 0, 255).astype(np.uint8), alpha])
    result = Image.fromarray(out)
    return result if (alpha < 255).any() else result.convert("RGB")


# ---------------------------------------------------------------------------
# geometry
# ---------------------------------------------------------------------------

def footprint(entry: dict[str, Any]) -> tuple[float, float]:
    """Width and height of the box around an annotation as drawn: larger
    than ``w`` x ``h`` for a rotated image."""
    try:
        w, h = float(entry.get("w") or 0), float(entry.get("h") or 0)
    except (TypeError, ValueError):
        return 0.0, 0.0
    if entry.get("kind") != "image":
        return w, h
    turn = number(entry, "rotation") % 360.0
    if not turn:
        return w, h
    c, s = abs(math.cos(math.radians(turn))), abs(math.sin(math.radians(turn)))
    return round(w * c + h * s, 6), round(w * s + h * c, 6)


def footprint_offset(entry: dict[str, Any]) -> tuple[float, float]:
    """From the top-left of the drawn box to the annotation's ``x``/``y``."""
    try:
        w, h = float(entry.get("w") or 0), float(entry.get("h") or 0)
    except (TypeError, ValueError):
        return 0.0, 0.0
    fw, fh = footprint(entry)
    return (fw - w) / 2.0, (fh - h) / 2.0


def recrop(entry: dict[str, Any], crop: Any) -> dict[str, Any]:
    """``crop``, ``w``, ``h``, ``x`` and ``y`` for another crop of an image:
    what stays in view keeps its scale and its place on the canvas."""
    old, new = crop_of(entry), crop_of({"crop": crop})
    w, h = float(entry["w"]), float(entry["h"])
    full_w = w / (1 - old[0] - old[2])
    full_h = h / (1 - old[1] - old[3])
    new_w = max(12.0, full_w * (1 - new[0] - new[2]))
    new_h = max(12.0, full_h * (1 - new[1] - new[3]))
    # How far the middle of the kept part moves, in the turned picture.
    dx = full_w * ((new[0] - new[2]) - (old[0] - old[2])) / 2
    dy = full_h * ((new[1] - new[3]) - (old[1] - old[3])) / 2
    dx, dy = -dx if entry.get("flip_h") else dx, -dy if entry.get("flip_v") else dy
    turn = math.radians(number(entry, "rotation"))
    cx = float(entry.get("x") or 0) + w / 2 + dx * math.cos(turn) - dy * math.sin(turn)
    cy = float(entry.get("y") or 0) + h / 2 + dx * math.sin(turn) + dy * math.cos(turn)
    return {"crop": list(new), "w": round(new_w, 2), "h": round(new_h, 2),
            "x": round(cx - new_w / 2, 2), "y": round(cy - new_h / 2, 2)}


def shown_size(entry: dict[str, Any], images: Any) -> tuple[float, float] | None:
    """The cropped picture's own size in pixels, for *Reset size* and for
    keeping proportions; None when the picture is missing."""
    record = (images or {}).get(str(entry.get("image") or ""))
    if not isinstance(record, dict):
        return None
    try:
        w, h = float(record["width"]), float(record["height"])
    except (KeyError, TypeError, ValueError):
        return None
    left, top, right, bottom = crop_of(entry)
    w, h = w * (1 - left - right), h * (1 - top - bottom)
    return (w, h) if w > 0 and h > 0 else None


def start_size(width: float, height: float, longest: float = 240.0
               ) -> tuple[float, float]:
    """The size a new image is drawn at: its own, up to `longest`."""
    k = min(1.0, longest / max(width, height, 1e-9))
    return max(12.0, round(width * k, 2)), max(12.0, round(height * k, 2))


# ---------------------------------------------------------------------------
# checking values from a caller
# ---------------------------------------------------------------------------

_RANGES = {"opacity": (0.0, 1.0), "transparent_tolerance": (0.0, 100.0),
           "brightness": (-100.0, 100.0), "contrast": (-100.0, 100.0)}


def _check_flag(key: str, value: Any) -> bool:
    if not isinstance(value, bool):
        raise ImageError(f"{key} must be true or false")
    return value


def _check_key(key: str, value: Any) -> str | None:
    if value is not None and not isinstance(value, str):
        raise ImageError(f"{key} must be the key of a stored picture")
    return value


def _check_colour(key: str, value: Any) -> str | None:
    if value is not None and _rgb(value) is None:
        raise ImageError(f"{key} must be #RRGGBB or null")
    return value


def _check_crop(_key: str, value: Any) -> list[float]:
    if (not isinstance(value, (list, tuple)) or len(value) != 4
            or not all(isinstance(v, (int, float)) and 0 <= v < 1 for v in value)
            or value[0] + value[2] > 1 - MIN_CROP_LEFT
            or value[1] + value[3] > 1 - MIN_CROP_LEFT):
        raise ImageError("crop must be [left, top, right, bottom] as "
                         "fractions that leave part of the picture")
    return [round(float(v), 6) for v in value]


def _check_number(key: str, value: Any) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)) \
            or not math.isfinite(value):
        raise ImageError(f"{key} must be a number")
    if key == "rotation":
        return round(float(value) % 360.0, 4) % 360.0
    low, high = _RANGES[key]
    if not low <= value <= high:
        raise ImageError(f"{key} must be from {low:g} to {high:g}")
    return value


_CHECKS: dict[str, Any] = {
    **dict.fromkeys(("greyscale", "flip_h", "flip_v", "lock_aspect"), _check_flag),
    **dict.fromkeys(("image", "raster"), _check_key),
    **dict.fromkeys(("rotation", *_RANGES), _check_number),
    "transparent_colour": _check_colour, "crop": _check_crop,
}


def check_fields(fields: dict[str, Any]) -> dict[str, Any]:
    """The image fields in `fields`, checked and in their stored form."""
    return {key: _CHECKS[key](key, value) for key, value in fields.items()
            if key in IMAGE_DEFAULTS}
