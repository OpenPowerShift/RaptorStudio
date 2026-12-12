"""The release-metadata diff scope used by the CI workflows."""
from __future__ import annotations

import importlib.util
from pathlib import Path

_SPEC = importlib.util.spec_from_file_location(
    "release_metadata_scope",
    Path(__file__).resolve().parents[2] / "tools" / "release_metadata_scope.py")
assert _SPEC and _SPEC.loader
scope = importlib.util.module_from_spec(_SPEC)
_SPEC.loader.exec_module(scope)


def test_a_version_bump_normalises_away():
    old = '[project]\nname = "raptor-studio"\nversion = "0.12.0"\n'
    new = '[project]\nname = "raptor-studio"\nversion = "0.13.0"\n'
    assert scope._normalise("pyproject.toml", old) == \
        scope._normalise("pyproject.toml", new)


def test_a_dependency_change_does_not_normalise_away():
    old = ('[project]\nversion = "0.12.0"\ndependencies = ["foo==1"]\n')
    new = ('[project]\nversion = "0.13.0"\ndependencies = ["foo==2"]\n')
    assert scope._normalise("pyproject.toml", old) != \
        scope._normalise("pyproject.toml", new)


def test_the_uv_lock_package_version_normalises_but_dependency_versions_do_not():
    old = ('[[package]]\nname = "raptor-studio"\nversion = "0.12.0"\n'
           '[[package]]\nname = "foo"\nversion = "1"\n')
    new = ('[[package]]\nname = "raptor-studio"\nversion = "0.13.0"\n'
           '[[package]]\nname = "foo"\nversion = "1"\n')
    assert scope._normalise("uv.lock", old) == scope._normalise("uv.lock", new)
    bumped = new.replace('name = "foo"\nversion = "1"',
                         'name = "foo"\nversion = "2"')
    assert scope._normalise("uv.lock", old) != scope._normalise("uv.lock", bumped)


def test_the_mcp_pin_normalises_with_the_version():
    old = ('[project]\nversion = "0.12.0"\n'
           'dependencies = ["raptor-studio[mcp]==0.12.0"]\n')
    new = ('[project]\nversion = "0.13.0"\n'
           'dependencies = ["raptor-studio[mcp]==0.13.0"]\n')
    path = "packaging/raptor-studio-mcp/pyproject.toml"
    assert scope._normalise(path, old) == scope._normalise(path, new)


def test_a_pin_with_an_extra_marker_does_not_normalise_away():
    old = ('[project]\nversion = "0.12.0"\n'
           'dependencies = ["raptor-studio[mcp]==0.12.0"]\n')
    new = ('[project]\nversion = "0.13.0"\n'
           'dependencies = ["raptor-studio[mcp]==0.13.0; sys_platform == \'win32\'"]\n')
    path = "packaging/raptor-studio-mcp/pyproject.toml"
    assert scope._normalise(path, old) != scope._normalise(path, new)


def test_server_json_normalises_only_version_fields():
    old = '{"version": "0.12.0", "packages": [{"version": "0.12.0"}]}'
    new = '{"version": "0.13.0", "packages": [{"version": "0.13.0"}]}'
    assert scope._normalise("server.json", old) == \
        scope._normalise("server.json", new)
    changed = '{"version": "0.13.0", "packages": [{"version": "0.13.0", "x": 1}]}'
    assert scope._normalise("server.json", old) != \
        scope._normalise("server.json", changed)


def _patch(monkeypatch, files, base, head=None):
    head = base if head is None else head
    monkeypatch.setattr(scope, "_changed", lambda base, head: files)
    monkeypatch.setattr(scope, "_show",
                        lambda ref, path: (head if ref == "head" else base).get(path))


