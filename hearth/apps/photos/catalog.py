"""SQLite cache of photo metadata, marks (keep/reject) and photo-book collections.

Reading EXIF for thousands of files takes a few seconds; the catalog means that
only happens once per file.  A file is re-read when its size or modified time changes.
"""
from __future__ import annotations

import os
import sqlite3
from datetime import datetime
from pathlib import Path
from typing import Dict, Iterable, List, Optional, Set

from .meta import PhotoMeta

_SCHEMA = """
CREATE TABLE IF NOT EXISTS photos(
    path TEXT PRIMARY KEY,
    size INTEGER, mtime REAL,
    taken TEXT, date_source TEXT, time_known INTEGER,
    width INTEGER, height INTEGER,
    make TEXT, model TEXT, lat REAL, lon REAL,
    kind TEXT, origin TEXT,
    flag INTEGER DEFAULT 0,
    sharp REAL, dhash TEXT
);
CREATE TABLE IF NOT EXISTS collection_items(
    collection TEXT, src TEXT, dest TEXT,
    PRIMARY KEY(collection, src)
);
"""

# A photo added to a photo book while its drive was unplugged is kept with this as its
# destination until it has been copied ("collected").
WAITING = ""

_COLS = ("path, size, mtime, taken, date_source, time_known, width, height, make, model, "
         "lat, lon, kind, origin, flag, sharp, dhash")


def _row_to_meta(r) -> PhotoMeta:
    taken = None
    if r[3]:
        try:
            taken = datetime.fromisoformat(r[3])
        except ValueError:
            taken = None
    return PhotoMeta(
        path=r[0], size=r[1] or 0, mtime=r[2] or 0.0, taken=taken,
        date_source=r[4] or "file", time_known=bool(r[5]),
        width=r[6] or 0, height=r[7] or 0, make=r[8] or "", model=r[9] or "",
        lat=r[10], lon=r[11], kind=r[12] or "image", origin=r[13] or "other",
        flag=r[14] or 0, sharp=r[15], dhash=r[16],
    )


def _meta_to_row(m: PhotoMeta):
    return (m.path, m.size, m.mtime, m.taken.isoformat() if m.taken else None, m.date_source,
            int(m.time_known), m.width, m.height, m.make, m.model, m.lat, m.lon, m.kind,
            m.origin, m.flag, m.sharp, m.dhash)


