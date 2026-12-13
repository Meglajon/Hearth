"""Finding people in photos, naming them, and filtering by person.

The face tests use two public-domain test pictures in tests/data (the astronaut is a
NASA photo; the cameraman is CC0), both from scikit-image's sample data."""
from __future__ import annotations

import os
import shutil
from pathlib import Path

import pytest

np = pytest.importorskip("numpy")

from hearth.apps.photos import faces, people  # noqa: E402
from hearth.apps.photos.face_store import (CONFIRMED, IGNORED, SUGGESTED, UNNAMED,  # noqa: E402
                                           FaceStore)
from hearth.apps.photos.faces import FoundFace  # noqa: E402

DATA = Path(__file__).parent / "data"
ASTRONAUT = DATA / "face_astronaut.png"
CAMERAMAN = DATA / "face_cameraman.png"
needs_opencv = pytest.mark.skipif(bool(faces.missing_reason()), reason="OpenCV not installed")


# ---------------------------------------------------------------- made-up faces

def _person(seed: int, count: int, spread: float = 0.35) -> np.ndarray:
    """`count` faces of one made-up person: a direction in 128 numbers, plus noise."""
    rng = np.random.default_rng(seed)
    centre = rng.normal(size=faces.EMBEDDING_SIZE)
    centre /= np.linalg.norm(centre)
    noise = rng.normal(size=(count, faces.EMBEDDING_SIZE)) * spread / np.sqrt(faces.EMBEDDING_SIZE)
    vectors = centre + noise
    return (vectors / np.linalg.norm(vectors, axis=1, keepdims=True)).astype(np.float32)


def _found(vector: np.ndarray, x: float = 0.4) -> FoundFace:
    return FoundFace(box=(x, 0.3, 0.2, 0.2), score=0.95, embedding=faces.to_bytes(vector),
                     crop=b"jpeg")


# ---------------------------------------------------------------- faces.py

@needs_opencv
def test_finds_the_face_in_a_portrait():
    found = faces.FaceFinder().find_in_file(str(ASTRONAUT))
    assert len(found) == 1
    x, y, w, h = found[0].box
    assert 0 <= x < 1 and 0 <= y < 1 and 0.05 < w < 0.6 and 0.05 < h < 0.6
    assert found[0].score >= faces.MIN_SCORE
    assert found[0].crop[:2] == b"\xff\xd8"                      # a JPEG
    assert np.isclose(np.linalg.norm(faces.to_vector(found[0].embedding)), 1.0, atol=1e-4)


@needs_opencv
def test_same_person_alike_and_strangers_not():
    from PIL import Image, ImageOps

    finder = faces.FaceFinder()
    picture = Image.open(ASTRONAUT).convert("RGB")
    original = faces.to_vector(finder.find_in_image(picture)[0].embedding)
    mirrored = faces.to_vector(finder.find_in_image(ImageOps.mirror(picture))[0].embedding)
    smaller = faces.to_vector(finder.find_in_image(picture.resize((256, 256)))[0].embedding)
    stranger = faces.to_vector(finder.find_in_file(str(CAMERAMAN))[0].embedding)
    assert faces.similarity(original, mirrored) > people.SURE
    assert faces.similarity(original, smaller) > people.SURE
    assert faces.similarity(original, stranger) < people.SAME_PERSON


@needs_opencv
def test_no_faces_in_a_blank_picture():
    from PIL import Image

    assert faces.FaceFinder().find_in_image(Image.new("RGB", (640, 480), "white")) == []


def test_missing_model_files_are_explained(tmp_path):
    assert faces.missing_reason(tmp_path) in (faces.MODELS_MISSING, faces.NEEDS_INSTALL)
    with pytest.raises(faces.FacesUnavailable):
        faces.FaceFinder(tmp_path)


def test_models_ship_with_hearth():
    assert (faces.MODEL_DIR / faces.DETECTOR_FILE).is_file()
    assert (faces.MODEL_DIR / faces.RECOGNISER_FILE).is_file()


# ---------------------------------------------------------------- people.py

