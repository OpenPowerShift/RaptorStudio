"""The brand pack in `brand/` and the splash image the application ships."""
from __future__ import annotations

from pathlib import Path
from xml.etree import ElementTree

REPO = Path(__file__).resolve().parents[2]
BRAND = REPO / "brand"


def test_splash_image_is_the_brand_packs_square_logo():
    shipped = REPO / "raptor" / "gui" / "resources" / "raptor_logo.png"
    assert shipped.read_bytes() == (BRAND / "png" / "logo-square.png").read_bytes(), \
        "run `python brand/build_brand.py`"


def test_brand_svgs_stand_alone():
    """Live text would fall back to another font on a machine without
    Space Grotesk, and an external image would go missing."""
    files = sorted((BRAND / "svg").glob("*.svg"))
    assert files
    for path in files:
        tags = {el.tag.rpartition("}")[2] for el in ElementTree.parse(path).iter()}
        assert not tags & {"text", "image"}, f"{path.name}: {tags}"


def test_application_icon_is_the_brand_packs():
    shipped = REPO / "raptor" / "gui" / "resources" / "raptor_icon.png"
    assert shipped.read_bytes() == (BRAND / "png" / "app-icon.png").read_bytes(), \
        "run `python brand/build_brand.py`, then `python installer/make_icons.py`"
