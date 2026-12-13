"""Browsing a photo library whose drive isn't plugged in. No Qt here.

Hearth keeps every photo's details (in the catalog) and a small preview (in the thumbnail
cache) on the computer's own disk. With those, a library on an external drive can be
looked through, marked and filtered while the drive is unplugged. Anything that needs the
photo itself - full-size viewing, rotating, copying - waits until the drive is back.
"""
from __future__ import annotations

import os
from typing import Callable, Dict, Iterable, List, Tuple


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
