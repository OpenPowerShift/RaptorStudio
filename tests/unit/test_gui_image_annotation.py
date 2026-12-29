"""Image annotations on the canvas: adding, editing, undo, copy, files."""
from __future__ import annotations

import base64
import os
import pathlib

import pytest

pytest.importorskip("PySide6")

from PySide6.QtCore import QMimeData, QPoint, QPointF, Qt, QUrl  # noqa: E402
from PySide6.QtGui import QDropEvent, QImage, QPainter  # noqa: E402
from PySide6.QtTest import QTest  # noqa: E402

from raptor.core import images as im  # noqa: E402
from raptor.core.annotations import annotation_geometry  # noqa: E402
from raptor.core.fileio import rbds as rbds_io  # noqa: E402
from raptor.core.fileio.rbd import load_rbd  # noqa: E402
from raptor.gui.ui import diagram_image_mixin as dim  # noqa: E402
from raptor.gui.ui.diagram import DiagramView  # noqa: E402
from raptor.gui.ui.image_dialog import EditImageDialog, moved_crop  # noqa: E402
from tests.unit.test_images import SVG, picture  # noqa: E402

GOLD = pathlib.Path(__file__).resolve().parents[2] / "tests" / "golden"


@pytest.fixture(scope="module")
def qapp():
    from PySide6.QtWidgets import QApplication
    return QApplication.instance() or QApplication([])


def _view():
    v = DiagramView()
    v.resize(900, 600)
    v.load_rbd(load_rbd(os.path.join(GOLD, "TwoBlockRedundancy", "input.rbd")))
    v._snap_state["x"] = v._snap_state["y"] = 0.0
    return v


@pytest.fixture
def view(qapp):
    v = _view()
    yield v
    v._stack.clear()
    v.close()
    v.deleteLater()


def add(v, data=None, at=None):
    aid = v.insert_image(*im.import_image(data or picture()),
                         at or QPointF(400, 400))
    assert aid is not None
    return aid, v._anno_items[aid]


def block_point(v) -> QPointF:
    return next(iter(v._block_items.values())).sceneBoundingRect().center()


def drop(v, mime, at: QPointF):
    event = QDropEvent(QPointF(v.mapFromScene(at)), Qt.DropAction.CopyAction, mime,
                       Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier)
    v.dropEvent(event)
    return event


def test_the_image_command_adds_a_picture_and_undo_takes_it_away(
        view, tmp_path, monkeypatch):
    path = tmp_path / "pump.svg"
    path.write_bytes(SVG)
    monkeypatch.setattr(dim.fdg, "getOpenFileName", lambda *_a, **_k: (str(path), ""))
    aid = view.choose_image()
    assert view._anno_items[aid].isSelected() and view._anno_items[aid]._vector
    assert view.annotation_entry(aid)["border_width"] == 0
    view._stack.undo()
    assert not view.annotations and aid not in view._anno_items
    view._stack.redo()
    assert view.annotation_entry(aid)["kind"] == "image"


def test_unusable_files_are_named_and_the_others_are_added(
        view, tmp_path, monkeypatch):
    good, bad = tmp_path / "a.png", tmp_path / "b.png"
    good.write_bytes(picture())
    bad.write_bytes(b"not a picture")
    said = []
    monkeypatch.setattr(dim.msgbox, "warning", lambda *a, **_k: said.append(a[2]))
    mime = QMimeData()
    mime.setUrls([QUrl.fromLocalFile(str(p)) for p in (good, bad)])
    assert drop(view, mime, QPointF(500, 500)).isAccepted()
    assert len(view.annotations) == 1 and "b.png: not a supported" in said[0]


def test_a_picture_dropped_on_a_block_follows_it(view, tmp_path):
    path = tmp_path / "a.png"
    path.write_bytes(picture())
    mime = QMimeData()
    mime.setUrls([QUrl.fromLocalFile(str(path))])
    drop(view, mime, block_point(view))
    entry = view.annotations[0]
    assert entry["anchor"]["ref"].startswith("Block:")
    aid, before = entry["id"], (entry["x"], entry["y"])
    view.rotate_image(aid, 90)
    block = next(iter(view._block_items.values()))
    top = view._anchor_geometry(entry["anchor"]["ref"])
    g = annotation_geometry(view.annotation_entry(aid))
    assert g["cy"] + g["half_h"] == pytest.approx(
        top["cy"] - top["half_h"] - 12, abs=0.02)
    block.setPos(block.pos() + QPointF(70, 30))
    view.follow_anchors()
    moved = annotation_geometry(view.annotation_entry(aid))
    assert (moved["cx"] - g["cx"], moved["cy"] - g["cy"]) == pytest.approx((70, 30), abs=0.02)
    assert before != (view.annotation_entry(aid)["x"], view.annotation_entry(aid)["y"])


