"""Saying who is in a photo from the Photos screen, and finding people in the People
filter: hand tags for people Hearth didn't find, sorting and typing a name."""
from __future__ import annotations

import os
import sqlite3
from types import SimpleNamespace

import pytest

np = pytest.importorskip("numpy")

from conftest import wait_for  # noqa: E402
from hearth.apps.photos import faces  # noqa: E402
from hearth.apps.photos.face_store import CONFIRMED, FaceStore  # noqa: E402
from hearth.apps.photos.faces import FoundFace  # noqa: E402
from hearth.apps.photos.people_names import (SORT_FIRST, SORT_MOST, SORT_SURNAME,  # noqa: E402
                                             name_matches, sort_people)


def _face(seed: int, x: float = 0.4) -> FoundFace:
    vector = np.random.default_rng(seed).normal(size=faces.EMBEDDING_SIZE)
    vector = (vector / np.linalg.norm(vector)).astype(np.float32)
    return FoundFace(box=(x, 0.3, 0.2, 0.2), score=0.9, embedding=faces.to_bytes(vector), crop=b"jpeg")


@pytest.fixture
def store():
    db = FaceStore(":memory:")
    db.save_photo("/p/a.jpg", 1, 1.0, [_face(1)])
    db.save_photo("/p/b.jpg", 1, 1.0, [])
    db.save_photo("/p/c.jpg", 1, 1.0, [])
    yield db
    db.close()


# ---------------------------------------------------------------- names

def test_people_sort_by_most_photos_first_name_or_surname():
    people = [SimpleNamespace(name=n, faces=f) for n, f in
              [("Katie Barnes", 653), ("Hariet Arnold", 590), ("Chris", 383), ("adam Zed", 590)]]
    assert [p.name for p in sort_people(people, SORT_MOST)] == [
        "Katie Barnes", "adam Zed", "Hariet Arnold", "Chris"]
    assert [p.name for p in sort_people(people, SORT_FIRST)] == [
        "adam Zed", "Chris", "Hariet Arnold", "Katie Barnes"]
    assert [p.name for p in sort_people(people, SORT_SURNAME)] == [
        "Hariet Arnold", "Katie Barnes", "Chris", "adam Zed"]


def test_a_few_letters_find_a_name():
    assert name_matches("Janis Barnes", "jan") and name_matches("Janis Barnes", "j bar")
    assert name_matches("Janis Barnes", "") and name_matches("Janis Barnes", "BARNES")
    assert not name_matches("Janis Barnes", "nis") and not name_matches("Janis Barnes", "j x")


# ---------------------------------------------------------------- hand tags in the store

def test_someone_hearth_didnt_find_can_be_added_by_hand(store):
    person = store.tag_photos(["/p/b.jpg", "/p/c.jpg"], "Janis Barnes")
    assert store.names_in("/p/b.jpg") == ["Janis Barnes"]
    assert store.tagged_in("/p/c.jpg") == [(person, "Janis Barnes")]
    assert store.paths_with({person}, together=False) == {"/p/b.jpg", "/p/c.jpg"}
    assert [(p.name, p.faces) for p in store.people()] == [("Janis Barnes", 2)]
    store.untag_photo("/p/c.jpg", person)
    assert store.paths_with({person}, together=False) == {"/p/b.jpg"}


def test_a_hand_tag_counts_with_faces_for_together(store):
    face = store.faces_in("/p/a.jpg")[0]
    store.name_faces([face.id], "Mum")
    store.tag_photos(["/p/a.jpg", "/p/b.jpg"], "Dad")
    mum, dad = store.person_named("Mum"), store.person_named("Dad")
    assert store.paths_with({mum, dad}, together=True) == {"/p/a.jpg"}
    assert store.names_in("/p/a.jpg") == ["Mum", "Dad"]


def test_a_named_face_replaces_a_hand_tag_so_nobody_counts_twice(store):
    person = store.tag_photos(["/p/a.jpg"], "Mum")
    store.name_faces([store.faces_in("/p/a.jpg")[0].id], "Mum")
    assert store.tagged_in("/p/a.jpg") == []
    assert [(p.id, p.faces) for p in store.people()] == [(person, 1)]
    store.tag_photos(["/p/a.jpg"], "Mum")                      # already named there
    assert store.tagged_in("/p/a.jpg") == []


