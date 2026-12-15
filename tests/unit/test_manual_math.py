"""STEM formulas: MathJax on every Antora STEM page and vector SVG in the PDF."""
from __future__ import annotations

import importlib.util
import os
import shutil
import sys
import xml.etree.ElementTree as ET
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[2]
BUILD_PDF = REPO / "tools" / "build_manual_pdf.py"
BUILD_CONTENT = REPO / "docs-site" / "tools" / "build_content.py"
MATHJAX_MODULES = REPO / "docs-site" / "node_modules" / "mathjax-full"


def _module(path: Path, name: str):
    spec = importlib.util.spec_from_file_location(name, path)
    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod
    spec.loader.exec_module(mod)
    return mod


@pytest.fixture(scope="module")
def bmp():
    return _module(BUILD_PDF, "build_manual_pdf")


@pytest.fixture(scope="module")
def bc():
    return _module(BUILD_CONTENT, "build_content")


def test_antora_has_global_stem_and_footer_loads_local_mathjax():
    playbook = (REPO / "docs-site" / "antora-playbook.yml").read_text(
        encoding="utf-8")
    assert "stem: asciimath" in playbook
    footer = (REPO / "docs-site" / "supplemental-ui" / "partials" /
              "footer-scripts.hbs").read_text(encoding="utf-8")
    assert "page.attributes.mathjax" in footer
    assert "/js/mathjax/startup.js" in footer
    config = (REPO / "docs" / "js" / "mathjax-config.js").read_text(
        encoding="utf-8")
    assert "input/asciimath" in config
    assert (REPO / "docs" / "js" / "mathjax" / "startup.js").is_file()
    pkg = (REPO / "docs-site" / "package.json").read_text(encoding="utf-8")
    assert '"mathjax-full"' in pkg


def test_every_generated_stem_page_gets_mathjax(bc):
    from pathlib import Path as _P
    pages = [
        bc.Page("user-guide-modelling", "ch03-voting.adoc", "Voting",
                _P("ch03-voting.adoc"),
                "= Voting\n\nBinary stem:[p^n] and\n\n[stem]\n++++\n"
                "R = sum_(i=k)^n binom(n, i) p^i q^(n-i)\n++++\n"),
        bc.Page("formulas", "formulas.adoc", "Formulas",
                _P("formulas.adoc"), "= Formulas\n\nInline stem:[A_o].\n"),
        bc.Page("reference", "plain.adoc", "Plain", _P("plain.adoc"),
                "= Plain\n\nNo formulas here.\n"),
    ]
    bc.ensure_mathjax(pages)
    for page in pages[:2]:
        assert ":page-mathjax: true" in page.text
        assert page.text.splitlines()[1] == ":page-mathjax: true"
    assert ":page-mathjax:" not in pages[2].text
    # Idempotent: a second pass does not duplicate the attribute.
    bc.ensure_mathjax(pages)
    assert all(page.text.count(":page-mathjax:") <= 1 for page in pages)
    # The real sources that use STEM are recognised, and the generated page
    # gets the MathJax attribute even when the source did not carry it.
    formulas_src = (REPO / "docs" / "formulas.adoc").read_text(encoding="utf-8")
    voting_src = (REPO / "new_docs" / "chapters" / "ch03-voting.adoc").read_text(
        encoding="utf-8")
    assert bc.page_uses_stem(formulas_src)
    assert bc.page_uses_stem(voting_src)
    assert ":page-mathjax: true" in voting_src
    generated = bc.Page("formulas", "formulas.adoc", "Formulas",
                        _P("formulas.adoc"), formulas_src)
    bc.ensure_mathjax([generated])
    assert ":page-mathjax: true" in generated.text
    # A chapter whose source already carries the attribute keeps it in the
    # header (directly under the title), not after a blank line.
    chapter = bc.Page(
        "user-guide-modelling", "ch03-voting.adoc", "Voting",
        _P("ch03-voting.adoc"),
        "[[ch-voting]]\n= Voting\n:stem: asciimath\n"
        ":page-mathjax: true\n\nBody stem:[p^n].\n")
    bc.ensure_mathjax([chapter])
    assert chapter.text.count(":page-mathjax:") == 1
    lines = chapter.text.splitlines()
    assert lines[0] == "[[ch-voting]]" and lines[1] == "= Voting"
    assert ":page-mathjax: true" in lines[2:4]
    # A body-only mention does not suppress the header attribute.
    body_only = bc.Page("user-guide-modelling", "body.adoc", "Body",
                        _P("body.adoc"),
                        "= Body\n\nText stem:[p^n].\n:page-mathjax: true\n")
    bc.ensure_mathjax([body_only])
    assert body_only.text.splitlines()[1] == ":page-mathjax: true"
    check = (REPO / "docs-site" / "tools" / "check_content.py").read_text(
        encoding="utf-8")
    assert "page-mathjax" in check


