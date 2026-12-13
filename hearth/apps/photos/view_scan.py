"""Opening a photo folder for the Photos screen: listing it, reading the details of new
photos in the background, and keeping your work safe while doing so.

A scan never throws away what you've done. A photo it can't find is only marked
missing (its mark, photo-book place and people come back if it turns up again); a
folder it can't read just now is left as it was; and a photo that moved - a new drive
letter, a renamed folder - takes its mark, photo-book place and people with it
(moves.py). Only deleting a photo through Hearth forgets it.

A mixin for PhotosWidget (view.py), which owns the widgets used here.
"""
from __future__ import annotations

import logging
import os
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from typing import Dict, List, Tuple

from PySide6.QtCore import QThread, Signal
from PySide6.QtWidgets import QFileDialog, QMessageBox

from ...core.paths import pictures_dir
from . import moves, offline
from .catalog import Catalog
from .meta import PhotoMeta, iter_media, read_meta
from .view_actions import add_menu_item

log = logging.getLogger("hearth.photos")

Stamp = Tuple[int, float]           # (size, modified time): has the file changed?


class ScanThread(QThread):
    """Lists the folder, recognises photos that moved, then reads the details of files
    the catalog doesn't know yet."""

    # every signal carries the scan's token, so results from a superseded scan are ignored
    listed = Signal(int, object, object, object)   # {path: stamp}, [unreadable], [(old, new)]
    batch = Signal(int, object)           # [PhotoMeta]
    progress = Signal(int, int, int)
    done = Signal(int)

    def __init__(self, token: int, root: str, known: Dict[str, Stamp], recursive: bool,
                 catalog_path: str = "", parent=None):
        super().__init__(parent)
        self.token = token
        self.catalog_path = catalog_path
        self.signatures: Dict[tuple, PhotoMeta] = {}
        self.everywhere: Dict[str, Stamp] = {}  # every photo the catalog knows, wherever it is
        self.reused = 0
        self.root, self.known, self.recursive = root, known, recursive
        self.unreadable: List[str] = []
        self._stop = False

    def stop(self) -> None:
        self._stop = True

    def _details(self, f: Tuple[str, int, float]) -> PhotoMeta:
        path, size, mtime = f
        known = self.signatures.get((os.path.basename(path).lower(), size))
        if known is not None:           # same photo already read elsewhere: no need to open it
            self.reused += 1
            return replace(known, path=path, size=size, mtime=mtime, flag=0)
        return read_meta(path, size, mtime)

    def _moves(self, files: Dict[str, Stamp]) -> List[moves.Move]:
        """Photos that are new here but known somewhere they no longer are."""
        new = {p: s for p, (s, _t) in files.items() if p not in self.known}
        if not new:
            return []
        return moves.find_moves(new, {p: s for p, (s, _t) in self.everywhere.items()})

    def _load_catalog(self) -> None:
        """Everything known about photos elsewhere, read here rather than on the window's
        thread: with tens of thousands of photos it takes a moment."""
        if not self.catalog_path:
            return
        catalog = Catalog(self.catalog_path)
        try:
            self.signatures = catalog.by_signature()
            self.everywhere = catalog.stamps()
        finally:
            catalog.close()

    def run(self) -> None:
        try:
            self._load_catalog()
            files: Dict[str, Stamp] = {}
            for path, size, mtime in iter_media(self.root, self.recursive, unreadable=self.unreadable):
                if self._stop:
                    return
                files[path] = (size, mtime)
            moved = self._moves(files)
            self.listed.emit(self.token, files, list(self.unreadable), moved)
            unchanged = {new: self.everywhere.get(old) for old, new in moved}
            todo = [(p, s, t) for p, (s, t) in files.items()
                    if self.known.get(p, unchanged.get(p)) != (s, t)]
            self._read_details(todo)
        except Exception:
            log.exception("Scan failed for %s", self.root)
        finally:
            if not self._stop:
                self.done.emit(self.token)

    def _read_details(self, todo: List[Tuple[str, int, float]]) -> None:
        total = len(todo)
        self.progress.emit(self.token, 0, total)
        workers = max(2, min(8, os.cpu_count() or 4))
        step = 64
        with ThreadPoolExecutor(max_workers=workers) as pool:
            for i in range(0, total, step):
                if self._stop:
                    return
                metas = list(pool.map(self._details, todo[i:i + step]))
                self.batch.emit(self.token, metas)
                self.progress.emit(self.token, min(i + step, total), total)