def test_paste_takes_a_picture_from_another_program(view, qapp):
    from PySide6.QtWidgets import QApplication
    mime = QMimeData()
    shot = QImage(30, 10, QImage.Format.Format_RGB32)
    shot.fill(Qt.GlobalColor.green)
    mime.setImageData(shot)
    assert dim.has_picture(mime)
    QApplication.clipboard().setMimeData(mime)
    assert view.can_paste() and view.paste() == 1
    assert (view.annotations[0]["w"], view.annotations[0]["h"]) == (30, 12)
    QApplication.clipboard().clear()


def test_copy_to_another_model_brings_the_picture(view, qapp):
    _aid, item = add(view)
    other = _view()
    view._scene.clearSelection()
    item.setSelected(True)
    view.copy_selection()
    other.paste()
    entry = other.annotations[0]
    assert im.CARRIED not in entry and entry["image"] in other._rbd_ref.images
    assert other._anno_items[entry["id"]]._levels
    other._stack.clear()
    other.close()
    other.deleteLater()


def test_edits_undo_and_survive_a_save(view, tmp_path):
    aid, item = add(view)
    for change in ({"brightness": 30.0}, {"rotation": 30.0}, {"flip_h": True},
                   {"crop": [0.5, 0.0, 0.0, 0.0]}, {"opacity": 0.4},
                   {"text": "Pump"}, {"border_width": 2.0}):
        before = dict(view.annotation_entry(aid))
        view.set_annotation_props(aid, change)
        after = dict(view.annotation_entry(aid))
        assert after != before
        view._stack.undo()
        assert view.annotation_entry(aid) == before
        view._stack.redo()
        assert view.annotation_entry(aid) == after
    pos = item.pos()
    view.write_back_annotations()
    assert (view.annotation_entry(aid)["x"], view.annotation_entry(aid)["y"]) \
        == (pos.x(), pos.y())
    path = tmp_path / "m.rbds"
    rbds_io.save_rbds(view._rbd_ref, str(path))
    back = rbds_io.load_rbds(str(path))
    assert back.annotations == view.annotations
    view.load_rbd(back)
    again = view._anno_items[aid]
    assert again.rotation() == 30 and again.props["flip_h"] and again._levels
    assert again.text_source() == "Pump"


def test_an_svg_gets_a_bitmap_only_while_a_colour_effect_is_on(view):
    aid, item = add(view, SVG)
    source = item.props["image"]
    view.set_annotation_props(aid, {"greyscale": True})
    assert item._vector is None and view.annotation_entry(aid)["raster"]
    view.set_annotation_props(aid, {"greyscale": False})
    entry = view.annotation_entry(aid)
    assert item._vector is not None and not entry.get("raster")
    assert entry["image"] == source


def test_resizing_keeps_proportions_and_the_far_corner(view):
    aid, item = add(view)
    view.set_annotation_props(aid, {"rotation": 40.0})
    corner = item.mapToScene(QPointF(0, 0))
    ratio = item.rect().width() / item.rect().height()
    item.resize_to(QPointF(120, 20))
    assert item.rect().width() / item.rect().height() == pytest.approx(ratio)
    now = item.mapToScene(QPointF(0, 0))
    assert (now.x(), now.y()) == pytest.approx((corner.x(), corner.y()))
    entry = view.annotation_entry(aid)
    assert (entry["x"], entry["w"]) == pytest.approx(
        (item.pos().x(), item.rect().width()), abs=0.01)
    view.set_annotation_props(aid, {"lock_aspect": False})
    item.resize_to(QPointF(100, 90))
    assert (item.rect().width(), item.rect().height()) == (100, 90)


