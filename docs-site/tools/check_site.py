#!/usr/bin/env python3
"""Check the generated HTML site, not just its Antora sources.

`check_content.py` proves the content tree is complete and its resource IDs
resolve.  This script walks the built site and checks the things only the
rendered HTML can show:

* every local ``href``/``src`` points at a file that exists;
* every ``#fragment`` link points at an id on the same page;
* no page has duplicate ids;
* every documentation page has an ``<article class="doc">`` and a title;
* the Lunr index and search UI are present;
* block images carry the lightbox role and their page loads its script.

Run it after ``npm run build`` (``npm run check`` does both).
"""
from __future__ import annotations

import json
import re
import sys
from collections import Counter
from html.parser import HTMLParser
from pathlib import Path
from urllib.parse import unquote, urlparse

ROOT = Path(__file__).resolve().parents[1]
REPO = ROOT.parent
SITE = ROOT / "build" / "site"
SITE_PATH = "/RaptorStudio/"
MANIFEST = ROOT / "build" / "content-manifest.json"
STEM_SOURCE_RE = re.compile(r"stem:\[|^\[stem\]\s*$", re.M)
MATHJAX_DELIMITER_RE = re.compile(r"\\\$")


def stem_page_errors(rel: str, html: str, *, expect_stem: bool = False) -> list[str]:
    """Check that STEM content is MathJax-ready, not raw AsciiDoc markup."""
    errors: list[str] = []
    if STEM_SOURCE_RE.search(html):
        errors.append(f"{rel}: unprocessed STEM markup survived in the HTML")
    has_rendered_stem = (
        'class="stemblock"' in html
        or bool(MATHJAX_DELIMITER_RE.search(html))
    )
    if expect_stem or has_rendered_stem:
        if not ("js/mathjax-config.js" in html
                and "js/mathjax/startup.js" in html):
            errors.append(f"{rel}: STEM page does not load the local MathJax assets")
        if not has_rendered_stem:
            errors.append(f"{rel}: STEM page has no MathJax-ready delimiters")
    return errors


class PageParser(HTMLParser):
    def __init__(self) -> None:
        super().__init__()
        self.ids: list[str] = []
        self.urls: list[tuple[str, str]] = []
        self.has_doc = False
        self.has_h1 = False
        self.images = 0
        self.tables = 0
        self.pres = 0
        self.mermaid = 0
        self.details = 0

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        data = dict(attrs)
        if "id" in data and data["id"]:
            self.ids.append(data["id"])
        if tag == "article" and "doc" in (data.get("class") or "").split():
            self.has_doc = True
        if tag == "h1":
            self.has_h1 = True
        if tag == "img":
            self.images += 1
        elif tag == "table":
            self.tables += 1
        elif tag == "pre":
            self.pres += 1
        elif tag == "details":
            self.details += 1
        if "mermaid" in (data.get("class") or "").split():
            self.mermaid += 1
        for key in ("href", "src"):
            value = data.get(key)
            if value:
                self.urls.append((tag, value))


_IMAGEBLOCK = re.compile(r'<div class="imageblock([^"]*)"[^>]*>(.*?)</div>', re.S)


def lightbox_page_errors(rel: str, html: str) -> list[str]:
    """Every block image that is not a link carries the `lightbox` role
    (lib/lightbox-extension.js), and a page with one loads the script."""
    errors: list[str] = []
    marked = 0
    for classes, body in _IMAGEBLOCK.findall(html):
        roles = classes.split()
        if "<img" not in body or "<a " in body or "no-lightbox" in roles:
            continue
        if "lightbox" not in roles:
            errors.append(f"{rel}: a block image has no lightbox role")
            break
        marked += 1
    if marked and "/js/lightbox.js" not in html:
        errors.append(f"{rel}: has lightbox images but does not load lightbox.js")
    return errors


def local_path(page: Path, url: str) -> Path | None:
    if url.startswith("/RaptorStudio/"):
        return SITE / url[len(SITE_PATH):]
    if url.startswith("/"):
        return None
    return (page.parent / url).resolve()


