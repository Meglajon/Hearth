"""Browsing a photo library whose drive isn't plugged in. No Qt here.

Hearth keeps every photo's details (in the catalog) and a small preview (in the thumbnail
cache) on the computer's own disk. With those, a library on an external drive can be
looked through, marked and filtered while the drive is unplugged. Anything that needs the
photo itself - full-size viewing, rotating, copying - waits until the drive is back.
"""
from __future__ import annotations

import os
from typing import Callable, Dict, Iterable, List, Optional, Tuple


def is_reachable(folder: str) -> bool:
    """True when the folder can be opened right now (its drive is plugged in)."""
    return bool(folder) and os.path.isdir(folder)


def drive_of(folder: str) -> str:
    """The drive a folder lives on, as people know it: 'F:' on Windows, else the folder."""
    drive, _rest = os.path.splitdrive(folder)
    return drive or folder


def is_drive_present(folder: str) -> bool:
    """True when the drive the folder is on is plugged in, whether or not the folder is
    still there. Tells 'unplugged' apart from 'deleted'."""
    drive, _rest = os.path.splitdrive(folder)
    if drive:
        return os.path.isdir(drive + os.sep)
    # without drive letters an unplugged drive can't be told apart from a deleted
    # folder, so assume unplugged: nothing is forgotten that might come back
    return os.path.isdir(folder)


def drive_needed_message(doing: str, folder: str) -> str:
    """What to tell someone who tries to do something that needs the photo files."""
    return (f"The drive with these photos ({drive_of(folder)}) isn't plugged in, so Hearth "
            f"can't {doing} right now.\n\nPlug the drive in and try again - Hearth notices "
            "within a few seconds.")


def offline_banner(folder: str, photo_count: int, without_preview: int = 0) -> str:
    """The words on the bar shown while browsing without the drive."""
    text = (f"Drive {drive_of(folder)} isn't plugged in - showing the saved previews of "
            f"{photo_count:,} photos. You can still mark, filter and add photos to a photo "
            "book; they're copied at full size when the drive is back.")
    if without_preview > 0:
        noun = "photo has" if without_preview == 1 else "photos have"
        text += (f" {without_preview:,} {noun} no saved preview yet - leave Hearth open with "
                 "the drive plugged in to finish them.")
    return text


def previews_banner(made: int, to_make: int) -> str:
    """The words on the bar while previews are being saved for browsing without the drive."""
    return (f"Saving previews so you can browse without the drive: {made:,} of {to_make:,} "
            "done. Carry on working meanwhile; if you close Hearth it picks up from here.")


def without_preview(counts: Dict[str, list], folder: str) -> int:
    """How many photos in `folder` had no saved preview when last checked (0 if unknown).
    `counts` is folder -> [photos with a preview, photos in all], as saved in settings."""
    have, total = (counts.get(folder) or [0, 0])[:2]
    return max(0, int(total) - int(have))


def drive_moved_message(old_folder: str, new_folder: str) -> str:
    """What to say when a library's drive came back under another letter."""
    return (f"Found your photos on drive {drive_of(new_folder)} (they were on "
            f"{drive_of(old_folder)}): your marks, photo books and people come with them.")


def book_missing_banner(book: str, count: int) -> str:
    """The words on the bar when photos wait for a photo book whose folder has gone."""
    noun = "photo is" if count == 1 else "photos are"
    return (f"{count:,} {noun} waiting for the photo book '{os.path.basename(book) or book}', but "
            f"its folder can't be found ({book}). If you moved or renamed it, choose "
            "Photo book: New ▾ → Find this book's folder….")


def is_folder_gone(folder: str) -> bool:
    """True when a folder's drive is plugged in but the folder isn't there: it was moved,
    renamed or deleted (rather than its drive being unplugged)."""
    if not folder or os.path.isdir(folder):
        return False
    if os.path.splitdrive(folder)[0]:
        return is_drive_present(folder)
    # without drive letters: an unplugged drive takes the folder above with it
    # (/Volumes/USB, /media/me/USB), while a moved or deleted folder leaves it behind
    parent = os.path.dirname(os.path.normpath(folder))
    return parent != folder and os.path.isdir(parent)