def test_hand_tags_follow_renames_joins_moves_and_deletes(store):
    sam = store.tag_photos(["/p/b.jpg"], "Sam")
    sammy = store.tag_photos(["/p/b.jpg", "/p/c.jpg"], "Sammy")
    store.rename_person(sammy, "Sam")                          # joined into one
    assert store.tagged_in("/p/b.jpg") == [(sam, "Sam")] and store.tagged_in("/p/c.jpg") == [(sam, "Sam")]
    store.move_paths([("/p/c.jpg", "/q/c.jpg")])
    assert store.tagged_in("/q/c.jpg") == [(sam, "Sam")]
    store.forget_paths(["/q/c.jpg"])
    assert store.paths_with({sam}, together=False) == {"/p/b.jpg"}
    store.remove_person(sam)
    assert store.tagged_in("/p/b.jpg") == []


def test_an_older_face_file_keeps_everything_and_gains_hand_tags(tmp_path):
    path = tmp_path / "faces.sqlite"
    old = sqlite3.connect(path)
    old.executescript("""
        CREATE TABLE face_photos(path TEXT PRIMARY KEY, size INTEGER, mtime REAL, faces INTEGER);
        CREATE TABLE faces(id INTEGER PRIMARY KEY, path TEXT, x REAL, y REAL, w REAL, h REAL,
            score REAL, embedding BLOB, crop BLOB, person INTEGER, status TEXT DEFAULT '',
            pile INTEGER DEFAULT -1, confidence REAL);
        CREATE TABLE people(id INTEGER PRIMARY KEY, name TEXT UNIQUE COLLATE NOCASE);
        CREATE TABLE not_this(face INTEGER, person INTEGER, PRIMARY KEY(face, person));
        INSERT INTO people(id, name) VALUES (7, 'Katie Barnes');
        INSERT INTO faces(id, path, x, y, w, h, person, status) VALUES (1, '/p/a.jpg', 0, 0, 1, 1, 7, 'confirmed');
        INSERT INTO face_photos VALUES ('/p/a.jpg', 1, 1.0, 1);
    """)
    old.commit()
    old.close()
    store = FaceStore(path)
    assert [(p.name, p.faces) for p in store.people()] == [("Katie Barnes", 1)]
    assert store.faces_in("/p/a.jpg")[0].status == CONFIRMED
    store.tag_photos(["/p/b.jpg"], "Katie Barnes")
    assert store.paths_with({7}, together=False) == {"/p/a.jpg", "/p/b.jpg"}
    store.close()


# ---------------------------------------------------------------- the People filter

def test_the_people_filter_sorts_and_finds_names(app):
    from hearth.apps.photos.face_store import Person
    from hearth.apps.photos.people_filter import PeopleFilter

    box = PeopleFilter()
    box.set_people([Person(1, "Katie Barnes", 653, 0), Person(2, "Hariet Arnold", 590, 0),
                    Person(3, "Janis Barnes", 563, 0)])
    names = lambda: [box.names.item(i).data(0x0101) for i in range(box.names.count())  # noqa: E731
                     if not box.names.item(i).isHidden()]
    assert names() == ["Katie Barnes", "Hariet Arnold", "Janis Barnes"]
    told = []
    box.sort_changed.connect(told.append)
    box.sort.setCurrentIndex(box.sort.findData(SORT_SURNAME))
    assert names() == ["Hariet Arnold", "Janis Barnes", "Katie Barnes"] and told == [SORT_SURNAME]
    box.find.setText("bar")
    assert names() == ["Janis Barnes", "Katie Barnes"]
    box.find.returnPressed.emit()                              # Enter ticks the first shown
    assert box.chosen()[0] == {3} and box.find.text() == ""
    box.find.setText("hariet")
    assert names() == ["Hariet Arnold", "Janis Barnes"]        # ticked people stay in view


# ---------------------------------------------------------------- on the Photos screen

def _portrait(photos):
    return next(m for m in photos.items.values() if m.kind == "image")