def main() -> int:
    if not SITE.is_dir():
        print("check_site.py: build/site is missing; run `npm run build`", file=sys.stderr)
        return 1

    errors: list[str] = []
    pages = sorted(SITE.rglob("*.html"))
    if not pages:
        print("check_site.py: no HTML pages found", file=sys.stderr)
        return 1

    local_links = 0
    fragments = 0
    id_cache: dict[Path, set[str]] = {}

    def ids_for(path: Path) -> set[str]:
        if path not in id_cache:
            parser = PageParser()
            parser.feed(path.read_text(encoding="utf-8", errors="replace"))
            id_cache[path] = set(parser.ids)
        return id_cache[path]

    for page in pages:
        parser = PageParser()
        html = page.read_text(encoding="utf-8", errors="replace")
        parser.feed(html)
        rel = page.relative_to(SITE)
        errors.extend(stem_page_errors(str(rel), html))

        duplicates = [item for item, count in Counter(parser.ids).items() if count > 1]
        if duplicates:
            errors.append(f"{rel}: duplicate id(s): {', '.join(duplicates[:5])}")

        if page != SITE / "index.html" and not parser.has_doc:
            errors.append(f"{rel}: no <article class=\"doc\">")
        if not parser.has_h1:
            errors.append(f"{rel}: no <h1>")

        errors.extend(lightbox_page_errors(str(rel), html))

        for tag, url in parser.urls:
            if not url or url.startswith(
                ("http://", "https://", "mailto:", "javascript:", "data:", "opsmodel:")
            ):
                continue
            parsed = urlparse(url)
            if parsed.path:
                target = local_path(page, unquote(parsed.path))
                if target is None:
                    continue
                if target.is_dir():
                    target = target / "index.html"
                local_links += 1
                if not target.exists():
                    errors.append(f"{rel}: {tag} {url} -> missing file")
            if parsed.fragment:
                fragments += 1
                target_page = page
                if parsed.path:
                    target_page = local_path(page, unquote(parsed.path)) or page
                    if target_page.is_dir():
                        target_page = target_page / "index.html"
                if parsed.fragment not in ids_for(target_page):
                    errors.append(f"{rel}: {tag} {url} -> missing fragment")

    for required in (
        SITE / "search-index.js",
        SITE / "_" / "js" / "search-ui.js",
        SITE / "_" / "js" / "lightbox.js",
        SITE / "sitemap.xml",
    ):
        if not required.is_file():
            errors.append(f"{required.relative_to(SITE)}: missing generated asset")

    # 5. Structural retention: a source table, code block, image or
    #    collapsible answer must not silently disappear during conversion.
    #    Counts are intentionally conservative (built may have more, e.g.
    #    the UI logo, Mermaid SVG wrappers or the included manual partial).
    if MANIFEST.is_file():
        manifest = json.loads(MANIFEST.read_text(encoding="utf-8"))
        structure_checked = 0
        for entry in manifest["pages"]:
            src_name = entry["src"]
            if src_name.startswith("generated:"):
                continue
            source = REPO / src_name
            built = SITE / "raptor-studio" / entry["module"] / entry["page"].replace(".adoc", ".html")
            if not source.is_file() or not built.is_file():
                continue
            text = source.read_text(encoding="utf-8", errors="replace")
            is_md = source.suffix.lower() == ".md"
            source_tables = (
                len(re.findall(r"(?m)^\|?\s*:?-{3,}:?\s*\|", text))
                if is_md
                else len(re.findall(r"(?m)^\|===\s*$", text)) // 2
            )
            source_blocks = (
                len(re.findall(r"(?m)^```", text)) // 2
                if is_md
                else len(re.findall(r"(?m)^(?:----|\.\.\.\.)\s*$", text)) // 2
            )
            source_images = len(re.findall(r"(?m)^image::", text))
            source_collapsibles = len(re.findall(r"\[%collapsible\]", text))
            parser = PageParser()
            built_text = built.read_text(encoding="utf-8", errors="replace")
            parser.feed(built_text)
            if STEM_SOURCE_RE.search(text):
                errors.extend(stem_page_errors(src_name, built_text,
                                               expect_stem=True))
            if parser.tables < source_tables:
                errors.append(f"{src_name}: {source_tables} source table(s), {parser.tables} rendered")
            if parser.pres + parser.mermaid < source_blocks:
                errors.append(f"{src_name}: {source_blocks} source block(s), {parser.pres + parser.mermaid} rendered")
            if parser.images < source_images:
                errors.append(f"{src_name}: {source_images} source image(s), {parser.images} rendered")
            if parser.details < source_collapsibles:
                errors.append(f"{src_name}: {source_collapsibles} source collapsible(s), {parser.details} rendered")
            structure_checked += 1
    else:
        structure_checked = 0

    if errors:
        print(f"check_site.py: {len(errors)} problem(s):\n", file=sys.stderr)
        for error in errors[:100]:
            print(f" - {error}", file=sys.stderr)
        return 1

    print(
        f"check_site.py: OK -- {len(pages)} pages, "
        f"{local_links} local links, {fragments} fragment links, "
        f"{structure_checked} source pages structurally retained."
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