def test_stem_sources_use_valid_asciimath_and_render_mathjax_safe_html():
    """Every formula source uses names MathJax's AsciiMath actually knows."""
    formulas = (REPO / "docs" / "formulas.adoc").read_text(encoding="utf-8")
    voting = (REPO / "new_docs" / "chapters" / "ch03-voting.adoc").read_text(
        encoding="utf-8")
    for source in (formulas, voting):
        assert "binom(" not in source      # MathJax spells it ((n),(i))
        assert "integral" not in source    # MathJax spells it int
        assert "_0^inf" not in source      # MathJax spells infinity oo
        assert " dif " not in source       # differential d
    assert "((n),(i))" in voting
    assert "((n),(r))" in formulas
    assert "int_0^oo" in formulas

    check_site = _module(REPO / "docs-site" / "tools" / "check_site.py",
                         "check_site")
    good = (
        '<article class="doc"><h1>Voting</h1><p>Inline \\$p^n\\$.</p>'
        '<div class="stemblock"><div class="content">\\$R\\$</div></div>'
        '<script src="_/js/mathjax-config.js"></script>'
        '<script src="_/js/mathjax/startup.js"></script></article>'
    )
    assert check_site.stem_page_errors("voting.html", good,
                                       expect_stem=True) == []
    inline_only = (
        '<article class="doc"><h1>Voting</h1><p>Inline \\$p^n\\$.</p>'
        '<script src="_/js/mathjax-config.js"></script>'
        '<script src="_/js/mathjax/startup.js"></script></article>'
    )
    assert check_site.stem_page_errors("voting.html", inline_only,
                                       expect_stem=True) == []
    missing_assets = good.replace("js/mathjax/startup.js", "js/other.js")
    assert check_site.stem_page_errors("voting.html", missing_assets,
                                       expect_stem=True)
    raw_stem = good.replace("\\$p^n\\$", "stem:[p^n]")
    assert check_site.stem_page_errors("voting.html", raw_stem,
                                       expect_stem=True)
    no_math = good.replace("\\$p^n\\$", "").replace(
        '<div class="stemblock"><div class="content">\\$R\\$</div></div>',
        "")
    assert check_site.stem_page_errors("voting.html", no_math,
                                       expect_stem=True)


def test_extracted_formulas_become_images_not_raw_stem(bmp):
    text = (
        "Inline stem:[binom(n, i)] plus display:\n\n"
        "[stem]\n++++\nA_o = (\"Green\" + \"Yellow\") / "
        "(\"Green\" + \"Yellow\" + \"Red\")\n++++\n\nAfter.\n"
    )

    captured: list[dict] = []

    class FakeRenderer:
        enabled = False

        def render(self, requests):
            captured.extend(requests)
            return [f"formula-{i:04d}.svg" for i in range(1, len(requests) + 1)]

    out = bmp._replace_stem(text, renderer=FakeRenderer(), warnings=[])
    assert "stem:[" not in out and "[stem]" not in out
    assert "_asciimath(" not in out
    assert ('image:formula-0001.svg[alt="pass:[binom(n, i)]",'
            'role=formula]') in out
    assert ('image::formula-0002.svg[alt="A_o = ('
            '&quot;Green&quot; + &quot;Yellow&quot;) / (') in out
    assert "\n\nAfter." in out
    assert captured[0]["max_width"] == bmp.FORMULA_INLINE_MAX_WIDTH_PT
    assert captured[1]["max_width"] == bmp.FORMULA_MAX_WIDTH_PT
    assert captured[1]["display"] is True


