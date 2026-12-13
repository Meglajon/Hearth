"""Marking photos Keep or Reject on the Photos screen, singly, by selection or all shown,
and bringing marks back from a daily safety copy.

A mixin for PhotosWidget (view.py), which owns the widgets used here.
"""
from __future__ import annotations

import logging
from typing import List

from PySide6.QtCore import QItemSelection, QItemSelectionModel
from PySide6.QtWidgets import QInputDialog, QMessageBox

from . import backups
from .meta import PhotoMeta

log = logging.getLogger("hearth.photos")


class MarksMixin:
    """Keep / Reject marking on the Photos screen."""

    # ================================================================ marking
    def _grid_action(self, action: str) -> None:
        if action == "keep":
            self.mark(1)
        elif action == "reject":
            self.mark(-1)
        elif action == "clear":
            self.mark(0)
        elif action == "book":
            self.copy_to_book()
        elif action == "open":
            self.open_viewer()
        elif action == "external":
            self.open_external()
        elif action in ("rotate_cw", "rotate_ccw"):
            self.rotate_selected(action == "rotate_cw")
        elif action == "straighten":
            self.straighten_current()

    def _set_flags(self, metas: List[PhotoMeta], flag: int) -> None:
        for m in metas:
            m.flag = flag
        self.catalog.set_flag([m.path for m in metas], flag)

    def mark(self, flag: int) -> None:
        metas = self._selected()
        if not metas:
            self.ctx.set_status("Select one or more photos first.")
            return
        single_row = self.grid.currentIndex().row() if len(metas) == 1 else -1
        self._set_flags(metas, flag)
        if self.filter.uses_marks() and self.groups is None:
            self._refresh(keep_view=True)                      # marked photos may leave the current view
        else:
            if len(metas) > 200:
                self.grid.viewport().update()
            else:
                for m in metas:
                    self._repaint(m.path)
            if single_row >= 0 and single_row + 1 < len(self.model.items):
                self.grid.setCurrentIndex(self.model.index(single_row + 1, 0))   # move on
            self._update_counts()
            self._update_info()
        word = {1: "Keep", -1: "Reject", 0: "unmarked"}[flag]
        self.ctx.set_status(f"{len(metas):,} marked {word}." if flag else f"{len(metas):,} marks cleared.")

    def mark_all_shown(self, flag: int) -> None:
        metas = list(self.model.items)
        if not metas:
            return
        if flag == -1:
            answer = QMessageBox.question(
                self, "Mark as Reject",
                f"Mark all {len(metas):,} photos currently shown as Reject?\n\n"
                "Nothing is deleted yet - you can still review them and clear marks.",
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                QMessageBox.StandardButton.No)
            if answer != QMessageBox.StandardButton.Yes:
                return
        self._set_flags(metas, flag)
        if self.filter.uses_marks() and self.groups is None:
            self._refresh(keep_view=True)
        else:
            self.grid.viewport().update()
            self._update_counts()
            self._update_info()

    def select_same_day(self) -> None:
        m = self._current()
        if m is None or m.taken is None:
            return
        day = m.taken.date()
        sel = self.grid.selectionModel()
        selection = QItemSelection()
        for row, other in enumerate(self.model.items):
            if other.taken and other.taken.date() == day:
                idx = self.model.index(row, 0)
                selection.select(idx, idx)
        sel.select(selection, QItemSelectionModel.SelectionFlag.ClearAndSelect)
        self.ctx.set_status(f"Selected everything shown from {day.strftime('%A %d %B %Y')}.")

    # ================================================================ safety copies
    def bring_back_marks(self, chosen: str = "") -> int:
        """Put back marks and photo-book places from one of the daily copies, without undoing
        anything done since. `chosen` names the copy's day (asks when empty). Returns how
        many things came back."""
        try:
            saved = backups.list_backups(self.ctx.data_dir)
            if not saved:
                QMessageBox.information(self, "Photos", "There are no backups yet. Hearth makes "
                                        "one each day you open Photos.")
                return 0
            labels = [day.strftime("%A %d %B %Y") for day, _path in saved]
            if not chosen:
                chosen, ok = QInputDialog.getItem(
                    self, "Bring back marks and photo books",
                    "Bring back the marks and photo-book photos saved on which day?\n"
                    "Anything you've marked since is kept as it is.", labels, 0, False)
                if not ok:
                    return 0
            path = saved[labels.index(chosen)][1]
            marks, places = self.catalog.merge_marks_from(str(path))
        except Exception:
            log.exception("Bringing back marks from a backup failed")
            QMessageBox.warning(self, "Photos", "The backup couldn't be read. The details are in "
                                "hearth.log.")
            return 0
        self._after_bringing_back(marks, places)
        return marks + places

    def _after_bringing_back(self, marks: int, places: int) -> None:
        if self.root:
            self.rescan()                       # show the marks and photo-book ticks
        if self.book:
            self.book_sources = self.catalog.collection_sources(self.book)
            self.delegate.in_book = self.book_sources
        self._update_drive_bar()
        if marks or places:
            self.ctx.set_status(f"Brought back {marks:,} marks and {places:,} photo-book photos.")
        else:
            self.ctx.set_status("Nothing to bring back: everything in that backup is already here.")
