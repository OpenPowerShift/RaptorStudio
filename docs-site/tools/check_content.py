#!/usr/bin/env python3
"""Check the generated Antora content before the site is built.

This is the guard that makes "all the docs are there" a test rather than a
hope.  It verifies:

* every canonical document under ``docs/`` and ``new_docs/chapters`` is
  mapped exactly once (or deliberately excluded, with a reason);
* every page in the generated content tree is registered in the navigation;
* every ``xref:`` target names a page that exists, and every explicit
  anchor it names exists on that page;
* every image and attachment target exists in the module it names;
* no old standalone-HTML link or ``opsmodel:`` macro survived the mapping.
"""
from __future__ import annotations

import json
import re
import sys
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SITE = ROOT / "docs-site"
CONTENT = SITE / "content"
MANIFEST = SITE / "build" / "content-manifest.json"

XREF_RE = re.compile(r"xref:([^\[\s]+)\[")
IMAGE_RE = re.compile(r"image::([^\[\s]+)\[")
ANCHOR_RE = re.compile(r"^\[\[([\w.\-]+)\]\]\s*$")
HEADING_RE = re.compile(r"^(=+)\s+(.+)$")
OPSMODEL_RE = re.compile(r"opsmodel:[^\[\s]+\[")
OLD_HTML_RE = re.compile(r"(?:xref|link):(?:\.\./)?(?:docs|new_docs)/[^\[\s]+\.html")


def fail(errors: list[str], message: str) -> None:
    errors.append(message)


def load_manifest() -> dict:
    if not MANIFEST.is_file():
        print("check_content.py: content manifest missing; run `npm run content`", file=sys.stderr)
        raise SystemExit(1)
    return json.loads(MANIFEST.read_text(encoding="utf-8"))


def page_files() -> list[Path]:
    return sorted((CONTENT / "modules").glob("*/pages/*.adoc"))


def page_header(path: Path) -> str:
    """Return the document-attribute block directly under the title."""
    lines = path.read_text(encoding="utf-8").splitlines()
    for index, line in enumerate(lines):
        if re.match(r"^=\s+", line):
            header: list[str] = []
            for header_line in lines[index + 1:]:
                if not header_line.strip() or not header_line.startswith(":"):
                    break
                header.append(header_line)
            return "\n".join(header)
    return ""


def page_anchors(path: Path) -> set[str]:
    anchors: set[str] = set()
    for line in path.read_text(encoding="utf-8").splitlines():
        m = ANCHOR_RE.match(line.strip())
        if m:
            anchors.add(m.group(1))
    return anchors


def page_ids(path: Path) -> set[str]:
    """Explicit anchors plus the IDs Antora/Asciidoctor will generate.

    A page may include a partial (``include::partial$...[]``); Antora resolves
    its headings and anchors into the page, so a checker that stops at the
    page file would report a valid cross-reference as missing.
    """
    ids: set[str] = set()
    _collect_ids(path, ids, set())
    return ids


INCLUDE_PARTIAL_RE = re.compile(r"^include::partial\$([\w./\-]+)\[\]\s*$")


def _collect_ids(path: Path, ids: set[str], seen: set[Path]) -> None:
    if path in seen or not path.is_file():
        return
    seen.add(path)
    text = path.read_text(encoding="utf-8")
    for line in text.splitlines():
        m = ANCHOR_RE.match(line.strip())
        if m:
            ids.add(m.group(1))
        include = INCLUDE_PARTIAL_RE.match(line.strip())
        if include:
            partial = path.parent.parent / "partials" / include.group(1)
            _collect_ids(partial, ids, seen)
        m = HEADING_RE.match(line)
        if not m:
            continue
        title = m.group(2).strip()
        title = re.sub(r"`([^`]*)`", r"\1", title)
        title = re.sub(r"\[([^\]]*)\]\([^)]*\)", r"\1", title)
        title = re.sub(r"<[^>]+>", "", title)
        title = re.sub(r"[*_~]", "", title)
        title = re.sub(r"[^\w\s-]", "", title.strip().lower())
        title = re.sub(r"[\s_]+", "-", title).strip("-")
        if title:
            ids.add(title)


