"""Finding and installing new versions of Hearth."""
from __future__ import annotations

import io
import json
import shutil
import subprocess
import zipfile

import pytest

from hearth.core import updates


def pages(version: str, titles=()):
    def get(url: str) -> bytes:
        if url == updates.VERSION_URL:
            return f'"""Hearth"""\n__version__ = "{version}"\n'.encode()
        return json.dumps([{"commit": {"message": title + "\n\nmore"}} for title in titles]).encode()
    return get


def zipped(files: dict) -> bytes:
    data = io.BytesIO()
    with zipfile.ZipFile(data, "w") as archive:
        for name, text in files.items():
            archive.writestr(name, text)
    return data.getvalue()


GOOD = {"Hearth-main/hearth/__init__.py": "new", "Hearth-main/hearth/app.py": "app",
        "Hearth-main/hearth/apps/new/tool.py": "tool"}


def test_versions_compare_as_numbers():
    assert updates.is_newer("1.12.0", "1.9.9")
    assert not updates.is_newer("1.12.0", "1.12.0")
    assert not updates.is_newer("1.2", "1.10")


def test_an_update_says_what_is_new():
    found = updates.find_update("1.12.0", pages("1.13.0", ["Hearth 1.13.0: A new tool", "Tidy up",
                                                          "Hearth 1.12.0: Old news"]))
    assert found == updates.Update("1.13.0", ["1.13.0: A new tool"])
    assert updates.find_update("1.13.0", pages("1.13.0")) is None


def test_a_missing_list_of_changes_doesnt_stop_an_update():
    def get(url: str) -> bytes:
        if url == updates.VERSION_URL:
            return b'__version__ = "2.0.0"'
        raise updates.UpdateError("busy")
    assert updates.find_update("1.0.0", get) == updates.Update("2.0.0", [])


def test_a_page_without_a_version_is_reported():
    with pytest.raises(updates.UpdateError):
        updates.find_update("1.0.0", lambda url: b"<html>sign in to the wifi</html>")


def test_a_zip_replaces_files_and_keeps_the_old_ones(tmp_path):
    folder, backup = tmp_path / "Hearth", tmp_path / "old"
    (folder / "hearth").mkdir(parents=True)
    (folder / "hearth/__init__.py").write_text("old")
    (folder / "mine.txt").write_text("mine")
    updates.install_zip(folder, backup, zipped(GOOD))
    assert (folder / "hearth/__init__.py").read_text() == "new"
    assert (folder / "hearth/apps/new/tool.py").read_text() == "tool"
    assert (folder / "mine.txt").read_text() == "mine"
    assert (backup / "hearth/__init__.py").read_text() == "old"


@pytest.mark.parametrize("data", [b"not a zip", zipped({"Hearth-main/README.md": "x"}),
                                  zipped({**GOOD, "Hearth-main/../../evil.py": "x"})])
def test_a_bad_download_changes_nothing(tmp_path, data):
    (tmp_path / "hearth").mkdir()
    (tmp_path / "hearth/__init__.py").write_text("old")
    with pytest.raises(updates.UpdateError):
        updates.install_zip(tmp_path, tmp_path / "backup", data)
    assert (tmp_path / "hearth/__init__.py").read_text() == "old"
    assert not (tmp_path / "hearth/app.py").exists()


def test_a_failed_replace_puts_the_old_version_back(tmp_path, monkeypatch):
    (tmp_path / "hearth").mkdir()
    (tmp_path / "hearth/__init__.py").write_text("old")
    real = updates.os.replace

    def replace(source, target):
        if target.name == "app.py":
            raise PermissionError("in use")
        real(source, target)
    monkeypatch.setattr(updates.os, "replace", replace)
    with pytest.raises(updates.UpdateError, match="put back"):
        updates.install_zip(tmp_path, tmp_path / "backup", zipped(GOOD))
    assert (tmp_path / "hearth/__init__.py").read_text() == "old"


@pytest.mark.skipif(shutil.which("git") is None, reason="needs git")
def test_a_git_copy_is_pulled_but_never_overwrites_changes(tmp_path):
    def git(folder, *words):
        subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@example.com", *words],
                       cwd=folder, check=True, capture_output=True)
    source, copy = tmp_path / "source", tmp_path / "copy"
    source.mkdir()
    git(source, "init", "-b", "main")
    (source / "a.txt").write_text("one")
    git(source, "add", ".")
    git(source, "commit", "-m", "one")
    git(tmp_path, "clone", str(source), str(copy))
    (source / "a.txt").write_text("two")
    git(source, "commit", "-am", "two")
    updates.install(copy, tmp_path / "backup")
    assert (copy / "a.txt").read_text() == "two"
    (copy / "a.txt").write_text("my own change")
    with pytest.raises(updates.UpdateError, match="changed on this computer"):
        updates.install(copy, tmp_path / "backup")
    assert (copy / "a.txt").read_text() == "my own change"
    git(copy, "checkout", ".")
    git(copy, "checkout", "-b", "trying")
    with pytest.raises(updates.UpdateError, match="trying"):
        updates.install(copy, tmp_path / "backup")


def test_a_git_copy_without_git_explains_what_to_do(tmp_path, monkeypatch):
    (tmp_path / ".git").mkdir()
    monkeypatch.setattr(updates, "find_git", lambda: None)
    with pytest.raises(updates.UpdateError, match="Pull origin"):
        updates.install(tmp_path, tmp_path / "backup")


def test_github_desktops_own_git_is_found(tmp_path, monkeypatch):
    monkeypatch.setattr(updates.shutil, "which", lambda name: None)
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path))
    assert updates.find_git() is None
    for version in ("app-3.9.1", "app-3.10.0"):
        folder = tmp_path / "GitHubDesktop" / version / "resources/app/git/cmd"
        folder.mkdir(parents=True)
        (folder / "git.exe").write_bytes(b"")
    assert "app-3.10.0" in updates.find_git()


def test_the_button_offers_an_update(tmp_path, monkeypatch):
    QtWidgets = pytest.importorskip("PySide6.QtWidgets")
    from hearth import update_button
    from hearth.core.settings import Settings

    app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
    said = []
    monkeypatch.setattr(QtWidgets.QMessageBox, "warning", lambda *a: said.append(a[2]))
    button = update_button.UpdateButton(Settings(tmp_path / "s.json"))
    monkeypatch.setattr(updates, "find_update", lambda: updates.Update("9.9.9", ["9.9.9: Better"]))
    button.check_quietly()
    button.job.wait()
    app.processEvents()
    assert button.text() == "Update to 9.9.9"
    monkeypatch.setattr(updates, "install", lambda folder, backup: (_ for _ in ()).throw(
        updates.UpdateError("No room")))
    button._install()
    button.job.wait()
    app.processEvents()
    assert said == ["No room"] and button.isEnabled() and button.text() == "Update to 9.9.9"
    button.stop()
