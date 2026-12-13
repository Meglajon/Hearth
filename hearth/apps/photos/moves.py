"""Recognising photos that moved, so their marks, photo-book places and people go with them.
No Qt here.

A photo "moves" when Windows gives its drive a different letter (F: one day, E: the
next), when a folder is renamed or moved in Explorer, or when a folder couldn't be read
for a moment and Hearth saw the photo again later. Hearth keeps what you did to a photo
under its full path, so without this a moved photo would look brand new and its Keep or
Reject mark, its place in a photo book and the names of the people in it would be left
behind under the old path.

A photo is taken to have moved from an old path to a new one when:
  * it has the same file name and size (the same test the thumbnail cache uses), and
  * nothing is at the old path any more (otherwise it's a copy, not a move), and
  * if the old path's drive isn't plugged in, the paths are the same apart from the drive
    letter. (Otherwise, with the drive away, opening a folder of copies on the Desktop
    would carry the drive's marks onto the copies.)
When more than one old path would fit, the one whose folders match most closely wins.
"""
from __future__ import annotations

import ntpath
import os
from typing import Callable, Dict, Iterable, List, Optional, Tuple

Move = Tuple[str, str]          # (old path, new path)

# Drive letters are split the Windows way on every system, so the rules (and their tests)
# behave the same everywhere; ordinary Mac and Linux paths simply have no drive.
_split_drive = ntpath.splitdrive


def path_parts(path: str) -> List[str]:
    """The folders and file name in a path, lower case, without the drive letter."""
    _drive, rest = _split_drive(path)
    return [p for p in rest.replace("\\", "/").lower().split("/") if p]


def shared_tail(old: str, new: str) -> int:
    """How many trailing parts (file name, then its folders) two paths have in common."""
    count = 0
    for a, b in zip(reversed(path_parts(old)), reversed(path_parts(new))):
        if a != b:
            break
        count += 1
    return count


def drive_is_present(path: str) -> bool:
    """True when the drive (or network share) a path is on is there. Paths without a drive
    letter (Mac, Linux) count as present: there an unplugged drive can't be told apart."""
    drive, _rest = _split_drive(path)
    return not drive or os.path.isdir(drive + os.sep)


def find_moves(new_files: Dict[str, int], known: Dict[str, int],
               exists: Callable[[str], bool] = os.path.exists,
               drive_present: Callable[[str], bool] = drive_is_present) -> List[Move]:
    """Pair up newly found photos (path -> size) with photos Hearth already knows (path
    -> size) that are no longer where they were. Each old and each new path is used at
    most once. Returns (old, new) pairs."""
    by_signature: Dict[Tuple[str, int], List[str]] = {}
    for path, size in known.items():
        if path not in new_files:
            by_signature.setdefault((os.path.basename(path).lower(), size), []).append(path)
    if not by_signature:
        return []
    options: List[Tuple[int, str, str]] = []
    is_gone: Dict[str, bool] = {}
    drives: Dict[str, bool] = {}
    for new, size in new_files.items():
        for old in by_signature.get((os.path.basename(new).lower(), size), ()):
            if old == new:
                continue
            if old not in is_gone:
                is_gone[old] = not exists(old)
            if not is_gone[old]:
                continue
            drive = _split_drive(old)[0]
            if drive not in drives:
                drives[drive] = drive_present(old)
            if drives[drive] or path_parts(old) == path_parts(new):
                options.append((shared_tail(old, new), old, new))
    return _best_pairs(options)


def _best_pairs(options: Iterable[Tuple[int, str, str]]) -> List[Move]:
    """Closest matches first; once a path is paired it isn't used again."""
    used_old, used_new = set(), set()
    pairs: List[Move] = []
    for _score, old, new in sorted(options, key=lambda o: (-o[0], o[1], o[2])):
        if old in used_old or new in used_new:
            continue
        used_old.add(old)
        used_new.add(new)
        pairs.append((old, new))
    return pairs


def is_under(path: str, folders: Iterable[str]) -> bool:
    """True when the path is inside one of the folders."""
    norm = os.path.normcase(os.path.normpath(path))
    for folder in folders:
        top = os.path.normcase(os.path.normpath(folder))
        if norm == top or norm.startswith(top.rstrip("\\/") + os.sep):
            return True
    return False


DRIVE_LETTERS = "CDEFGHIJKLMNOPQRSTUVWXYZ"
_DRIVE_REMOTE = 4       # GetDriveTypeW's answer for a network drive


def drive_letters_in_use() -> str:
    """The letters of the drives plugged in now (Windows), leaving out network drives: a
    disconnected one can take many seconds to answer, and they don't change letter. On
    other systems, every letter (there, paths have no drive letter anyway)."""
    if os.name != "nt":
        return DRIVE_LETTERS
    import ctypes   # Windows only; asking which drives exist reads nothing from them
    kernel = ctypes.windll.kernel32
    mask = kernel.GetLogicalDrives()
    return "".join(letter for i, letter in enumerate("ABCDEFGHIJKLMNOPQRSTUVWXYZ")
                   if letter in DRIVE_LETTERS and mask & (1 << i)
                   and kernel.GetDriveTypeW(f"{letter}:\\") != _DRIVE_REMOTE)


def on_drive(path: str, letter: str) -> str:
    """The same path on another drive letter."""
    _drive, rest = _split_drive(path)
    return f"{letter}:{rest}"


def find_moved_folder(folder: str, known_files: Iterable[str] = (),
                      is_folder: Callable[[str], bool] = os.path.isdir,
                      is_file: Callable[[str], bool] = os.path.isfile,
                      letters: str = DRIVE_LETTERS) -> Optional[str]:
    """Where a folder is now if its drive came back under another letter (Windows gives a
    USB drive a different letter when another device has taken its usual one).

    It's the same path on another drive, provided the files Hearth knew there
    (`known_files`, a few are enough) are there too - so an unrelated C:\\Photos can't be
    mistaken for F:\\Photos. Only when exactly one drive fits. None otherwise, for
    paths without a drive letter, and for a whole drive (F:\\) with no known files."""
    drive, rest = _split_drive(folder)
    samples = list(known_files)
    if len(drive) != 2 or drive[1] != ":" or not (rest.strip("\\/") or samples):
        return None
    found = [on_drive(folder, letter) for letter in letters
             if letter != drive[0].upper() and is_folder(on_drive(folder, letter))
             and all(is_file(on_drive(f, letter)) for f in samples)]
    return found[0] if len(found) == 1 else None
