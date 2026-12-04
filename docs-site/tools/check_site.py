#!/usr/bin/env python3
"""Check the generated HTML site, not just its Antora sources.

`check_content.py` proves the content tree is complete and its resource IDs
resolve.  This script walks the built site and checks the things only the
rendered HTML can show:

* every local ``href``/``src`` points at a file that exists;
* every ``#fragment`` link points at an id on the same page;
* no page has duplicate ids;
* every documentation page has an ``<article class="doc">`` and a title;
* the Lunr index and search UI are present.

Run it after ``npm run build`` (``npm run check`` does both).
"""
from __future__ import annotations

import re
import sys
from collections import Counter
from html.parser import HTMLParser
from pathlib import Path
from urllib.parse import unquote, urlparse

ROOT = Path(__file__).resolve().parents[1]
SITE = ROOT / "build" / "site"
SITE_PATH = "/RaptorStudio/"


class PageParser(HTMLParser):
    def __init__(self) -> None:
        super().__init__()
        self.ids: list[str] = []
        self.urls: list[tuple[str, str]] = []
        self.has_doc = False
        self.has_h1 = False

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        data = dict(attrs)
        if "id" in data and data["id"]:
            self.ids.append(data["id"])
        if tag == "article" and "doc" in (data.get("class") or "").split():
            self.has_doc = True
        if tag == "h1":
            self.has_h1 = True
        for key in ("href", "src"):
            value = data.get(key)
            if value:
                self.urls.append((tag, value))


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
        parser.feed(page.read_text(encoding="utf-8", errors="replace"))
        rel = page.relative_to(SITE)

        duplicates = [item for item, count in Counter(parser.ids).items() if count > 1]
        if duplicates:
            errors.append(f"{rel}: duplicate id(s): {', '.join(duplicates[:5])}")

        if page != SITE / "index.html" and not parser.has_doc:
            errors.append(f"{rel}: no <article class=\"doc\">")
        if not parser.has_h1:
            errors.append(f"{rel}: no <h1>")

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
        SITE / "sitemap.xml",
    ):
        if not required.is_file():
            errors.append(f"{required.relative_to(SITE)}: missing generated asset")

    if errors:
        print(f"check_site.py: {len(errors)} problem(s):\n", file=sys.stderr)
        for error in errors[:100]:
            print(f" - {error}", file=sys.stderr)
        return 1

    print(
        f"check_site.py: OK -- {len(pages)} pages, "
        f"{local_links} local links, {fragments} fragment links."
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