class ScanMixin:
    """Opening folders and scanning them on the Photos screen."""

    # ================================================================ folders
    def _rebuild_recent(self) -> None:
        self.recent_menu.clear()
        recent = offline.recent_folders(self.settings.get("recent", []),
                                        self.catalog.has_photos_under)
        if not recent:
            a = self.recent_menu.addAction("(nothing yet)")
            a.setEnabled(False)
        for p, is_reachable in recent:
            label = p if is_reachable else f"{p}   (drive not plugged in - saved previews)"
            add_menu_item(self.recent_menu, label, lambda *_, p=p: self.open_folder(p))

    def choose_folder(self) -> None:
        start = self.root or str(pictures_dir())
        folder = QFileDialog.getExistingDirectory(self, "Choose a photo folder", start)
        if folder:
            self.open_folder(folder)

    def _subfolders_toggled(self, on: bool) -> None:
        self.settings.set("recursive", bool(on))
        if self.root:
            self.rescan()

    def rescan(self) -> None:
        if self.root:
            self.open_folder(self.root)

    def open_folder(self, folder: str) -> None:
        """Show the photos in a folder: at once from what's saved, then up to date."""
        folder = os.path.normpath(folder)
        is_reachable = os.path.isdir(folder)
        if not is_reachable and not self.catalog.has_photos_under(folder):
            QMessageBox.warning(self, "Photos", f"That folder can't be found:\n{folder}")
            return
        self._stop_scan()
        self.close_results(refresh=False)
        self.root = folder
        self.items = {}
        self.folder_label.setText(folder)
        self.settings.set("last_root", folder)
        recent = [folder] + [p for p in self.settings.get("recent", []) if p != folder]
        self.settings.set("recent", recent[:8])
        self._rebuild_recent()
        self.centre.setCurrentWidget(self.grid)
        if not is_reachable:
            self._open_offline(folder)
            return
        if self.is_offline:
            self._set_offline(False)
        self._start_scan(folder)

    def _start_scan(self, folder: str) -> None:
        self._scan_prefix = folder if folder.endswith(os.sep) else folder + os.sep
        cached = self.catalog.load_under(self._scan_prefix, include_missing=True)
        self._cached = cached
        known = {p: (m.size, m.mtime) for p, m in cached.items()}
        self.progress.setRange(0, 0)
        self.progress.setVisible(True)
        self.ctx.set_status(f"Scanning {folder}…")
        self._scan_token += 1
        self._unreadable: List[str] = []
        self.scan = ScanThread(self._scan_token, folder, known, self.subfolders.isChecked(),
                               self.catalog.db_path, self)
        self.scan.listed.connect(self._scan_listed)
        self.scan.batch.connect(self._scan_batch)
        self.scan.progress.connect(self._scan_progress)
        self.scan.done.connect(self._scan_finished)
        self.scan.start()

    def _stop_scan(self) -> None:
        self.stop_face_scan()                   # it reads the same drive; resumes after
        self.stop_previews()
        if self.scan is not None:
            self.scan.stop()
            self.scan.wait(8000)
            self.scan = None

    # ================================================================ what the scan found
    def _scan_listed(self, token: int, files: Dict[str, Stamp], unreadable: List[str],
                     moved: List[moves.Move]) -> None:
        if token != self._scan_token:
            return
        if not offline.is_reachable(self.root):
            self._drive_gone()  # unplugged while listing: an empty list doesn't mean deleted
            return
        try:
            if moved:
                self._carry_over(moved)
            self._unreadable = unreadable
            if unreadable:
                log.warning("Couldn't read %d folders under %s (kept as they were): %s",
                            len(unreadable), self.root, unreadable[:5])
            self._note_missing(files, unreadable)
        except Exception:
            log.exception("Keeping track of moved and missing photos failed")
        cached = self._cached
        self.items = {p: m for p, m in cached.items()
                      if (p in files and (m.size, m.mtime) == files[p])
                      or (p not in files and unreadable and moves.is_under(p, unreadable))}
        self._library_changed(keep_view=True)
        self._update_drive_bar()                # photos waiting to be collected? say so now

    def _carry_over(self, moved: List[moves.Move]) -> None:
        """Photos that moved keep their mark, photo-book places and people."""
        self.catalog.move_paths(moved)
        self.faces_moved(moved)
        self._cached = self.catalog.load_under(self._scan_prefix, include_missing=True)
        if self.book:
            self.book_sources = self.catalog.collection_sources(self.book)
            self.delegate.in_book = self.book_sources
        log.info("Recognised %d photos that moved, e.g. %s -> %s", len(moved), *moved[0])
        self.ctx.set_status(f"Recognised {len(moved):,} photos that had moved (a new drive letter "
                            "or a renamed folder). Their marks, photo books and people came too.")

    def _note_missing(self, files: Dict[str, Stamp], unreadable: List[str]) -> None:
        """Mark photos the scan didn't find as missing (not forgotten), and found ones as back."""
        were_missing = self.catalog.missing_under(self._scan_prefix)
        back = [p for p in were_missing if p in files]
        if back:
            self.catalog.set_missing(back, False)
        if not self.subfolders.isChecked():
            return                              # only part of the folder was listed
        gone = [p for p in self._cached if p not in files and p not in were_missing
                and not (unreadable and moves.is_under(p, unreadable))]
        if gone:
            self.catalog.set_missing(gone)

    def _scan_batch(self, token: int, metas: List[PhotoMeta]) -> None:
        if token != self._scan_token:
            return
        for m in metas:
            old = self._cached.get(m.path)
            if old is not None:
                m.flag = old.flag               # file was edited: keep the user's mark
            self.items[m.path] = m
        self.catalog.upsert_many(metas)
        if not self._bg_timer.isActive():
            self._bg_timer.start()                  # at most about once a second

    def _scan_progress(self, token: int, done: int, total: int) -> None:
        if token != self._scan_token:
            return
        self._scan_total = total
        if total:
            self.progress.setRange(0, total)
            self.progress.setValue(done)
            self.ctx.set_status(f"Reading photo details… {done:,} of {total:,}")

    def _scan_finished(self, token: int) -> None:
        if token != self._scan_token:
            return
        self.progress.setVisible(False)
        self._bg_timer.stop()
        self._library_changed(keep_view=True)
        n = len(self.items)
        reused = self.scan.reused if self.scan is not None else 0
        extra = f" ({reused:,} recognised from photos already scanned elsewhere)" if reused else ""
        message = f"{n:,} photos and videos in {self.root}{extra}"
        if self._unreadable:
            message += (". Some folders couldn't be read just now (is the drive still waking "
                        "up?) - their photos are kept as they were. Rescan in a minute.")
        self.ctx.set_status(message)
        self.start_previews()                   # saved previews, for browsing without the drive
        self._update_drive_bar()
        self.resume_face_scan()

    def _library_changed(self, keep_view: bool = False) -> None:
        cams: Dict[str, int] = {}
        for m in self.items.values():
            cams[m.camera] = cams.get(m.camera, 0) + 1
        self.filter.set_cameras(cams)
        self._update_dates()
        self._refresh(keep_view=keep_view)

    def _update_dates(self) -> None:
        """Fill the Year list and the date boxes' range from the photos read so far."""
        years: Dict[int, int] = {}
        first = last = None
        for m in self.items.values():
            if m.taken:                             # every dated photo, so "all" really is all
                d = m.taken.date()
                years[d.year] = years.get(d.year, 0) + 1
                first = d if first is None or d < first else first
                last = d if last is None or d > last else last
        self.filter.set_years(years)
        self.filter.set_date_span(first, last)