def test_linear_fallback_only_when_conversion_is_unavailable(bmp):
    text = ("Inline stem:[binom(n, i)]\n\n[stem]\n++++\n"
            "p^n\n++++\n")
    out = bmp._replace_stem(text, renderer=None)
    assert "stem:[" not in out and "[stem]" not in out
    assert "_asciimath(" not in out
    assert "[.formula]#" in out
    assert "C(n, i)" in out

    class Failing:
        enabled = True

        def render(self, requests):
            return [None] * len(requests)

    warnings: list[str] = []
    out = bmp._replace_stem(text, renderer=Failing(), warnings=warnings)
    assert "image" not in out and "[.formula]#" in out
    assert warnings and "linear fallback" in warnings[0]


def test_conversion_failure_falls_back_linear(bmp, tmp_path):
    node = os.environ.get("RAPTOR_NODE") or shutil.which("node")
    if node is None:
        pytest.skip("node is not installed")
    script = tmp_path / "broken.js"
    script.write_text("process.stderr.write('boom'); process.exit(1);",
                      encoding="utf-8")
    renderer = bmp.FormulaRenderer(tmp_path, node=node, script=script)
    assert renderer.enabled, "a custom script only needs node"
    warnings: list[str] = []
    out = bmp._replace_stem("stem:[A_o]", renderer=renderer,
                            warnings=warnings)
    assert "[.formula]#" in out
    assert renderer.error == "boom"
    # A failed batch does not crash the build.


def test_generated_pdf_sources_never_keep_raw_stem_or_placeholders(
        bmp, tmp_path, monkeypatch):
    src = tmp_path / "src"
    gen = tmp_path / "generated"
    monkeypatch.setattr(bmp, "SRC", src)
    monkeypatch.setattr(bmp, "GENERATED", gen)
    monkeypatch.setattr(bmp, "BOOK", REPO / "manual" / "book.adoc")

    class FakeRenderer:
        enabled = True

        def __init__(self, out_dir):
            self.out_dir = Path(out_dir)
            self.n = 0

        def render(self, requests):
            names = []
            self.out_dir.mkdir(parents=True, exist_ok=True)
            for _req in requests:
                self.n += 1
                name = f"formula-{self.n:04d}.svg"
                (self.out_dir / name).write_text(
                    '<svg xmlns="http://www.w3.org/2000/svg" '
                    'width="10pt" height="10pt" viewBox="0 0 1000 1000">'
                    '<path d="M0 0"/></svg>', encoding="utf-8")
                names.append(name)
            return names

    monkeypatch.setattr(bmp, "FormulaRenderer", FakeRenderer)
    warnings: list[str] = []
    bmp._write_generated(warnings)
    assert not warnings
    for rel in ("docs/formulas.adoc", "new_docs/chapters/ch03-voting.adoc"):
        text = (src / rel).read_text(encoding="utf-8")
        assert "stem:[" not in text and "[stem]" not in text, rel
        assert "_asciimath(" not in text, rel
        assert "image:formula-" in text or "image::formula-" in text, rel
    svgs = list((gen / "images").glob("formula-*.svg"))
    assert svgs and all(ET.parse(p).getroot().tag.endswith("svg") for p in svgs)