def test_a_release_pr_diff_is_recognised(monkeypatch):
    files = ["pyproject.toml", "raptor/__init__.py", "CHANGELOG.md"]
    base = {
        "pyproject.toml":
            '[project]\nversion = "0.12.0"\n',
        "raptor/__init__.py":
            '__version__ = "0.12.0"  # x-release-please-version\n',
    }
    head = {
        "pyproject.toml":
            '[project]\nversion = "0.13.0"\n',
        "raptor/__init__.py":
            '__version__ = "0.13.0"  # x-release-please-version\n',
    }
    _patch(monkeypatch, files, base, head)
    assert scope.is_release_only("base", "head") is True


def test_a_code_change_is_not_release_only(monkeypatch):
    _patch(monkeypatch, ["pyproject.toml", "raptor/gui/ui/diagram.py"],
           {"pyproject.toml": '[project]\nversion = "0.12.0"\n'})
    assert scope.is_release_only("base", "head") is False


def test_a_real_dependency_bump_is_not_release_only(monkeypatch):
    files = ["pyproject.toml", "uv.lock"]
    base = {
        "pyproject.toml":
            '[project]\nversion = "0.12.0"\ndependencies = ["foo==1"]\n',
        "uv.lock":
            '[[package]]\nname = "raptor-studio"\nversion = "0.12.0"\n',
    }
    head = {
        "pyproject.toml":
            '[project]\nversion = "0.12.0"\ndependencies = ["foo==2"]\n',
        "uv.lock":
            '[[package]]\nname = "raptor-studio"\nversion = "0.12.0"\n',
    }
    monkeypatch.setattr(scope, "_changed", lambda b, h: files)
    monkeypatch.setattr(scope, "_show",
                        lambda ref, path: (head if ref == "head" else base)[path])
    assert scope.is_release_only("base", "head") is False


def test_an_unparseable_file_is_not_release_only(monkeypatch):
    _patch(monkeypatch, ["pyproject.toml"],
           {"pyproject.toml": "not = [toml"})
    assert scope.is_release_only("base", "head") is False


def test_the_scope_tool_itself_is_never_release_only(monkeypatch):
    _patch(monkeypatch, ["tools/release_metadata_scope.py"], {})
    assert scope.is_release_only("base", "head") is False


def test_removing_the_release_please_marker_is_not_release_only(monkeypatch):
    files = ["packaging/raptor-studio-mcp/pyproject.toml"]
    base = {
        "packaging/raptor-studio-mcp/pyproject.toml":
            '[project]\nversion = "0.12.0"  # x-release-please-version\n'
            'dependencies = ["raptor-studio[mcp]==0.12.0"]  # x-release-please-version\n',
    }
    head = {
        "packaging/raptor-studio-mcp/pyproject.toml":
            '[project]\nversion = "0.13.0"\n'
            'dependencies = ["raptor-studio[mcp]==0.13.0"]  # x-release-please-version\n',
    }
    monkeypatch.setattr(scope, "_changed", lambda b, h: files)
    monkeypatch.setattr(scope, "_show",
                        lambda ref, path: (head if ref == "head" else base)[path])
    assert scope.is_release_only("base", "head") is False


def test_moving_the_marker_off_the_version_line_is_not_release_only(monkeypatch):
    files = ["raptor/__init__.py"]
    base = {
        "raptor/__init__.py":
            '__version__ = "0.12.0"  # x-release-please-version\n',
    }
    head = {
        "raptor/__init__.py":
            '# x-release-please-version\n__version__ = "0.13.0"\n',
    }
    monkeypatch.setattr(scope, "_changed", lambda b, h: files)
    monkeypatch.setattr(scope, "_show",
                        lambda ref, path: (head if ref == "head" else base)[path])
    assert scope.is_release_only("base", "head") is False


def test_a_wildcard_or_operator_pin_change_is_not_release_only():
    old = ('[project]\nversion = "0.12.0"\n'
           'dependencies = ["raptor-studio[mcp]==0.12.0"]\n')
    path = "packaging/raptor-studio-mcp/pyproject.toml"
    old_norm = scope._normalise(path, old)
    for pin in ("raptor-studio[mcp]==0.13.*",
                "raptor-studio[mcp]===0.13.0",
                "raptor-studio[mcp]==0.13.0+local"):
        new = ('[project]\nversion = "0.13.0"\n'
               f'dependencies = ["{pin}"]\n')
        assert scope._normalise(path, new) != old_norm, pin


