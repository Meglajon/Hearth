"""My apps: the list, and finding apps to put on it."""
from __future__ import annotations

import json
import subprocess

import pytest
from conftest import wait_for

from hearth.apps.myapps import browser, catalogue, refresh, shelf
from hearth.apps.myapps.refresh import CopyState
from hearth.apps.myapps.shelf import FILE, WEB, AppLink
from hearth.core.updates import UpdateError, find_git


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


def test_older_lists_still_load_and_new_details_are_kept():
    old = [{"name": "Game", "kind": "web", "target": "https://example.com/"}]
    assert shelf.load(old) == [AppLink("Game", WEB, "https://example.com/")]
    assert shelf.dump(shelf.load(old)) == old
    full = AppLink("Game", WEB, "https://example.com/", section="Games", repo="game", folder="C:/game")
    assert shelf.load(json.loads(json.dumps(shelf.dump([full])))) == [full]


def _site(path: str = "") -> str:
    return f"https://{shelf.OWNER.lower()}.github.io/{path}"


def test_organising_makes_one_card_for_each_app(tmp_path):
    folder = tmp_path / "Hollow Log"
    page, tool = str(folder / "index.html"), str(tmp_path / "tools" / "tool.bat")
    listed = [AppLink("Uncle Jumps", WEB, _site("uncle-jumps/"), section="Games"),
              AppLink("Journey Through Hollow Log", WEB, _site("hollowlog/"), section="Games", repo="hollowlog")]
    before = [AppLink("Hollow Log", FILE, page), AppLink("Hollowlog", WEB, _site("hollowlog/")),
              AppLink("Tool", FILE, tool), AppLink("News", WEB, "https://example.com/")]
    copies = {"hollowlog": str(folder)}
    after = shelf.organise(before, listed, copies)
    assert [link.name for link in after] == ["Uncle Jumps", "Journey Through Hollow Log", "Tool", "News"]
    assert after[1].folder == str(folder) and shelf.folders_of(after) == {str(folder)}
    assert shelf.organise(after, listed, copies) == after                       # and it settles
    assert list(shelf.by_section(after)) == ["Games", shelf.ON_COMPUTER, shelf.OTHER_PAGES]


def test_organising_respects_what_the_user_chose(tmp_path):
    page = str(tmp_path / "Hollow Log" / "index.html")
    listed = [AppLink("Hollow", WEB, _site("hollowlog/"), repo="hollowlog"),
              AppLink("Uncle Jumps", WEB, _site("uncle-jumps/"))]
    copies = {"hollowlog": str(tmp_path / "Hollow Log")}
    renamed = shelf.organise([AppLink("Amy's game", WEB, _site("hollowlog/"))], listed, copies)
    assert renamed[0].name == "Amy's game"
    # with the web one taken off, the copy on this computer keeps its own card
    left = shelf.organise([AppLink("Hollow Log", FILE, page)], listed, copies, [shelf.key_of(listed[0])])
    assert [link.name for link in left] == ["Uncle Jumps", "Hollow Log"]


# ---------------------------------------------------------------- the home page's list

PAGE = """<script>
const SECTIONS = [
  { title: "Games", projects: [
      { name: "Crumbs & Chrome", // a comment, with "quotes"
        text: "Race tiny cars " +
              "across the table.",
        image: "images/crumbs.jpg",
        links: [ { label: "Play", url: "SITE/crumbs/" }, { label: "Code", url: "https://github.com/x" }, ], },
      { name: "Broken" },
      { name: 'It\\'s \\u00a35', links: [{ label: "Play", url: "SITE/five/" }], },
      { name: "Elsewhere", links: [{ url: "https://example.com/" }] },
  ], },
  { title: "Apps & tools", projects: [
      { repo: "Hearth", name: "Hearth", links: [{ label: "Download", url: "https://github.com/y.zip" }] },
  ] },
];
SECTIONS.forEach(section => alert(section));
</script>""".replace("SITE", _site().rstrip("/"))


def _web(page: str = PAGE, projects=(), picture: bytes = b"jpeg"):
    def get(url: str) -> bytes:
        if url == catalogue.HOME_PAGE_URL:
            return page.encode()
        if url == shelf.PAGES_URL:
            return json.dumps([{"name": name, "has_pages": True} for name in projects]).encode()
        return picture
    return get