class Catalog:
    def __init__(self, db_path):
        self.db_path = str(db_path)
        if self.db_path != ":memory:":
            Path(self.db_path).parent.mkdir(parents=True, exist_ok=True)
        self.db = sqlite3.connect(self.db_path)
        self.db.executescript(_SCHEMA)
        self.db.commit()

    def close(self) -> None:
        try:
            self.db.commit()
            self.db.close()
        except sqlite3.Error:
            pass

    # ---- photos
    def load_under(self, root: str) -> Dict[str, PhotoMeta]:
        cur = self.db.execute(
            f"SELECT {_COLS} FROM photos WHERE substr(path, 1, ?) = ?", (len(root), root))
        return {r[0]: _row_to_meta(r) for r in cur}

    def get(self, path: str) -> Optional[PhotoMeta]:
        """The saved details of one photo, or None if the catalog doesn't know it."""
        row = self.db.execute(f"SELECT {_COLS} FROM photos WHERE path=?", (path,)).fetchone()
        return _row_to_meta(row) if row else None

    def has_photos_under(self, root: str) -> bool:
        """True when the catalog knows at least one photo inside `root`."""
        prefix = root if root.endswith(("/", "\\")) else root + os.sep
        cur = self.db.execute("SELECT 1 FROM photos WHERE substr(path, 1, ?) = ? LIMIT 1",
                              (len(prefix), prefix))
        return cur.fetchone() is not None

    def by_signature(self) -> Dict[tuple, PhotoMeta]:
        """(file name, size) -> details, for every file seen anywhere before.

        Lets a copy of an already-scanned photo (on a backup drive, say) skip being
        read again. Files dated only by their modified date are left out, because
        that date belongs to the copy, not the photo.
        """
        out: Dict[tuple, PhotoMeta] = {}
        cur = self.db.execute(f"SELECT {_COLS} FROM photos WHERE date_source != 'file'")
        for r in cur:
            m = _row_to_meta(r)
            out.setdefault((m.name.lower(), m.size), m)
        return out

    def upsert_many(self, metas: Iterable[PhotoMeta]) -> None:
        self.db.executemany(
            f"INSERT OR REPLACE INTO photos({_COLS}) VALUES ({','.join('?' * 17)})",
            [_meta_to_row(m) for m in metas])
        self.db.commit()

    def set_flag(self, paths: Iterable[str], flag: int) -> None:
        self.db.executemany("UPDATE photos SET flag=? WHERE path=?", [(flag, p) for p in paths])
        self.db.commit()

    def set_analysis(self, path: str, sharp: Optional[float], dhash: Optional[str],
                     commit: bool = True) -> None:
        self.db.execute("UPDATE photos SET sharp=?, dhash=? WHERE path=?", (sharp, dhash, path))
        if commit:
            self.db.commit()

    def commit(self) -> None:
        self.db.commit()

    def remove(self, paths: Iterable[str]) -> None:
        paths = list(paths)
        self.db.executemany("DELETE FROM photos WHERE path=?", [(p,) for p in paths])
        self.db.executemany("DELETE FROM collection_items WHERE src=?", [(p,) for p in paths])
        self.db.commit()

    def rename(self, old: str, new: str) -> None:
        self.db.execute("DELETE FROM photos WHERE path=?", (new,))
        self.db.execute("UPDATE photos SET path=? WHERE path=?", (new, old))
        self.db.execute("UPDATE OR REPLACE collection_items SET src=? WHERE src=?", (new, old))
        self.db.commit()

    # ---- collections (photo books)
    def collection_add(self, collection: str, pairs: Iterable[tuple]) -> None:
        self.db.executemany(
            "INSERT OR REPLACE INTO collection_items(collection, src, dest) VALUES (?,?,?)",
            [(collection, s, d) for s, d in pairs])
        self.db.commit()

    def collection_sources(self, collection: str) -> Set[str]:
        cur = self.db.execute("SELECT src FROM collection_items WHERE collection=?", (collection,))
        return {r[0] for r in cur}

    def collection_wait(self, collection: str, sources: Iterable[str]) -> None:
        """Add photos to a photo book, to be copied once their drive is plugged in.
        Photos already in the book are left as they are."""
        self.db.executemany(
            "INSERT OR IGNORE INTO collection_items(collection, src, dest) VALUES (?,?,?)",
            [(collection, s, WAITING) for s in sources])
        self.db.commit()

    def collection_waiting(self) -> Dict[str, List[str]]:
        """Photo book folder -> the photos waiting to be copied into it."""
        out: Dict[str, List[str]] = {}
        cur = self.db.execute("SELECT collection, src FROM collection_items WHERE dest=? "
                              "ORDER BY collection, src", (WAITING,))
        for book, src in cur:
            out.setdefault(book, []).append(src)
        return out

    def collection_remove_missing(self, collection: str, existing_dests: Set[str]) -> None:
        """Forget copies that were deleted from the photo book's folder (photos still
        waiting to be copied are kept)."""
        cur = self.db.execute(
            "SELECT src, dest FROM collection_items WHERE collection=?", (collection,))
        gone = [(collection, s) for s, d in cur if d != WAITING and d not in existing_dests]
        self.db.executemany("DELETE FROM collection_items WHERE collection=? AND src=?", gone)
        self.db.commit()

    def collection_dests(self, collection: str) -> List[str]:
        cur = self.db.execute("SELECT dest FROM collection_items WHERE collection=? AND dest!=?",
                              (collection, WAITING))
        return [r[0] for r in cur]