def test_moving_the_pin_marker_to_the_version_line_is_not_release_only(monkeypatch):
    files = ["packaging/raptor-studio-mcp/pyproject.toml"]
    base = {
        "packaging/raptor-studio-mcp/pyproject.toml":
            '[project]\nversion = "0.12.0"  # x-release-please-version\n'
            'dependencies = ["raptor-studio[mcp]==0.12.0"]  # x-release-please-version\n',
    }
    head = {
        "packaging/raptor-studio-mcp/pyproject.toml":
            '[project]\nversion = "0.13.0"  # x-release-please-version # x-release-please-version\n'
            'dependencies = ["raptor-studio[mcp]==0.13.0"]\n',
    }
    monkeypatch.setattr(scope, "_changed", lambda b, h: files)
    monkeypatch.setattr(scope, "_show",
                        lambda ref, path: (head if ref == "head" else base)[path])
    assert scope.is_release_only("base", "head") is False


def test_a_pin_for_a_different_version_is_not_release_only(monkeypatch):
    files = [
        "pyproject.toml",
        "packaging/raptor-studio-mcp/pyproject.toml",
        "raptor/__init__.py",
        "server.json",
        ".release-please-manifest.json",
        "uv.lock",
    ]
    base = {
        "pyproject.toml": '[project]\nversion = "0.12.0"\n',
        "packaging/raptor-studio-mcp/pyproject.toml":
            '[project]\nversion = "0.12.0"\n'
            'dependencies = ["raptor-studio[mcp]==0.12.0"]\n',
        "raptor/__init__.py": '__version__ = "0.12.0"\n',
        "server.json": '{"version": "0.12.0", "packages": [{"version": "0.12.0"}]}',
        ".release-please-manifest.json": '{".": "0.12.0"}',
        "uv.lock": '[[package]]\nname = "raptor-studio"\nversion = "0.12.0"\n',
    }
    head = {
        "pyproject.toml": '[project]\nversion = "0.13.0"\n',
        "packaging/raptor-studio-mcp/pyproject.toml":
            '[project]\nversion = "0.13.0"\n'
            'dependencies = ["raptor-studio[mcp]==0.12.1"]\n',
        "raptor/__init__.py": '__version__ = "0.13.0"\n',
        "server.json": '{"version": "0.13.0", "packages": [{"version": "0.13.0"}]}',
        ".release-please-manifest.json": '{".": "0.13.0"}',
        "uv.lock": '[[package]]\nname = "raptor-studio"\nversion = "0.13.0"\n',
    }
    monkeypatch.setattr(scope, "_changed", lambda b, h: files)
    monkeypatch.setattr(scope, "_show",
                        lambda ref, path: (head if ref == "head" else base)[path])
    assert scope.is_release_only("base", "head") is False


def test_a_marker_on_a_comment_is_not_enough_for_the_pin(monkeypatch):
    files = ["packaging/raptor-studio-mcp/pyproject.toml"]
    base = {
        "packaging/raptor-studio-mcp/pyproject.toml":
            '[project]\nversion = "0.12.0"  # x-release-please-version\n'
            'dependencies = ["raptor-studio[mcp]==0.12.0"]  # x-release-please-version\n',
    }
    head = {
        "packaging/raptor-studio-mcp/pyproject.toml":
            '[project]\nversion = "0.13.0"  # x-release-please-version\n'
            'dependencies = ["raptor-studio[mcp]==0.13.0"]\n'
            '# raptor-studio[mcp]  # x-release-please-version\n',
    }
    monkeypatch.setattr(scope, "_changed", lambda b, h: files)
    monkeypatch.setattr(scope, "_show",
                        lambda ref, path: (head if ref == "head" else base)[path])
    assert scope.is_release_only("base", "head") is False
