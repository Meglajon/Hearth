"""Nothing you do to your photos gets lost: marks, photo-book places and people survive a
drive that's slow to wake up, a new drive letter, a renamed folder and a photo moved away
and back; photos waiting for a photo book get copied; previews are saved for browsing
without the drive."""
from __future__ import annotations

import os
import shutil
import sqlite3

import pytest

from conftest import wait_for
from hearth.apps.photos import moves, offline
from hearth.apps.photos.catalog import WAITING, Catalog
from hearth.apps.photos.meta import PhotoMeta, iter_media


# ---------------------------------------------------------------- recognising moved photos

def test_a_new_drive_letter_is_recognised():
    known = {"F:/Photos/2019/IMG_1.jpg": 100, "F:/Photos/2019/IMG_2.jpg": 200}
    new = {"E:/Photos/2019/IMG_1.jpg": 100, "E:/Photos/2019/IMG_2.jpg": 200}
    assert sorted(moves.find_moves(new, known, exists=lambda p: False)) == [
        ("F:/Photos/2019/IMG_1.jpg", "E:/Photos/2019/IMG_1.jpg"),
        ("F:/Photos/2019/IMG_2.jpg", "E:/Photos/2019/IMG_2.jpg")]


def test_copies_elsewhere_dont_take_the_marks_of_an_unplugged_drive():
    known = {"F:/Photos/2019/IMG_1.jpg": 100}
    desktop = {"C:/Users/jo/Desktop/Holiday/IMG_1.jpg": 100}
    unplugged = {"drive_present": lambda p: not p.startswith("F:"), "exists": lambda p: False}
    assert moves.find_moves(desktop, known, **unplugged) == []
    back_as_e = {"E:/Photos/2019/IMG_1.jpg": 100}
    assert moves.find_moves(back_as_e, known, **unplugged) == [("F:/Photos/2019/IMG_1.jpg",
                                                                "E:/Photos/2019/IMG_1.jpg")]
    # with the drive plugged in and the file gone from it, it was moved (say, in Explorer)
    assert moves.find_moves(desktop, known, exists=lambda p: False, drive_present=lambda p: True)


def test_a_copy_is_not_a_move():
    known = {"/a/IMG_1.jpg": 100}
    assert moves.find_moves({"/b/IMG_1.jpg": 100}, known, exists=lambda p: True) == []


def test_a_different_size_is_a_different_photo():
    assert moves.find_moves({"/b/IMG_1.jpg": 101}, {"/a/IMG_1.jpg": 100}, exists=lambda p: False) == []


def test_the_closest_folder_wins_and_each_photo_moves_once():
    known = {"/old/2019/June/IMG_1.jpg": 5, "/old/2020/May/IMG_1.jpg": 5}
    new = {"/new/2020/May/IMG_1.jpg": 5, "/new/elsewhere/IMG_1.jpg": 5}
    got = dict(moves.find_moves(new, known, exists=lambda p: False))
    assert got["/old/2020/May/IMG_1.jpg"] == "/new/2020/May/IMG_1.jpg"
    assert got["/old/2019/June/IMG_1.jpg"] == "/new/elsewhere/IMG_1.jpg"
    one = moves.find_moves({"/x/IMG_9.jpg": 1, "/y/IMG_9.jpg": 1}, {"/z/IMG_9.jpg": 1},
                           exists=lambda p: False)
    assert len(one) == 1


def test_names_are_matched_ignoring_case_and_drive():
    assert moves.path_parts(r"F:\Photos\IMG_1.JPG")[-1] == "img_1.jpg"
    assert moves.shared_tail("/a/b/c.jpg", "/x/b/C.JPG") == 2
    assert moves.is_under("/lib/phone/a.jpg", ["/lib/phone"])
    assert not moves.is_under("/lib/phones/a.jpg", ["/lib/phone"])


