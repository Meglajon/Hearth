"""Photos added to a photo book while their drive was unplugged must still reach the book
when the drive comes back as a different letter, or when the book's folder has moved:
finding the drive and the book again, and saying plainly what's going on."""
from __future__ import annotations

import os
import shutil

from conftest import wait_for
from hearth.apps.photos import moves, offline, view_offline
from hearth.apps.photos.catalog import WAITING, Catalog


# ---------------------------------------------------------------- finding a folder again

def _drives(*present):
    """Pretend drives: is_folder and is_file that answer for the given paths only."""
    paths = set(present)
    folders = {os.path.dirname(p) for p in paths} | paths
    return (lambda p: p in folders), (lambda p: p in paths)


def test_a_library_is_found_under_its_new_drive_letter():
    is_folder, is_file = _drives("E:\\Photos", "E:\\Photos\\a.jpg")
    assert moves.find_moved_folder("F:\\Photos", ["F:\\Photos\\a.jpg"],
                                   is_folder, is_file) == "E:\\Photos"


def test_a_folder_of_the_same_name_without_the_photos_is_not_taken():
    is_folder, is_file = _drives("C:\\Photos", "C:\\Photos\\other.jpg")
    assert moves.find_moved_folder("F:\\Photos", ["F:\\Photos\\a.jpg"], is_folder, is_file) is None


def test_two_drives_that_both_fit_are_left_for_the_user_to_choose():
    is_folder, is_file = _drives("E:\\Photos\\a.jpg", "G:\\Photos\\a.jpg")
    assert moves.find_moved_folder("F:\\Photos", ["F:\\Photos\\a.jpg"], is_folder, is_file) is None


def test_only_drive_letter_paths_and_never_a_whole_drive_are_looked_for():
    everything = (lambda p: True), (lambda p: True)
    assert moves.find_moved_folder("/media/usb/Photos", [], *everything) is None
    assert moves.find_moved_folder("F:\\", [], *everything) is None
    assert moves.find_moved_folder("F:\\Photos", [], *everything, letters="F") is None


def test_a_library_on_a_whole_drive_is_found_by_its_photos():
    is_folder, is_file = _drives("E:\\", "E:\\a.jpg")
    assert moves.find_moved_folder("F:\\", ["F:\\a.jpg"], is_folder, is_file) == "E:\\"


def test_on_drive_swaps_only_the_letter():
    assert moves.on_drive("F:\\Photos\\2019\\a.jpg", "E") == "E:\\Photos\\2019\\a.jpg"


def test_drive_letters_in_use_are_all_letters_off_windows():
    if os.name != "nt":
        assert moves.drive_letters_in_use() == moves.DRIVE_LETTERS


# ---------------------------------------------------------------- photo books in the catalog

def test_a_photo_book_moves_with_its_copied_and_waiting_photos():
    cat = Catalog(":memory:")
    cat.collection_add("F:\\Books\\Holiday", [("F:\\p\\a.jpg", "F:\\Books\\Holiday\\a.jpg")])
    cat.collection_wait("F:\\Books\\Holiday", ["F:\\p\\b.jpg"])
    cat.collection_wait("C:\\Books\\Other", ["F:\\p\\c.jpg"])
    cat.rename_collection("F:\\Books\\Holiday", "E:\\Books\\Holiday")
    assert cat.collection_dest("E:\\Books\\Holiday", "F:\\p\\a.jpg") == "E:\\Books\\Holiday\\a.jpg"
    assert cat.collection_dest("E:\\Books\\Holiday", "F:\\p\\b.jpg") == WAITING
    assert cat.collection_sources("F:\\Books\\Holiday") == set()
    assert cat.collection_waiting()["C:\\Books\\Other"] == ["F:\\p\\c.jpg"]
    assert cat.collection_dest("E:\\Books\\Holiday", "F:\\p\\zzz.jpg") is None


def test_a_book_whose_folder_has_gone_is_named_only_when_its_photos_are_here(tmp_path):
    here = tmp_path / "a.jpg"
    here.write_bytes(b"x")
    waiting = {"gone": [str(here), "/nowhere/b.jpg"], "unplugged": [str(here)]}
    assert offline.missing_books(waiting, is_gone=lambda b: b == "gone") == {"gone": 1}
    assert offline.is_folder_gone(str(tmp_path / "never made"))
    assert not offline.is_folder_gone(str(tmp_path)) and not offline.is_folder_gone("")


def test_the_details_line_says_copied_or_waiting_and_why():
    book = os.path.join("Books", "Holiday")
    assert offline.book_state_line(book, None, True, False) == ""
    assert "copied at full size as a.jpg" in offline.book_state_line(book, "x/a.jpg", True, False)
    assert "Collect now" in offline.book_state_line(book, WAITING, True, False)
    assert "drive is back" in offline.book_state_line(book, WAITING, False, False)
    assert "can't be found" in offline.book_state_line(book, WAITING, True, True)