def test_dragging_the_handle_is_one_undo_step(view, qapp):
    aid, item = add(view, picture(size=(200, 100)))
    view.show()
    item.setSelected(True)
    before = dict(view.annotation_entry(aid))
    count = view._stack.count()
    corner = view.mapFromScene(item.mapToScene(item._handle.pos()))
    port = view.viewport()
    QTest.mousePress(port, Qt.MouseButton.LeftButton, pos=corner)
    for step in (10, 25, 40):
        QTest.mouseMove(port, corner + QPoint(step, step // 2))
    QTest.mouseRelease(port, Qt.MouseButton.LeftButton, pos=corner + QPoint(40, 20))
    assert item.rect().width() > 200 and view._stack.count() == count + 1
    view._stack.undo()
    assert view.annotation_entry(aid) == before
    assert item.rect().width() == 200


def grab(v, item) -> QImage:
    """The item as the canvas draws it, nothing around it."""
    box = item.sceneBoundingRect()
    out = QImage(round(box.width()), round(box.height()),
                 QImage.Format.Format_ARGB32)
    out.fill(Qt.GlobalColor.white)
    item.setSelected(False)
    painter = QPainter(out)
    v._scene.render(painter, out.rect(), box)
    painter.end()
    return out


@pytest.mark.parametrize("data", [picture(size=(200, 100)), SVG], ids=["png", "svg"])
def test_the_canvas_draws_flips_and_rotation(view, data):
    aid, item = add(view, data, QPointF(2000, 2000))
    view.set_annotation_props(aid, {"w": 200.0, "h": 100.0})

    def ends():
        shot = grab(view, item)
        w, h = shot.width(), shot.height()
        return [shot.pixelColor(*p).name() for p in
                ((12, h // 2), (w - 12, h // 2), (w // 2, 12), (w // 2, h - 12))]
    red, blue = "#ff0000", "#0000ff"
    assert ends()[:2] == [red, blue]
    view.flip_image(aid, "flip_h")
    assert ends()[:2] == [blue, red]
    view.flip_image(aid, "flip_h")
    view.rotate_image(aid, 90)      # clockwise: the left end goes to the top
    assert ends()[2:] == [red, blue]


def test_a_block_in_front_of_a_picture_gets_the_click(view):
    aid, item = add(view, picture(size=(240, 240)), QPointF(3000, 3000))
    spot = block_point(view)
    view.set_annotation_props(aid, {"x": spot.x() - 120, "y": spot.y() - 120})
    assert view._anchor_pick_target(spot) is not item
    assert view._anchor_pick_target(spot + QPointF(-115, -115)) is item


def test_replace_keeps_place_and_colours(view, tmp_path, monkeypatch):
    aid, _item = add(view)
    view.set_annotation_props(aid, {"brightness": 10.0, "crop": [0.1, 0, 0, 0]})
    path = tmp_path / "new.png"
    path.write_bytes(picture(size=(50, 50)))
    monkeypatch.setattr(dim.fdg, "getOpenFileName", lambda *_a, **_k: (str(path), ""))
    old = dict(view.annotation_entry(aid))
    assert view.replace_image(aid)
    new = view.annotation_entry(aid)
    assert new["image"] != old["image"] and new["w"] == new["h"] == old["w"]
    assert new["brightness"] == 10 and new["crop"] == [0, 0, 0, 0]


def test_a_crop_leaves_the_rest_where_it_was_and_reset_restores_it(view):
    aid, item = add(view, picture(size=(200, 100)))
    view.set_annotation_props(aid, {"rotation": 30.0, "flip_h": True})
    state = view._anno_state(aid)
    # flipped: the picture's right half is on the left of the box
    kept = item.mapToScene(QPointF(50, 50))
    view.set_annotation_props(aid, im.recrop(state, [0.5, 0, 0, 0]))
    now = item.mapToScene(item.rect().center())
    assert (now.x(), now.y()) == pytest.approx((kept.x(), kept.y()), abs=0.02)
    view.reset_image(aid)
    entry = view.annotation_entry(aid)
    assert (entry["w"], entry["h"], entry["rotation"]) == (200, 100, 0)
    assert entry["crop"] == [0, 0, 0, 0] and not entry["flip_h"]


def test_crop_handles_stay_inside_the_picture():
    assert moved_crop([0, 0, 0, 0], 0, 0.2, 0.3) == [0.2, 0.3, 0, 0]
    assert moved_crop([0, 0, 0, 0], 4, -0.2, -0.3) == pytest.approx([0, 0, 0.2, 0.3])
    assert moved_crop([0, 0, 0.5, 0], 7, 5, 0)[0] == pytest.approx(0.49)
    assert moved_crop([0.1, 0, 0.2, 0], "move", 1, 1) == pytest.approx([0.3, 0, 0, 0])


@pytest.mark.parametrize("data", [picture(), SVG], ids=["png", "svg"])
def test_the_dialog_crops_and_picks_a_colour(view, data):
    aid, _item = add(view, data)
    entry, stored = view._anno_state(aid), dict(view._rbd_ref.images)
    dialog = EditImageDialog(view, entry, view._rbd_ref.images)
    assert dialog.changes() == {}
    dialog.edges[0].setValue(25)
    dialog.edges[2].setValue(90)        # stops before nothing is left
    assert dialog.view.crop == pytest.approx([0.25, 0, 0.74, 0])
    box = dialog.view.picture_rect()
    dialog.pick.setChecked(True)
    QTest.mouseClick(dialog.view, Qt.MouseButton.LeftButton,
                     pos=(box.topLeft() + QPointF(5, 5)).toPoint())
    assert dialog.changes()["transparent_colour"] == "#FF0000"
    assert not dialog.pick.isChecked()
    assert dialog.view._shown.pixelColor(2, 2).alpha() == 0
    assert view._rbd_ref.images == stored       # nothing joins until OK
    dialog.clear.click()
    assert "transparent_colour" not in dialog.changes()
    dialog.deleteLater()


def test_a_missing_picture_is_shown_as_a_box(view):
    aid, item = add(view)
    view._rbd_ref.images.clear()
    item.apply_props()
    grab(view, item)
    assert not item._levels and view.edit_image(aid) is False


def test_the_inspector_edits_an_image(view, qapp):
    from PySide6.QtWidgets import QCheckBox, QDoubleSpinBox
    from raptor.gui.ui.inspector import InspectorDock
    aid, item = add(view, picture(size=(200, 100)))
    panel = InspectorDock()
    panel.anchor_source = view
    got = []
    panel.annotation_prop_changed.connect(lambda a, c: got.append((a, c)))
    panel.show_annotation(item)
    widget = panel._scroll_general.widget()
    spins = widget.findChildren(QDoubleSpinBox)
    width = next(s for s in spins if s.value() == 200)
    width.setValue(100)
    assert got[-1] == (aid, {"w": 100, "h": 50})
    grey = next(b for b in widget.findChildren(QCheckBox) if b.text() == "Greyscale")
    grey.setChecked(True)
    assert got[-1] == (aid, {"greyscale": True})
    panel.deleteLater()


def test_a_library_template_carries_its_picture(view):
    from raptor.api.library.model import part_from_element
    aid, _item = add(view)
    part = part_from_element("annotation", im.carry(
        view.annotation_entry(aid), view._rbd_ref.images), name="Logo")
    other = _view()
    new = other.add_annotation_from_part(part)
    entry = other.annotation_entry(new)
    assert entry["image"] in other._rbd_ref.images and im.CARRIED not in entry
    assert base64.b64decode(other._rbd_ref.images[entry["image"]]["data"])
    other._stack.clear()
    other.close()
    other.deleteLater()


@pytest.mark.parametrize("data", [picture(size=(200, 100)), SVG], ids=["png", "svg"])
def test_the_exported_svg_looks_like_the_canvas(view, data):
    from PySide6.QtCore import QByteArray, QRectF
    from PySide6.QtSvg import QSvgRenderer

    from raptor.render.svg import render_svg
    aid, item = add(view, data, QPointF(900, 900))
    view.set_annotation_props(aid, {
        "w": 200.0, "h": 100.0, "rotation": 30.0, "flip_h": True, "opacity": 0.5,
        "crop": [0.1, 0.0, 0.0, 0.0], "contrast": 20.0, "border_width": 3.0})
    canvas = grab(view, item)
    text, _meta = render_svg(view._rbd_ref)
    renderer = QSvgRenderer(QByteArray(text.encode()))
    port, box = renderer.viewBoxF(), item.sceneBoundingRect()
    exported = QImage(canvas.size(), QImage.Format.Format_ARGB32)
    exported.fill(Qt.GlobalColor.white)
    painter = QPainter(exported)
    painter.scale(canvas.width() / box.width(), canvas.height() / box.height())
    renderer.render(painter, QRectF(port.topLeft() - box.topLeft(), port.size()))
    painter.end()
    # inside the picture, clear of its edges and the red/blue join
    for x, y in ((40, 30), (40, 70), (75, 50), (130, 50), (160, 30), (160, 70)):
        at = (item.mapToScene(QPointF(x, y)) - box.topLeft()).toPoint()
        a, b = canvas.pixelColor(at), exported.pixelColor(at)
        assert max(abs(a.red() - b.red()), abs(a.green() - b.green()),
                   abs(a.blue() - b.blue())) < 12, (x, y, a.name(), b.name())


#: Strokes that run along, and past, the edge of the SVG's own page.
_OVERHANGING_SVG = (
    b'<svg xmlns="http://www.w3.org/2000/svg" width="80" height="60" '
    b'viewBox="0 0 80 60"><rect x="0" y="0" width="80" height="60" '
    b'fill="#cde" stroke="#a00" stroke-width="16"/></svg>')


@pytest.mark.parametrize("selected", [False, True])
@pytest.mark.parametrize("data", [_OVERHANGING_SVG, None], ids=["svg", "png"])
def test_a_picture_draws_nothing_outside_the_box_qt_erases(view, data, selected):
    """What an item draws outside `boundingRect` is not erased when it
    moves, so it leaves a trail until the whole canvas is redrawn."""
    from PySide6.QtWidgets import QStyleOptionGraphicsItem
    _aid, item = add(view, data)
    item.setSelected(selected)
    pad, k = 20, 4
    box = item.boundingRect()
    image = QImage(int((box.width() + 2 * pad) * k), int((box.height() + 2 * pad) * k),
                   QImage.Format.Format_ARGB32)
    image.fill(Qt.GlobalColor.transparent)
    painter = QPainter(image)
    painter.scale(k, k)
    painter.translate(pad - box.left(), pad - box.top())
    item.paint(painter, QStyleOptionGraphicsItem())
    painter.end()
    inside = range(pad * k, image.width() - pad * k)
    rows = range(pad * k, image.height() - pad * k)
    outside = [(x, y) for x in range(0, image.width(), 2)
               for y in range(0, image.height(), 2)
               if image.pixelColor(x, y).alpha() and not (x in inside and y in rows)]
    assert outside == []


def test_a_picture_anchored_to_a_block_moves_with_it_during_the_drag(view):
    aid, item = add(view)
    bid, block = next(iter(view._block_items.items()))
    view.set_annotation_props(aid, {"anchor": {
        "target": "Block", "ref": f"Block:{bid}", "location": "above",
        "gap": 12.0}})
    view.follow_anchors()
    view.show()
    gap = item.pos() - block.pos()
    was, stored = block.pos(), view.annotation_entry(aid)
    port = view.viewport()
    at = view.mapFromScene(block.sceneBoundingRect().center())
    QTest.mousePress(port, Qt.MouseButton.LeftButton, pos=at)
    for i in range(1, 6):
        QTest.mouseMove(port, at + QPoint(12 * i, 6 * i))
        from PySide6.QtGui import QMouseEvent
        from PySide6.QtCore import QEvent
        p = QPointF(at + QPoint(12 * i, 6 * i))
        view.mouseMoveEvent(QMouseEvent(
            QEvent.Type.MouseMove, p, port.mapToGlobal(p),
            Qt.MouseButton.NoButton, Qt.MouseButton.LeftButton,
            Qt.KeyboardModifier.NoModifier))
    assert (block.pos() - was).manhattanLength() > 10
    assert item.isVisible()
    assert (item.pos() - block.pos() - gap).manhattanLength() < 0.05
    assert view.annotation_entry(aid) == stored
    steps = view._stack.count()
    QTest.mouseRelease(port, Qt.MouseButton.LeftButton, pos=at + QPoint(60, 30))
    assert view._stack.count() == steps + 1
    assert (item.pos() - block.pos() - gap).manhattanLength() < 0.05
    view._stack.undo()
    assert (item.pos() - was - gap).manhattanLength() < 0.05
