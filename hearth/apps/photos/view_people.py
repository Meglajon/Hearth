"""People on the Photos screen: the People button and window, looking through the photos
for faces in the background, and the People filter.

A mixin for PhotosWidget (view.py), which owns the widgets used here. The rules live in
faces.py, people.py and face_store.py. Those need numpy and OpenCV, which a copy updated
without running the installer again won't have yet, so they are imported only when
needed and Photos works without them (the People button then says what to do).
"""
from __future__ import annotations

import logging
from typing import TYPE_CHECKING, Callable, Dict, List, Optional, Set, Tuple

from PySide6.QtCore import QTimer
from PySide6.QtGui import QImage
from PySide6.QtWidgets import QMessageBox, QPushButton

from .faces import NEEDS_INSTALL
from .meta import PhotoMeta
from .photo_people_box import FaceRow, PhotoPeopleBox
from .people_names import SORT_MOST

if TYPE_CHECKING:
    from .face_store import FaceStore
    from .people_scan import FaceScanThread, MatchThread
    from .people_window import PeopleWindow

log = logging.getLogger("hearth.photos")

MATCH_DELAY_MS = 800        # wait for a burst of naming to finish before re-matching
FACES_ON_KEY = "faces_on"   # setting: keep looking for people whenever a folder is opened
PEOPLE_SORT_KEY = "people_sort"     # setting: the order of the People filter list


