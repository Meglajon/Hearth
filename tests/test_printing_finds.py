"""Finding designs on the web: catching downloads and putting them in the parts library."""
from __future__ import annotations

import json
import os
import subprocess
import sys
import threading
import zipfile
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest
from PIL import Image

from conftest import wait_for
from hearth.apps.printing import finds, parts, webengine
from hearth.apps.printing.finds import Download, FindError
from hearth.core.gitcopy import UpdateError

ALONE = "HEARTH_BROWSER_TEST"          # set when a test has a process to itself
HEART = parts.SERVER.parent / "models" / "heart.stl"
CELTIC = parts.SERVER.parent / "models" / "celtic-heart.stl"


# ===== the rules
def test_what_is_typed_becomes_an_address():
    site = finds.SITES[0]
    assert finds.address_for(site, "  ") == site.home
    assert finds.address_for(site, "cable clip & hook") == site.search.format("cable+clip+%26+hook")
    assert finds.address_for(site, "https://example.com/thing:1") == "https://example.com/thing:1"


@pytest.mark.parametrize("title, name", [
    ("Mac mini base - the Original by ann3773 by ann - Thingiverse", "Mac mini base - the Original"),
    ("Cable clip by Jo Smith | Download free STL model | Printables.com", "Cable clip"),
    ("Cable clip - Free 3D Print Model - MakerWorld", "Cable clip"),
    ("Plain name", "Plain name"), ("", "")])
def test_names_come_from_page_titles(title, name):
    assert finds.name_from_title(title) == name


def test_a_visitor_check_is_recognised():
    assert finds.is_checking_visitor("Just a moment...")
    assert not finds.is_checking_visitor("Cable clip - Thingiverse")


def test_only_designs_are_wanted():
    assert finds.refusal("clip.STL") == "" and finds.refusal("files.zip") == ""
    assert "someone else's printer" in finds.refusal("clip.gcode")
    assert "isn't a 3D design" in finds.refusal("instructions.pdf")


def test_a_zip_is_looked_into(tmp_path):
    path = tmp_path / "thing.zip"
    with zipfile.ZipFile(path, "w") as archive:
        for name in ("files/a.stl", "files/b.3MF", "images/a.png", "__MACOSX/files/a.stl"):
            archive.writestr(name, "x")
    assert finds.pieces_in_zip(path) == ["files/a.stl", "files/b.3MF"]
    path.write_bytes(b"not a zip")
    with pytest.raises(FindError):
        finds.pieces_in_zip(path)


def test_pictures_become_modest_pngs(tmp_path):
    Image.new("RGB", (2000, 1000), "red").save(tmp_path / "picture", "JPEG")
    with Image.open(finds.as_png(tmp_path / "picture")) as image:
        assert image.format == "PNG" and image.size == (800, 400)
    (tmp_path / "picture").write_bytes(b"<html>")
    assert finds.as_png(tmp_path / "picture") is None


def test_workbenchs_answer_is_read():
    assert finds.read_answer('{"parts": [{"id": "a", "name": "A"}], "problem": ""}\n') == finds.Added("a", ["A"])
    with pytest.raises(FindError, match="damaged"):
        finds.read_answer('{"parts": [], "problem": "That STL file is empty or damaged."}')
    with pytest.raises(FindError):
        finds.read_answer("")