def test_piles_keep_people_apart():
    mum, dad, sam = _person(1, 30), _person(2, 20), _person(3, 5)
    labels = people.make_piles(np.vstack([mum, dad, sam]))
    assert len(set(labels[:30])) == 1 and len(set(labels[30:50])) == 1 and len(set(labels[50:])) == 1
    assert len({labels[0], labels[30], labels[50]}) == 3
    assert labels[0] == 0                                        # the biggest pile first


def test_piles_of_nothing():
    assert len(people.make_piles(np.zeros((0, faces.EMBEDDING_SIZE), np.float32))) == 0


def test_suggest_only_when_sure():
    mum, dad = _person(1, 10), _person(2, 10)
    known = {1: people.examples(mum[:5]), 2: people.examples(dad[:5])}
    stranger = _person(9, 1)
    vectors = np.vstack([mum[5:], dad[5:], stranger])
    ids = list(range(100, 100 + len(vectors)))
    found = people.suggest(vectors, ids, known)
    assert all(found[i][0] == 1 for i in ids[:5])
    assert all(found[i][0] == 2 for i in ids[5:10])
    assert ids[10] not in found                                  # a stranger isn't guessed


def test_suggest_respects_not_this_person():
    mum = _person(1, 6)
    known = {1: people.examples(mum[:5])}
    assert people.suggest(mum[5:], [7], known, not_this={(7, 1)}) == {}


def test_suggest_with_nobody_named():
    assert people.suggest(_person(1, 3), [1, 2, 3], {}) == {}


def test_photos_with_any_or_together():
    named = [("a.jpg", 1), ("a.jpg", 2), ("b.jpg", 1), ("c.jpg", 2), ("d.jpg", 3)]
    assert people.photos_with(named, {1, 2}, together=False) == {"a.jpg", "b.jpg", "c.jpg"}
    assert people.photos_with(named, {1, 2}, together=True) == {"a.jpg"}
    assert people.photos_with(named, {1}, together=True) == {"a.jpg", "b.jpg"}
    assert people.photos_with(named, set(), together=False) == set()


# ---------------------------------------------------------------- face_store.py

@pytest.fixture
def store(tmp_path):
    """A store holding 8 photos of Mum, 6 of Dad and 3 lone strangers."""
    db = FaceStore(tmp_path / "faces.sqlite")
    mum, dad = _person(1, 8), _person(2, 6)
    for i, v in enumerate(mum):
        db.save_photo(f"/p/mum{i}.jpg", 100, 1.0, [_found(v)])
    for i, v in enumerate(dad):
        db.save_photo(f"/p/dad{i}.jpg", 100, 1.0, [_found(v)])
    for i in range(3):
        db.save_photo(f"/p/other{i}.jpg", 100, 1.0, [_found(_person(20 + i, 1)[0])])
    db.save_photo("/p/empty.jpg", 100, 1.0, [])
    db.regroup()
    yield db
    db.close()


def _pile_with(db: FaceStore, path: str) -> int:
    face = db.faces_in(path)[0]
    return db.pile_of(face.id)


def test_store_groups_look_alikes(store):
    piles = store.piles(min_faces=2)
    assert [p.faces for p in piles] == [8, 6]
    assert store.lone_count() == 3
    assert store.scanned_count() == (18, 17)
    assert store.needs_scan({"/p/mum0.jpg": (100, 1.0), "/p/new.jpg": (5, 2.0),
                             "/p/dad0.jpg": (999, 1.0)}) == ["/p/new.jpg", "/p/dad0.jpg"]


def test_naming_part_of_a_pile_suggests_the_rest(store):
    mum_faces = store.pile_faces(_pile_with(store, "/p/mum0.jpg"))
    store.name_faces([f.id for f in mum_faces[:3]], "Mum")
    store.suggest_names()
    mum = store.person_named("mum")                       # names ignore capitals
    assert mum is not None
    statuses = [f.status for f in store.faces_of(mum)]
    assert statuses.count(CONFIRMED) == 3 and statuses.count(SUGGESTED) == 5
    person = store.people()[0]
    assert (person.name, person.faces, person.to_check) == ("Mum", 8, 5)
    assert store.names_in("/p/mum5.jpg") == ["Mum"]
    assert store.names_in("/p/dad0.jpg") == []            # Dad isn't guessed as Mum