def test_tagging_from_the_details_panel(app, photos):
    m = _portrait(photos)
    photos.grid.setCurrentIndex(photos.model.index(
        next(i for i, x in enumerate(photos.model.items) if x.path == m.path)))
    photos._update_info()
    box = photos.photo_people
    assert box.isVisibleTo(photos.info_panel)
    assert "hasn't looked" in box.note.text()
    box.add_edit.setText("Janis Barnes")
    box.add_edit.returnPressed.emit()
    store = photos.face_store
    person = store.person_named("Janis Barnes")
    assert store.paths_with({person}, together=False) == {m.path}
    assert [photos.filter.people.names.item(i).text()
            for i in range(photos.filter.people.names.count())] == ["Janis Barnes (1)"]
    photos.filter.people.tick(person)
    photos._refresh()
    assert [x.path for x in photos.model.items] == [m.path]
    box.untag_photo.emit(person)
    assert store.paths_with({person}, together=False) == set()


def test_tagging_several_selected_photos_at_once(app, photos):
    photos.grid.selectAll()
    chosen = [x for x in photos._selected() if x.kind == "image"]
    photos._update_info()
    assert f"{len(chosen):,} selected" in photos.photo_people.add_edit.placeholderText()
    photos.photo_people.tag_photos.emit("Gran")
    gran = photos.face_store.person_named("Gran")
    assert photos.face_store.paths_with({gran}, together=False) == {x.path for x in chosen}


def test_naming_and_checking_a_face_from_the_details_panel(app, photos):
    m = _portrait(photos)
    store = photos.face_store
    store.save_photo(m.path, m.size, m.mtime, [_face(1, 0.1), _face(2, 0.6)])
    left, right = store.faces_in(m.path)
    photos.grid.setCurrentIndex(photos.model.index(
        next(i for i, x in enumerate(photos.model.items) if x.path == m.path)))
    photos._update_info()
    edits = photos.photo_people.face_edits()
    assert len(edits) == 2 and edits[0].placeholderText() == "Who is this?"
    edits[0].setText("Peter Cull")
    edits[0].returnPressed.emit()
    assert store.names_in(m.path) == ["Peter Cull"]
    photos.photo_people.not_face.emit(left.id)
    assert store.names_in(m.path) == []
    assert os.path.basename(m.path) in photos.info_label.text()
    assert wait_for(app, lambda: photos.face_match is None or not photos.face_match.isRunning())


# ---------------------------------------------------------------- the People window

def test_the_people_window_stays_put_whatever_the_photo_shape(app, tmp_path):
    from PySide6.QtGui import QImage

    from hearth.apps.photos.people_window import PeopleWindow
    from hearth.core.settings import ScopedSettings, Settings

    db = FaceStore(":memory:")
    long_path = "/media/photos/" + "a very long folder name/" * 6 + "photo with a long name.jpg"
    shapes = {"/p/tall.jpg": (300, 1600), "/p/wide.jpg": (2400, 300), "/p/huge.jpg": (3000, 3000),
              long_path: (400, 300)}
    for seed, path in enumerate(shapes):
        db.save_photo(path, 1, 1.0, [_face(seed)])
    db.name_faces([f.id for p in shapes for f in db.faces_in(p)], "Mum")
    settings = ScopedSettings(Settings(tmp_path / "settings.json"), "photos")
    window = PeopleWindow(db, lambda path: QImage(*shapes[path], QImage.Format.Format_RGB32),
                          settings=settings)
    window.show()
    app.processEvents()
    sizes = window.split.sizes()
    places = set()
    for row in range(window.faces.count()):
        window.faces.setCurrentRow(row)
        app.processEvents()
        assert window.photo.has_photo()
        assert window.split.sizes() == sizes and window.width() == 1180
        places.add((window.photo.geometry().getRect(), window.library_btn.y()))
    assert len(places) == 1                            # nothing below the photo moved
    assert window.photo.height() > 400                 # and the photo fills its column
    window.split.setSizes([300, 500, 380])
    window._save_split()
    window.move(40, 30)
    window.close()
    again = PeopleWindow(db, lambda path: None, settings=settings)
    again.show()
    app.processEvents()
    assert again.split.sizes() == settings.get("people_window_split")
    assert settings.get("people_window_place")[2:] == [1180, 760]
    again.close()
    db.close()


def test_a_photo_fills_its_room_without_stretching():
    from PySide6.QtCore import QSize

    from hearth.apps.photos.people_preview import fit_rect
    rect = fit_rect(QSize(400, 200), QSize(300, 300))
    assert (rect.x(), rect.y(), rect.width(), rect.height()) == (0, 75, 300, 150)
    assert fit_rect(QSize(0, 0), QSize(300, 300)).isEmpty()
