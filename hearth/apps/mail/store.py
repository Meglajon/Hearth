"""Local SQLite copy of email headers, so browsing and searching are instant and offline."""
from __future__ import annotations

import sqlite3
from datetime import datetime
from pathlib import Path
from typing import Dict, Iterable, List, Optional, Set

from .classify import Msg

_SCHEMA = """
CREATE TABLE IF NOT EXISTS messages(
    uid INTEGER PRIMARY KEY,
    date TEXT, from_name TEXT, from_email TEXT, subject TEXT,
    msgid TEXT, thrid TEXT, size INTEGER,
    has_att INTEGER DEFAULT 0, promo INTEGER DEFAULT 0, social INTEGER DEFAULT 0,
    category TEXT DEFAULT 'other', snippet TEXT DEFAULT '', amount REAL, unsub INTEGER DEFAULT 0,
    previewed INTEGER DEFAULT 0
);
CREATE TABLE IF NOT EXISTS kv(k TEXT PRIMARY KEY, v TEXT);
"""
_COLS = ("uid, date, from_name, from_email, subject, msgid, thrid, size, has_att, promo, social, "
         "category, snippet, amount, unsub")


def _row_to_msg(r) -> Msg:
    return Msg(uid=r[0], date=datetime.fromisoformat(r[1]), from_name=r[2] or "",
               from_email=r[3] or "", subject=r[4] or "", msgid=r[5] or "", thrid=r[6] or "",
               size=r[7] or 0, has_att=bool(r[8]), promo=bool(r[9]), social=bool(r[10]),
               category=r[11] or "other", snippet=r[12] or "", amount=r[13], unsub=bool(r[14]))


class MailStore:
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

    # ---- key/value
    def get(self, key: str, default: str = "") -> str:
        row = self.db.execute("SELECT v FROM kv WHERE k=?", (key,)).fetchone()
        return row[0] if row else default

    def put(self, key: str, value: str) -> None:
        self.db.execute("INSERT OR REPLACE INTO kv(k, v) VALUES (?,?)", (key, str(value)))
        self.db.commit()

    # ---- messages
    def clear(self) -> None:
        self.db.execute("DELETE FROM messages")
        self.db.commit()

    def known_uids(self) -> Set[int]:
        return {r[0] for r in self.db.execute("SELECT uid FROM messages")}

    def count(self) -> int:
        return self.db.execute("SELECT COUNT(*) FROM messages").fetchone()[0]

    def upsert(self, msgs: Iterable[Msg]) -> None:
        self.db.executemany(
            f"INSERT OR REPLACE INTO messages({_COLS}) VALUES ({','.join('?' * 15)})",
            [(m.uid, m.date.isoformat(), m.from_name, m.from_email, m.subject, m.msgid, m.thrid,
              m.size, int(m.has_att), int(m.promo), int(m.social), m.category, m.snippet,
              m.amount, int(m.unsub)) for m in msgs])
        self.db.commit()

    def all(self) -> List[Msg]:
        cur = self.db.execute(f"SELECT {_COLS} FROM messages ORDER BY date DESC")
        return [_row_to_msg(r) for r in cur]

    def set_categories(self, pairs: Iterable[tuple]) -> None:
        """pairs of (uid, category)"""
        self.db.executemany("UPDATE messages SET category=? WHERE uid=?",
                            [(c, u) for u, c in pairs])
        self.db.commit()

    def set_previews(self, items: Dict[int, tuple]) -> None:
        """items: uid -> (snippet, amount)"""
        self.db.executemany(
            "UPDATE messages SET snippet=?, amount=COALESCE(?, amount), previewed=1 WHERE uid=?",
            [(s, a, u) for u, (s, a) in items.items()])
        self.db.commit()

    def unpreviewed(self, categories: Iterable[str], limit: int) -> List[int]:
        cats = list(categories)
        if not cats:
            return []
        marks = ",".join("?" * len(cats))
        cur = self.db.execute(
            f"SELECT uid FROM messages WHERE previewed=0 AND promo=0 AND category IN ({marks}) "
            f"ORDER BY date DESC LIMIT ?", (*cats, limit))
        return [r[0] for r in cur]

    def remove_missing(self, still_there: Set[int], since: Optional[datetime] = None) -> int:
        """Forget messages that have been deleted from Gmail (only within the synced window)."""
        if since is None:
            rows = [r[0] for r in self.db.execute("SELECT uid FROM messages")]
        else:
            rows = [r[0] for r in self.db.execute(
                "SELECT uid FROM messages WHERE date >= ?", (since.isoformat(),))]
        gone = [(u,) for u in rows if u not in still_there]
        self.db.executemany("DELETE FROM messages WHERE uid=?", gone)
        self.db.commit()
        return len(gone)
