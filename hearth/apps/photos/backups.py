"""Daily safety copies of what you've done to your photos. No Qt here.

Your Keep/Reject marks and photo books live in catalog.sqlite, and the people you've
named in faces.sqlite. Once a day, when Photos opens, a copy of the catalog is put in
backups/<date>/ beside them, and the last fortnight's are kept. The faces file holds a
small picture of every face, so it can be big: it is copied once a week and the last two
copies are kept. Copies are made in the background with SQLite's own backup, which is
safe while Hearth is using the file.
"""
from __future__ import annotations

import logging
import os
import shutil
import sqlite3
import threading
from datetime import date, timedelta
from pathlib import Path
from typing import List, Optional, Tuple

log = logging.getLogger("hearth.photos")

CATALOG = "catalog.sqlite"
FACES = "faces.sqlite"
KEEP_DAYS = 14              # daily copies of marks and photo books kept
FACES_EVERY_DAYS = 7        # how often the (big) faces file is copied
FACES_KEEP = 2              # copies of the faces file kept


def backups_dir(data_dir: Path) -> Path:
    """Where the safety copies are kept."""
    return Path(data_dir) / "backups"


def copy_database(source: Path, target: Path) -> None:
    """Copy an SQLite file safely even while it's open, via a temporary file."""
    target.parent.mkdir(parents=True, exist_ok=True)
    tmp = target.with_suffix(".tmp")
    src = sqlite3.connect(str(source), timeout=30)
    try:
        dst = sqlite3.connect(str(tmp))
        try:
            src.backup(dst)
        finally:
            dst.close()
    finally:
        src.close()
    os.replace(tmp, target)


def list_backups(data_dir: Path, name: str = CATALOG) -> List[Tuple[date, Path]]:
    """(day, file) for each saved copy of `name`, newest first."""
    out: List[Tuple[date, Path]] = []
    root = backups_dir(data_dir)
    if not root.is_dir():
        return out
    for folder in root.iterdir():
        day = _day_of(folder.name)
        if day is not None and (folder / name).is_file():
            out.append((day, folder / name))
    return sorted(out, reverse=True)


def make_backups(data_dir: Path, today: date) -> List[Path]:
    """Make today's copies if they aren't made yet, then tidy away old ones. Returns
    the copies made."""
    data_dir = Path(data_dir)
    folder = backups_dir(data_dir) / today.isoformat()
    made: List[Path] = []
    if (data_dir / CATALOG).is_file() and not (folder / CATALOG).is_file():
        copy_database(data_dir / CATALOG, folder / CATALOG)
        made.append(folder / CATALOG)
    newest_faces = list_backups(data_dir, FACES)
    if (data_dir / FACES).is_file() and (
            not newest_faces or today - newest_faces[0][0] >= timedelta(days=FACES_EVERY_DAYS)):
        copy_database(data_dir / FACES, folder / FACES)
        made.append(folder / FACES)
    prune(data_dir, today)
    return made


def prune(data_dir: Path, today: date) -> None:
    """Remove copies older than KEEP_DAYS (keeping the newest FACES_KEEP faces copies)
    and anything left half-written."""
    keep_faces = {path for _day, path in list_backups(data_dir, FACES)[:FACES_KEEP]}
    for folder in list(backups_dir(data_dir).iterdir()):
        day = _day_of(folder.name)
        if day is None or not folder.is_dir():
            continue
        for leftover in folder.glob("*.tmp"):
            leftover.unlink(missing_ok=True)
        if today - day >= timedelta(days=KEEP_DAYS):
            (folder / CATALOG).unlink(missing_ok=True)
        faces = folder / FACES
        if faces.is_file() and faces not in keep_faces:
            faces.unlink()
        if not any(folder.iterdir()):
            shutil.rmtree(folder, ignore_errors=True)


def start_backups(data_dir: Path, today: Optional[date] = None) -> threading.Thread:
    """Make today's copies on a background thread, so opening Photos isn't held up."""
    def work() -> None:
        try:
            for path in make_backups(data_dir, today or date.today()):
                log.info("Saved a safety copy: %s", path)
        except Exception:
            log.exception("Making the daily safety copy failed")

    thread = threading.Thread(target=work, name="hearth-backups", daemon=True)
    thread.start()
    return thread


def _day_of(name: str) -> Optional[date]:
    try:
        return date.fromisoformat(name)
    except ValueError:
        return None
