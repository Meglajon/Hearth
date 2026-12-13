"""The montage maker and the duplicate finders, as opened from the Photos screen.

A mixin for PhotosWidget (view.py), which owns the widgets used here.
"""
from __future__ import annotations

import logging
from typing import List, Tuple

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QApplication, QMessageBox, QProgressDialog

from ...core.text import human_size
from . import dupes
from .meta import PhotoMeta

log = logging.getLogger("hearth.photos")


class ToolsMixin:
    """The montage maker and duplicate finders of the Photos screen."""

    # ================================================================ montage
    def montage_pool(self) -> Tuple[List[PhotoMeta], str]:
        selected = self._selected()
        if len(selected) > 1:
            pool = selected
            text = (f"Using the {len(pool):,} selected photos. To use everything shown instead, "
                    "close this and click a single photo first.")
        else:
            pool = list(self.model.items)
            desc = self.filter.describe() if self.groups is None else ""
            text = (f"Using the {len(pool):,} photos shown in the browser"
                    + (f" (filter: {desc})" if desc else "") + ". Tip: filter first - e.g. "
                    "'Evenings & weekends', 'Hide copies', 'At least 2 MP' - or select photos.")
        return pool, text

    def open_montage(self):
        from .montage_dialog import MontageDialog
        if self._needs_drive("make a montage (it needs the full-size photos)"):
            return None
        pool, text = self.montage_pool()
        if not [m for m in pool if m.kind == "image"]:
            QMessageBox.information(self, "Photo montage", "There are no photos to use - open a "
                                    "folder and show (or select) some photos first.")
            return None
        dlg = MontageDialog(pool, text, self.thumbs.cache_dir, self.settings, self,
                            current=self._current())
        self._montage_dialog = dlg
        dlg.finished.connect(lambda *_: self._montage_closed(dlg))
        dlg.open()
        return dlg

    def _montage_closed(self, dlg) -> None:
        analysed = [m for m in getattr(dlg, "analysed_metas", []) if m.dhash]
        if analysed:
            self.catalog.upsert_many(analysed)
        self._montage_dialog = None

    # ================================================================ duplicates
    def find_exact_duplicates(self) -> None:
        metas = list(self.items.values())
        if not metas or self._needs_drive("compare the files"):
            return
        dlg = QProgressDialog("Comparing files…", "", 0, 0, self)
        dlg.setCancelButton(None)
        dlg.setWindowModality(Qt.WindowModality.WindowModal)
        dlg.setMinimumDuration(300)

        def progress(done: int, total: int) -> None:
            if done % 5 == 0 or done == total:
                dlg.setMaximum(total)
                dlg.setValue(done)
                QApplication.processEvents()

        groups = dupes.exact_groups(metas, progress)
        dlg.close()
        if not groups:
            QMessageBox.information(self, "Photos", "No identical copies found in this folder.")
            return
        extra = dupes.extras(groups)
        self._show_groups(groups, f"{len(groups):,} sets of identical copies "
                          f"({len(extra):,} spare files, {human_size(sum(m.size for m in extra))}). "
                          "The first in each set is the one to keep.")

    def find_similar(self) -> None:
        images = [m for m in self.items.values() if m.kind == "image"]
        if not images:
            return
        ready = sum(1 for m in images if m.dhash)
        if ready < len(images):
            answer = QMessageBox.question(
                self, "Find similar shots",
                f"{ready:,} of {len(images):,} photos have been analysed so far (it happens in "
                "the background while thumbnails are prepared).\n\nSearch the ones analysed so far?",
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No)
            if answer != QMessageBox.StandardButton.Yes:
                return
        groups = dupes.similar_groups(images)
        if not groups:
            QMessageBox.information(self, "Photos", "No look-alike shots found.")
            return
        extra = dupes.extras(groups)
        self._show_groups(groups, f"{len(groups):,} sets of look-alike shots taken moments apart "
                          f"({len(extra):,} spares). The sharpest in each set comes first - "
                          "check before rejecting, the sharpest isn't always the best.")

    def _show_groups(self, groups: List[List[PhotoMeta]], text: str) -> None:
        self.group_list = groups
        self.groups = dupes.group_index(groups)
        self.banner_label.setText(text)
        self.banner.setVisible(True)
        self.filter.setEnabled(False)
        self._refresh()

    def close_results(self, refresh: bool = True) -> None:
        if self.groups is None:
            return
        self.groups = None
        self.group_list = []
        self.banner.setVisible(False)
        self.filter.setEnabled(True)
        if refresh:
            self._refresh()

    def reject_extras(self) -> None:
        extra = [m for m in dupes.extras(self.group_list) if m.path in self.items]
        if extra:
            self._set_flags(extra, -1)
            self.grid.viewport().update()
            self._update_counts()
            self.ctx.set_status(f"{len(extra):,} spares marked Reject. Review, then 'Delete rejected…'.")
