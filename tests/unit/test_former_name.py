"""Files, folders and settings from before the application was renamed."""
from __future__ import annotations

import json
from pathlib import Path

import pytest
from PySide6.QtCore import QByteArray, QCoreApplication, QSettings

from raptor.api import file_types as ft
from raptor.core import former_name
from raptor.core.fileio import rbds

REPO = Path(__file__).resolve().parents[2]


@pytest.fixture
def settings_store(tmp_path):
    """A settings folder of its own, and the application's name put back."""
    org, app = QCoreApplication.organizationName(), QCoreApplication.applicationName()
    kind, scope = QSettings.Format.IniFormat, QSettings.Scope.UserScope
    before = Path(QSettings(kind, scope, "x", "y").fileName()).parents[1]
    QSettings.setPath(kind, scope, str(tmp_path))
    yield lambda name: QSettings(kind, scope, "OpenPowerShift", name)
    QSettings.setPath(kind, scope, str(before))
    QCoreApplication.setOrganizationName(org)
    QCoreApplication.setApplicationName(app)


def test_settings_move_to_the_new_name_on_first_load(settings_store):
    from raptor.gui.ui import settings
    old = settings_store(former_name.OLD_SETTINGS_NAME)
    values = {"appearance/dark_mode": True, "files/recent": ["a.rbds", "b.rbds"],
              "window/geometry": QByteArray(b"\x00\x01\xff"),
              "editing/block_defaults": {"mean": 3.5}, "schema_version": 2}
    for key, value in values.items():
        old.setValue(key, value)
    old.sync()
    old_file = Path(old.fileName())
    assert old_file.is_file()
    del old

    settings.name_the_application()

    assert QCoreApplication.applicationName() == "Swallowtail"
    new = settings_store("Swallowtail")
    assert new.value("window/geometry") == values["window/geometry"]
    assert new.value("files/recent") == values["files/recent"]
    assert new.value("editing/block_defaults") == values["editing/block_defaults"]
    assert settings.get_bool("appearance/dark_mode") is True
    assert not old_file.exists()


def test_a_setting_already_saved_under_the_new_name_wins(settings_store):
    from raptor.gui.ui import settings
    for name, value in ((former_name.OLD_SETTINGS_NAME, 5), ("Swallowtail", 30)):
        store = settings_store(name)
        store.setValue("files/autosave_min", value)
        store.sync()
    settings.name_the_application()
    settings.name_the_application()          # nothing left to do the second time
    assert settings.get_int("files/autosave_min") == 30


def test_the_users_folder_is_renamed_once(tmp_path):
    old = tmp_path / former_name.OLD_NAME
    (old / "recovery").mkdir(parents=True)
    (old / "recovery" / "1.rbds").write_text("work")
    new = former_name.app_folder(tmp_path)
    assert new == tmp_path / "swallowtail" and not old.exists()
    assert (new / "recovery" / "1.rbds").read_text() == "work"
    # two folders: the new one is used and the old one is not touched
    old.mkdir()
    assert former_name.app_folder(tmp_path) == new and old.is_dir()


def test_a_folder_that_cannot_be_renamed_is_used_where_it_is(tmp_path, monkeypatch):
    old = tmp_path / former_name.OLD_NAME
    old.mkdir()

    def refuse(self, target):
        raise PermissionError(target)
    monkeypatch.setattr(Path, "rename", refuse)
    assert former_name.app_folder(tmp_path) == old


def test_a_model_saved_under_the_old_name_opens_and_saves_under_the_new_one():
    text = (REPO / "tests/fixtures/hierarchy_exits/PumpStation.rbds").read_text(encoding="utf-8")
    text = text.replace('"format": "swallowtail"', f'"format": "{former_name.OLD_NAME}"')
    assert json.loads(text)["format"] == former_name.OLD_NAME
    doc = json.loads(rbds.render_rbds(rbds.parse_rbds(text)))
    assert doc["format"] == "swallowtail"
    assert doc["meta"]["generator"].startswith("Swallowtail ")


@pytest.mark.parametrize("found, same", [
    ("swallowtail-archive", True), ("raptor-studio-archive", True),
    ("swallowtail", False), ("raptor-studio", False), (None, False), (["x"], False)])
def test_is_format(found, same):
    assert former_name.is_format(found, "swallowtail-archive") is same


def test_registering_file_types_replaces_the_old_linux_entries(tmp_path, monkeypatch):
    monkeypatch.setattr(ft.shutil, "which", lambda name: None)
    old = tmp_path / "applications" / ft.OLD_DESKTOP_ID
    old.parent.mkdir()
    old.write_text("[Desktop Entry]\n")
    plan = ft.linux_plan(data_home=tmp_path, default_of=lambda mime: ft.OLD_DESKTOP_ID)
    assert plan.skipped == []                # the old entry was ours
    for step in plan.steps:
        step.run()
    assert not old.exists() and (tmp_path / "applications" / ft.DESKTOP_ID).exists()


def test_registering_file_types_replaces_the_old_windows_entries():
    classes = "Software\\Classes\\"

    class Registry(dict):
        set = dict.__setitem__

        def delete_tree(self, key):
            for name in [k for k in self if k == key or k.startswith(key + "\\")]:
                del self[name]

        def notify(self):
            pass
    reg = Registry({classes + "RaptorStudio.rbd": "x", classes + ".rbd": "RaptorStudio.rbd",
                    classes + "RaptorStudio.rbd\\DefaultIcon": "y"})
    plan = ft.windows_plan(registry=reg)
    for step in plan.steps:
        step.run()
    assert plan.skipped == [] and reg[classes + ".rbd"] == "Swallowtail.rbd"
    assert not any("RaptorStudio" in k for k in reg)
