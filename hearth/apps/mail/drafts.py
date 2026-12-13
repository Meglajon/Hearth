"""Drafts kept on this computer: one small file per email being written, saved as you
type so nothing is lost if Hearth closes. No GUI here."""
from __future__ import annotations

import json
import logging
import os
import shutil
from datetime import datetime
from pathlib import Path
from typing import List, Optional

from .compose import Draft

log = logging.getLogger("hearth.mail")


class DraftStore:
    """Drafts in a folder: <id>.json each, and <id>/ holding copies of forwarded
    attachments (Hearth's own copies; your files are attached from where they are)."""

    def __init__(self, folder) -> None:
        self.folder = Path(folder)
        self.folder.mkdir(parents=True, exist_ok=True)

    def _path(self, draft_id: str) -> Path:
        return self.folder / f"{draft_id}.json"

    def files_dir(self, draft_id: str) -> Path:
        """Where copies of a forwarded email's attachments go for this draft."""
        folder = self.folder / draft_id
        folder.mkdir(parents=True, exist_ok=True)
        return folder

    def save(self, draft: Draft) -> None:
        """Save (or update) a draft, safely: a temporary file replaces the old one."""
        draft.updated = datetime.now().isoformat(timespec="seconds")
        target = self._path(draft.id)
        temporary = target.with_suffix(".tmp")
        temporary.write_text(json.dumps(draft.to_dict(), ensure_ascii=False, indent=1),
                             encoding="utf-8")
        os.replace(temporary, target)

    def load(self, draft_id: str) -> Optional[Draft]:
        try:
            return Draft.from_dict(json.loads(self._path(draft_id).read_text(encoding="utf-8")))
        except (OSError, ValueError, TypeError):
            return None

    def all(self) -> List[Draft]:
        """Every saved draft, most recently changed first (unreadable files are skipped)."""
        drafts = []
        for path in self.folder.glob("*.json"):
            draft = self.load(path.stem)
            if draft is None:
                log.warning("Skipping a draft that can't be read: %s", path)
            else:
                drafts.append(draft)
        return sorted(drafts, key=lambda d: d.updated, reverse=True)

    def count(self) -> int:
        return sum(1 for _ in self.folder.glob("*.json"))

    def delete(self, draft_id: str) -> None:
        """Remove a draft once sent or discarded, with Hearth's copies of its attachments."""
        try:
            self._path(draft_id).unlink()
        except FileNotFoundError:
            pass
        copies = self.folder / draft_id
        if copies.is_dir():
            # only Hearth's own copies live here (forwarded attachments), never your files
            shutil.rmtree(copies, ignore_errors=True)
