"""My apps: the list, and finding apps to put on it."""
from __future__ import annotations

import json

import pytest

from hearth.apps.myapps import shelf
from hearth.apps.myapps.shelf import FILE, WEB, AppLink
from hearth.core.updates import UpdateError


def test_the_list_survives_saving_and_bad_entries():
    links = [AppLink("Game", WEB, "https://example.com/game/"), AppLink("Tool", FILE, "/x/tool.bat")]
    saved = shelf.dump(links)
    assert shelf.load(json.loads(json.dumps(saved))) == links
    assert shelf.load([{"name": "half"}, "junk", {"name": "a", "kind": "odd", "target": "b"}]) == []
    assert shelf.load(None) == []


def test_nothing_is_listed_twice():
    game = AppLink("Game", WEB, "https://example.com/game/")
    assert shelf.add([game], [AppLink("Again", WEB, "https://example.com/game")]) == [game]
    assert len(shelf.add([game], [AppLink("Other", WEB, "https://example.com/")])) == 2


@pytest.mark.parametrize("text, address", [
    ("example.com/game", "https://example.com/game"), (" http://example.com ", "http://example.com"),
    ("javascript:alert(1)", None), ("file:///C:/x", None), ("hello", None), ("two words.com", None)])
def test_web_addresses(text, address):
    assert shelf.web_address(text) == address


def test_the_file_that_starts_an_app_is_found(tmp_path):
    folder = tmp_path / "Hollow Log"
    folder.mkdir()
    assert shelf.find_starter(folder) is None
    (folder / "index.html").write_text("x")
    assert shelf.find_starter(folder).name == "index.html"
    for name in ("Install Hollow Log.bat", "Run tests.bat", "helper.bat", "readme.txt"):
        (folder / name).write_text("x")
    assert shelf.find_starter(folder).name == "helper.bat"
    (folder / "Start game.bat").write_text("x")
    assert shelf.find_starter(folder).name == "Start game.bat"
    (folder / "HollowLog.pyw").write_text("x")
    assert shelf.find_starter(folder).name == "HollowLog.pyw"


def test_the_github_folder_is_searched_without_hearth(tmp_path):
    for name in ("amy-pie", "Hearth", "empty", ".cache"):
        (tmp_path / name).mkdir()
    for name in ("amy-pie", "Hearth"):
        (tmp_path / name / "start.bat").write_text("x")
    found = shelf.find_on_computer(tmp_path, tmp_path / "Hearth")
    assert found == [AppLink("Amy pie", FILE, str(tmp_path / "amy-pie" / "start.bat"))]
    assert shelf.find_on_computer(tmp_path / "none", tmp_path) == []


def test_web_pages_come_from_github():
    site = f"{shelf.OWNER}.github.io"
    pages = json.dumps([{"name": "uncle-jumps", "has_pages": True}, {"name": "notes", "has_pages": False},
                        {"name": site, "has_pages": True}]).encode()
    found = shelf.find_on_web(lambda url: pages)
    assert [link.target for link in found] == [f"https://{site.lower()}/", f"https://{site.lower()}/uncle-jumps/"]

    def offline(url: str) -> bytes:
        raise UpdateError("no internet")
    assert shelf.find_on_web(offline) == []


def test_the_screen(tmp_path, monkeypatch):
    QtWidgets = pytest.importorskip("PySide6.QtWidgets")
    from hearth.apps.myapps import view
    from hearth.core.settings import Settings
    from hearth.core.subapp import AppContext

    app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
    settings = Settings(tmp_path / "s.json").scoped("myapps")
    tool = tmp_path / "tool.bat"
    tool.write_text("x")
    link = AppLink("Tool", FILE, str(tool))
    monkeypatch.setattr(shelf, "find_on_computer", lambda github, hearth: [link])
    monkeypatch.setattr(shelf, "find_on_web", lambda: [])
    monkeypatch.setattr(view.ChooseDialog, "exec", lambda self: True)
    opened, said = [], []
    monkeypatch.setattr(shelf, "start_file", opened.append)
    monkeypatch.setattr(QtWidgets.QMessageBox, "warning", lambda *a: said.append(a[2]))
    widget = view.MyAppsWidget(AppContext("myapps", settings, tmp_path))
    widget.find_apps()
    widget.job.wait()
    app.processEvents()
    assert widget.links == [link] and widget.flow.count() == 1 and widget.job is None
    assert shelf.load(settings.get("apps")) == [link]
    widget.open_app(link)
    assert opened == [str(tool)]
    tool.unlink()
    widget.open_app(link)
    assert len(opened) == 1 and "isn't where it was" in said[0]
    widget.take_off(link)
    assert widget.links == [] and settings.get("apps") == []
    widget.stop()