def test_mathjax_node_renders_representative_equations(bmp, tmp_path):
    node = os.environ.get("RAPTOR_NODE") or shutil.which("node")
    if node is None or not MATHJAX_MODULES.is_dir():
        pytest.skip("node and docs-site mathjax-full are needed")
    renderer = bmp.FormulaRenderer(tmp_path, node=node)
    assert renderer.enabled
    requests = [
        {"expr": "p^n", "display": False,
         "max_width": bmp.FORMULA_INLINE_MAX_WIDTH_PT},
        {"expr": "((n),(i))", "display": False,
         "max_width": bmp.FORMULA_INLINE_MAX_WIDTH_PT},
        {"expr": 'A_o = ("Green" + "Yellow") / '
                 '("Green" + "Yellow" + "Red")', "display": True,
         "max_width": bmp.FORMULA_MAX_WIDTH_PT},
        {"expr": 'I_B(i) = A_i^"perfect" - A_i^"failed"',
         "display": False, "max_width": bmp.FORMULA_INLINE_MAX_WIDTH_PT},
        {"expr": "R = sum_(i=k)^n ((n),(i)) p^i q^(n-i)",
         "display": True, "max_width": bmp.FORMULA_MAX_WIDTH_PT},
    ]
    names = renderer.render(requests)
    assert all(names), renderer.error
    values = []
    for name in names:
        svg = tmp_path / name
        assert svg.is_file()
        text = svg.read_text(encoding="utf-8")
        root = ET.fromstring(text)
        assert root.tag.endswith("svg")
        width = float(root.attrib["width"].removesuffix("pt"))
        height = float(root.attrib["height"].removesuffix("pt"))
        values.append((width, height))
        assert root.attrib["viewBox"]
        assert "<path" in text and "d=" in text  # glyph outlines, not linear text
        assert "currentColor" not in text
        assert "data-mml-node" not in text
        assert "#0B2340" in text
    # The binomial is a stacked coefficient (tall), not linear "C(n, i)".
    assert values[1][1] > values[0][1] * 2
    # The fractional availability and importance equations are taller than
    # a single-line power and sit within their width budgets.
    assert values[2][1] > values[0][1] * 2
    assert values[3][0] > values[0][0] * 2
    for (width, _height), req in zip(values, requests):
        assert width <= req["max_width"] + 0.01
    # The rendered source has image macros, never raw stem markup.
    text = bmp._replace_stem(
        "stem:[((n),(i))] and\n\n[stem]\n++++\nI_B(i)\n++++\n",
        renderer=renderer, warnings=[])
    assert "stem:[" not in text and "[stem]" not in text
    assert "image:formula-" in text and "image::formula-" in text


def test_all_real_formulas_render_offline_without_warnings(bmp, tmp_path):
    node = os.environ.get("RAPTOR_NODE") or shutil.which("node")
    if node is None or not MATHJAX_MODULES.is_dir():
        pytest.skip("node and docs-site mathjax-full are needed")
    renderer = bmp.FormulaRenderer(tmp_path, node=node)
    warnings: list[str] = []
    for path in (REPO / "docs" / "formulas.adoc",
                 REPO / "new_docs" / "chapters" / "ch03-voting.adoc"):
        source = path.read_text(encoding="utf-8")
        out = bmp._replace_stem(source, renderer=renderer, warnings=warnings)
        assert not warnings, warnings
        assert "stem:[" not in out and "[stem]" not in out
        assert "image:formula-" in out and "image::formula-" in out
    svgs = list(tmp_path.glob("formula-*.svg"))
    assert len(svgs) > 120
    for svg in svgs:
        root = ET.fromstring(svg.read_text(encoding="utf-8"))
        assert root.tag.endswith("svg")
        width = float(root.attrib["width"].removesuffix("pt"))
        height = float(root.attrib["height"].removesuffix("pt"))
        assert 0 < width <= max(bmp.FORMULA_MAX_WIDTH_PT,
                                bmp.FORMULA_INLINE_MAX_WIDTH_PT) + 0.01
        assert 0 < height < 80