def test_saying_who_it_really_is(store):
    mum_faces = store.pile_faces(_pile_with(store, "/p/mum0.jpg"))
    store.name_faces([f.id for f in mum_faces], "Mum")
    wrong = store.faces_in("/p/dad0.jpg")[0]
    store.name_faces([wrong.id], "Mum")                   # a mistake...
    store.name_faces([wrong.id], "Dad")                   # ...put right by typing who it is
    dad = store.person_named("Dad")
    assert [f.path for f in store.faces_of(dad)] == ["/p/dad0.jpg"]
    assert store.faces_in("/p/dad0.jpg")[0].status == CONFIRMED
    store.suggest_names()
    assert "/p/dad3.jpg" in {f.path for f in store.faces_of(dad)}


def test_not_them_stops_the_same_guess(store):
    mum_faces = store.pile_faces(_pile_with(store, "/p/mum0.jpg"))
    store.name_faces([f.id for f in mum_faces[:4]], "Mum")
    store.suggest_names()
    mum = store.person_named("Mum")
    guessed = [f for f in store.faces_of(mum, SUGGESTED)]
    assert guessed
    store.not_this_person([guessed[0].id])
    store.suggest_names()
    face = next(f for f in store.faces_in(guessed[0].path))
    assert face.person != mum and face.status == UNNAMED


def test_rename_into_an_existing_name_joins_them(store):
    store.name_faces([store.faces_in("/p/mum0.jpg")[0].id], "Mum")
    store.name_faces([store.faces_in("/p/mum1.jpg")[0].id], "Mother")
    mother = store.person_named("Mother")
    kept = store.rename_person(mother, "mum")
    assert kept == store.person_named("Mum")
    assert [p.name for p in store.people()] == ["Mum"]
    assert len(store.faces_of(kept)) == 2


def test_forgetting_a_name_keeps_the_faces(store):
    store.name_faces([store.faces_in("/p/mum0.jpg")[0].id], "Mum")
    store.remove_person(store.person_named("Mum"))
    assert store.people() == []
    assert store.faces_in("/p/mum0.jpg")[0].status == UNNAMED


def test_ignore_and_bring_back(store):
    face = store.faces_in("/p/other0.jpg")[0]
    store.ignore([face.id])
    assert store.ignored_count() == 1 and store.faces_in("/p/other0.jpg")[0].status == IGNORED
    store.unignore([face.id])
    assert store.ignored_count() == 0


def test_names_survive_the_photo_being_edited(store):
    store.name_faces([store.faces_in("/p/mum0.jpg")[0].id], "Mum")
    saved = store.db.execute("SELECT embedding FROM faces WHERE path=?", ("/p/mum0.jpg",))
    again = faces.to_vector(saved.fetchone()[0])
    store.save_photo("/p/mum0.jpg", 120, 2.0, [_found(again)])      # e.g. after a rotate
    face = store.faces_in("/p/mum0.jpg")[0]
    assert face.person == store.person_named("Mum") and face.status == CONFIRMED


def test_moved_and_deleted_photos(store):
    store.name_faces([store.faces_in("/p/mum0.jpg")[0].id], "Mum")
    store.rename_path("/p/mum0.jpg", "/q/mum0.jpg")
    assert store.names_in("/q/mum0.jpg") == ["Mum"]
    store.forget_paths(["/q/mum0.jpg"])
    assert store.faces_in("/q/mum0.jpg") == []
    assert store.needs_scan({"/q/mum0.jpg": (100, 1.0)}) == ["/q/mum0.jpg"]


def test_paths_with_people(store):
    mum = store.add_person("Mum")
    dad = store.add_person("Dad")
    store.set_person([store.faces_in("/p/mum0.jpg")[0].id], mum)
    store.set_person([store.faces_in("/p/dad0.jpg")[0].id], dad)
    store.save_photo("/p/both.jpg", 1, 1.0, [_found(_person(1, 1)[0], 0.1),
                                             _found(_person(2, 1)[0], 0.6)])
    both = store.faces_in("/p/both.jpg")
    store.set_person([both[0].id], mum)
    store.set_person([both[1].id], dad)
    assert store.paths_with({mum, dad}, together=True) == {"/p/both.jpg"}
    assert store.paths_with({mum, dad}, together=False) == {"/p/mum0.jpg", "/p/dad0.jpg", "/p/both.jpg"}
    assert store.names_in("/p/both.jpg") == ["Mum", "Dad"]          # left to right


