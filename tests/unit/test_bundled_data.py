"""The bundled docs and tutorial models are found in a checkout AND shipped in
the wheel: an installed MCP server once answered `read_doc` with not-found and
listed no examples, because it only looked beside the package and the wheel
puts `docs/` and `new_docs/` under the install's data directory."""
from __future__ import annotations

import os
import sys
import tomllib
import zipfile
from pathlib import Path

import pytest

from raptor import bundled
from raptor.mcp import docs, examples

REPO = Path(__file__).resolve().parents[2]


def test_data_root_is_the_checkout_here():
    assert bundled.data_root() == REPO
    assert docs.CHAPTERS.is_dir()


def test_candidate_roots_cover_venv_and_user_installs():
    roots = bundled.candidate_roots()
    assert roots[0] == REPO
    assert Path(sys.prefix).resolve() in roots


def test_data_root_finds_an_install_prefix(tmp_path, monkeypatch):
    (tmp_path / "new_docs" / "chapters").mkdir(parents=True)
    monkeypatch.setattr(bundled, "_CHECKOUT", tmp_path / "site-packages")
    monkeypatch.setattr(sys, "prefix", str(tmp_path))
    bundled.data_root.cache_clear()
    try:
        assert bundled.data_root() == tmp_path.resolve()
    finally:
        bundled.data_root.cache_clear()


def test_help_site_zip_is_extracted(tmp_path, monkeypatch):
    """The wheel ships one archive; the viewer gets a real file tree."""
    archive = tmp_path / "new_docs" / "help-site.zip"
    archive.parent.mkdir(parents=True)
    with zipfile.ZipFile(archive, "w") as zf:
        zf.writestr("raptor-studio/index.html", "<html>help</html>")
    monkeypatch.setattr(bundled, "_CHECKOUT", tmp_path / "site-packages")
    monkeypatch.setattr(sys, "prefix", str(tmp_path))
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path / "state"))
    bundled.help_site_root.cache_clear()
    try:
        root = bundled.help_site_root()
        assert root is not None
        assert (root / "raptor-studio" / "index.html").is_file()
    finally:
        bundled.help_site_root.cache_clear()


@pytest.fixture
def help_archive(tmp_path, monkeypatch):
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path / "state"))
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path / "state"))
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    archive = tmp_path / "help-site.zip"
    with zipfile.ZipFile(archive, "w") as zf:
        zf.writestr("raptor-studio/index.html", "ours")
    return archive


def test_help_is_unpacked_into_a_private_folder(help_archive, tmp_path):
    """It went to a path in the shared temporary folder that another user
    could make first, with their own pages (#741)."""
    root = bundled._extract_help_site(help_archive)
    assert tmp_path in root.parents
    assert (root / "raptor-studio" / "index.html").read_text() == "ours"
    assert os.listdir(root.parent) == [root.name]       # no staging left
    if os.name == "posix":
        assert root.parent.stat().st_mode & 0o777 == 0o700
    assert bundled._extract_help_site(help_archive) == root


@pytest.mark.skipif(os.name != "posix", reason="POSIX file owners")
def test_a_help_folder_of_another_user_is_refused(help_archive, monkeypatch):
    bundled._extract_help_site(help_archive)
    me = os.geteuid()
    monkeypatch.setattr(os, "geteuid", lambda: me + 1)
    with pytest.raises(PermissionError, match="does not belong"):
        bundled._extract_help_site(help_archive)


def test_tutorial_models_are_examples():
    names = {e["name"] for e in examples.list_examples()}
    tutorial = {p.stem for p in (REPO / "new_docs" / "models").glob("*.rbd*")}
    assert tutorial <= names
    assert examples.find_example("water1") == REPO / "new_docs" / "models" / "Water1.rbds"


def _wheel_data_files() -> set[str]:
    table = tomllib.loads((REPO / "pyproject.toml").read_text())["tool"]["setuptools"]["data-files"]
    out: set[str] = set()
    for patterns in table.values():
        for pattern in patterns:
            out |= {str(p.relative_to(REPO)) for p in REPO.glob(pattern)}
    return out


def test_wheel_ships_what_the_mcp_server_serves():
    shipped = _wheel_data_files()
    needed = [docs.RBDS_FORMAT, docs.IEC61078_DOC, docs.MCP_GUIDE,
              docs.MCP_DOCS, docs.MCP_REFERENCE,
              REPO / "docs" / "ANALYTICAL.md",
              *docs.CHAPTERS.glob("*.adoc"),
              *(REPO / "new_docs" / "models").glob("*.rbd*")]
    missing = [str(p.relative_to(REPO)) for p in needed if str(p.relative_to(REPO)) not in shipped]
    assert not missing


def test_tutorial_models_validate_clean():
    """The shipped examples are what new users open first: no errors and no
    warnings. (Seven once fanned out from a Start or hierarchy In marker,
    which Raptor 7 refuses; gen_models.py now inserts a Split node.)

    Hospital3 is the exception: chapter 20 (ch-advisor) teaches the reader
    to find and fix its mistakes, so it must stay broken. check_models.py
    lists it in REFUSED and checks the error.

    A warning is accepted only when the model's own Advisor ignore list
    names it (rule M-VAL-000 on that block, with a reason): the Hospital4
    battery's life is its 3 h autonomy, shorter than its 48 h recharge on
    purpose (ch-capstone)."""
    import json
    import re

    from raptor.api.validate import issues
    from raptor.core.fileio.rbds import load_rbds

    broken_on_purpose = {"Hospital3.rbds"}
    dirty = {}
    for path in sorted((REPO / "new_docs" / "models").glob("*.rbds")):
        if path.name in broken_on_purpose:
            assert issues(load_rbds(str(path))), f"{path.name} should have problems"
            continue
        ignored = {e.get("target") for e in
                   json.loads(path.read_text()).get("advisor", {}).get("ignored", [])
                   if e.get("rule") == "M-VAL-000" and e.get("reason")}
        found = []
        for i in issues(load_rbds(str(path))):
            m = re.match(r"Block (\d+) ", i.element or "")
            if i.severity == "warning" and m and f"block:{m.group(1)}" in ignored:
                continue
            found.append(str(i))
        if found:
            dirty[path.name] = found
    assert not dirty
