"""Self-test step for browsing without the drive: unplug the 'drive' (rename the library),
browse and pick photo-book photos from the saved previews, plug it back in and collect
them, then bring the drive back under a new name (like a new drive letter) and check the
marks and photo books came too.

Part of selftest.py (which was too long to take it); uses the same check/pump/shot helpers.
"""
from __future__ import annotations

import os
from typing import Callable


def offline_checks(photos, lib: str, check: Callable, pump: Callable, wait_for: Callable,
                   shot: Callable, window) -> None:
    """Run the browsing-without-the-drive steps in order."""
    wait_for(lambda: photos.thumbs.pending_count() == 0 and not photos.previews_busy(), 60)
    photos.release_videos()
    counts = photos.settings.get("preview_counts", {}) or {}
    have, total = (counts.get(photos.root) or [0, 0])[:2]
    check("every photo has a saved preview", total > 0 and have == total, f"{have} of {total}")
    marked = next(m for m in photos.model.items if m.kind == "image")
    photos._set_flags([marked], 1)
    if not _unplugged_steps(photos, lib, marked, check, pump, wait_for, shot, window):
        return
    _new_letter_steps(photos, lib, marked, check, pump, wait_for, shot, window)


def _wait_for_scan(photos, wait_for: Callable, pump: Callable) -> bool:
    ok = wait_for(lambda: not photos.is_offline and photos.scan is not None
                  and photos.scan.isFinished(), 60)
    pump(0.5)
    return ok


def _unplugged_steps(photos, lib, marked, check, pump, wait_for, shot, window) -> bool:
    count = len(photos.items)
    unplugged = lib + " (unplugged)"
    try:
        os.rename(lib, unplugged)
    except OSError as e:
        check("unplug the photo drive", False, str(e))
        return False
    try:
        photos._check_drive()
        pump(0.3)
        check("drive unplugged: photos still listed", photos.is_offline and len(photos.items) == count
              and photos.drive_bar.isVisible(), f"{len(photos.items)} of {count}")
        photos.grid.setCurrentIndex(photos.model.index(0, 0))
        photos.open_viewer()
        ok = wait_for(lambda: photos.viewer.canvas.image() is not None, 10)
        check("drive unplugged: viewer shows the saved preview", ok)
        shot(window, "5d_photos_offline_viewer.png")
        photos.close_viewer()
        before = len(os.listdir(photos.book))
        picks = [m for m in photos.model.items if m.path not in photos.book_sources
                 and m.kind == "image"][:2]
        added = photos.copy_to_book(picks)
        check("drive unplugged: photos wait for the photo book",
              added == 2 and len(os.listdir(photos.book)) == before and photos.waiting_count() == 2,
              f"added {added}, waiting {photos.waiting_count()}")
        shot(window, "2b_photos_offline.png")
    finally:
        os.rename(unplugged, lib)
    photos._check_drive()
    _wait_for_scan(photos, wait_for, pump)
    check("drive back: marks kept", photos.items.get(marked.path) is not None
          and photos.items[marked.path].flag == 1)
    check("drive back: Collect is offered", photos.collect_btn.isVisible(),
          photos.drive_bar_label.text())
    shot(window, "2c_photos_collect.png")
    collected = photos.collect_waiting()
    check("drive back: waiting photos collected at full size",
          collected == 2 and len(os.listdir(photos.book)) == before + 2 and photos.waiting_count() == 0,
          f"collected {collected}")
    return True


def _new_letter_steps(photos, lib, marked, check, pump, wait_for, shot, window) -> None:
    """The drive is unplugged, a photo is added to the photo book, and the drive comes back
    under another name: Hearth should find it by itself, with the marks and the waiting
    photo. Then it goes back to its old name."""
    from .apps.photos import view_offline
    other = lib + " E"
    real_search = view_offline.find_library_elsewhere
    # there are no drive letters here, so stand in for looking on the other letters
    view_offline.find_library_elsewhere = lambda folder, known: (
        folder, other if folder == lib and os.path.isdir(other) else None)
    os.rename(lib, other)
    try:
        photos._check_drive()
        pump(0.3)
        pick = next(m for m in photos.model.items if m.path not in photos.book_sources
                    and m.kind == "image")
        photos.copy_to_book([pick])
        found = wait_for(lambda: photos._check_drive() or photos.root == other, 20)
        check("new drive letter: Hearth finds the drive by itself", found, photos.root)
        _wait_for_scan(photos, wait_for, pump)
        moved = os.path.join(other, os.path.relpath(marked.path, lib))
        in_book = sum(1 for p in photos.book_sources if p.startswith(other + os.sep))
        check("new drive letter: marks and photo books come too",
              photos.items.get(moved) is not None and photos.items[moved].flag == 1 and in_book >= 3,
              f"{in_book} photo-book photos found at the new place")
        waiting = os.path.join(other, os.path.relpath(pick.path, lib))
        state = photos._book_state(waiting)
        check("new drive letter: details say the photo is waiting", "Collect now" in state, state)
        check("new drive letter: the waiting photo is collected", photos.collect_waiting() == 1,
              photos.drive_bar_label.text())
        state = photos._book_state(waiting)
        check("details say the photo was copied at full size", "copied at full size" in state, state)
    finally:
        view_offline.find_library_elsewhere = real_search
        os.rename(other, lib)
    photos.open_folder(lib)
    _wait_for_scan(photos, wait_for, pump)
    check("back to the old letter: marks back too", photos.items.get(marked.path) is not None
          and photos.items[marked.path].flag == 1)
    photos._set_flags([photos.items[marked.path]], 0)       # leave the library as it was