class PeopleMixin:
    """People behaviour of the Photos screen."""

    # ================================================================ setting up
    def _init_people(self) -> None:
        """Open the face store and the timers; call before the UI is built."""
        self.face_db_path = self.ctx.data_dir / "faces.sqlite"
        self.face_store: Optional[FaceStore] = None
        self.people_problem = ""                # why People can't work here, for the user
        try:
            from . import face_store
            self.face_store = face_store.FaceStore(self.face_db_path)
        except ImportError:
            log.warning("People is unavailable until the installer is run again", exc_info=True)
            self.people_problem = NEEDS_INSTALL
        except Exception:
            log.exception("Opening the saved faces failed")
            self.people_problem = ("The saved faces couldn't be opened. "
                                   "The details are in hearth.log.")
        self.people_window: Optional[PeopleWindow] = None
        self.face_scan: Optional[FaceScanThread] = None
        self.face_match: Optional[MatchThread] = None
        self._face_token = 0
        self._face_done_before = 0      # photos already looked at when this run started
        self._face_photo_count = 0      # photos in the folder, looked at or not
        self._people_cache: Optional[Tuple[Tuple[frozenset, bool], Set[str]]] = None
        self._people_names: Dict[int, str] = {}     # person id -> name, kept up to date
        self._match_timer = QTimer(self)
        self._match_timer.setSingleShot(True)
        self._match_timer.setInterval(MATCH_DELAY_MS)
        self._match_timer.timeout.connect(self._rematch)
        self._init_names_save()

    def _build_people_button(self) -> QPushButton:
        self.people_btn = QPushButton("People")
        self.people_btn.setToolTip("Find the people in your photos and say who they are,\n"
                                   "so you can filter by person. Everything stays on this computer.")
        self.people_btn.clicked.connect(lambda *_: self.open_people())
        return self.people_btn

    def _wire_people(self) -> None:
        self.thumbs.ready.connect(self._people_photo_ready)
        self.filter.people.set_sort_order(self.settings.get(PEOPLE_SORT_KEY, SORT_MOST))
        self.filter.people.sort_changed.connect(lambda order: self.settings.set(PEOPLE_SORT_KEY, order))
        if self.face_store is not None:
            self._update_people_filter()

    # ================================================================ the window
    def open_people(self) -> None:
        """Show the People window (it stays open beside the photos)."""
        if self.face_store is None:
            QMessageBox.information(self, "People", self.people_problem)
            return
        try:
            if self.people_window is None:
                from .people_window import PeopleWindow
                window = PeopleWindow(self.face_store, self._people_preview, self,
                                      settings=self.settings)
                window.names_changed.connect(self._names_changed)
                window.scan_wanted.connect(self._scan_wanted)
                window.forget_wanted.connect(self.forget_faces)
                window.save_names_wanted.connect(self.save_names_into_photos)
                window.show_in_library.connect(self.show_photo_in_library)
                self.people_window = window
            self._report_face_scan()
            self.people_window.show()
            self.people_window.raise_()
            self.people_window.activateWindow()
        except Exception:
            log.exception("Opening the People window failed")
            QMessageBox.warning(self, "People", "The People window couldn't open. "
                                "The details are in hearth.log.")

    def _people_preview(self, path: str) -> Optional[QImage]:
        meta = self.items.get(path) or self.catalog.get(path)
        return self.thumbs.get(meta) if meta is not None else None

    def _people_photo_ready(self, path: str) -> None:
        if self.people_window is not None and self.people_window.isVisible():
            self.people_window.photo_ready(path)

    def show_photo_in_library(self, path: str) -> None:
        """Clear the filters so the photo is shown, then select it."""
        if path not in self.items:
            QMessageBox.information(self, "People", "That photo isn't in the folder open in "
                                    "Photos. Open its folder to see it there.")
            return
        self.filter.clear()
        self._refresh()
        row = next((i for i, m in enumerate(self.model.items) if m.path == path), -1)
        if row >= 0:
            self.grid.setCurrentIndex(self.model.index(row))
            self.grid.scrollTo(self.model.index(row))
        self.window().raise_()
        self.window().activateWindow()

    # ================================================================ looking for faces
    def _scan_wanted(self, is_wanted: bool) -> None:
        if is_wanted:
            self.start_face_scan()
        else:
            self.settings.set(FACES_ON_KEY, False)
            self.stop_face_scan()
            self._report_face_scan()

    def start_face_scan(self, quietly: bool = False) -> None:
        """Look for faces in the open folder's photos that haven't been looked at yet.
        quietly: started by itself after a folder loaded, so don't pop up messages."""
        try:
            if self.face_scan is not None or self.face_store is None:
                return
            from . import faces
            from .people_scan import FaceScanThread
            reason = faces.missing_reason()
            if reason:
                if not quietly:
                    QMessageBox.warning(self, "People", reason)
                return
            if not quietly and self._needs_drive("look for people"):
                return
            if self.is_offline or not self.root:
                return
            self.settings.set(FACES_ON_KEY, True)
            todo, photo_count = self._face_todo()
            if not todo:
                self._report_face_scan("Every photo here has been looked at.")
                return
            # progress counts the whole folder, so after a pause, an unplugged drive or a
            # restart it carries on from where it was rather than starting again at 0%
            self._face_done_before, self._face_photo_count = photo_count - len(todo), photo_count
            self._face_token += 1
            scan = FaceScanThread(self._face_token, self.face_db_path, todo, self)
            scan.progress.connect(self._face_progress)
            scan.regrouped.connect(self._faces_regrouped)
            scan.failed.connect(self._face_scan_failed)
            scan.done.connect(self._face_scan_done)
            self.face_scan = scan
            scan.start()
            self._report_face_scan(self._face_scan_words(0), self._face_done_before, photo_count)
        except Exception:
            log.exception("Starting to look for faces failed")
            if not quietly:
                QMessageBox.warning(self, "People", "Couldn't start looking for people. "
                                    "The details are in hearth.log.")

    def _face_todo(self) -> Tuple[List[Tuple[str, int, float]], int]:
        """The photos still to look at as (path, size, modified), and how many photos
        there are in all."""
        photos = {m.path: (m.size, m.mtime) for m in self.items.values() if m.kind == "image"}
        todo = [(path, *photos[path]) for path in sorted(self.face_store.needs_scan(photos))]
        return todo, len(photos)

    def _face_scan_words(self, done: int) -> str:
        """What to say while looking for people, `done` photos into this run."""
        so_far = self._face_done_before + done
        text = f"Looking for people… {so_far:,} of {self._face_photo_count:,} photos"
        if self._face_done_before:
            text += " (carrying on from where it stopped)"
        return text

    def stop_face_scan(self) -> None:
        """Stop looking for faces (what's been found so far is kept)."""
        self._face_token += 1                   # anything it still sends is now stale
        if self.face_scan is not None:
            self.face_scan.stop()
            self.face_scan.wait(15000)
            self.face_scan = None
            self._report_face_scan()

    def resume_face_scan(self) -> None:
        """After a folder has loaded: carry on looking for people if that was switched on."""
        if self.settings.get(FACES_ON_KEY, False):
            self.start_face_scan(quietly=True)

    def _face_progress(self, token: int, done: int, total: int) -> None:
        if token == self._face_token:
            self._report_face_scan(self._face_scan_words(done), self._face_done_before + done,
                                   self._face_photo_count)

    def _faces_regrouped(self, token: int) -> None:
        if token == self._face_token:
            self._people_changed()

    def _face_scan_failed(self, token: int, message: str) -> None:
        if token == self._face_token:
            self.settings.set(FACES_ON_KEY, False)
            QMessageBox.warning(self, "People", message)

    def _face_scan_done(self, token: int) -> None:
        if token != self._face_token:
            return
        self.face_scan = None
        self._report_face_scan()
        self._people_changed()

    def _report_face_scan(self, text: str = "", done: int = 0, total: int = 0) -> None:
        is_scanning = self.face_scan is not None
        if not text and not is_scanning and self.face_store is not None:
            photos, found = self.face_store.scanned_count()
            text = (f"Looked at {photos:,} photos · {found:,} faces found" if photos
                    else "Hearth hasn't looked for faces yet.")
        if self.people_window is not None:
            self.people_window.set_scan_state(is_scanning, text, done, total)
        if is_scanning:
            self.people_btn.setText(f"People ({done * 100 // total}%)" if total else "People…")
        else:
            self.people_btn.setText("People")

    # ================================================================ names changing
    def _names_changed(self) -> None:
        self._people_cache = None
        self._update_people_filter()
        self._schedule_refresh()
        self._match_timer.start()               # re-match once the naming pauses

    def _rematch(self) -> None:
        if self.face_match is not None and self.face_match.isRunning():
            self._match_timer.start()           # still busy: try again shortly
            return
        from .people_scan import MatchThread
        match = MatchThread(0, self.face_db_path, regroup=False, parent=self)
        match.done.connect(lambda *_: self._people_changed())
        self.face_match = match
        match.start()

    def _people_changed(self) -> None:
        """Suggestions or piles changed in the background: show the new state."""
        self._people_cache = None
        if self.people_window is not None and self.people_window.isVisible():
            self.people_window.refresh()
        self._update_people_filter()
        if self.filter.people.chosen()[0]:
            self._schedule_refresh()
        self._update_info()

    def _update_people_filter(self) -> None:
        if self.face_store is None:
            return
        try:
            everyone = self.face_store.people()
            self._people_names = {p.id: p.name for p in everyone}
            self.filter.people.set_people(everyone)
        except Exception:
            log.exception("Listing people for the filter failed")

    def forget_faces(self) -> None:
        """Delete every face and name (the user asked, in the People window)."""
        if self.face_store is None:
            return
        try:
            self.settings.set(FACES_ON_KEY, False)
            self.stop_face_scan()
            if self.face_match is not None:
                self.face_match.wait(15000)
            self.face_store.forget_everything()
        except Exception:
            log.exception("Deleting face data failed")
            QMessageBox.warning(self, "People", "The face data couldn't be deleted. "
                                "The details are in hearth.log.")
        self._people_changed()
        self._report_face_scan()
        self._schedule_refresh()

    # ================================================================ used by the screen
    def people_paths(self) -> Optional[Set[str]]:
        """The photos showing the people ticked in the filter, or None when nobody is."""
        ids, together = self.filter.people.chosen()
        if not ids or self.face_store is None:
            return None
        key = (frozenset(ids), together)
        if self._people_cache is None or self._people_cache[0] != key:
            try:
                self._people_cache = (key, self.face_store.paths_with(set(ids), together))
            except Exception:
                log.exception("Finding photos of people failed")
                return None
        return self._people_cache[1]

    def people_line(self, path: str) -> str:
        """"Mum, Dad" for the details panel, or "" when nobody named is in the photo."""
        if self.face_store is None:
            return ""
        try:
            return ", ".join(self.face_store.names_in(path))
        except Exception:
            log.exception("Reading who is in a photo failed")
            return ""

    # ================================================================ people in one photo
    def _build_photo_people(self) -> PhotoPeopleBox:
        """The details panel's "People in this photo" box."""
        box = PhotoPeopleBox()
        box.name_face.connect(lambda face, name: self._change_people(
            lambda: self.face_store.name_faces([face], name)))
        box.confirm_face.connect(lambda face: self._change_people(
            lambda: self.face_store.confirm([face])))
        box.not_face.connect(lambda face: self._change_people(
            lambda: self.face_store.not_this_person([face])))
        box.tag_photos.connect(self._tag_chosen_photos)
        box.untag_photo.connect(self._untag_current_photo)
        box.setVisible(False)
        self.photo_people = box
        return box

    def _update_photo_people(self, current: Optional[PhotoMeta], selected: List[PhotoMeta]) -> None:
        """Show who is in the photo being looked at (photos only, not videos)."""
        box = self.photo_people
        if self.face_store is None or current is None or current.kind != "image":
            box.setVisible(False)
            return
        try:
            from .face_store import IGNORED, NAMED, SUGGESTED
            names = self._people_names
            rows = [FaceRow(f.id, f.crop, names.get(f.person, "") if f.status in NAMED else "",
                            f.status == SUGGESTED)
                    for f in self.face_store.faces_in(current.path) if f.status != IGNORED]
            images = sum(1 for m in selected if m.kind == "image")
            box.show_people(rows, self.face_store.tagged_in(current.path),
                            sorted(names.values(), key=str.casefold), max(1, images),
                            self.face_store.has_looked_at(current.path))
            box.setVisible(True)
        except Exception:
            log.exception("Showing who is in a photo failed")
            box.setVisible(False)

    def _tag_chosen_photos(self, name: str) -> None:
        """Add someone to the selected photos (or the one being looked at)."""
        paths = [m.path for m in self._selected() if m.kind == "image"]
        current = self._current()
        if not paths and current is not None:
            paths = [current.path]
        if paths:
            self._change_people(lambda: self.face_store.tag_photos(paths, name))
            self.ctx.set_status(f"Added {name} to {len(paths):,} photo{'s' if len(paths) != 1 else ''}.")

    def _untag_current_photo(self, person: int) -> None:
        current = self._current()
        if current is not None:
            self._change_people(lambda: self.face_store.untag_photo(current.path, person))

    def _change_people(self, change: Callable[[], object]) -> None:
        """Save a change made in the details panel, then show it everywhere."""
        try:
            change()
        except Exception:
            log.exception("Saving who is in a photo failed")
            QMessageBox.warning(self, "People", "That couldn't be saved. The details are in "
                                "hearth.log.")
            return
        self._names_changed()
        if self.people_window is not None and self.people_window.isVisible():
            self.people_window.refresh()
        self._update_info()

    def faces_gone(self, paths: List[str]) -> None:
        """Photos were deleted through Hearth: forget their faces."""
        if self.face_store is None:
            return
        try:
            self.face_store.forget_paths(paths)
        except Exception:
            log.exception("Forgetting the faces of deleted photos failed")
        self._people_cache = None

    def faces_moved(self, moved: List[Tuple[str, str]]) -> None:
        """Photos moved (renamed in Hearth, a new drive letter, a renamed folder): their
        people go with them. `moved` is a list of (old path, new path)."""
        if self.face_store is None:
            return
        try:
            self.face_store.move_paths(moved)
        except Exception:
            log.exception("Moving the faces of moved photos failed")
        self._people_cache = None

    def shutdown_people(self) -> None:
        """Stop the background work and close the face store (Hearth is closing)."""
        self._match_timer.stop()
        self.stop_face_scan()
        self.stop_saving_names(wait=True)
        if self.face_match is not None:
            self.face_match.wait(15000)
        if self.people_window is not None:
            self.people_window.close()
        if self.face_store is not None:
            self.face_store.close()