def test_folders_that_cant_be_read_are_reported(tmp_path, monkeypatch):
    (tmp_path / "ok").mkdir()
    (tmp_path / "ok" / "a.jpg").write_bytes(b"x")
    (tmp_path / "asleep").mkdir()
    (tmp_path / "asleep" / "b.jpg").write_bytes(b"x")
    real = os.scandir

    def scandir(path):
        if str(path).endswith("asleep"):
            raise OSError("The device is not ready")
        return real(path)

    monkeypatch.setattr(os, "scandir", scandir)
    unreadable = []
    found = [p for p, _s, _t in iter_media(str(tmp_path), unreadable=unreadable)]
    assert [os.path.basename(p) for p in found] == ["a.jpg"]
    assert unreadable == [str(tmp_path / "asleep")]


# ---------------------------------------------------------------- the catalog keeps things

def test_a_missing_photo_is_hidden_but_not_forgotten():
    cat = Catalog(":memory:")
    cat.upsert_many([PhotoMeta(path="/lib/a.jpg", size=5, flag=-1)])
    cat.collection_wait("/book", ["/lib/a.jpg"])
    cat.set_missing(["/lib/a.jpg"])
    assert cat.load_under("/lib/") == {} and not cat.has_photos_under("/lib")
    assert cat.load_under("/lib/", include_missing=True)["/lib/a.jpg"].flag == -1
    assert cat.missing_under("/lib/") == {"/lib/a.jpg"}
    assert cat.collection_waiting() == {"/book": ["/lib/a.jpg"]}
    cat.set_missing(["/lib/a.jpg"], False)
    assert cat.load_under("/lib/")["/lib/a.jpg"].flag == -1


def test_moving_carries_the_mark_and_the_photo_book_place():
    cat = Catalog(":memory:")
    cat.upsert_many([PhotoMeta(path="F:/p/a.jpg", size=5, flag=1), PhotoMeta(path="F:/p/b.jpg", size=6)])
    cat.collection_wait("/book", ["F:/p/a.jpg"])
    cat.collection_add("/book", [("F:/p/b.jpg", "/book/b.jpg")])
    cat.move_paths([("F:/p/a.jpg", "E:/p/a.jpg"), ("F:/p/b.jpg", "E:/p/b.jpg")])
    assert cat.get("E:/p/a.jpg").flag == 1 and cat.get("F:/p/a.jpg") is None
    assert cat.collection_waiting() == {"/book": ["E:/p/a.jpg"]}
    assert cat.collection_copied("/book") == {"E:/p/b.jpg"}
    assert cat.stamps()["E:/p/b.jpg"] == (6, 0.0)


def test_an_older_catalog_is_upgraded(tmp_path):
    path = tmp_path / "catalog.sqlite"
    db = sqlite3.connect(path)
    db.executescript("CREATE TABLE photos(path TEXT PRIMARY KEY, size INTEGER, mtime REAL, "
                     "taken TEXT, date_source TEXT, time_known INTEGER, width INTEGER, "
                     "height INTEGER, make TEXT, model TEXT, lat REAL, lon REAL, kind TEXT, "
                     "origin TEXT, flag INTEGER DEFAULT 0, sharp REAL, dhash TEXT);"
                     "INSERT INTO photos(path, size, flag) VALUES ('/lib/a.jpg', 5, 1);")
    db.commit()
    db.close()
    cat = Catalog(path)
    assert cat.load_under("/lib/")["/lib/a.jpg"].flag == 1
    cat.close()


def test_faces_move_with_their_photo():
    face_store = pytest.importorskip("hearth.apps.photos.face_store")
    store = face_store.FaceStore(":memory:")
    store.db.execute("INSERT INTO face_photos(path, size, mtime, faces) VALUES ('F:/a.jpg', 1, 1, 1)")
    store.db.execute("INSERT INTO faces(path, x, y, w, h, score) VALUES ('F:/a.jpg', 0, 0, 1, 1, 1)")
    store.move_paths([("F:/a.jpg", "E:/a.jpg")])
    assert [f.path for f in store.faces_in("E:/a.jpg")] == ["E:/a.jpg"]
    assert store.faces_in("F:/a.jpg") == []