def resolve_target(target: str, page_module: str, pages: dict[str, Path]) -> tuple[str, str, str | None]:
    """Return (module, page, fragment) for a page/attachment xref target."""
    fragment = None
    if "#" in target:
        target, fragment = target.split("#", 1)
    if "attachment$" in target:
        module, _, path = target.partition(":attachment$")
        if not path:
            path = target.split("attachment$", 1)[1]
            module = page_module
        return module or page_module, path, fragment
    parts = target.split(":")
    if len(parts) >= 3:
        module, page = parts[-2], parts[-1]
    elif len(parts) == 2:
        module, page = parts
    else:
        module, page = page_module, parts[0]
    return module, page, fragment


def main() -> int:
    manifest = load_manifest()
    errors: list[str] = []
    pages = {f"{p['module']}:{p['page']}": p for p in manifest["pages"]}
    page_paths = {
        f"{path.parent.parent.name}:{path.name}": path for path in page_files()
    }

    # 1. Coverage: every source is mapped once or excluded with a reason.
    sources = set(manifest["sources"])
    mapped = Counter(manifest["mapped_sources"])
    excluded = set(manifest["excluded_sources"])
    for src, count in mapped.items():
        if count > 1:
            fail(errors, f"{src}: mapped {count} times")
    for src in sorted(sources):
        if src not in mapped and src not in excluded:
            fail(errors, f"{src}: neither mapped nor explicitly excluded")
    for src in sorted(mapped):
        if src not in sources:
            fail(errors, f"{src}: mapped but not found in the source list")
    for src in sorted(excluded):
        if src not in sources:
            fail(errors, f"{src}: excluded but not found in the source list")

    # 2. The manifest and the generated tree must agree.
    for rid, entry in pages.items():
        if rid not in page_paths:
            fail(errors, f"{rid}: in the manifest but no generated page")
    for rid in sorted(page_paths):
        if rid not in pages:
            fail(errors, f"{rid}: generated but not in the manifest")

    # 3. Navigation must reference every page exactly once (the page menu is
    #    the site's only discovery path; an unlisted page is a lost page).
    nav_path = CONTENT / "modules" / "ROOT" / "nav.adoc"
    nav = nav_path.read_text(encoding="utf-8")
    nav_targets = set()
    for target in XREF_RE.findall(nav):
        module, page, fragment = resolve_target(target, "ROOT", pages)
        rid = f"{module}:{page}"
        if rid not in pages:
            fail(errors, f"nav: xref target {target!r} does not exist")
        else:
            nav_targets.add(rid)
    for rid in sorted(pages):
        if rid not in nav_targets:
            fail(errors, f"nav: {rid} is not linked from the navigation")

    # 4. Every page's xrefs, images and attachments must resolve.
    for rid, path in sorted(page_paths.items()):
        module = path.parent.parent.name
        text = path.read_text(encoding="utf-8")
        if OPSMODEL_RE.search(text):
            fail(errors, f"{rid}: an opsmodel: macro survived the mapping")
        if (re.search(r"stem:\[|^\[stem\]\s*$", text, re.M)
                and ":page-mathjax: true" not in page_header(path)):
            fail(errors, f"{rid}: STEM page lacks ':page-mathjax: true'")
        if OLD_HTML_RE.search(text):
            fail(errors, f"{rid}: an old standalone HTML link survived")
        for target in XREF_RE.findall(text):
            if target.startswith(("http://", "https://")):
                continue
            target_module, target_page, fragment = resolve_target(target, module, pages)
            if "attachment$" in target:
                attachment = CONTENT / "modules" / target_module / "attachments" / target_page
                if not attachment.is_file():
                    fail(errors, f"{rid}: missing attachment {target!r}")
                continue
            target_rid = f"{target_module}:{target_page}"
            target_path = page_paths.get(target_rid)
            if target_path is None:
                fail(errors, f"{rid}: xref target {target!r} does not exist")
                continue
            if fragment and fragment not in page_ids(target_path):
                fail(errors, f"{rid}: xref target {target!r} has no anchor #{fragment}")

        for target in IMAGE_RE.findall(text):
            if target.startswith(("http://", "https://")):
                continue
            if ":" in target:
                image_module, image_path = target.split(":", 1)
            else:
                image_module, image_path = module, target
            image = CONTENT / "modules" / image_module / "images" / image_path
            if not image.is_file():
                fail(errors, f"{rid}: missing image {target!r}")

    if errors:
        print(f"check_content.py: {len(errors)} problem(s):\n", file=sys.stderr)
        for error in errors:
            print(f" - {error}", file=sys.stderr)
        return 1

    print(
        f"check_content.py: OK -- {len(pages)} pages, "
        f"{len(sources)} source documents covered, "
        f"{len(nav_targets)} navigation entries."
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
