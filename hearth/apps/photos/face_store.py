"""Where faces and people are kept: an SQLite file in Hearth's own folder. No Qt here.

Each face found in a photo is saved with its position, a small picture and its
embedding. A face is either:
  * unnamed (status "") and in a pile of look-alikes,
  * "suggested": Hearth thinks it's a named person and counts it, but you haven't checked,
  * "confirmed": you said who it is (by naming a pile, or by typing a name), or
  * "ignored": not a face, or nobody you want to name.
Nothing here is uploaded anywhere.
"""
from __future__ import annotations

import sqlite3
from dataclasses import dataclass
from pathlib import Path
from typing import Dict, Iterable, List, Optional, Sequence, Set, Tuple

import numpy as np

from . import people
from .faces import EMBEDDING_SIZE, FoundFace, to_vector

UNNAMED = ""
SUGGESTED = "suggested"
CONFIRMED = "confirmed"
IGNORED = "ignored"
NAMED = (SUGGESTED, CONFIRMED)    # faces that count for a person (filter, details)

CARRY_OVER = 0.6   # a face found again after an edit (e.g. a rotate) keeps its name above this

_SCHEMA = """
CREATE TABLE IF NOT EXISTS face_photos(
    path TEXT PRIMARY KEY, size INTEGER, mtime REAL, faces INTEGER);
CREATE TABLE IF NOT EXISTS faces(
    id INTEGER PRIMARY KEY, path TEXT, x REAL, y REAL, w REAL, h REAL, score REAL,
    embedding BLOB, crop BLOB, person INTEGER, status TEXT DEFAULT '',
    pile INTEGER DEFAULT -1, confidence REAL);
CREATE INDEX IF NOT EXISTS faces_path ON faces(path);
CREATE INDEX IF NOT EXISTS faces_person ON faces(person);
CREATE INDEX IF NOT EXISTS faces_pile ON faces(pile);
CREATE TABLE IF NOT EXISTS people(
    id INTEGER PRIMARY KEY, name TEXT UNIQUE COLLATE NOCASE);
CREATE TABLE IF NOT EXISTS not_this(
    face INTEGER, person INTEGER, PRIMARY KEY(face, person));
CREATE TABLE IF NOT EXISTS photo_tags(
    path TEXT, person INTEGER, PRIMARY KEY(path, person));
CREATE TABLE IF NOT EXISTS names_saved(
    path TEXT PRIMARY KEY, signature TEXT, size INTEGER, mtime REAL);
"""
# photo_tags: people you said are in a photo where Hearth didn't find their face (side
# on, far away, a hat). Added in 1.11; older face files simply get the empty table.
# names_saved: every photo Hearth has saved names into (1.12), with a fingerprint of
# what was written, so pressing the button again only rewrites photos that changed.


@dataclass
class Face:
    """One saved face, for showing in the People window."""

    id: int
    path: str
    box: Tuple[float, float, float, float]
    crop: bytes
    person: Optional[int]
    status: str
    confidence: Optional[float]


@dataclass
class Person:
    """A named person and how many photos they've been found in."""

    id: int
    name: str
    faces: int          # named faces, checked or not
    to_check: int       # of those, suggested by Hearth and not yet checked


@dataclass
class Pile:
    """A group of unnamed faces that look alike."""

    id: int
    faces: int
    first_face: int     # the face to show for the pile


