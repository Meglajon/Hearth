"""Saving a preview of every photo on the computer's own disk, so a library on an external
drive can be looked through, marked and put into photo books with the drive unplugged.

Runs in the background after a folder has been read. It only makes the previews that
aren't saved yet, so stopping (closing Hearth, unplugging the drive) loses nothing: next
time it carries on where it left off. It says how far it has got, so you can tell when
the whole library is ready to browse without the drive.
"""
from __future__ import annotations

import logging
import os
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import List, Optional, Tuple

from PySide6.QtCore import QThread, Signal

from . import imaging
from .meta import PhotoMeta

log = logging.getLogger("hearth.photos")

THREADS = 3         # a hard drive isn't made to seek between a dozen files at once
CHUNK = 24          # photos per step: often enough to report progress and to stop quickly

Job = Tuple[str, int, float, bool]       # path, size, modified time, needs sharpness worked out
Analysis = Tuple[str, Optional[float], Optional[str]]


def preview_jobs(metas: List[PhotoMeta]) -> List[Job]:
    """The photos (not videos) to make sure have a saved preview."""
    return [(m.path, m.size, m.mtime, m.sharp is None) for m in metas if m.kind != "video"]


class PreviewMaker(QThread):
    """Makes the missing saved previews for a list of photos."""

    counted = Signal(int, int, int)       # token, previews already saved, photos in all
    progress = Signal(int, int, int)      # token, previews made so far, previews to make
    analysed = Signal(int, object)        # token, [(path, sharpness, dhash)]
    finished = Signal(int, int, int)      # token, photos with a saved preview, photos in all

    def __init__(self, token: int, cache_dir: Path, jobs: List[Job], root: str, parent=None):
        super().__init__(parent)
        self.token, self.cache_dir, self.jobs, self.root = token, Path(cache_dir), jobs, root
        self._stop = False

    def stop(self) -> None:
        self._stop = True

    def run(self) -> None:
        try:
            self._run()
        except Exception:
            log.exception("Saving previews failed")

    def _run(self) -> None:
        missing, analyse_only = self._sort_jobs()
        if missing is None:
            return
        have = len(self.jobs) - len(missing)
        self.counted.emit(self.token, have, len(self.jobs))
        made = 0
        with ThreadPoolExecutor(max_workers=THREADS) as pool:
            for start in range(0, len(missing), CHUNK):
                if self._stop:
                    return
                results = list(pool.map(self._make, missing[start:start + CHUNK]))
                made += sum(1 for ok, _a in results if ok)
                self._send_analysis(results)
                self.progress.emit(self.token, min(start + CHUNK, len(missing)), len(missing))
                if not all(ok for ok, _a in results) and not os.path.isdir(self.root):
                    return              # the drive went away: carry on next time
            for start in range(0, len(analyse_only), CHUNK * 4):
                if self._stop:
                    return
                self._send_analysis(list(pool.map(self._make, analyse_only[start:start + CHUNK * 4])))
        self.finished.emit(self.token, have + made, len(self.jobs))

    def _sort_jobs(self) -> Tuple[Optional[List[Job]], List[Job]]:
        """Split the jobs into previews still to make and saved ones that only need
        their sharpness worked out. (None, []) if asked to stop meanwhile."""
        missing: List[Job] = []
        analyse_only: List[Job] = []
        for job in self.jobs:
            if self._stop:
                return None, []
            path, size, mtime, needs_analysis = job
            if imaging.find_cached(self.cache_dir, path, size, mtime) is None:
                missing.append(job)
            elif needs_analysis:
                analyse_only.append(job)
        return missing, analyse_only

    def _make(self, job: Job) -> Tuple[bool, Optional[Analysis]]:
        """Make (or read) one saved preview; (did it work, its sharpness if wanted)."""
        path, size, mtime, needs_analysis = job
        if self._stop:
            return False, None
        try:
            image, _was_saved = imaging.get_thumb(self.cache_dir, path, size, mtime)
        except Exception:
            return False, None
        if not needs_analysis:
            return True, None
        sharp, dhash = imaging.analyse(image)
        return True, (path, sharp, dhash)

    def _send_analysis(self, results: List[Tuple[bool, Optional[Analysis]]]) -> None:
        found = [a for _ok, a in results if a is not None and a[1] is not None]
        if found:
            self.analysed.emit(self.token, found)
