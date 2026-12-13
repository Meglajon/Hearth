"""Photo books for the Photos screen: choosing a book, copying photos into it, and
collecting photos that were added while their drive was unplugged.

A mixin for PhotosWidget (view.py), which owns the widgets used here.
"""
from __future__ import annotations

import logging
import os
from itertools import islice
from typing import List, Optional, Tuple

from PySide6.QtCore import Qt, QUrl
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import QFileDialog, QInputDialog, QMessageBox

from ...core.paths import pictures_dir
from ...core.progress import run_chunked
from . import moves, offline, ops
from .meta import PhotoMeta

log = logging.getLogger("hearth.photos")

KNOWN_COPIES_TO_CHECK = 3   # copies that must be in a folder before it's taken to be the book's


class BooksMixin:
    """Photo-book behaviour of the Photos screen."""

    # ================================================================ choosing a book
    def _load_books(self) -> None:
        self._relink_books()
        # a book on a drive that's unplugged stays on the list, and so does one whose
        # folder has gone while photos still wait for it (so they aren't forgotten); one
        # whose folder was deleted with nothing waiting is dropped
        waiting = self.catalog.collection_waiting()
        books = [b for b in self.settings.get("books", [])
                 if not offline.is_folder_gone(b) or waiting.get(b)]
        self.settings.set("books", books)
        self.book_combo.clear()
        for b in books:
            self.book_combo.addItem(_book_label(b), b)
            self.book_combo.setItemData(self.book_combo.count() - 1, b, Qt.ItemDataRole.ToolTipRole)
        if not books:
            self.book_combo.addItem("(none yet - click New)", "")
        current = self.settings.get("book", "")
        idx = self.book_combo.findData(current) if current in books else (0 if books else -1)
        if idx >= 0:
            self.book_combo.setCurrentIndex(idx)
        self._set_book(self.book_combo.currentData() or "")

    def _relink_books(self) -> None:
        """Photo books whose folder isn't where it was but is on another drive letter
        (the drive came back as E: instead of F:) are pointed at where they are now."""
        try:
            letters = None
            for book in list(self.settings.get("books", [])):
                if os.path.isdir(book):
                    continue
                letters = letters if letters is not None else moves.drive_letters_in_use()
                known = list(islice((d for d in self.catalog.collection_dests(book) if d),
                                    KNOWN_COPIES_TO_CHECK))
                found = moves.find_moved_folder(book, known, letters=letters)
                if found:
                    self._move_book(book, found)
        except Exception:
            log.exception("Looking for moved photo-book folders failed")

    def _move_book(self, old: str, new: str) -> None:
        """A photo book's folder is now somewhere else: its photos, copied and waiting,
        and the settings that name it follow."""
        log.info("Photo book %s is now at %s", old, new)
        self.catalog.rename_collection(old, new)
        books = [new if b == old else b for b in self.settings.get("books", [])]
        self.settings.set("books", list(dict.fromkeys(books)))
        if self.settings.get("book", "") == old:
            self.settings.set("book", new)
        if self.book == old:
            self.book = new

    def _book_chosen(self, index: int) -> None:
        self._set_book(self.book_combo.itemData(index) or "")
        if self.filter.uses_book():
            self._refresh()

    def _set_book(self, folder: str) -> None:
        self.book = folder
        self.settings.set("book", folder)
        self._forget_deleted_copies(folder)
        self.book_sources = self.catalog.collection_sources(folder) if folder else set()
        self.delegate.in_book = self.book_sources
        self.grid.viewport().update()
        self.book_btn.setToolTip(f"Copies go to: {folder}" if folder else "Create a photo book first")

    def _forget_deleted_copies(self, folder: str) -> None:
        """Copies deleted from a book's folder in Explorer leave the book, so pressing C
        copies those photos again."""
        if folder and os.path.isdir(folder):
            existing = {os.path.join(folder, n) for n in os.listdir(folder)}
            self.catalog.collection_remove_missing(folder, existing)

    def _add_book(self, folder: str) -> None:
        books = [b for b in self.settings.get("books", []) if b != folder]
        self.settings.set("books", [folder] + books)
        self.settings.set("book", folder)
        self._load_books()

    def new_book(self) -> bool:
        name, ok = QInputDialog.getText(self, "New photo book", "Name for the photo book "
                                        "(a folder with this name is created):")
        name = (name or "").strip().strip(". ")
        if not ok or not name:
            return False
        for ch in '\\/:*?"<>|':
            name = name.replace(ch, "-")
        base = self.settings.get("books_base", "")
        if not base or not os.path.isdir(base):
            suggested = os.path.join(str(pictures_dir()), "Photo Books")
            try:
                os.makedirs(suggested, exist_ok=True)
            except OSError:
                suggested = str(pictures_dir())
            base = QFileDialog.getExistingDirectory(
                self, "Where should photo-book folders be kept? (asked once)", suggested)
            if not base:
                return False
            base = os.path.normpath(base)
            self.settings.set("books_base", base)
        folder = os.path.join(base, name)
        try:
            os.makedirs(folder, exist_ok=True)
        except OSError as e:
            QMessageBox.warning(self, "Photos", f"Couldn't create the folder:\n{e}")
            return False
        self._add_book(folder)
        self.ctx.set_status(f"Photo book '{name}' ready: {folder}")
        return True

    def use_existing_book(self) -> None:
        folder = QFileDialog.getExistingDirectory(self, "Choose the photo book's folder",
                                                  self.book or str(pictures_dir()))
        if folder:
            self._add_book(os.path.normpath(folder))

    def find_book_folder(self, chosen: str = "") -> bool:
        """For a photo book whose folder was moved or renamed: ask where it is now and
        point the book there, with its photos. Returns True when it was moved."""
        if not self.book:
            return False
        if os.path.isdir(self.book) and not chosen:
            QMessageBox.information(self, "Photos", "This photo book's folder is where Hearth "
                                    f"expects it:\n{self.book}")
            return False
        try:
            folder = chosen or QFileDialog.getExistingDirectory(
                self, f"Where is the photo book '{os.path.basename(self.book)}' now?",
                str(pictures_dir()))
            if not folder:
                return False
            folder = os.path.normpath(folder)
            if folder != self.book:
                self._move_book(self.book, folder)
                self._add_book(folder)
            self._update_drive_bar()
            self._update_info()
            self.ctx.set_status(f"Photo book '{os.path.basename(folder)}' is now at {folder}.")
            return True
        except Exception:
            log.exception("Moving the photo book %s failed", self.book)
            QMessageBox.warning(self, "Photos", "Couldn't move the photo book to that folder. "
                                "The details are in hearth.log.")
            return False

    def open_book_folder(self) -> None:
        if self.book and os.path.isdir(self.book):
            QDesktopServices.openUrl(QUrl.fromLocalFile(self.book))
        elif self.book:
            QMessageBox.information(self, "Photos", offline.drive_needed_message(
                "open this photo book's folder", self.book))

    # ================================================================ copying
    def copy_to_book(self, metas: Optional[List[PhotoMeta]] = None) -> int:
        """Copy photos into the current photo book. While their drive is unplugged they
        are added to the book now and copied later by Collect. Returns how many."""
        metas = self._selected() if metas is None else metas
        if not metas:
            self.ctx.set_status("Select one or more photos first.")
            return 0
        if not self.book and not self.new_book():
            return 0
        if not self.is_offline and offline.is_folder_gone(self.book):
            QMessageBox.warning(self, "Photos", offline.book_gone_message(self.book))
            return 0
        is_waiting = self.is_offline or not os.path.isdir(self.book)
        if not is_waiting:
            self._forget_deleted_copies(self.book)
        # a photo waiting for its drive counts as done only while the drive is away; once
        # it's back, pressing C again copies it now rather than saying "already in it"
        done = self.book_sources if is_waiting else self.catalog.collection_copied(self.book)
        todo = [m for m in metas if m.path not in done]
        skipped = len(metas) - len(todo)
        if not todo:
            self.ctx.set_status(offline.already_in_book_message(self.book, skipped, is_waiting))
            return 0
        if is_waiting:
            count, msg = self._add_waiting(todo)
        else:
            count, msg = self._copy_now(todo)
        if skipped:
            msg += f" {skipped:,} were already in it."
        self.ctx.set_status(msg)
        self._update_info()
        if self.filter.uses_book():
            self._schedule_refresh()
        return count

    def _add_waiting(self, todo: List[PhotoMeta]) -> Tuple[int, str]:
        """Put photos in the book now; their files are copied when the drive is back.
        Returns how many, and what to tell the user."""
        sources = [m.path for m in todo]
        self.catalog.collection_wait(self.book, sources)
        self.book_sources.update(sources)
        for path in sources:
            self._repaint(path)
        self._update_drive_bar()
        name = os.path.basename(self.book)
        return len(sources), (f"{len(sources):,} added to '{name}'. They'll be copied at full "
                              "size when the drive is plugged in and you press Collect.")

    def _copy_now(self, todo: List[PhotoMeta]) -> Tuple[int, str]:
        """Copy photos into the book straight away. Returns how many, and what to say."""
        done, failed = self._copy_files(self.book, todo)
        name = os.path.basename(self.book)
        msg = f"{len(done):,} copied to '{name}' ({len(self.book_sources):,} in the book)."
        if failed:
            msg += f" {len(failed)} failed."
            self._report_copy_failures(failed)
        return len(done), msg

    def _copy_files(self, book: str, metas: List[PhotoMeta]
                    ) -> Tuple[List[Tuple[str, str]], List[Tuple[str, str]]]:
        """Copy the photos' files into a book's folder and note them in the catalog.
        Returns (copied as (source, copy), failed as (source, reason))."""
        prefix = ({m.path: m.taken for m in metas if m.taken}
                  if self.act_date_names.isChecked() else None)
        done: List[Tuple[str, str]] = []
        failed: List[Tuple[str, str]] = []

        def step(chunk: List[PhotoMeta]) -> None:
            copied, problems = ops.copy_to([m.path for m in chunk], book, date_prefix=prefix)
            done.extend(copied)
            failed.extend(problems)

        run_chunked(self, f"Copying {len(metas):,} photos to the photo book…", metas, step)
        if done:
            self.catalog.collection_add(book, done)
            if book == self.book:
                self.book_sources.update(s for s, _ in done)
                for s, _ in done:
                    self._repaint(s)
        return done, failed

    def _report_copy_failures(self, failed: List[Tuple[str, str]]) -> None:
        QMessageBox.warning(self, "Photos", "Some photos couldn't be copied:\n" +
                            "\n".join(f"{os.path.basename(p)}: {e}" for p, e in failed[:8]))

    # ================================================================ collecting
    def waiting_count(self) -> int:
        """How many photos are waiting to be copied to photo books, in all books."""
        return sum(len(v) for v in self.catalog.collection_waiting().values())

    def collect_waiting(self) -> int:
        """Copy, at full size, the photos added to photo books while their drive was
        unplugged. Returns how many were copied."""
        try:
            ready, still_waiting = offline.ready_to_collect(self.catalog.collection_waiting())
            if not ready:
                QMessageBox.information(self, "Photos", "None of the waiting photos can be "
                                        "reached yet. Plug in the drive they're on and try again.")
                return 0
            copied, failed = 0, []
            for book, sources in ready.items():
                metas = [self.items.get(s) or self._meta_for(s) for s in sources]
                done, problems = self._copy_files(book, metas)
                copied += len(done)
                failed.extend(problems)
        except Exception:
            log.exception("Collecting waiting photos failed")
            QMessageBox.warning(self, "Photos", "Something went wrong while copying the waiting "
                                "photos. The details are in hearth.log.")
            return 0
        msg = f"Collected {copied:,} photo{'s' if copied != 1 else ''} into your photo books."
        if still_waiting:
            msg += f" {still_waiting:,} are still waiting for their drive."
        if failed:
            msg += f" {len(failed)} couldn't be copied."
            self._report_copy_failures(failed)
        self.ctx.set_status(msg)
        self._update_drive_bar()
        return copied

    def _book_state(self, path: str) -> str:
        """For the details panel: whether a photo has been copied into the current photo
        book or is waiting, and why."""
        dest = self.catalog.collection_dest(self.book, path)
        return offline.book_state_line(self.book, dest, not self.is_offline,
                                       offline.is_folder_gone(self.book))

    def _meta_for(self, path: str) -> PhotoMeta:
        """Details of a photo outside the folder being shown, from the catalog if it
        knows it (for naming copies by date), else just its path."""
        return self.catalog.get(path) or PhotoMeta(path=path)


def _book_label(book: str) -> str:
    """How a photo book is listed: its name, and why it can't be used right now."""
    name = os.path.basename(book) or book
    if os.path.isdir(book):
        return name
    if offline.is_folder_gone(book):
        return name + " (folder not found)"
    return name + " (drive not plugged in)"