class FaceStore:
    """Faces and people for one Hearth user. Make one per thread."""

    def __init__(self, db_path) -> None:
        self.db_path = str(db_path)
        if self.db_path != ":memory:":
            Path(self.db_path).parent.mkdir(parents=True, exist_ok=True)
        self.db = sqlite3.connect(self.db_path, timeout=30)
        if self.db_path != ":memory:":
            self.db.execute("PRAGMA journal_mode=WAL")   # the scan writes while you name
        self.db.executescript(_SCHEMA)
        self.db.commit()

    def close(self) -> None:
        try:
            self.db.commit()
            self.db.close()
        except sqlite3.Error:
            pass

    # ================================================================ scanning
    def needs_scan(self, files: Dict[str, Tuple[int, float]]) -> List[str]:
        """The photos (path -> (size, modified)) not yet looked at as they are now."""
        done = {p: (s, t) for p, s, t in self.db.execute("SELECT path, size, mtime FROM face_photos")}
        return [p for p, sig in files.items() if done.get(p) != tuple(sig)]

    def save_photo(self, path: str, size: int, mtime: float, found: Sequence[FoundFace]) -> None:
        """Record the faces found in a photo, replacing any found in it before. A face
        that was named before (and still looks the same, e.g. after a rotate) keeps
        its name."""
        old = self._old_faces(path)
        self.db.execute("DELETE FROM faces WHERE path=?", (path,))
        for face in found:
            person, status, old_id = _carried(face, old)
            cur = self.db.execute(
                "INSERT INTO faces(path, x, y, w, h, score, embedding, crop, person, status) "
                "VALUES (?,?,?,?,?,?,?,?,?,?)",
                (path, *face.box, face.score, face.embedding, face.crop, person, status))
            if old_id is not None:
                self.db.execute("UPDATE not_this SET face=? WHERE face=?", (cur.lastrowid, old_id))
        self._drop_orphans()
        self.db.execute("INSERT OR REPLACE INTO face_photos(path, size, mtime, faces) VALUES (?,?,?,?)",
                        (path, size, mtime, len(found)))
        self.db.commit()

    def _old_faces(self, path: str) -> List[Tuple[int, np.ndarray, Optional[int], str]]:
        rows = self.db.execute("SELECT id, embedding, person, status FROM faces WHERE path=?", (path,))
        return [(fid, to_vector(emb), person, status) for fid, emb, person, status in rows]

    def _drop_orphans(self) -> None:
        self.db.execute("DELETE FROM not_this WHERE face NOT IN (SELECT id FROM faces)")

    def has_looked_at(self, path: str) -> bool:
        """True when Hearth has looked for faces in this photo."""
        return self.db.execute("SELECT 1 FROM face_photos WHERE path=?", (path,)).fetchone() is not None

    def scanned_count(self) -> Tuple[int, int]:
        """(photos looked at, faces found)."""
        photos = self.db.execute("SELECT COUNT(*) FROM face_photos").fetchone()[0]
        faces = self.db.execute("SELECT COUNT(*) FROM faces").fetchone()[0]
        return photos, faces

    def forget_paths(self, paths: Iterable[str]) -> None:
        """Photos deleted through Hearth: their faces go too."""
        rows = [(p,) for p in paths]
        self.db.executemany("DELETE FROM faces WHERE path=?", rows)
        self.db.executemany("DELETE FROM face_photos WHERE path=?", rows)
        self.db.executemany("DELETE FROM photo_tags WHERE path=?", rows)
        self.db.executemany("DELETE FROM names_saved WHERE path=?", rows)
        self._drop_orphans()
        self.db.commit()

    def rename_path(self, old: str, new: str) -> None:
        """A photo moved through Hearth: its faces and names move with it."""
        self.move_paths([(old, new)])

    def move_paths(self, moves: Iterable[Tuple[str, str]]) -> None:
        """Photos moved from old to new paths: their faces and names move with them."""
        for old, new in moves:
            self.db.execute("UPDATE faces SET path=? WHERE path=?", (new, old))
            self.db.execute("DELETE FROM face_photos WHERE path=?", (new,))
            self.db.execute("UPDATE face_photos SET path=? WHERE path=?", (new, old))
            self.db.execute("DELETE FROM photo_tags WHERE path=?", (new,))
            self.db.execute("UPDATE photo_tags SET path=? WHERE path=?", (new, old))
            self.db.execute("DELETE FROM names_saved WHERE path=?", (new,))
            self.db.execute("UPDATE names_saved SET path=? WHERE path=?", (new, old))
        self.db.commit()

    def forget_everything(self) -> None:
        """Delete every face and name (the 'Delete all face data' button). The list of
        photos names were saved into is kept, so they can still be taken out again."""
        for table in ("faces", "face_photos", "people", "not_this", "photo_tags"):
            self.db.execute(f"DELETE FROM {table}")
        self.db.commit()
        if self.db_path != ":memory:":
            self.db.execute("VACUUM")

    # ================================================================ people
    def people(self) -> List[Person]:
        """Everyone named, most photographed first. A person's photos count their named
        faces and the photos they were added to by hand."""
        rows = self.db.execute(
            "SELECT p.id, p.name, COUNT(f.id), SUM(f.status = ?), "
            "(SELECT COUNT(*) FROM photo_tags t WHERE t.person = p.id) FROM people p "
            "LEFT JOIN faces f ON f.person = p.id AND f.status IN (?, ?) GROUP BY p.id",
            (SUGGESTED, *NAMED)).fetchall()
        everyone = [Person(pid, name, count + tags, int(check or 0))
                    for pid, name, count, check, tags in rows]
        return sorted(everyone, key=lambda p: (-p.faces, p.name))

    def person_named(self, name: str) -> Optional[int]:
        row = self.db.execute("SELECT id FROM people WHERE name=?", (name.strip(),)).fetchone()
        return row[0] if row else None

    def add_person(self, name: str) -> int:
        """The id of the person with this name (any capitals), adding them if new."""
        name = " ".join(name.split())
        if not name:
            raise ValueError("A person needs a name.")
        existing = self.person_named(name)
        if existing is not None:
            return existing
        cur = self.db.execute("INSERT INTO people(name) VALUES (?)", (name,))
        self.db.commit()
        return cur.lastrowid

    def rename_person(self, person: int, name: str) -> int:
        """Give someone a new name. If another person already has it, the two are
        joined into one. Returns the person's id afterwards."""
        name = " ".join(name.split())
        other = self.person_named(name)
        if other is not None and other != person:
            self.merge_people(person, other)
            return other
        self.db.execute("UPDATE people SET name=? WHERE id=?", (name, person))
        self.db.commit()
        return person

    def merge_people(self, person: int, into: int) -> None:
        """Two names turned out to be the same person: move every face to `into`."""
        self.db.execute("UPDATE faces SET person=? WHERE person=?", (into, person))
        self.db.execute("UPDATE OR IGNORE not_this SET person=? WHERE person=?", (into, person))
        self.db.execute("DELETE FROM not_this WHERE person=?", (person,))
        self.db.execute("UPDATE OR IGNORE photo_tags SET person=? WHERE person=?", (into, person))
        self.db.execute("DELETE FROM photo_tags WHERE person=?", (person,))
        self._drop_doubled_tags()
        self.db.execute("DELETE FROM people WHERE id=?", (person,))
        self.db.commit()

    def remove_person(self, person: int) -> None:
        """Forget a name. Their faces become unnamed again (in a pile of their own)."""
        pile = self._next_pile()
        self.db.execute("UPDATE faces SET person=NULL, status=?, pile=? WHERE person=?",
                        (UNNAMED, pile, person))
        self.db.execute("DELETE FROM not_this WHERE person=?", (person,))
        self.db.execute("DELETE FROM photo_tags WHERE person=?", (person,))
        self.db.execute("DELETE FROM people WHERE id=?", (person,))
        self.db.commit()

    # ================================================================ saying who it is
    def name_faces(self, face_ids: Sequence[int], name: str) -> int:
        """These faces are `name` (a new or existing person): confirmed. Returns the
        person's id."""
        person = self.add_person(name)
        self.set_person(face_ids, person)
        return person

    def set_person(self, face_ids: Sequence[int], person: int) -> None:
        """These faces are this person: confirmed."""
        self.db.executemany(
            "UPDATE faces SET person=?, status=?, pile=-1, confidence=NULL WHERE id=?",
            [(person, CONFIRMED, fid) for fid in face_ids])
        self.db.executemany("DELETE FROM not_this WHERE face=? AND person=?",
                            [(fid, person) for fid in face_ids])
        self._drop_doubled_tags()
        self.db.commit()

    def confirm(self, face_ids: Sequence[int]) -> None:
        """Hearth's suggestion for these faces was right."""
        self.db.executemany("UPDATE faces SET status=? WHERE id=? AND person IS NOT NULL",
                            [(CONFIRMED, fid) for fid in face_ids])
        self.db.commit()

    def not_this_person(self, face_ids: Sequence[int]) -> None:
        """These faces aren't who they're marked as, and we don't know who they are:
        they go back to unnamed, and won't be suggested as that person again."""
        rows = self.db.execute(
            f"SELECT id, person FROM faces WHERE id IN ({_marks(face_ids)}) AND person IS NOT NULL",
            list(face_ids)).fetchall()
        self.db.executemany("INSERT OR IGNORE INTO not_this(face, person) VALUES (?,?)", rows)
        pile = self._next_pile()
        self.db.executemany("UPDATE faces SET person=NULL, status=?, pile=?, confidence=NULL WHERE id=?",
                            [(UNNAMED, pile, fid) for fid in face_ids])
        self.db.commit()

    def ignore(self, face_ids: Sequence[int]) -> None:
        """Not a face, or nobody to name: hidden from piles and never suggested."""
        self.db.executemany("UPDATE faces SET person=NULL, status=?, pile=-1, confidence=NULL WHERE id=?",
                            [(IGNORED, fid) for fid in face_ids])
        self.db.commit()

    def unignore(self, face_ids: Sequence[int]) -> None:
        """Put ignored faces back among the unnamed ones."""
        pile = self._next_pile()
        self.db.executemany("UPDATE faces SET status=?, pile=? WHERE id=? AND status=?",
                            [(UNNAMED, pile, fid, IGNORED) for fid in face_ids])
        self.db.commit()

    # ================================================================ by hand
    def tag_photos(self, paths: Sequence[str], name: str) -> int:
        """Say `name` (a new or existing person) is in these photos, for when Hearth
        didn't find their face. Photos where their face is already named are left as
        they are, except that a guess of their face there is now confirmed. Returns the
        person's id."""
        person = self.add_person(name)
        # you said they're in it, and Hearth's guess agrees: that settles the guess
        self.db.executemany("UPDATE faces SET status=? WHERE path=? AND person=? AND status=?",
                            [(CONFIRMED, p, person, SUGGESTED) for p in paths])
        self.db.executemany("INSERT OR IGNORE INTO photo_tags(path, person) VALUES (?,?)",
                            [(p, person) for p in paths])
        self._drop_doubled_tags()
        self.db.commit()
        return person

    def untag_photo(self, path: str, person: int) -> None:
        """Take back a person added to a photo by hand."""
        self.db.execute("DELETE FROM photo_tags WHERE path=? AND person=?", (path, person))
        self.db.commit()

    def tagged_in(self, path: str) -> List[Tuple[int, str]]:
        """The people added to a photo by hand, as (id, name), by name."""
        return list(self.db.execute(
            "SELECT p.id, p.name FROM photo_tags t JOIN people p ON p.id = t.person "
            "WHERE t.path=? ORDER BY p.name", (path,)))

    # ================================================================ saving into the photos
    def marks_to_save(self) -> Dict[str, List[Tuple[str, Optional[Tuple[float, float, float, float]]]]]:
        """path -> [(name, face box or None)] for every photo with someone you've said
        is in it: confirmed faces (with their box) and people added by hand (no box).
        Hearth's own guesses aren't included until you've checked them."""
        marks: Dict[str, List[Tuple[str, Optional[Tuple[float, float, float, float]]]]] = {}
        for path, name, x, y, w, h in self.db.execute(
                "SELECT f.path, p.name, f.x, f.y, f.w, f.h FROM faces f JOIN people p "
                "ON p.id = f.person WHERE f.status=? ORDER BY f.path, f.x", (CONFIRMED,)):
            marks.setdefault(path, []).append((name, (x, y, w, h)))
        for path, name in self.db.execute(
                "SELECT t.path, p.name FROM photo_tags t JOIN people p ON p.id = t.person "
                "ORDER BY t.path, p.name"):
            marks.setdefault(path, []).append((name, None))
        return marks

    def names_saved(self) -> Dict[str, Tuple[str, int, float]]:
        """path -> (fingerprint, size, modified) for every photo names were saved into."""
        return {path: (sig, size, mtime) for path, sig, size, mtime
                in self.db.execute("SELECT path, signature, size, mtime FROM names_saved")}

    def note_names_saved(self, saved: Iterable[Tuple[str, str, Tuple[int, float], Tuple[int, float]]]
                         ) -> None:
        """Remember photos names were saved into, as (path, fingerprint, (size, modified)
        before, after); an empty fingerprint means the names were taken out. A photo's
        new size is noted too, so it isn't looked through for faces again."""
        for path, signature, before, after in saved:
            if signature:
                self.db.execute("INSERT OR REPLACE INTO names_saved(path, signature, size, mtime) "
                                "VALUES (?,?,?,?)", (path, signature, *after))
            else:
                self.db.execute("DELETE FROM names_saved WHERE path=?", (path,))
            self.db.execute("UPDATE face_photos SET size=?, mtime=? WHERE path=? AND size=? "
                            "AND mtime=?", (*after, path, *before))
        self.db.commit()

    def _drop_doubled_tags(self) -> None:
        """A hand tag isn't needed where the person's face is named in the same photo."""
        self.db.execute(
            f"DELETE FROM photo_tags WHERE EXISTS (SELECT 1 FROM faces f WHERE f.path = "
            f"photo_tags.path AND f.person = photo_tags.person AND f.status IN ({_marks(NAMED)}))",
            NAMED)

    def _next_pile(self) -> int:
        return (self.db.execute("SELECT MAX(pile) FROM faces").fetchone()[0] or 0) + 1

    # ================================================================ looking things up
    def faces_of(self, person: int, status: Optional[str] = None) -> List[Face]:
        """A person's faces (only suggested or only confirmed ones, if `status` is
        given), least sure first so mistakes come to the top."""
        statuses = (status,) if status else NAMED
        return self._faces(f"person=? AND status IN ({_marks(statuses)}) "
                           "ORDER BY status = 'confirmed', confidence, id", (person, *statuses))

    def pile_faces(self, pile: int) -> List[Face]:
        return self._faces("pile=? AND status=? ORDER BY id", (pile, UNNAMED))

    def ignored_faces(self) -> List[Face]:
        return self._faces("status=? ORDER BY id DESC", (IGNORED,))

    def faces_in(self, path: str) -> List[Face]:
        return self._faces("path=? ORDER BY x", (path,))

    def _faces(self, where: str, args: Sequence) -> List[Face]:
        rows = self.db.execute(
            f"SELECT id, path, x, y, w, h, crop, person, status, confidence FROM faces WHERE {where}",
            list(args))
        return [Face(r[0], r[1], (r[2], r[3], r[4], r[5]), r[6], r[7], r[8], r[9]) for r in rows]

    def piles(self, min_faces: int = 1) -> List[Pile]:
        """Groups of unnamed faces, biggest first."""
        rows = self.db.execute(
            "SELECT pile, COUNT(*), MIN(id) FROM faces WHERE status=? AND pile >= 0 "
            "GROUP BY pile HAVING COUNT(*) >= ? ORDER BY COUNT(*) DESC, pile",
            (UNNAMED, min_faces))
        return [Pile(pile, count, first) for pile, count, first in rows]

    def lone_faces(self, limit: int = 600) -> List[Face]:
        """Unnamed faces like no other (piles of one), clearest first."""
        return self._faces("status='' AND pile IN (SELECT pile FROM faces WHERE status='' "
                           "AND pile >= 0 GROUP BY pile HAVING COUNT(*) = 1) "
                           "ORDER BY score DESC LIMIT ?", (limit,))

    def lone_count(self) -> int:
        return self.db.execute(
            "SELECT COUNT(*) FROM (SELECT pile FROM faces WHERE status='' AND pile >= 0 "
            "GROUP BY pile HAVING COUNT(*) = 1)").fetchone()[0]

    def ignored_count(self) -> int:
        return self.db.execute("SELECT COUNT(*) FROM faces WHERE status=?", (IGNORED,)).fetchone()[0]

    def pile_of(self, face_id: int) -> Optional[int]:
        """The pile an unnamed face is in now (piles are renumbered when regrouped)."""
        row = self.db.execute("SELECT pile FROM faces WHERE id=? AND status=''", (face_id,)).fetchone()
        return row[0] if row else None

    def cover_face(self, person: int) -> Optional[int]:
        """The face to show for a person: their clearest confirmed one."""
        row = self.db.execute(
            "SELECT id FROM faces WHERE person=? ORDER BY status='confirmed' DESC, score DESC "
            "LIMIT 1", (person,)).fetchone()
        return row[0] if row else None

    def crop(self, face_id: int) -> Optional[bytes]:
        row = self.db.execute("SELECT crop FROM faces WHERE id=?", (face_id,)).fetchone()
        return row[0] if row else None

    def names_in(self, path: str) -> List[str]:
        """Who is in a photo, left to right."""
        rows = self.db.execute(
            f"SELECT p.name FROM faces f JOIN people p ON p.id = f.person "
            f"WHERE f.path=? AND f.status IN ({_marks(NAMED)}) ORDER BY f.x", (path, *NAMED))
        names: List[str] = []
        for (name,) in rows:
            if name not in names:
                names.append(name)
        names += [name for _pid, name in self.tagged_in(path) if name not in names]
        return names

    def paths_with(self, person_ids: Set[int], together: bool) -> Set[str]:
        """Photos showing these people: all of them at once, or any of them."""
        if not person_ids:
            return set()
        rows = self.db.execute(
            f"SELECT path, person FROM faces WHERE person IN ({_marks(person_ids)}) "
            f"AND status IN ({_marks(NAMED)}) UNION ALL SELECT path, person FROM photo_tags "
            f"WHERE person IN ({_marks(person_ids)})", (*person_ids, *NAMED, *person_ids))
        return people.photos_with(rows, set(person_ids), together)

    # ================================================================ matching
    def suggest_names(self) -> int:
        """Look again at every unnamed and suggested face, and suggest who it is from
        the faces you've confirmed. Returns how many are suggested."""
        examples = self._examples()
        ids, vectors = self._embeddings(f"status IN ('{UNNAMED}', '{SUGGESTED}')")
        not_this = set(self.db.execute("SELECT face, person FROM not_this"))
        found = people.suggest(vectors, ids, examples, not_this)
        unsuggest = [(UNNAMED, fid) for fid in ids if fid not in found]
        self.db.executemany(
            "UPDATE faces SET person=NULL, status=?, confidence=NULL WHERE id=? AND status='suggested'",
            unsuggest)
        # only faces still unnamed or suggested: you may have named one while this ran
        self.db.executemany("UPDATE faces SET person=?, status=?, confidence=? WHERE id=? "
                            "AND status IN ('', 'suggested')",
                            [(pid, SUGGESTED, score, fid) for fid, (pid, score) in found.items()])
        self.db.commit()
        return len(found)

    def regroup(self) -> int:
        """Sort the unnamed faces into piles of look-alikes again. Returns how many piles."""
        ids, vectors = self._embeddings(f"status = '{UNNAMED}'")
        labels = people.make_piles(vectors)
        self.db.executemany("UPDATE faces SET pile=? WHERE id=? AND status=''",
                            [(int(label), fid) for fid, label in zip(ids, labels)])
        self.db.commit()
        return int(labels.max()) + 1 if len(labels) else 0

    def _examples(self) -> Dict[int, np.ndarray]:
        by_person: Dict[int, List[np.ndarray]] = {}
        for person, emb in self.db.execute(
                "SELECT person, embedding FROM faces WHERE status=? AND person IS NOT NULL", (CONFIRMED,)):
            by_person.setdefault(person, []).append(to_vector(emb))
        return {pid: people.examples(np.vstack(vs)) for pid, vs in by_person.items()}

    def _embeddings(self, where: str) -> Tuple[List[int], np.ndarray]:
        ids: List[int] = []
        vectors: List[np.ndarray] = []
        for fid, emb in self.db.execute(f"SELECT id, embedding FROM faces WHERE {where} ORDER BY id"):
            ids.append(fid)
            vectors.append(to_vector(emb))
        array = np.vstack(vectors) if vectors else np.zeros((0, EMBEDDING_SIZE), dtype=np.float32)
        return ids, array


def _marks(values: Iterable) -> str:
    """'?,?,?' for an SQL IN (...) with one mark per value."""
    return ",".join("?" * len(list(values)))


def _carried(face: FoundFace, old: List[Tuple[int, np.ndarray, Optional[int], str]]
             ) -> Tuple[Optional[int], str, Optional[int]]:
    """The name a re-found face keeps: (person, status, old face id) of the old face it
    matches, or nothing. Each old face is used once."""
    vector = to_vector(face.embedding)
    best, best_score = None, CARRY_OVER
    for index, (_fid, old_vector, _person, _status) in enumerate(old):
        score = float(vector @ old_vector)
        if score >= best_score:
            best, best_score = index, score
    if best is None:
        return None, UNNAMED, None
    old_id, _v, person, status = old.pop(best)
    return person, status, old_id