def test_already_in_the_book_says_whether_copied_or_waiting():
    assert "already copied" in offline.already_in_book_message("Holiday", 3, False)
    assert "waiting" in offline.already_in_book_message("Holiday", 1, True)
    assert offline.already_in_book_message("Holiday", 1, True).startswith("That photo")


# ---------------------------------------------------------------- on the Photos screen

def _in_phone(photos):
    return sorted((m for m in photos.items.values()
                   if os.sep + "phone" + os.sep in m.path and m.kind == "image"), key=lambda m: m.path)


def _unplug(photos) -> None:
    os.rename(photos.lib, photos.lib + "-unplugged")
    photos._check_drive()
    assert photos.is_offline


def test_the_drive_is_found_by_itself_under_a_new_letter(app, photos, monkeypatch):
    marked, waiting = _in_phone(photos)[:2]
    photos._set_flags([marked], 1)
    _unplug(photos)
    assert photos.copy_to_book([waiting]) == 1
    new_lib = os.path.join(os.path.dirname(os.path.dirname(photos.lib)), "drive E", "Photos")
    os.makedirs(os.path.dirname(new_lib))
    os.rename(photos.lib + "-unplugged", new_lib)            # back, as E: instead of F:
    looked_for = []

    def find(folder, known):
        looked_for.append((folder, known))
        return folder, new_lib if all(os.path.exists(k.replace(photos.lib, new_lib))
                                      for k in known) else None
    monkeypatch.setattr(view_offline, "find_library_elsewhere", find)
    old_lib = photos.lib

    def checked() -> bool:
        photos._check_drive()
        return photos.root == new_lib
    assert wait_for(app, checked, 10)
    assert looked_for and looked_for[0][0] == old_lib and looked_for[0][1]
    assert wait_for(app, lambda: photos.scan is not None and not photos.scan.isRunning())
    app.processEvents()
    assert not photos.is_offline
    assert photos.items[marked.path.replace(old_lib, new_lib)].flag == 1
    assert waiting.path.replace(old_lib, new_lib) in photos.book_sources
    assert old_lib not in photos.settings.get("recent") and new_lib in photos.settings.get("recent")
    assert any("Found your photos" in s for s in photos.status)
    assert photos.collect_btn.isVisibleTo(photos)
    assert photos.collect_waiting() == 1 and len(os.listdir(photos.book_dir)) == 1


def test_a_book_whose_folder_moved_keeps_its_waiting_photos_and_can_be_pointed_at_it(app, photos):
    waiting = _in_phone(photos)[0]
    _unplug(photos)
    photos.copy_to_book([waiting])
    os.rename(photos.lib + "-unplugged", photos.lib)
    moved_book = photos.book_dir + " (moved)"
    os.rename(photos.book_dir, moved_book)
    photos._load_books()
    assert photos.book == photos.book_dir                     # not quietly forgotten
    assert "folder not found" in photos.book_combo.currentText()
    photos._check_drive()
    assert wait_for(app, lambda: photos.scan is not None and not photos.scan.isRunning())
    app.processEvents()
    assert "can't be found" in photos.drive_bar_label.text()

    told = len(photos.told)
    assert photos.copy_to_book([_in_phone(photos)[1]]) == 0  # says so, rather than waiting
    assert len(photos.told) == told + 1 and "Find this book's folder" in photos.told[-1]
    photos._update_info()

    assert photos.find_book_folder(chosen=moved_book)
    assert photos.book == moved_book and photos.settings.get("books") == [moved_book]
    assert waiting.path in photos.book_sources
    assert photos.collect_waiting() == 1 and len(os.listdir(moved_book)) == 1


def test_pressing_c_on_copied_photos_says_so_and_a_deleted_copy_is_copied_again(app, photos):
    chosen = _in_phone(photos)[:2]
    assert photos.copy_to_book(chosen) == 2
    assert photos.copy_to_book(chosen) == 0
    assert "already copied" in photos.status[-1]
    copies = sorted(os.listdir(photos.book_dir))
    os.remove(os.path.join(photos.book_dir, copies[0]))     # deleted in Explorer
    assert photos.copy_to_book(chosen) == 1
    assert len(os.listdir(photos.book_dir)) == 2


def test_the_details_say_whether_a_photo_is_copied_or_waiting(app, photos):
    copied, waiting = _in_phone(photos)[:2]
    photos.copy_to_book([copied])
    assert "copied at full size" in photos._book_state(copied.path)
    _unplug(photos)
    photos.copy_to_book([waiting])
    assert "when the drive is back" in photos._book_state(waiting.path)
    assert "waiting to be copied" in photos.drive_bar_label.text()


def test_a_deleted_book_with_nothing_waiting_is_dropped(app, photos):
    shutil.rmtree(photos.book_dir)
    photos._load_books()
    assert photos.settings.get("books") == [] and photos.book == ""
