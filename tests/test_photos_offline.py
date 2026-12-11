"""Browsing a photo library while its drive is unplugged, and collecting photo-book
photos at full size once it's back."""
import os
import time

import pytest

from hearth.apps.photos import offline
from hearth.apps.photos.catalog import Catalog
from hearth.apps.photos.meta import PhotoMeta


# ---------------------------------------------------------------- logic (no Qt)

def test_drive_of_names_the_drive_letter_or_the_folder():
    assert offline.drive_of("/media/photos") == "/media/photos"
    if os.name == "nt":
        assert offline.drive_of(r"F:\PHOTOS\Personal") == "F:"


def test_is_reachable(tmp_path):
    assert offline.is_reachable(str(tmp_path))
    assert not offline.is_reachable(str(tmp_path / "unplugged"))
    assert not offline.is_reachable("")


def test_directly_in_leaves_out_subfolders(tmp_path):
    root = str(tmp_path / "lib")
    metas = {os.path.join(root, "a.jpg"): 1, os.path.join(root, "phone", "b.jpg"): 2}
    assert list(offline.directly_in(metas, root)) == [os.path.join(root, "a.jpg")]


def test_recent_folders_keeps_unplugged_folders_that_have_saved_photos(tmp_path):
    here = str(tmp_path)
    unplugged = str(tmp_path / "gone")
    forgotten = str(tmp_path / "never-scanned")
    got = offline.recent_folders([here, unplugged, forgotten], lambda f: f == unplugged)
    assert got == [(here, True), (unplugged, False)]


def test_ready_to_collect_splits_what_can_be_copied_now():
    present = {"/books/holiday", "/photos/a.jpg", "/photos/b.jpg"}
    waiting = {"/books/holiday": ["/photos/a.jpg", "/photos/b.jpg", "/photos/gone.jpg"],
               "/unplugged/book": ["/photos/a.jpg"]}
    ready, still = offline.ready_to_collect(waiting, exists=present.__contains__)
    assert ready == {"/books/holiday": ["/photos/a.jpg", "/photos/b.jpg"]}
    assert still == 2


def test_ready_to_collect_with_nothing_waiting():
    assert offline.ready_to_collect({}) == ({}, 0)


def test_banners_read_naturally():
    assert offline.waiting_banner(1).startswith("1 photo is waiting")
    assert offline.waiting_banner(1200).startswith("1,200 photos are waiting")
    assert "62,074" in offline.offline_banner("/media/photos", 62074)
    assert "rotate photos" in offline.drive_needed_message("rotate photos", "/media/photos")


# ---------------------------------------------------------------- catalog

def test_catalog_keeps_photos_waiting_for_a_photo_book(tmp_path):
    cat = Catalog(":memory:")
    cat.collection_add("/book", [("/p/done.jpg", "/book/done.jpg")])
    cat.collection_wait("/book", ["/p/a.jpg", "/p/done.jpg"])    # done.jpg is already copied
    assert cat.collection_waiting() == {"/book": ["/p/a.jpg"]}
    assert cat.collection_sources("/book") == {"/p/a.jpg", "/p/done.jpg"}
    assert cat.collection_dests("/book") == ["/book/done.jpg"]
    # tidying the book's folder must not forget photos that haven't been copied yet
    cat.collection_remove_missing("/book", {"/book/done.jpg"})
    assert cat.collection_waiting() == {"/book": ["/p/a.jpg"]}
    cat.collection_add("/book", [("/p/a.jpg", "/book/a.jpg")])   # collected
    assert cat.collection_waiting() == {}
    assert sorted(cat.collection_dests("/book")) == ["/book/a.jpg", "/book/done.jpg"]


def test_catalog_knows_which_folders_it_has_photos_for(tmp_path):
    cat = Catalog(":memory:")
    lib = str(tmp_path / "lib")
    cat.upsert_many([PhotoMeta(path=os.path.join(lib, "a.jpg"), size=5)])
    assert cat.has_photos_under(lib)
    assert not cat.has_photos_under(str(tmp_path / "li"))        # a prefix isn't a folder
    assert cat.get(os.path.join(lib, "a.jpg")).size == 5
    assert cat.get(os.path.join(lib, "nope.jpg")) is None


# ---------------------------------------------------------------- the Photos screen

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")


@pytest.fixture(scope="module")
def app():
    QtWidgets = pytest.importorskip("PySide6.QtWidgets")
    return QtWidgets.QApplication.instance() or QtWidgets.QApplication([])


def _wait(app, until, seconds=20.0):
    end = time.time() + seconds
    while time.time() < end:
        app.processEvents()
        if until():
            return True
        time.sleep(0.01)
    return False