# ---------------------------------------------------------------- on the Photos screen

def _in_phone(photos):
    return sorted((m for m in photos.items.values()
                   if os.sep + "phone" + os.sep in m.path and m.kind == "image"), key=lambda m: m.path)


def _rescan(app, photos):
    photos.rescan()
    assert wait_for(app, lambda: photos.scan is not None and not photos.scan.isRunning())
    app.processEvents()


def test_a_folder_that_cant_be_read_keeps_its_marks_and_photo_book_places(app, photos, monkeypatch):
    marked, waiting = _in_phone(photos)[:2]
    photos._set_flags([marked], -1)
    os.rename(photos.lib, photos.lib + "-unplugged")
    photos._check_drive()
    assert photos.copy_to_book([waiting]) == 1               # waits for the drive

    real = os.scandir

    def drive_still_waking_up(path):
        if str(path).endswith(os.sep + "phone"):
            raise OSError("The device is not ready")
        return real(path)

    monkeypatch.setattr(os, "scandir", drive_still_waking_up)
    os.rename(photos.lib + "-unplugged", photos.lib)
    photos._check_drive()
    assert wait_for(app, lambda: photos.scan is not None and not photos.scan.isRunning())
    app.processEvents()
    assert photos.items[marked.path].flag == -1               # still shown, still marked
    assert photos.catalog.get(marked.path).flag == -1
    assert photos.waiting_count() == 1                        # still waiting, not forgotten
    assert any("couldn't be read" in s for s in photos.status)

    monkeypatch.setattr(os, "scandir", real)                  # awake now
    _rescan(app, photos)
    assert photos.collect_waiting() == 1
    assert len(os.listdir(photos.book_dir)) == 1


def test_a_new_drive_letter_keeps_marks_photo_books_and_people(app, photos):
    marked, waiting = _in_phone(photos)[:2]
    photos._set_flags([marked], 1)
    os.rename(photos.lib, photos.lib + "-unplugged")
    photos._check_drive()
    photos.copy_to_book([waiting])
    moved_faces = []
    photos.faces_moved = moved_faces.extend
    new_lib = os.path.join(os.path.dirname(os.path.dirname(photos.lib)), "drive E", "Photos")
    os.makedirs(os.path.dirname(new_lib))
    os.rename(photos.lib + "-unplugged", new_lib)            # the drive came back as E:

    photos.open_folder(new_lib)
    assert wait_for(app, lambda: photos.scan is not None and not photos.scan.isRunning())
    app.processEvents()
    new_marked = marked.path.replace(photos.lib, new_lib)
    new_waiting = waiting.path.replace(photos.lib, new_lib)
    assert photos.items[new_marked].flag == 1
    assert photos.catalog.get(marked.path) is None
    assert (marked.path, new_marked) in moved_faces
    assert new_waiting in photos.book_sources
    assert photos.scan._stop is False and photos._scan_total == 0      # nothing read again
    assert any("had moved" in s for s in photos.status)
    assert photos.collect_waiting() == 1


def test_a_photo_moved_away_and_back_keeps_its_mark(app, photos, tmp_path):
    m = _in_phone(photos)[0]
    photos._set_flags([m], -1)
    away = str(tmp_path / m.name)
    shutil.move(m.path, away)
    _rescan(app, photos)
    assert m.path not in photos.items                         # not shown while it's gone
    shutil.move(away, m.path)
    _rescan(app, photos)
    assert photos.items[m.path].flag == -1


