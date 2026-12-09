"""File operations: delete (to the Recycle Bin), copy to a photo-book folder, move.

Nothing here ever deletes a file permanently.  If the Recycle Bin isn't
available, files are moved into a ``_Hearth_Trash`` folder instead.
"""
from __future__ import annotations

import os
import shutil
from datetime import datetime
from typing import Iterable, List, Optional, Tuple

try:
    from send2trash import send2trash as _send2trash  # type: ignore
except Exception:  # pragma: no cover - depends on the machine
    _send2trash = None

TRASH_DIR_NAME = "_Hearth_Trash"


def recycle_bin_available() -> bool:
    return _send2trash is not None


def unique_dest(folder: str, name: str) -> str:
    """A path in folder that doesn't exist yet: name.jpg, name (2).jpg, name (3).jpg ..."""
    dest = os.path.join(folder, name)
    if not os.path.exists(dest):
        return dest
    stem, ext = os.path.splitext(name)
    n = 2
    while True:
        dest = os.path.join(folder, f"{stem} ({n}){ext}")
        if not os.path.exists(dest):
            return dest
        n += 1


def trash(paths: Iterable[str], fallback_root: Optional[str] = None, use_recycle_bin: bool = True,
          fallback_dir: Optional[str] = None
          ) -> Tuple[List[str], List[Tuple[str, str]], str]:
    """Remove files safely. Returns (removed_paths, [(path, error)], where_they_went).

    fallback_dir, if given, is the exact folder to move files into when the
    Recycle Bin can't be used (so several calls can share one folder).
    """
    removed: List[str] = []
    failed: List[Tuple[str, str]] = []
    where = "the Recycle Bin"
    made_fallback = False
    for p in paths:
        if not os.path.exists(p):
            removed.append(p)          # already gone: treat as done
            continue
        try:
            if use_recycle_bin and _send2trash is not None:
                try:
                    _send2trash(os.path.normpath(p))
                    removed.append(p)
                    continue
                except Exception:
                    pass               # e.g. network drive with no bin: use the folder instead
            if fallback_dir is None:
                fallback_dir = new_trash_dir(fallback_root or os.path.dirname(p))
            if not made_fallback:
                os.makedirs(fallback_dir, exist_ok=True)
                made_fallback = True
                where = fallback_dir
            shutil.move(p, unique_dest(fallback_dir, os.path.basename(p)))
            removed.append(p)
        except Exception as e:
            failed.append((p, str(e)))
    return removed, failed, where


def new_trash_dir(root: str) -> str:
    return os.path.join(root, TRASH_DIR_NAME, datetime.now().strftime("%Y-%m-%d_%H%M%S"))


def copy_to(paths: Iterable[str], dest_folder: str, date_prefix: Optional[dict] = None
            ) -> Tuple[List[Tuple[str, str]], List[Tuple[str, str]]]:
    """Copy files, keeping their dates. Returns ([(src, dest)], [(src, error)]).

    date_prefix maps path -> datetime; when given, copies are named
    ``2026-03-14_101523_original.jpg`` so a photo book sorts in time order.
    """
    os.makedirs(dest_folder, exist_ok=True)
    done: List[Tuple[str, str]] = []
    failed: List[Tuple[str, str]] = []
    for p in paths:
        try:
            name = os.path.basename(p)
            if date_prefix and date_prefix.get(p):
                name = date_prefix[p].strftime("%Y-%m-%d_%H%M%S_") + name
            dest = unique_dest(dest_folder, name)
            shutil.copy2(p, dest)
            done.append((p, dest))
        except Exception as e:
            failed.append((p, str(e)))
    return done, failed


def move_to(paths: Iterable[str], dest_folder: str
            ) -> Tuple[List[Tuple[str, str]], List[Tuple[str, str]]]:
    os.makedirs(dest_folder, exist_ok=True)
    done: List[Tuple[str, str]] = []
    failed: List[Tuple[str, str]] = []
    for p in paths:
        try:
            if os.path.normcase(os.path.abspath(os.path.dirname(p))) == \
                    os.path.normcase(os.path.abspath(dest_folder)):
                continue                       # already there
            dest = unique_dest(dest_folder, os.path.basename(p))
            shutil.move(p, dest)
            done.append((p, dest))
        except Exception as e:
            failed.append((p, str(e)))
    return done, failed