@pytest.fixture
def photos(app, tmp_path, monkeypatch):
    from PySide6.QtWidgets import QMessageBox

    from hearth.apps.photos.sample import build_library
    from hearth.apps.photos.view import PhotosWidget
    from hearth.core.settings import ScopedSettings, Settings
    from hearth.core.subapp import AppContext

    told = []
    monkeypatch.setattr(QMessageBox, "information", lambda *a, **k: told.append(a[2]))
    monkeypatch.setattr(QMessageBox, "warning", lambda *a, **k: told.append(a[2]))
    lib = str(tmp_path / "drive" / "Photos")
    build_library(lib)
    book = tmp_path / "Photo Books" / "Holiday"
    book.mkdir(parents=True)
    settings = ScopedSettings(Settings(tmp_path / "settings.json"), "photos")
    settings.set("books", [str(book)])
    settings.set("book", str(book))
    status = []
    ctx = AppContext("photos", settings, tmp_path / "data", set_status=status.append)
    widget = PhotosWidget(ctx)
    widget.told, widget.status, widget.lib, widget.book_dir = told, status, lib, str(book)
    widget.open_folder(lib)
    assert _wait(app, lambda: widget.scan is not None and not widget.scan.isRunning()
                 and widget.items)
    app.processEvents()
    assert _wait(app, lambda: widget.thumbs.pending_count() == 0)     # previews saved
    yield widget
    widget.thumbs.shutdown()
    widget.catalog.close()


def _unplug(photos):
    os.rename(photos.lib, photos.lib + "-unplugged")
    photos._check_drive()


def _plug_in(app, photos):
    os.rename(photos.lib + "-unplugged", photos.lib)
    photos._check_drive()
    assert _wait(app, lambda: photos.scan is not None and not photos.scan.isRunning())
    app.processEvents()


def test_unplugging_the_drive_keeps_the_photos_browsable(app, photos):
    count = len(photos.items)
    _unplug(photos)
    assert photos.is_offline
    assert len(photos.items) == count               # everything is still listed
    assert photos.drive_bar.isVisibleTo(photos)
    first = next(iter(photos.items.values()))
    photos.thumbs.forget(first.path)                # not in memory: read from the saved copy
    assert _wait(app, lambda: photos.thumbs.get(first) is not None)


def test_opening_an_unplugged_folder_shows_saved_previews(app, photos):
    _unplug(photos)
    photos.root = ""
    photos.open_folder(photos.lib)                  # e.g. from the Recent menu
    assert photos.is_offline and photos.items
    assert photos.told == []                        # no "folder can't be found"


def test_marks_still_work_without_the_drive(app, photos):
    _unplug(photos)
    m = next(iter(photos.items.values()))
    photos._set_flags([m], 1)
    assert photos.catalog.get(m.path).flag == 1


def test_changing_files_waits_for_the_drive(app, photos):
    _unplug(photos)
    m = next(x for x in photos.items.values() if x.kind == "image")
    assert photos._rotate([m], clockwise=True) is False
    photos._set_flags([m], -1)
    assert photos.delete_rejected(confirm=False) == 0
    assert os.path.exists(m.path.replace(photos.lib, photos.lib + "-unplugged"))
    assert len(photos.told) == 2
    assert all("isn't plugged in" in t for t in photos.told)


def test_photo_book_photos_are_collected_when_the_drive_is_back(app, photos):
    _unplug(photos)
    chosen = [m for m in photos.items.values() if m.kind == "image"][:3]
    assert photos.copy_to_book(chosen) == 3
    assert os.listdir(photos.book_dir) == []        # nothing can be copied yet
    assert photos.waiting_count() == 3
    assert {m.path for m in chosen} <= photos.book_sources      # shown as in the book

    _plug_in(app, photos)
    assert not photos.is_offline
    assert photos.collect_btn.isVisibleTo(photos)   # the bar offers Collect
    assert photos.collect_waiting() == 3
    assert len(os.listdir(photos.book_dir)) == 3    # the full-size files
    copies = [os.path.join(photos.book_dir, n) for n in os.listdir(photos.book_dir)]
    assert sorted(map(os.path.getsize, copies)) == sorted(os.path.getsize(m.path) for m in chosen)
    assert photos.waiting_count() == 0
    assert not photos.drive_bar.isVisibleTo(photos)


def test_a_rescan_without_the_drive_forgets_nothing(app, photos):
    m = next(iter(photos.items.values()))
    photos._set_flags([m], -1)
    _unplug(photos)
    photos.rescan()
    _plug_in(app, photos)
    assert photos.items[m.path].flag == -1