def test_pressing_c_again_once_the_drive_is_back_copies_the_waiting_photos(app, photos):
    chosen = _in_phone(photos)[:2]
    os.rename(photos.lib, photos.lib + "-unplugged")
    photos._check_drive()
    assert photos.copy_to_book(chosen) == 2
    os.rename(photos.lib + "-unplugged", photos.lib)
    photos._check_drive()
    assert wait_for(app, lambda: photos.scan is not None and not photos.scan.isRunning())
    app.processEvents()
    assert photos.copy_to_book(chosen) == 2
    assert len(os.listdir(photos.book_dir)) == 2 and photos.waiting_count() == 0
    assert photos.copy_to_book(chosen) == 0                   # now they really are in it


def test_the_collect_bar_shows_as_soon_as_the_drive_is_back(app, photos):
    m = _in_phone(photos)[0]
    os.rename(photos.lib, photos.lib + "-unplugged")
    photos._check_drive()
    photos.copy_to_book([m])
    os.rename(photos.lib + "-unplugged", photos.lib)
    photos._check_drive()
    assert wait_for(app, lambda: photos.collect_btn.isVisibleTo(photos))


# ---------------------------------------------------------------- saved previews

def test_every_photo_gets_a_saved_preview_and_hearth_knows_it(app, photos):
    from hearth.apps.photos import imaging

    images = [m for m in photos.items.values() if m.kind == "image"]
    assert all(imaging.find_cached(photos.thumbs.cache_dir, m.path, m.size, m.mtime) for m in images)
    counts = photos.settings.get("preview_counts")
    assert counts[photos.root] == [len(images), len(images)]
    assert all(m.sharp is not None for m in images)           # sharpness worked out too


def test_the_preview_saver_picks_up_where_it_left_off(app, tmp_path):
    from PIL import Image

    from hearth.apps.photos.previews import PreviewMaker

    lib = tmp_path / "lib"
    lib.mkdir()
    jobs = []
    for n in range(5):
        path = lib / f"IMG_{n}.jpg"
        Image.new("RGB", (640, 480), (n * 40, 90, 120)).save(path)
        jobs.append((str(path), path.stat().st_size, path.stat().st_mtime, False))
    events = []
    first = PreviewMaker(1, tmp_path / "cache", jobs[:2], str(lib))
    first.finished.connect(lambda *a: events.append(("first", a)))
    first.run()                                              # in this thread, for the test
    second = PreviewMaker(2, tmp_path / "cache", jobs, str(lib))
    second.counted.connect(lambda *a: events.append(("counted", a)))
    second.progress.connect(lambda *a: events.append(("progress", a)))
    second.finished.connect(lambda *a: events.append(("finished", a)))
    second.run()
    assert ("first", (1, 2, 2)) in events
    assert ("counted", (2, 2, 5)) in events                  # two were already saved
    assert ("progress", (2, 3, 3)) in events
    assert ("finished", (2, 5, 5)) in events


def test_the_preview_saver_stops_when_the_drive_goes(tmp_path):
    from hearth.apps.photos.previews import PreviewMaker

    jobs = [(str(tmp_path / "gone" / f"IMG_{n}.jpg"), 10, 1.0, False) for n in range(3)]
    finished = []
    maker = PreviewMaker(1, tmp_path / "cache", jobs, str(tmp_path / "gone"))
    maker.finished.connect(lambda *a: finished.append(a))
    maker.run()
    assert finished == []                                    # stopped, to carry on next time


def test_preview_words():
    assert "1,200 of 5,000" in offline.previews_banner(1200, 5000)
    assert "no saved preview" not in offline.offline_banner("/media/photos", 10)
    assert "3 photos have no saved preview" in offline.offline_banner("/media/photos", 10, 3)
    assert offline.without_preview({"/lib": [7, 10]}, "/lib") == 3
    assert offline.without_preview({}, "/lib") == 0
    assert WAITING == ""


# ---------------------------------------------------------------- daily safety copies

def _catalog_with_mark(path):
    cat = Catalog(path)
    cat.upsert_many([PhotoMeta(path="/lib/a.jpg", size=5, flag=1),
                     PhotoMeta(path="/lib/b.jpg", size=6, flag=-1)])
    cat.collection_wait("/book", ["/lib/a.jpg"])
    return cat