def test_a_download_joins_the_library(tmp_path, monkeypatch):
    monkeypatch.setenv("WORKBENCH_HOME", str(tmp_path / "home"))
    folder = tmp_path / "in"
    folder.mkdir()
    with zipfile.ZipFile(folder / "hearts.zip", "w") as archive:
        archive.write(HEART, "files/heart.stl")
        archive.write(CELTIC, "files/other.stl")
    Image.new("RGB", (40, 30)).save(folder / "picture", "JPEG")
    download = Download(folder / "hearts.zip", "Two hearts", "https://example.com/thing:1", folder / "picture")
    added = finds.add_to_library(download, ["files/heart.stl"])
    assert added == finds.Added("two-hearts", ["Two hearts"])
    again = finds.add_to_library(download, ["files/heart.stl"])
    assert again.part_id == "two-hearts"                # the same design isn't added twice
    library = tmp_path / "home" / "Library"
    part = next(part for part in parts.list_parts(library) if part.id == "two-hearts")
    assert part.picture and part.has_design and not part.is_prepared
    assert json.loads((library / "two-hearts/part.json").read_text())["source"] == "https://example.com/thing:1"
    (folder / "bad.stl").write_text("nothing")
    with pytest.raises(FindError, match="damaged"):
        finds.add_to_library(Download(folder / "bad.stl", "Bad", ""))


# ===== the web browser part
def test_the_browser_part_matches_the_qt_installed(monkeypatch):
    assert webengine.requirement("6.12.1") == "PySide6-WebEngine==6.12.1.*"
    versions = {"PySide6-WebEngine": "6.12.0.140", "PySide6-Essentials": "6.12.1"}
    monkeypatch.setattr(webengine, "_version", versions.get)
    monkeypatch.setattr(webengine.importlib.util, "find_spec", lambda name: object())
    assert not webengine.is_ready()                     # left over from an older Qt
    versions["PySide6-WebEngine"] = "6.12.1.140"
    assert webengine.is_ready()
    del versions["PySide6-WebEngine"]
    assert webengine.is_ready()                         # built in, before 6.12
    monkeypatch.setattr(webengine.importlib.util, "find_spec", lambda name: None)
    assert not webengine.is_ready()


def test_a_failed_fetch_is_explained(monkeypatch):
    class Failed:
        returncode, stderr = 1, "no internet"
    monkeypatch.setattr(webengine, "_version", lambda package: "6.12.1")
    monkeypatch.setattr(webengine, "run_quietly", lambda command, folder: Failed)
    with pytest.raises(UpdateError, match="couldn't be downloaded"):
        webengine.fetch()


# ===== the screen
def make_screen(tmp_path):
    from hearth.apps.printing.find_view import FindDesigns
    from hearth.core.settings import Settings
    from hearth.core.subapp import AppContext

    return FindDesigns(AppContext("printing", Settings(tmp_path / "s.json").scoped("printing"), tmp_path / "data"))


def test_the_screen_fetches_the_browser_part_first(app, tmp_path, monkeypatch):
    monkeypatch.setattr(webengine, "is_ready", lambda: False)
    fetched = []
    monkeypatch.setattr(webengine, "fetch", lambda: fetched.append(True))
    screen = make_screen(tmp_path)
    screen.start()
    assert screen.browser is None and not screen.search_button.isEnabled()
    screen.fetch_button.click()
    assert wait_for(app, lambda: screen.job is None)
    assert fetched and screen.fetch_button.isEnabled()
    screen.stop()


PAGE = """<html><head><title>Lovely heart by Ann - Thingiverse</title>
<meta property="og:title" content="Lovely heart by Ann"><meta property="og:image" content="/picture.jpg">
</head><body>%s</body></html>"""


class PretendSite(BaseHTTPRequestHandler):
    """A design site with one thing on it."""

    def log_message(self, *_args) -> None:
        pass

    def do_GET(self) -> None:
        kind, more, body = "application/octet-stream", {}, b""
        if self.path == "/thing":
            picture = f"http://{self.headers['Host']}/picture.jpg"
            kind, body = "text/html", (PAGE % "one").replace("/picture.jpg", picture).encode()
        elif self.path == "/other":
            kind, body = "text/html", b"<title>Other</title>"
        elif self.path == "/picture.jpg":
            kind, body = "image/jpeg", self.server.picture
        elif self.path in ("/heart.stl", "/heart.gcode"):
            body, more = HEART.read_bytes(), {"Content-Disposition": f'attachment; filename="{self.path[1:]}"'}
        self.send_response(200)
        for name, value in {"Content-Type": kind, "Content-Length": str(len(body)), **more}.items():
            self.send_header(name, value)
        self.end_headers()
        self.wfile.write(body)