def test_forget_everything(store):
    store.name_faces([store.faces_in("/p/mum0.jpg")[0].id], "Mum")
    store.forget_everything()
    assert store.people() == [] and store.scanned_count() == (0, 0)


# ---------------------------------------------------------------- screens

@pytest.fixture(scope="module")
def app():
    QtWidgets = pytest.importorskip("PySide6.QtWidgets")
    return QtWidgets.QApplication.instance() or QtWidgets.QApplication([])


def test_people_filter_box(app):
    from hearth.apps.photos.face_store import Person
    from hearth.apps.photos.people_filter import PeopleFilter, join_names

    box = PeopleFilter()
    changes = []
    box.changed.connect(lambda: changes.append(1))
    assert box.chosen() == (set(), False) and box.describe() == ""
    box.set_people([Person(1, "Mum", 8, 0), Person(2, "Dad", 6, 2)])
    box.tick(1)
    box.tick(2)
    assert box.chosen() == ({1, 2}, False) and changes
    assert box.describe() == "with Mum or Dad"
    box.together.setChecked(True)
    assert box.describe() == "with Mum and Dad together"
    box.set_people([Person(2, "Dad", 6, 2)])                # Mum was forgotten
    assert box.chosen() == ({2}, True)
    box.clear()
    assert box.chosen() == (set(), False)
    assert join_names(["A", "B", "C"], "and") == "A, B and C"


@pytest.fixture
def window(app, store, monkeypatch):
    from PySide6.QtWidgets import QMessageBox

    from hearth.apps.photos.people_window import PeopleWindow

    monkeypatch.setattr(QMessageBox, "question", lambda *a, **k: QMessageBox.StandardButton.Yes)
    w = PeopleWindow(store, lambda path: None)
    w.changes = []
    w.names_changed.connect(lambda: w.changes.append(1))
    yield w
    w.close()


def _key(widget, key, text=""):
    from PySide6.QtCore import QEvent, Qt
    from PySide6.QtGui import QKeyEvent

    event = QKeyEvent(QEvent.Type.KeyPress, key, Qt.KeyboardModifier.NoModifier, text)
    return widget.eventFilter(widget.faces, event)


def test_window_names_a_pile_by_typing(window):
    from PySide6.QtCore import Qt

    from hearth.apps.photos.people_window import PILE

    assert window.view[0] == PILE                     # opens on the first pile to name
    assert window.faces.count() == 8
    _key(window, Qt.Key.Key_M, "M")                   # typing goes to the name box
    window.name_edit.setText("Mum")
    window.name_chosen()
    assert [p.name for p in window.store.people()] == ["Mum"]
    assert window.changes
    assert window.view[0] == PILE and window.faces.count() == 6     # on to the next pile


def test_window_check_view_says_who_it_really_is(window):
    from PySide6.QtCore import Qt

    from hearth.apps.photos.people_window import PERSON

    store = window.store
    mum_faces = store.pile_faces(_pile_with(store, "/p/mum0.jpg"))
    store.name_faces([f.id for f in mum_faces[:3]], "Mum")
    store.suggest_names()
    window.refresh()
    window._select_view((PERSON, store.person_named("Mum")))
    assert window.faces.count() == 5                  # the ones to check
    window.faces.setCurrentRow(0)
    window.faces.item(0).setSelected(True)
    window.name_edit.setText("Auntie Jo")             # not Mum: say who it is instead
    window.name_chosen()
    jo = store.person_named("Auntie Jo")
    assert jo is not None and store.faces_of(jo)[0].status == CONFIRMED
    window.faces.clearSelection()
    window.faces.item(0).setSelected(True)
    _key(window, Qt.Key.Key_Y, "y")                   # Y: that's right
    assert len(store.faces_of(store.person_named("Mum"), CONFIRMED)) == 4
    window.faces.item(0).setSelected(True)
    _key(window, Qt.Key.Key_Delete)                   # Delete: ignore
    assert store.ignored_count() == 1


