"""Saving the names of the people in each photo into the photo files, from the People
window's "Save names into the photos…" button.

A mixin for PhotosWidget (view.py). The file work is in people_metadata.py and runs
on a worker thread; this module asks first, shows progress and records the results.
"""
from __future__ import annotations

import logging
from typing import TYPE_CHECKING, Dict, List, Optional

from PySide6.QtCore import QThread, Signal
from PySide6.QtWidgets import QMessageBox

from . import imaging
from .people_metadata import (SKIPPED, UNCHANGED, WRITTEN, JobOutcome, NamesJob, describe_run,
                              make_jobs, run_job)

if TYPE_CHECKING:
    from PySide6.QtWidgets import QWidget

log = logging.getLogger("hearth.photos")

RECORD_EVERY = 50        # results noted down together, so thousands of photos don't mean thousands of saves
SAVE, TAKE_OUT = "save", "take out"


class NamesSaveThread(QThread):
    """Saves the names into each photo in turn. Never touches widgets."""

    progress = Signal(int, int, int)     # token, photos done, photos to do
    saved = Signal(int, object)          # token, a JobOutcome
    done = Signal(int)                   # token

    def __init__(self, token: int, jobs: List[NamesJob], parent=None):
        super().__init__(parent)
        self.token, self.jobs = token, jobs
        self._stop = False

    def stop(self) -> None:
        self._stop = True

    def run(self) -> None:
        try:
            for done, job in enumerate(self.jobs, 1):
                if self._stop:
                    break
                self.saved.emit(self.token, run_job(job))
                self.progress.emit(self.token, done, len(self.jobs))
        except Exception:
            log.exception("Saving names into the photos failed")
        finally:
            self.done.emit(self.token)


