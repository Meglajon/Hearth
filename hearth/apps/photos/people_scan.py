"""Background work for people: looking through photos for faces, and re-working the
suggestions and piles after you name someone. Workers never touch widgets; they emit
signals carrying plain data, tagged with a token so a stopped run's news is ignored."""
from __future__ import annotations

import logging
import os
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from typing import List, Optional, Tuple

from PySide6.QtCore import QThread, Signal

from .face_store import FaceStore
from .faces import FaceFinder, FacesUnavailable, FoundFace

log = logging.getLogger("hearth.photos")

FINDER_THREADS = 2        # finding faces is heavy; two keeps the computer usable
CHUNK = 16                # photos handed to the finders at a time
REGROUP_EVERY_S = 45      # how often new faces are sorted into piles during a long scan
REGROUP_SHARE = 0.1       # ...but sorting may take at most this share of the time


class FaceScanThread(QThread):
    """Looks for faces in the photos given, saving what it finds as it goes."""

    progress = Signal(int, int, int)     # token, photos done, photos to do
    regrouped = Signal(int)              # token: suggestions and piles have been updated
    failed = Signal(int, str)            # token, message for the user
    done = Signal(int)                   # token

    def __init__(self, token: int, db_path, todo: List[Tuple[str, int, float]], parent=None):
        super().__init__(parent)
        self.token, self.db_path, self.todo = token, db_path, todo
        self._stop = False
        self._local = threading.local()

    def stop(self) -> None:
        self._stop = True

    def run(self) -> None:
        store = None
        try:
            FaceFinder()                         # fail early, with a clear message
            store = FaceStore(self.db_path)
            self._scan(store)
            store.suggest_names()
            store.regroup()
            self.regrouped.emit(self.token)
        except FacesUnavailable as e:
            self.failed.emit(self.token, str(e))
        except Exception:
            log.exception("Looking for faces failed")
            self.failed.emit(self.token, "Looking for faces stopped because of a problem. "
                                         "The details are in hearth.log.")
        finally:
            if store is not None:
                store.close()
            self.done.emit(self.token)

    def _scan(self, store: FaceStore) -> None:
        total = len(self.todo)
        last_regroup = time.monotonic()
        wait = REGROUP_EVERY_S
        with ThreadPoolExecutor(max_workers=FINDER_THREADS) as pool:
            for start in range(0, total, CHUNK):
                if self._stop:
                    return
                chunk = self.todo[start:start + CHUNK]
                for (path, size, mtime), found in zip(chunk, pool.map(self._find, chunk)):
                    if found is not None:
                        store.save_photo(path, size, mtime, found)
                self.progress.emit(self.token, min(start + CHUNK, total), total)
                if time.monotonic() - last_regroup > wait:
                    took = self._regroup(store)
                    # sorting tens of thousands of faces takes a while: do it less often
                    wait = max(REGROUP_EVERY_S, took / REGROUP_SHARE)
                    last_regroup = time.monotonic()

    def _regroup(self, store: FaceStore) -> float:
        """Update suggestions and piles mid-scan; returns how long it took, in seconds."""
        started = time.monotonic()
        store.suggest_names()
        store.regroup()
        self.regrouped.emit(self.token)
        return time.monotonic() - started

    def _find(self, item: Tuple[str, int, float]) -> Optional[List[FoundFace]]:
        """Faces in one photo; [] for a photo that can't be read (so it isn't tried
        again), None when it's gone (e.g. the drive was unplugged: try again later)."""
        if self._stop:
            return None
        path = item[0]
        finder = getattr(self._local, "finder", None)
        if finder is None:
            finder = self._local.finder = FaceFinder()
        try:
            return finder.find_in_file(path)
        except Exception:
            if not os.path.exists(path):
                return None
            log.warning("Couldn't look for faces in %s", path, exc_info=True)
            return []


class MatchThread(QThread):
    """Works out suggestions (and, if asked, piles) again after names change."""

    done = Signal(int)                   # token

    def __init__(self, token: int, db_path, regroup: bool = False, parent=None):
        super().__init__(parent)
        self.token, self.db_path, self.should_regroup = token, db_path, regroup

    def run(self) -> None:
        store = None
        try:
            store = FaceStore(self.db_path)
            store.suggest_names()
            if self.should_regroup:
                store.regroup()
        except Exception:
            log.exception("Matching faces failed")
        finally:
            if store is not None:
                store.close()
            self.done.emit(self.token)