@pytest.fixture
def photos(app, tmp_path, monkeypatch):
    """The Photos screen on the sample library plus three portraits in a People folder."""
    from PIL import Image, ImageOps
    from PySide6.QtWidgets import QMessageBox

    from hearth.apps.photos.sample import build_library
    from hearth.apps.photos.view import PhotosWidget
    from hearth.core.settings import ScopedSettings, Settings
    from hearth.core.subapp import AppContext

    told = []
    monkeypatch.setattr(QMessageBox, "information", lambda *a, **k: told.append(a[2]))
    monkeypatch.setattr(QMessageBox, "warning", lambda *a, **k: told.append(a[2]))
    lib = tmp_path / "Photos"
    build_library(str(lib))
    folder = lib / "People"
    folder.mkdir()
    Image.open(ASTRONAUT).convert("RGB").save(folder / "eileen.jpg")
    ImageOps.mirror(Image.open(ASTRONAUT).convert("RGB")).save(folder / "eileen again.jpg")
    shutil.copy(CAMERAMAN, folder / "cameraman.png")
    settings = ScopedSettings(Settings(tmp_path / "settings.json"), "photos")
    ctx = AppContext("photos", settings, tmp_path / "data", set_status=lambda *_: None)
    widget = PhotosWidget(ctx)
    widget.told, widget.folder = told, folder
    widget.open_folder(str(lib))
    assert _wait(app, lambda: widget.scan is not None and not widget.scan.isRunning() and widget.items)
    app.processEvents()
    yield widget
    widget.shutdown()


def _wait(app, until, seconds=60.0):
    import time

    end = time.time() + seconds
    while time.time() < end:
        app.processEvents()
        if until():
            return True
        time.sleep(0.02)
    return False


@needs_opencv
def test_find_name_and_filter_by_person(app, photos):
    photos.open_people()
    window = photos.people_window
    window.scan_btn.click()                            # "Look for people"
    assert photos.face_scan is not None
    assert _wait(app, lambda: photos.face_scan is None)
    assert photos.settings.get("faces_on") is True     # carries on next time
    eileen = os.path.join(str(photos.folder), "eileen.jpg")
    again = os.path.join(str(photos.folder), "eileen again.jpg")
    store = photos.face_store
    assert store.scanned_count()[0] >= 3
    face = store.faces_in(eileen)[0]
    store.name_faces([face.id], "Eileen")
    window._act(lambda: None)                          # as the window does after naming
    assert _wait(app, lambda: store.names_in(again) == ["Eileen"])   # suggested by itself
    app.processEvents()
    assert [photos.filter.people.names.item(i).text()
            for i in range(photos.filter.people.names.count())] == ["Eileen (2)"]
    photos.filter.people.tick(store.person_named("Eileen"))
    photos._refresh()
    assert sorted(m.path for m in photos.model.items) == sorted([eileen, again])
    assert "with Eileen" in photos.filter.describe()
    photos.grid.setCurrentIndex(photos.model.index(0))
    photos._update_info()
    assert "Eileen" in [e.text() for e in photos.photo_people.face_edits()]
    photos.filter.invert.setChecked(True)              # everyone except Eileen
    photos._refresh()
    assert eileen not in {m.path for m in photos.model.items}
    window.close()


def test_people_waits_for_the_drive(app, photos):
    photos.is_offline = True
    photos.start_face_scan()
    assert photos.face_scan is None
    assert photos.told and "plug" in photos.told[-1].lower()


def test_photos_works_without_opencv(app, photos):
    photos.face_store.close()
    photos.face_store = None
    photos.people_problem = faces.NEEDS_INSTALL
    photos.open_people()
    assert photos.told[-1] == faces.NEEDS_INSTALL
    assert photos.people_paths() is None and photos.people_line("x.jpg") == ""
    photos._refresh()
    assert photos.model.items


@needs_opencv
def test_carrying_on_after_the_drive_was_unplugged_doesnt_start_again_at_0(app, photos):
    images = sorted((m for m in photos.items.values() if m.kind == "image"), key=lambda m: m.path)
    for m in images[:-1]:                              # looked at before the drive went
        photos.face_store.save_photo(m.path, m.size, m.mtime, [])
    photos.start_face_scan()
    assert photos.face_scan is not None
    expected = (len(images) - 1) * 100 // len(images)
    assert photos.people_btn.text() == f"People ({expected}%)"
    assert _wait(app, lambda: photos.face_scan is None)
    assert photos.face_store.scanned_count()[0] == len(images)      # only one more looked at