def test_the_home_pages_games_are_read():
    links = catalogue.find_listed(_web(projects=["Hearth", "crumbs", "new-thing"]))
    assert [link.name for link in links] == ["Crumbs & Chrome", "It's £5", "New thing"]
    first = links[0]
    assert (first.section, first.about) == ("Games", "Race tiny cars across the table.")
    assert first.picture == _site("images/crumbs.jpg") and first.target == _site("crumbs/")


@pytest.mark.parametrize("page", [
    "no list here", "SECTIONS = [", 'SECTIONS = [{title: go()}]', 'SECTIONS = [{title "x"}]',
    'SECTIONS = ["a" + 5]', "SECTIONS = " + "[" * 5000])
def test_a_list_that_cant_be_read_says_so(page):
    with pytest.raises(UpdateError, match="couldn't be read"):
        catalogue.find_listed(_web(page))


def test_pictures_are_kept_once_downloaded(tmp_path):
    link = AppLink("Game", WEB, _site("g/"), picture=_site("images/../g.jpg"))
    catalogue.fetch_pictures([link], tmp_path / "p", _web(picture=b"one"))
    catalogue.fetch_pictures([link], tmp_path / "p", _web(picture=b"two"))
    assert catalogue.picture_path(link, tmp_path / "p").read_bytes() == b"one"
    assert [path.name for path in (tmp_path / "p").iterdir()] == ["g.jpg"]


# ---------------------------------------------------------------- copies on this computer

def _git(folder, *words):
    subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@example.com", *words],
                   cwd=folder, check=True, capture_output=True)


@pytest.fixture
def copy(tmp_path):
    """A copy of a project that has one newer change waiting."""
    source, folder = tmp_path / "source", tmp_path / "GitHub" / "My Game"
    source.mkdir()
    folder.parent.mkdir()
    _git(source, "init", "-b", "main")
    (source / "index.html").write_text("one")
    _git(source, "add", ".")
    _git(source, "commit", "-m", "one")
    _git(tmp_path, "clone", str(source), str(folder))
    (source / "index.html").write_text("two")
    _git(source, "commit", "-am", "two")
    return folder


def test_checking_changes_nothing_and_updating_does(copy):
    git, done = find_git(), []
    assert refresh.check(str(copy), git) == CopyState(waiting=1)
    assert (copy / "index.html").read_text() == "one"
    assert refresh.update([str(copy)], done.append) == [] and done == [str(copy)]
    assert (copy / "index.html").read_text() == "two" and refresh.check(str(copy), git) == CopyState()


def test_updating_never_overwrites_the_users_changes(copy):
    (copy / "index.html").write_text("mine")
    problems = refresh.update([str(copy)])
    assert len(problems) == 1 and "My Game" in problems[0] and "changed on this computer" in problems[0]
    assert (copy / "index.html").read_text() == "mine"


def test_a_copy_that_cant_be_checked_says_why(tmp_path):
    assert "Pull origin" in refresh.check(str(tmp_path), find_git()).problem


def test_copies_are_matched_to_their_github_project(tmp_path):
    for name, url in (("AmyPie", "https://github.com/Someone/fox-and-the-seasons.git"),
                      ("Other", "git@github.com:Someone/other"), ("Hearth", "https://github.com/Someone/Hearth"),
                      ("Elsewhere", "https://example.com/x.git")):
        (tmp_path / name / ".git").mkdir(parents=True)
        (tmp_path / name / ".git" / "config").write_text(f'[core]\n\tbare = false\n[remote "origin"]\n\turl = {url}\n'
                                                         '\tfetch = +refs/heads/*:refs/remotes/origin/*\n[branch "main"]\n')
    (tmp_path / "plain").mkdir()
    assert refresh.find_copies(tmp_path, tmp_path / "Hearth") == {
        "fox-and-the-seasons": str(tmp_path / "AmyPie"), "other": str(tmp_path / "Other")}