@pytest.fixture
def site(tmp_path):
    Image.new("RGB", (60, 40), "red").save(tmp_path / "p.jpg")
    server = ThreadingHTTPServer(("127.0.0.1", 0), PretendSite)
    server.picture = (tmp_path / "p.jpg").read_bytes()
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{server.server_port}"
    server.shutdown()


needs_browser = pytest.mark.skipif(not webengine.is_ready(), reason="needs the web browser part")


@needs_browser
def test_a_download_on_a_site_lands_in_the_library():
    """Runs the next test in a process of its own, as the real window does: the browser can't
    share one with Hearth's other screens (see find_window.py)."""
    result = subprocess.run([sys.executable, "-m", "pytest", "-q", f"{__file__}::test_in_its_own_process"],
                            env={**os.environ, ALONE: "1"}, capture_output=True, text=True, timeout=180)
    assert result.returncode == 0, result.stdout[-4000:] + result.stderr[-2000:]


@needs_browser
@pytest.mark.skipif(ALONE not in os.environ, reason="run by the test above")
def test_in_its_own_process(app, site, tmp_path, monkeypatch):
    if sys.platform.startswith("linux") and os.geteuid() == 0:
        monkeypatch.setenv("QTWEBENGINE_DISABLE_SANDBOX", "1")      # it won't run as root otherwise
    monkeypatch.setenv("WORKBENCH_HOME", str(tmp_path / "home"))
    screen = make_screen(tmp_path)
    monkeypatch.setattr(finds, "address_for", lambda chosen, words: f"{site}/thing")
    opened = []
    screen.open_part.connect(opened.append)
    screen.resize(900, 600)
    screen.show()
    screen.start()
    page = screen.browser.page
    assert wait_for(app, lambda: page.title().startswith("Lovely heart"), 40)

    page.runJavaScript("location.href = '/heart.gcode'")
    assert wait_for(app, lambda: "someone else's printer" in screen.message.text())
    page.runJavaScript("location.href = 'bambustudio://open'")
    assert wait_for(app, lambda: "another program" in screen.message.text())

    page.runJavaScript("location.href = '/heart.stl'")
    assert wait_for(app, lambda: "in your library" in screen.message.text(), 40), screen.message.text()
    assert screen.message.text() == "Lovely heart is in your library."
    part = next(part for part in parts.list_parts(tmp_path / "home" / "Library") if part.id == "lovely-heart")
    assert part.picture is not None
    screen.part_button.click()
    assert opened == ["lovely-heart"]

    page.runJavaScript("const a = document.createElement('a'); a.href = '/other'; a.target = '_blank';"
                       "document.body.append(a); a.click()")
    assert wait_for(app, lambda: screen.browser.address().endswith("/other"))
    screen.stop()
    screen.close()


def test_hearths_icon_is_where_it_says():
    from hearth.core.paths import app_icon_path
    assert app_icon_path().is_file()


CALLER = """import sys
from PySide6.QtCore import QCoreApplication
from hearth.apps.printing.find_window import pass_on
app = QCoreApplication([])
sys.exit(0 if pass_on(*sys.argv[1:]) else 1)"""


def test_a_second_copy_hands_over_to_the_first(app):
    from hearth.apps.printing.find_window import Doorbell, pass_on

    place = f"hearth-test-{os.getpid()}"
    assert not pass_on("clip", place)
    bell, heard = Doorbell(place=place), []
    bell.rung.connect(heard.append)
    for words in ("cable clip", ""):
        caller = subprocess.Popen([sys.executable, "-c", CALLER, words, place])
        assert wait_for(app, lambda: caller.poll() is not None) and caller.returncode == 0
    assert wait_for(app, lambda: len(heard) == 2)
    assert heard == ["cable clip", ""]
    bell.server.close()