def missing_books(waiting: Dict[str, List[str]],
                  is_gone: Callable[[str], bool] = is_folder_gone,
                  exists: Callable[[str], bool] = os.path.exists) -> Dict[str, int]:
    """Photo books whose folder has gone although photos waiting for them are here:
    book folder -> how many of those photos."""
    out: Dict[str, int] = {}
    for book, sources in waiting.items():
        if is_gone(book):
            here = sum(1 for s in sources if exists(s))
            if here:
                out[book] = here
    return out


def book_state_line(book: str, dest: Optional[str], is_photo_reachable: bool,
                    is_book_gone: bool) -> str:
    """For the details panel: whether a photo is in the current photo book, and if it's
    only waiting, why. Empty when it isn't in the book."""
    if dest is None:
        return ""
    name = os.path.basename(book) or book
    if dest:
        return f"In the photo book '{name}' - copied at full size as {os.path.basename(dest)}"
    if is_book_gone:
        return (f"Waiting for the photo book '{name}', but its folder can't be found - "
                "choose New ▾ → Find this book's folder…")
    if not is_photo_reachable:
        return f"Waiting for the photo book '{name}': copied at full size when the drive is back"
    return f"Waiting for the photo book '{name}': press Collect now to copy it"


def already_in_book_message(book: str, count: int, is_waiting: bool) -> str:
    """What to say when C is pressed on photos that are already in the photo book."""
    name = os.path.basename(book) or book
    what = "That photo is" if count == 1 else f"All {count:,} photos are"
    if is_waiting:
        return (f"{what} already in '{name}', waiting to be copied at full size when the "
                "drive is plugged in.")
    return f"{what} already copied into '{name}' at full size."


def book_gone_message(book: str) -> str:
    """What to say when the current photo book's folder has gone."""
    return (f"The folder for the photo book '{os.path.basename(book) or book}' can't be "
            f"found:\n{book}\n\nIf you moved or renamed it, choose New ▾ → Find this "
            "book's folder… and pick where it is now - the photos in it and waiting for it "
            "come along. Or make a new photo book.")


def waiting_banner(count: int) -> str:
    """The words on the bar when photos are waiting to be copied to photo books."""
    noun = "photo is" if count == 1 else "photos are"
    return f"{count:,} {noun} waiting to be copied to your photo books at full size."


def directly_in(metas: Dict[str, object], folder: str) -> Dict[str, object]:
    """Only the entries whose file sits directly in `folder` (not in a subfolder), for when
    'Include subfolders' is off."""
    folder = os.path.normcase(os.path.normpath(folder))
    return {p: m for p, m in metas.items()
            if os.path.normcase(os.path.dirname(p)) == folder}


def recent_folders(recent: Iterable[str], has_photos: Callable[[str], bool]
                   ) -> List[Tuple[str, bool]]:
    """The Recent list as (folder, is_reachable). A folder whose drive is unplugged stays
    on the list when Hearth has its photos saved, so it can still be browsed."""
    out: List[Tuple[str, bool]] = []
    for folder in recent:
        if is_reachable(folder):
            out.append((folder, True))
        elif has_photos(folder):
            out.append((folder, False))
    return out


def ready_to_collect(waiting: Dict[str, List[str]], exists: Callable[[str], bool] = os.path.exists
                     ) -> Tuple[Dict[str, List[str]], int]:
    """Split the photos waiting for each photo book into those that can be copied now
    (photo book folder and photo both reachable) and a count of those still waiting."""
    ready: Dict[str, List[str]] = {}
    still_waiting = 0
    for book, sources in waiting.items():
        if not exists(book):
            still_waiting += len(sources)
            continue
        here = [s for s in sources if exists(s)]
        if here:
            ready[book] = here
        still_waiting += len(sources) - len(here)
    return ready, still_waiting