def test_a_refresh_without_the_internet_keeps_the_list(tmp_path):
    def offline(url: str) -> bytes:
        raise UpdateError("no internet")
    links = [AppLink("Game", WEB, _site("g/"))]
    result = refresh.refresh(links, [], tmp_path, tmp_path, tmp_path / "p", offline)
    assert result.links == links and result.note == "no internet"


# ---------------------------------------------------------------- opening

def test_web_apps_open_in_a_window_of_their_own():
    chrome = browser.program_in('"C:\\Program Files\\Google\\chrome.exe" --single-argument %1')
    assert chrome == "C:\\Program Files\\Google\\chrome.exe" and browser.program_in("") == ""
    assert browser.app_window_command("https://x.com/", chrome) == [chrome, "--app=https://x.com/"]
    assert browser.app_window_command("https://x.com/", "C:\\firefox.exe") is None
    assert browser.app_window_command("https://x.com/", "") is None


# ---------------------------------------------------------------- the screen

@pytest.fixture
def screen(app, tmp_path, monkeypatch):
    from PySide6 import QtWidgets

    from hearth.apps.myapps import view
    from hearth.core.settings import Settings
    from hearth.core.subapp import AppContext

    said = []
    for kind in ("warning", "information"):
        monkeypatch.setattr(QtWidgets.QMessageBox, kind, lambda *a: said.append(a[2]))
    monkeypatch.setattr(view, "documents_dir", lambda: tmp_path)
    widget = view.MyAppsWidget(AppContext("myapps", Settings(tmp_path / "s.json").scoped("myapps"), tmp_path))
    widget.said = said
    yield widget
    widget.stop()


def _finish(app, widget):
    assert wait_for(app, lambda: widget.job is None)


def test_adding_opening_and_taking_off(app, screen, tmp_path, monkeypatch):
    from hearth.apps.myapps import view

    tool = tmp_path / "tool.bat"
    tool.write_text("x")
    link = AppLink("Tool", FILE, str(tool))
    monkeypatch.setattr(shelf, "find_on_computer", lambda github, hearth: [link])
    monkeypatch.setattr(view.ChooseDialog, "exec", lambda self: True)
    opened = []
    monkeypatch.setattr(shelf, "start_file", opened.append)
    screen.find_apps()
    _finish(app, screen)
    assert screen.links == [link] and shelf.load(screen.ctx.settings.get("apps")) == [link]
    screen.open_app(link)
    assert opened == [str(tool)]
    tool.unlink()
    screen.open_app(link)
    assert len(opened) == 1 and "isn't where it was" in screen.said[0]
    screen.take_off(link)
    assert screen.links == [] and screen.ctx.settings.get("apps") == []


def test_web_apps_fall_back_to_a_tab(app, screen, monkeypatch):
    windows, tabs = [], []
    monkeypatch.setattr(browser, "open_window", lambda address: windows.append(address) or len(windows) == 1)
    monkeypatch.setattr(screen, "_open_tab", tabs.append)
    game = AppLink("Game", WEB, "https://example.com/")
    screen.open_app(game)
    assert tabs == []
    screen.open_app(game)
    assert tabs == [game]


def test_refreshing_updating_and_staying_off(app, screen, copy, monkeypatch):
    listed = [AppLink("My Game", WEB, _site("g/"), section="Games", repo="g"),
              AppLink("Unwanted", WEB, _site("u/"), section="Games")]
    monkeypatch.setattr(catalogue, "find_listed", lambda get: listed)
    monkeypatch.setattr(refresh, "find_copies", lambda github, hearth: {"g": str(copy)})
    screen.take_off(listed[1])
    screen.refresh_if_due()
    _finish(app, screen)
    assert [link.name for link in screen.links] == ["My Game"]                  # taken off stays off
    assert screen.waiting() == [str(copy)] and not screen.update_button.isHidden()
    assert screen.note.text() == "1 update is ready."
    screen.refresh_if_due()
    assert screen.job is None                                                   # not again so soon
    screen.update_copies(screen.waiting())
    _finish(app, screen)
    assert (copy / "index.html").read_text() == "two"
    assert screen.waiting() == [] and screen.update_button.isHidden() and screen.said == []
    screen.put_back()
    _finish(app, screen)
    assert [link.name for link in screen.links] == ["My Game", "Unwanted"]