class NamesSaveMixin:
    """The "Save names into the photos…" button's behaviour."""

    def _init_names_save(self) -> None:
        self.names_save: Optional[NamesSaveThread] = None
        self._names_token = 0
        self._names_outcomes: List[JobOutcome] = []
        self._names_unrecorded: List[JobOutcome] = []
        self._names_taking_out = False
        self._names_stopped = False

    # ================================================================ starting
    def save_names_into_photos(self) -> None:
        """The button: ask what to do, then start (or stop a run that's going)."""
        if self.face_store is None:
            return
        if self.names_save is not None:
            self.stop_saving_names()
            return
        try:
            choice = self._ask_save_names()
            if choice is not None:
                self.start_saving_names(is_taking_out=choice == TAKE_OUT)
        except Exception:
            log.exception("Starting to save names into the photos failed")
            QMessageBox.warning(self._names_parent(), "Save names",
                                "Saving the names couldn't start. The details are in hearth.log.")

    def _ask_save_names(self) -> Optional[str]:
        to_save = len(self.face_store.marks_to_save())
        saved_before = len(self.face_store.names_saved())
        box = QMessageBox(self._names_parent())
        box.setWindowTitle("Save names into the photos")
        box.setIcon(QMessageBox.Icon.Question)
        box.setText(f"Save the names of the people in {to_save:,} photos into the photos themselves?")
        box.setInformativeText(
            "Then Windows and other photo programs can see who's in them too (in Windows, "
            "the names show as Tags).\n\n"
            "JPEGs keep the names inside them; the picture itself isn't changed. Other files "
            "get a small .xmp file beside them.\n\n"
            "Each photo is checked after saving, and only used if it reads back correctly. "
            "Hearth's guesses you haven't checked aren't saved. Press this again after "
            "naming more people to add them; names you change are put right.\n\n"
            "The drive with the photos needs to be plugged in.")
        save = box.addButton("Save names", QMessageBox.ButtonRole.AcceptRole)
        take_out = None
        if saved_before:
            take_out = box.addButton(f"Take them out of {saved_before:,} photos…",
                                     QMessageBox.ButtonRole.DestructiveRole)
            take_out.setToolTip("Remove the names Hearth saved into the photos. Keywords and "
                                "face tags from other programs stay.")
        box.addButton(QMessageBox.StandardButton.Cancel)
        save.setEnabled(to_save > 0 or saved_before > 0)
        box.exec()
        if box.clickedButton() is save:
            return SAVE
        if take_out is not None and box.clickedButton() is take_out:
            sure = QMessageBox.question(
                self._names_parent(), "Take the names out",
                f"Take the names Hearth saved out of {saved_before:,} photos?\n\n"
                "The names stay in Hearth, so you can save them again later.")
            return TAKE_OUT if sure == QMessageBox.StandardButton.Yes else None
        return None

    def start_saving_names(self, is_taking_out: bool = False) -> None:
        """Save everyone's names into their photos (or take them out) in the background."""
        marks = {} if is_taking_out else self.face_store.marks_to_save()
        jobs = make_jobs(marks, self.face_store.names_saved())
        self._names_token += 1
        self._names_outcomes, self._names_unrecorded = [], []
        self._names_taking_out, self._names_stopped = is_taking_out, False
        thread = NamesSaveThread(self._names_token, jobs, self)
        thread.saved.connect(self._name_saved)
        thread.progress.connect(self._names_progress)
        thread.done.connect(self._names_done)
        self.names_save = thread
        self._show_save_state(True, "Saving names…" if not is_taking_out else "Taking names out…")
        thread.start()

    def stop_saving_names(self, wait: bool = False) -> None:
        """Stop after the photo being saved (Hearth never stops half way through a file)."""
        if self.names_save is None:
            return
        self._names_stopped = True
        self.names_save.stop()
        if wait:
            self.names_save.wait(30000)

    # ================================================================ results
    def _name_saved(self, token: int, outcome: JobOutcome) -> None:
        if token != self._names_token:
            return
        self._names_outcomes.append(outcome)
        if outcome.result.status != SKIPPED:
            self._names_unrecorded.append(outcome)
        else:
            log.warning("Names not saved into %s: %s", outcome.job.path, outcome.result.message)
        if len(self._names_unrecorded) >= RECORD_EVERY:
            self._record_names_saved()

    def _record_names_saved(self) -> None:
        """Note down the photos done so far: in the face store, and their new sizes in
        the catalog and thumbnail cache (the picture is the same, so is the thumbnail)."""
        done, self._names_unrecorded = self._names_unrecorded, []
        if not done:
            return
        try:
            self.face_store.note_names_saved(
                [(o.job.path, o.job.signature, o.before, (o.result.size, o.result.mtime))
                 for o in done])
            changed = [o for o in done if o.result.status == WRITTEN and o.result.size != o.before[0]]
            self._note_new_sizes(changed)
        except Exception:
            log.exception("Noting the photos names were saved into failed")

    def _note_new_sizes(self, changed: List[JobOutcome]) -> None:
        metas = []
        for outcome in changed:
            imaging.carry_thumb(self.thumbs.cache_dir, outcome.job.path, outcome.before[0],
                                outcome.result.size)
            meta = self.items.get(outcome.job.path) or self.catalog.get(outcome.job.path)
            if meta is not None and meta.size == outcome.before[0]:
                meta.size, meta.mtime = outcome.result.size, outcome.result.mtime
                metas.append(meta)
        if metas:
            self.catalog.upsert_many(metas)

    def _names_progress(self, token: int, done: int, total: int) -> None:
        if token == self._names_token:
            doing = "Taking names out" if self._names_taking_out else "Saving names"
            self._show_save_state(True, f"{doing}… {done:,} of {total:,} photos")

    def _names_done(self, token: int) -> None:
        if token != self._names_token or self.names_save is None:
            return
        self._record_names_saved()
        self.names_save = None
        summary = describe_run(self._names_outcomes, self._names_taking_out, self._names_stopped)
        self._show_save_state(False, summary.splitlines()[0])
        log.info("Saving names into the photos: %s", summary.replace("\n", " "))
        self._tell_names_summary(summary)

    def _tell_names_summary(self, summary: str) -> None:
        QMessageBox.information(self._names_parent(), "Save names", summary)

    def _show_save_state(self, is_saving: bool, text: str) -> None:
        if self.people_window is not None:
            self.people_window.set_save_state(is_saving, text)

    def _names_parent(self) -> QWidget:
        window = self.people_window
        return window if window is not None and window.isVisible() else self

    @property
    def names_outcome_counts(self) -> Dict[str, int]:
        """How many photos of the last run were written, already up to date or left alone."""
        counts = {WRITTEN: 0, UNCHANGED: 0, SKIPPED: 0}
        for outcome in self._names_outcomes:
            counts[outcome.result.status] += 1
        return counts