def test_one_copy_a_day_and_old_ones_tidied_away(tmp_path):
    from datetime import date, timedelta

    from hearth.apps.photos import backups

    _catalog_with_mark(tmp_path / "catalog.sqlite").close()
    sqlite3.connect(tmp_path / "faces.sqlite").execute("CREATE TABLE t(x)").connection.close()
    start = date(2026, 12, 1)
    assert len(backups.make_backups(tmp_path, start)) == 2            # marks and faces
    assert backups.make_backups(tmp_path, start) == []               # once a day
    for n in range(1, 20):
        backups.make_backups(tmp_path, start + timedelta(days=n))
    days = [day for day, _p in backups.list_backups(tmp_path)]
    assert len(days) == backups.KEEP_DAYS and days[0] == start + timedelta(days=19)
    faces = backups.list_backups(tmp_path, backups.FACES)
    assert len(faces) == backups.FACES_KEEP                          # weekly, the last two
    assert faces[0][0] - faces[1][0] == timedelta(days=backups.FACES_EVERY_DAYS)
    restored = Catalog(backups.list_backups(tmp_path)[0][1])
    assert restored.get("/lib/a.jpg").flag == 1
    restored.close()


def test_a_half_written_copy_is_cleared_up(tmp_path):
    from datetime import date

    from hearth.apps.photos import backups

    _catalog_with_mark(tmp_path / "catalog.sqlite").close()
    stray = backups.backups_dir(tmp_path) / "2026-12-01" / "catalog.tmp"
    stray.parent.mkdir(parents=True)
    stray.write_bytes(b"cut off when Hearth closed")
    backups.make_backups(tmp_path, date(2026, 12, 2))
    assert not stray.exists()


def test_marks_come_back_without_undoing_newer_ones(tmp_path):
    _catalog_with_mark(tmp_path / "saved.sqlite").close()
    cat = Catalog(":memory:")
    cat.upsert_many([PhotoMeta(path="/lib/a.jpg", size=5, flag=0),      # mark was lost
                     PhotoMeta(path="/lib/b.jpg", size=6, flag=1)])     # changed since: kept
    marks, places = cat.merge_marks_from(str(tmp_path / "saved.sqlite"))
    assert (marks, places) == (1, 1)
    assert cat.get("/lib/a.jpg").flag == 1 and cat.get("/lib/b.jpg").flag == 1
    assert cat.collection_waiting() == {"/book": ["/lib/a.jpg"]}
    assert cat.merge_marks_from(str(tmp_path / "saved.sqlite")) == (0, 0)


def test_a_photo_the_catalog_lost_comes_back_with_its_mark(tmp_path):
    _catalog_with_mark(tmp_path / "saved.sqlite").close()
    cat = Catalog(":memory:")
    assert cat.merge_marks_from(str(tmp_path / "saved.sqlite")) == (2, 1)
    assert cat.get("/lib/b.jpg").flag == -1


def test_bringing_back_marks_on_the_photos_screen(app, photos, monkeypatch):
    from datetime import date, timedelta

    from PySide6.QtWidgets import QInputDialog

    from hearth.apps.photos import backups

    m = _in_phone(photos)[0]
    photos._set_flags([m], 1)
    yesterday = date.today() - timedelta(days=1)             # today's copy was made on opening
    backups.make_backups(photos.ctx.data_dir, yesterday)
    photos.catalog.set_flag([m.path], 0)                     # lost, say
    label = yesterday.strftime("%A %d %B %Y")
    monkeypatch.setattr(QInputDialog, "getItem", lambda *a, **k: (label, True))
    assert photos.bring_back_marks() == 1
    assert wait_for(app, lambda: photos.scan is not None and not photos.scan.isRunning())
    app.processEvents()
    assert photos.items[m.path].flag == 1
    assert any("Brought back 1 marks" in s for s in photos.status)
