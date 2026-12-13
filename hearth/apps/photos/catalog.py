"""SQLite cache of photo metadata, marks (keep/reject) and photo-book collections.
No Qt here.

Reading EXIF for thousands of files takes a few seconds; the catalog means that
only happens once per file.  A file is re-read when its size or modified time changes.

A photo that seems to have gone (not found by a scan) is only marked missing, never
forgotten: its mark and photo-book place come back if it turns up again, there or
somewhere else (see moves.py). Only deleting through Hearth forgets a photo.
"""
from __future__ import annotations

import os
import sqlite3
from datetime import datetime
from pathlib import Path
from typing import Dict, Iterable, List, Optional, Set, Tuple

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

# columns added after the first version, with how to add them to an older catalog
_ADDED_COLUMNS = {"missing": "INTEGER DEFAULT 0"}   # 1 = not found by the last scan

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
        have = {row[1] for row in self.db.execute("PRAGMA table_info(photos)")}
        for name, kind in _ADDED_COLUMNS.items():
            if name not in have:
                self.db.execute(f"ALTER TABLE photos ADD COLUMN {name} {kind}")
        self.db.commit()

    def close(self) -> None:
        try:
            self.db.commit()
            self.db.close()
        except sqlite3.Error:
            pass

    # ---- photos
    def load_under(self, root: str, include_missing: bool = False) -> Dict[str, PhotoMeta]:
        """Every photo whose path starts with `root`; with include_missing, also those the
        last scan didn't find."""
        hide = "" if include_missing else " AND missing=0"
        cur = self.db.execute(
            f"SELECT {_COLS} FROM photos WHERE substr(path, 1, ?) = ?{hide}", (len(root), root))
        return {r[0]: _row_to_meta(r) for r in cur}

    def missing_under(self, root: str) -> Set[str]:
        """Photos under `root` that the last scan didn't find."""
        cur = self.db.execute("SELECT path FROM photos WHERE substr(path, 1, ?) = ? AND missing=1",
                              (len(root), root))
        return {r[0] for r in cur}

    def set_missing(self, paths: Iterable[str], is_missing: bool = True) -> None:
        """Note that photos weren't found (or have been found again). Nothing is forgotten."""
        self.db.executemany("UPDATE photos SET missing=? WHERE path=?",
                            [(int(is_missing), p) for p in paths])
        self.db.commit()

    def stamps(self) -> Dict[str, tuple]:
        """path -> (size, modified time) for every photo known, wherever it is, for
        recognising photos that moved."""
        return {path: (size or 0, mtime or 0.0)
                for path, size, mtime in self.db.execute("SELECT path, size, mtime FROM photos")}

    def get(self, path: str) -> Optional[PhotoMeta]:
        """The saved details of one photo, or None if the catalog doesn't know it."""
        row = self.db.execute(f"SELECT {_COLS} FROM photos WHERE path=?", (path,)).fetchone()
        return _row_to_meta(row) if row else None

    def has_photos_under(self, root: str) -> bool:
        """True when the catalog knows at least one photo inside `root`."""
        prefix = root if root.endswith(("/", "\\")) else root + os.sep
        cur = self.db.execute("SELECT 1 FROM photos WHERE substr(path, 1, ?) = ? AND missing=0 LIMIT 1",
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
        """A photo was renamed or moved: its details, mark and photo-book places go with it."""
        self.move_paths([(old, new)])

    def move_paths(self, moves: Iterable[tuple]) -> None:
        """Photos moved from old to new paths (see moves.py): carry everything over."""
        for old, new in moves:
            self.db.execute("DELETE FROM photos WHERE path=?", (new,))
            self.db.execute("UPDATE photos SET path=?, missing=0 WHERE path=?", (new, old))
            self.db.execute("UPDATE OR REPLACE collection_items SET src=? WHERE src=?", (new, old))
        self.db.commit()

    def merge_marks_from(self, backup_path: str) -> Tuple[int, int]:
        """Bring back marks and photo-book places from a saved copy of the catalog, without
        undoing anything since: a mark is only put back on a photo that has none now.
        Returns (marks brought back, photo-book places brought back)."""
        self.db.commit()
        self.db.execute("ATTACH DATABASE ? AS saved", (str(backup_path),))
        try:
            before = self.db.total_changes
            self.db.execute(
                "UPDATE photos SET flag=(SELECT s.flag FROM saved.photos s WHERE s.path=photos.path) "
                "WHERE flag=0 AND path IN (SELECT path FROM saved.photos WHERE flag!=0)")
            self.db.execute(
                f"INSERT OR IGNORE INTO photos({_COLS}) SELECT {_COLS} FROM saved.photos WHERE flag!=0")
            marks = self.db.total_changes - before
            before = self.db.total_changes
            self.db.execute("INSERT OR IGNORE INTO collection_items(collection, src, dest) "
                            "SELECT collection, src, dest FROM saved.collection_items")
            places = self.db.total_changes - before
            self.db.commit()
        finally:
            self.db.execute("DETACH DATABASE saved")
        return marks, places

    # ---- collections (photo books)
    def collection_add(self, collection: str, pairs: Iterable[tuple]) -> None:
        self.db.executemany(
            "INSERT OR REPLACE INTO collection_items(collection, src, dest) VALUES (?,?,?)",
            [(collection, s, d) for s, d in pairs])
        self.db.commit()

    def collection_dest(self, collection: str, src: str) -> Optional[str]:
        """Where a photo's copy is in a photo book: None if it isn't in the book, WAITING
        ("") if it's waiting to be copied."""
        row = self.db.execute("SELECT dest FROM collection_items WHERE collection=? AND src=?",
                              (collection, src)).fetchone()
        return row[0] if row else None

    def rename_collection(self, old: str, new: str) -> None:
        """A photo book's folder moved (renamed, or a new drive letter): its photos, copied
        and waiting, go with it."""
        rows = self.db.execute("SELECT src, dest FROM collection_items WHERE collection=?",
                               (old,)).fetchall()
        moved = [(new, src, dest if dest == WAITING or not dest.startswith(old)
                  else new + dest[len(old):]) for src, dest in rows]
        self.db.executemany("INSERT OR REPLACE INTO collection_items(collection, src, dest) "
                            "VALUES (?,?,?)", moved)
        self.db.execute("DELETE FROM collection_items WHERE collection=?", (old,))
        self.db.commit()

    def collection_copied(self, collection: str) -> Set[str]:
        """The photos already copied into a photo book (not those still waiting)."""
        cur = self.db.execute("SELECT src FROM collection_items WHERE collection=? AND dest!=?",
                              (collection, WAITING))
        return {r[0] for r in cur}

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
