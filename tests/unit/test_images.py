"""Image annotations without Qt: import, cleaning, effects, storage, drawing."""
from __future__ import annotations

import base64
import gzip
import io
import json

import pytest
from PIL import Image

from raptor.api.annotations import (
    BuildError, _place_at_location, list_annotations, place_annotation, update_annotation)
from raptor.api.workspace import Workspace
from raptor.core import images as im
from raptor.core import model_limits
from raptor.core.annotations import annotation_geometry
from raptor.core.fileio import rbds, rbds_versions
from raptor.core.fileio.version_edits import NewVersion, VersionEdits
from raptor.core.redact import RedactOptions, declassify
from raptor.render.svg import render_svg

SVG = (b'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 40 20">'
       b'<rect width="20" height="20" fill="#ff0000"/>'
       b'<rect x="20" width="20" height="20" fill="#0000ff"/></svg>')


def picture(fmt="PNG", size=(40, 20), mode="RGB", **kw) -> bytes:
    """Left half red, right half blue."""
    img = Image.new("RGB", size, (255, 0, 0))
    img.paste((0, 0, 255), (size[0] // 2, 0, size[0], size[1]))
    out = io.BytesIO()
    img.convert(mode).save(out, fmt, **kw)
    return out.getvalue()


def b64(data: bytes) -> str:
    return base64.b64encode(data).decode()


def model(blocks: int = 1):
    rbd = rbds.parse_rbds(json.dumps({
        "format": "raptor-studio", "version": 4,
        "elements": {"blocks": [
            {"id": i + 1, "name": f"B{i + 1}", "x": 10.0 * i, "y": 0.0}
            for i in range(blocks)]}}))
    return rbd


def pixels(shown: im.Drawable) -> Image.Image:
    return Image.open(io.BytesIO(shown.data)).convert("RGBA")


# -- import ----------------------------------------------------------------

@pytest.mark.parametrize("fmt", ["PNG", "JPEG", "GIF", "WEBP", "BMP", "TIFF"])
def test_each_bitmap_format_imports(fmt):
    key, record = im.import_image(picture(fmt))
    assert record["type"] in (im.PNG, im.JPEG)
    assert (record["width"], record["height"]) == (40, 20)
    assert im.picture_bytes(key, record)


@pytest.mark.parametrize("data", [SVG, gzip.compress(SVG)])
def test_svg_and_svgz_import_as_vectors(data):
    _key, record = im.import_image(data)
    assert record["type"] == im.SVG
    assert (record["width"], record["height"]) == (40, 20)


@pytest.mark.parametrize("data, says", [
    (b"", "empty"), (b"hello", "not a supported"), (picture()[:60], "damaged"),
    (b"<svg xmlns='http://www.w3.org/2000/svg'><g></svg>", "damaged"),
    (b"\x1f\x8bnot gzip", "damaged"),
])
def test_unusable_files_say_why(data, says):
    with pytest.raises(im.ImageError, match=says):
        im.import_image(data)


def test_a_large_picture_is_shrunk_and_a_bomb_is_refused(monkeypatch):
    _key, record = im.import_image(picture(size=(5000, 10)))
    assert record["width"] == im.MAX_EDGE
    monkeypatch.setattr(im, "MAX_PIXELS", 100)
    with pytest.raises(im.ImageError, match="too large to open"):
        im.import_image(picture())


def test_a_picture_over_the_byte_limit_is_made_to_fit(monkeypatch):
    import os
    noise = Image.frombytes("RGBA", (200, 200), os.urandom(160_000))
    out = io.BytesIO()
    noise.save(out, "PNG")
    monkeypatch.setattr(im, "MAX_IMAGE_BYTES", 50_000)
    key, record = im.import_image(out.getvalue())
    assert len(im.picture_bytes(key, record)) <= 50_000


def test_a_photo_is_turned_upright_and_loses_its_metadata():
    exif = Image.Exif()
    exif[0x0112] = 6                    # stored on its side
    exif[0x010E] = "SECRET-PLACE"
    key, record = im.import_image(picture("JPEG", exif=exif))
    assert (record["width"], record["height"]) == (20, 40)
    data = im.picture_bytes(key, record)
    assert b"SECRET-PLACE" not in data and not Image.open(io.BytesIO(data)).getexif()


def test_a_16_bit_picture_keeps_its_greys():
    img = Image.new("I;16", (2, 1))
    img.putpixel((0, 0), 0)
    img.putpixel((1, 0), 40000)
    out = io.BytesIO()
    img.save(out, "PNG")
    key, record = im.import_image(out.getvalue())
    got = Image.open(io.BytesIO(im.picture_bytes(key, record))).convert("L")
    assert [got.getpixel((x, 0)) for x in (0, 1)] == [0, 255]


# -- SVG safety --------------------------------------------------------------

@pytest.mark.parametrize("bad", [
    '<script>alert(1)</script>', '<rect onload="alert(1)"/>',
    '<image href="http://evil.example/a.png"/>',
    '<image xlink:href="file:///etc/passwd"/>',
    '<use href="http://evil.example/a.svg#x"/>',
    '<foreignObject><p xmlns="http://www.w3.org/1999/xhtml">evil</p></foreignObject>',
    '<style>@import url(http://evil.example/a.css);</style>',
    '<style>rect{fill:url("http://evil.example/a#b")}</style>',
    r'<style>rect{fill:\75rl(http://evil.example/a)}</style>',
    '<rect style="fill:url(http://evil.example/a)"/>',
    '<rect fill="url(http://evil.example/a)"/>',
    '<a href="javascript:alert(1)"><rect/></a>',
    '<set attributeName="href" to="javascript:alert(1)"/>',
    '<image href="data:image/svg+xml;base64,PHN2Zy8+"/>',
    '<g xml:base="http://evil.example/"/>',
])
def test_nothing_in_an_svg_runs_or_reaches_outside(bad):
    text = ('<svg xmlns="http://www.w3.org/2000/svg" '
            'xmlns:xlink="http://www.w3.org/1999/xlink" viewBox="0 0 9 9">'
            f'{bad}<circle r="3"/></svg>')
    clean = im.clean_svg(text.encode())[0].decode()
    assert "circle" in clean
    for word in ("evil", "alert", "passwd", "script", "svg+xml"):
        assert word not in clean, clean


def test_an_svg_keeps_its_own_gradients():
    text = ('<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 9 9"><defs>'
            '<linearGradient id="g"/></defs><rect fill="url(#g)" '
            'style="stroke:url(#g)"/></svg>')
    assert im.clean_svg(text.encode())[0].decode().count("url(#g)") == 2


@pytest.mark.parametrize("encoding", ["utf-8", "utf-16"])
def test_xml_entities_are_refused(encoding):
    text = ('<?xml version="1.0"?><!DOCTYPE svg [<!ENTITY a "aaaa">]>'
            '<svg xmlns="http://www.w3.org/2000/svg"><text>&a;</text></svg>')
    with pytest.raises(im.ImageError, match="entities"):
        im.import_image(text.encode(encoding))


def test_an_unclean_svg_in_a_model_file_is_cleaned_before_drawing():
    bad = SVG.replace(b"</svg>", b"<script>alert(1)</script></svg>")
    key, record = im.make_record(im.SVG, bad, 40, 20)
    shown = im.drawable({"kind": "image", "image": key}, {key: record})
    assert b"alert" not in shown.data


def test_a_record_that_does_not_match_its_key_is_not_drawn():
    key, record = im.import_image(picture())
    assert im.drawable({"image": "0" * 64}, {"0" * 64: record}) is None
    assert im.drawable({"image": key}, {key: {**record, "data": "!!"}}) is None
    assert im.drawable({"image": key}, {key: {**record, "type": "text/html"}}) is None


# -- effects -----------------------------------------------------------------

def shown_with(**fields) -> Image.Image:
    key, record = im.import_image(picture())
    return pixels(im.drawable({"image": key, **fields}, {key: record}))


def test_no_effect_draws_the_stored_picture_itself():
    key, record = im.import_image(picture())
    assert im.drawable({"image": key}, {key: record}).data == im.picture_bytes(key, record)


def test_effects_on_known_colours():
    assert shown_with(crop=[0.5, 0, 0, 0]).size == (20, 20)
    assert shown_with(crop=[0.5, 0, 0, 0]).getpixel((0, 0)) == (0, 0, 255, 255)
    keyed = shown_with(transparent_colour="#FF0000", transparent_tolerance=0)
    assert keyed.getpixel((0, 0))[3] == 0 and keyed.getpixel((39, 0))[3] == 255
    assert shown_with(brightness=100).getpixel((0, 0)) == (255, 255, 255, 255)
    assert shown_with(brightness=-100).getpixel((0, 0)) == (0, 0, 0, 255)
    assert shown_with(contrast=-100).getpixel((0, 0)) == (128, 128, 128, 255)
    assert shown_with(greyscale=True).getpixel((0, 0)) == (76, 76, 76, 255)


def test_tolerance_widens_the_transparent_colour():
    near = shown_with(transparent_colour="#F00000", transparent_tolerance=2)
    wide = shown_with(transparent_colour="#F00000", transparent_tolerance=10)
    assert near.getpixel((0, 0))[3] == 255 and wide.getpixel((0, 0))[3] == 0


def test_cropping_an_svg_keeps_it_a_vector():
    key, record = im.import_image(SVG)
    shown = im.drawable({"image": key, "crop": [0.5, 0, 0, 0]}, {key: record})
    assert shown.mime == im.SVG and b'viewBox="20 0 20 20"' in shown.data


@pytest.mark.parametrize("fields", [
    {"crop": [0.5, 0, 0.5, 0]}, {"crop": [0, 0]}, {"opacity": 2}, {"rotation": "x"},
    {"brightness": float("nan")}, {"transparent_colour": "red"}, {"flip_h": 1},
    {"image": 3}])
def test_bad_values_are_refused(fields):
    with pytest.raises(im.ImageError):
        im.check_fields(fields)


# -- file --------------------------------------------------------------------

def test_a_model_without_images_is_still_version_4():
    doc = json.loads(rbds.render_rbds(model()))
    assert doc["version"] == 4 and "images" not in doc


def test_an_image_survives_the_file_and_unused_pictures_do_not():
    rbd = model()
    entry = place_annotation(rbd, kind="image", image_base64=b64(picture()),
                             adjacent_to="B1", text="Pump", rotation=30,
                             crop=[0.1, 0, 0, 0], brightness=5)
    spare, record = im.import_image(picture(size=(8, 8)))
    rbd.images[spare] = record
    text = rbds.render_rbds(rbd)
    doc = json.loads(text)
    assert doc["version"] == 5 and list(doc["images"]) == [entry["image"]]
    back = rbds.parse_rbds(text)
    assert not back.format_warnings
    assert back.annotations == [entry] and set(back.images) == {entry["image"]}
    assert rbds.render_rbds(back) == text


def save_with_version(path, rbd, label):
    text = rbds.render_rbds(rbd)
    block = rbds_versions.prepare_versions(
        path, VersionEdits(add=[NewVersion(label=label)]), json.loads(text),
        versions_from=path if path.exists() else None)
    path.write_text(rbds_versions.embed_versions(text, block), encoding="utf-8")


def test_versions_share_one_copy_and_restore_with_the_picture(tmp_path):
    path = tmp_path / "m.rbds"
    rbd = model()
    entry = place_annotation(rbd, kind="image", image_base64=b64(picture()), x=0, y=0)
    data = rbd.images[entry["image"]]["data"]
    save_with_version(path, rbd, "one")
    entry["x"] = 5.0
    save_with_version(path, rbd, "two")
    rbd.annotations.clear()
    save_with_version(path, rbd, "gone")
    text = path.read_text(encoding="utf-8")
    assert text.count(data) == 1 and json.loads(text)["version"] == 5

    now = rbds.load_rbds(str(path))
    assert not now.annotations and not now.images
    versions = {v.label: v for v in rbds_versions.list_versions(path)}
    for label in ("one", "two"):
        assert versions[label].model_hash == rbds_versions.model_hash(versions[label].model)
        back = rbds.parse_rbds(rbds_versions.read_version_model(path, versions[label].id))
        assert back.images[entry["image"]]["data"] == data
    # the current model is the version just saved, not a changed one
    assert rbds_versions.model_digest(path) == versions["gone"].model_hash

    rbds_versions.restore_in_place(path, versions["one"].id)
    assert rbds.load_rbds(str(path)).images
    rbds_versions.restore_in_place(path, versions["gone"].id)
    keep = {v.id for v in rbds_versions.list_versions(path)
            if not im.image_keys(v.model.get("annotations"))}
    rbds_versions.rewrite_versions(path, VersionEdits(delete={
        v.id for v in rbds_versions.list_versions(path)} - keep))
    doc = json.loads(path.read_text(encoding="utf-8"))
    assert "images" not in doc and doc["version"] == 4


@pytest.mark.parametrize("policy", ["text", "all"])
def test_a_declassified_copy_has_no_picture_data(policy):
    rbd = model()
    entry = place_annotation(rbd, kind="image", image_base64=b64(picture()), x=0, y=0)
    copy, _report = declassify(rbd, RedactOptions(annotations=policy))
    text = rbds.render_rbds(copy)
    assert entry["image"] not in text and '"image"' not in text


def test_an_image_does_not_make_results_stale():
    from raptor.core.run_manifest import model_results_hash
    rbd = model()
    before = model_results_hash(rbd)
    place_annotation(rbd, kind="image", image_base64=b64(picture()), x=0, y=0)
    assert model_results_hash(rbd) == before


def test_size_limits_count_pictures_apart(monkeypatch, tmp_path):
    monkeypatch.setattr(model_limits, "MAX_MODEL_DATA_BYTES", 2000)
    pictures = json.dumps({"data": "A" * 5000}).encode()
    elements = json.dumps(["block"] * 1000).encode()
    assert model_limits.size_problem(pictures) is None
    assert "without its images" in model_limits.size_problem(elements)
    assert "per-model limit" in model_limits.size_problem(pictures, limit=4000)
    path = tmp_path / "m"
    path.write_bytes(elements)
    assert "without its images" in model_limits.size_problem(path)


# -- placement and API ---------------------------------------------------------

def test_a_rotated_image_keeps_its_gap():
    rbd = model()
    entry = place_annotation(rbd, kind="image", image_base64=b64(picture()),
                             adjacent_to="B1", location="above", gap=12, rotation=90,
                             w=100, h=50)
    g = annotation_geometry(entry)
    assert (g["half_w"], g["half_h"]) == pytest.approx((25, 50))
    from raptor.api.annotations import _anchor_for
    block = _anchor_for(rbd, "B1")
    assert g["cy"] + g["half_h"] == pytest.approx(block["cy"] - block["half_h"] - 12)
    assert g["cx"] == pytest.approx(block["cx"])
    x, y = _place_at_location(block, "above", 12, 50, 100)
    assert (g["cx"] - 25, g["cy"] - 50) == pytest.approx((x, y))


def test_layout_keeps_a_rotated_image_with_its_block():
    from raptor.api.annotations import follow_layout
    rbd = model()
    entry = place_annotation(rbd, kind="image", image_base64=b64(picture()),
                             adjacent_to="B1", rotation=90, w=100, h=50)
    before = dict(entry)
    assert follow_layout(rbd) == 0 and entry == before


def test_size_follows_the_picture():
    rbd = model()
    sized = place_annotation(rbd, kind="image", image_base64=b64(picture()), x=0, y=0, w=80)
    assert (sized["w"], sized["h"]) == (80, 40)
    big = place_annotation(rbd, kind="image", image_base64=b64(picture(size=(1000, 500))),
                           x=0, y=0)
    assert (big["w"], big["h"]) == (240, 120)


def test_api_update_and_list(tmp_path):
    ws = Workspace(str(tmp_path))
    from raptor.api.annotations import add_annotation
    mid = ws.create_model("m")["model_id"]
    made = add_annotation(ws, mid, kind="image", image_base64=b64(picture()),
                          x=0, y=0, text="Pump")
    aid = made["annotation_id"]
    update_annotation(ws, mid, aid, {"brightness": 20, "rotation": -90})
    listed = list_annotations(ws, mid)["annotations"][0]
    assert listed["rotation"] == 270 and listed["brightness"] == 20
    assert listed["picture"] == {"type": im.PNG, "width": 40, "height": 20}
    assert "data" not in json.dumps(listed)
    update_annotation(ws, mid, aid, {"image_base64": b64(picture(size=(10, 10)))})
    listed = list_annotations(ws, mid)["annotations"][0]
    assert listed["picture"]["width"] == 10 and listed["brightness"] == 20
    before = json.dumps(ws.get(mid).rbd.annotations)
    for patch in ({"crop": [1, 1, 1, 1]}, {"image_base64": "@@"}, {"image": "nope"}):
        with pytest.raises(BuildError):
            update_annotation(ws, mid, aid, patch)
    assert json.dumps(ws.get(mid).rbd.annotations) == before


def test_reanchoring_keeps_the_picture_and_its_size():
    rbd = model()
    entry = place_annotation(rbd, kind="image", image_base64=b64(picture()),
                             adjacent_to="B1", w=77, h=33, rotation=15)

    class One:
        def get(self, _mid):
            return type("H", (), {"rbd": rbd})()

        def save(self, _mid):
            pass
    out = update_annotation(One(), "m", entry["id"], {"location": "left"})["annotation"]
    assert (out["image"], out["w"], out["h"], out["rotation"]) == (entry["image"], 77, 33, 15)


@pytest.mark.parametrize("kwargs", [
    {"kind": "image", "x": 0, "y": 0}, {"kind": "rect", "x": 0, "y": 0, "rotation": 5},
    {"kind": "rect", "x": 0, "y": 0, "image_base64": "AAAA"}])
def test_bad_requests_leave_the_model_alone(kwargs):
    rbd = model()
    with pytest.raises(BuildError):
        place_annotation(rbd, **kwargs)
    assert not rbd.annotations and not rbd.images


# -- SVG export -----------------------------------------------------------------

def test_svg_export_draws_the_adjusted_picture_turned_and_framed():
    rbd = model()
    entry = place_annotation(rbd, kind="image", image_base64=b64(picture()), x=0, y=0,
                             w=80, h=40, rotation=30, flip_h=True, opacity=0.5,
                             greyscale=True, border_width=2, text='A "b" <c>')
    text, meta = render_svg(rbd)
    shown = im.drawable(entry, rbd.images)
    assert shown.uri in text and 'rotate(30 40.00 20.00)' in text
    assert 'opacity="0.5"' in text and "scale(-1 1)" in text and meta["annotations_drawn"] == 1
    from xml.etree import ElementTree as ET
    ET.fromstring(text)


def test_svg_export_marks_a_missing_picture():
    rbd = model()
    place_annotation(rbd, kind="image", image_base64=b64(picture()), x=0, y=0)
    rbd.images.clear()
    text, _meta = render_svg(rbd)
    assert "<image" not in text and 'stroke-dasharray="4 3"' in text


# -- libraries --------------------------------------------------------------------

def test_a_copied_annotation_carries_its_picture():
    rbd, other = model(), model()
    entry = place_annotation(rbd, kind="image", image_base64=b64(picture()), x=0, y=0)
    back = im.unpack(im.carry(entry, rbd.images), other.images)
    assert back == entry and set(other.images) == {entry["image"]}
    forged = {**entry, im.CARRIED: {"f" * 64: rbd.images[entry["image"]]}}
    other.images.clear()
    im.unpack(forged, other.images)
    assert not other.images
