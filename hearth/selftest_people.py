"""Self-test step for People: find faces in a small folder of portraits, name one person,
check Hearth suggests the same person in their other photos, filter by them, and save
the names into the photo files and take them out again.

Part of selftest.py (which was too long to take it); uses the same check/pump/shot helpers.
"""
from __future__ import annotations

import os
from pathlib import Path
from typing import Callable

PORTRAITS = Path(__file__).resolve().parent.parent / "tests" / "data"   # public-domain test faces


def _make_people_folder(folder: str) -> bool:
    """Two people, each in more than one photo: the astronaut three times (as taken,
    mirrored, smaller) and the cameraman twice. False if the test pictures are missing."""
    from PIL import Image, ImageOps

    astronaut, cameraman = PORTRAITS / "face_astronaut.png", PORTRAITS / "face_cameraman.png"
    if not astronaut.is_file() or not cameraman.is_file():
        return False
    os.makedirs(folder, exist_ok=True)
    first = Image.open(astronaut).convert("RGB")
    second = Image.open(cameraman).convert("RGB")
    first.save(os.path.join(folder, "trip 1.jpg"))
    ImageOps.mirror(first).save(os.path.join(folder, "trip 2.jpg"))
    first.resize((300, 300)).save(os.path.join(folder, "trip 3.jpg"))
    second.save(os.path.join(folder, "garden 1.jpg"))
    ImageOps.mirror(second).save(os.path.join(folder, "garden 2.jpg"))
    return True


def people_checks(photos, work: str, check: Callable, pump: Callable, wait_for: Callable,
                  shot: Callable, window) -> None:
    """Run the People step, then put the Photos screen back on the library it was showing."""
    from .apps.photos import faces

    reason = faces.missing_reason()
    if not check("People: face finding is installed", not reason, reason):
        return
    folder = os.path.join(work, "People test")
    if not check("People: test portraits found", _make_people_folder(folder), str(PORTRAITS)):
        return
    library = photos.root
    photos.open_folder(folder)
    wait_for(lambda: photos.scan is not None and photos.scan.isFinished() and len(photos.items) == 5, 30)
    pump(0.3)
    try:
        _find_and_name(photos, folder, check, pump, wait_for, shot, window)
    finally:
        if photos.people_window is not None:
            photos.people_window.close()
        photos.filter.clear()
        photos.open_folder(library)
        wait_for(lambda: photos.scan is not None and photos.scan.isFinished(), 60)
        pump(0.3)


def _find_and_name(photos, folder: str, check: Callable, pump: Callable, wait_for: Callable,
                   shot: Callable, window) -> None:
    photos.open_people()
    people = photos.people_window
    check("People: window opens", people is not None and people.isVisible())
    people.scan_btn.click()
    wait_for(lambda: photos.face_scan is None, 120)
    pump(0.3)
    store = photos.face_store
    looked, found = store.scanned_count()
    check("People: faces found in every portrait", looked == 5 and found == 5,
          f"{found} faces in {looked} photos")
    piles = store.piles(min_faces=2)
    check("People: look-alikes put together", sorted(p.faces for p in piles) == [2, 3],
          str([p.faces for p in piles]))
    first = os.path.join(folder, "trip 1.jpg")
    face = store.faces_in(first)[0]
    store.name_faces([face.id], "Eileen")
    people._act(lambda: None)                     # what the window does after naming
    wait_for(lambda: len(store.names_in(os.path.join(folder, "trip 3.jpg"))) == 1, 20)
    pump(0.5)
    eileen = store.person_named("Eileen")
    check("People: her other photos suggested",
          eileen is not None and len(store.faces_of(eileen)) == 3,
          f"{len(store.faces_of(eileen)) if eileen else 0} faces named Eileen")
    people.refresh()
    shot(people, "10_people.png")
    photos.filter.people.tick(eileen)
    photos._refresh()
    shown = sorted(os.path.basename(m.path) for m in photos.model.items)
    check("People: filter shows only her photos", shown == ["trip 1.jpg", "trip 2.jpg", "trip 3.jpg"],
          ", ".join(shown))
    photos.grid.setCurrentIndex(photos.model.index(0, 0))
    pump(0.3)
    names_here = [edit.text() for edit in photos.photo_people.face_edits()]
    check("People: details say who is in the photo", "Eileen" in names_here, ", ".join(names_here))
    shot(window, "10b_photos_people_filter.png")
    _tag_by_hand(photos, store, check, pump)
    _save_into_photos(photos, folder, check, wait_for)


def _tag_by_hand(photos, store, check: Callable, pump: Callable) -> None:
    """Add someone Hearth didn't find, from the details panel, and find them in the filter."""
    current = photos._current()
    box = photos.photo_people
    box.add_edit.setText("Grandad")
    box.add_edit.returnPressed.emit()
    pump(0.3)
    grandad = store.person_named("Grandad")
    tagged = store.paths_with({grandad}, together=False) if grandad is not None else set()
    check("People: someone added by hand from the details panel",
          current is not None and tagged == {current.path}, f"{len(tagged)} photos")
    people = photos.filter.people
    people.find.setText("gran")
    shown = [people.names.item(i).text() for i in range(people.names.count())
             if not people.names.item(i).isHidden()]
    check("People: typing a name finds them in the filter",
          any(s.startswith("Grandad") for s in shown),
          ", ".join(shown))
    people.find.clear()


def _save_into_photos(photos, folder: str, check: Callable, wait_for: Callable) -> None:
    """Save the checked names into the photo files, see they read back with the picture
    untouched, then take them out again."""
    from .apps.photos import people_metadata, people_xmp

    first = os.path.join(folder, "trip 1.jpg")
    with open(first, "rb") as f:
        original = f.read()
    told = []
    photos._tell_names_summary = told.append            # instead of a message box
    try:
        photos.start_saving_names()
        wait_for(lambda: photos.names_save is None, 60)
        with open(first, "rb") as f:
            saved = f.read()
        xmp = people_metadata.jpeg_xmp(saved) or ""
        check("People: names saved into the photo file",
              "Eileen" in people_xmp.keywords(xmp) and "Eileen" in people_xmp.regions_by_name(xmp),
              (told or ["nothing said"])[-1])
        check("People: the picture itself is unchanged", people_metadata.is_same_picture(original, saved))
        photos.start_saving_names(is_taking_out=True)
        wait_for(lambda: photos.names_save is None, 60)
        with open(first, "rb") as f:
            check("People: names taken out again, leaving the file as it was", f.read() == original,
                  (told or ["nothing said"])[-1])
    finally:
        del photos._tell_names_summary
