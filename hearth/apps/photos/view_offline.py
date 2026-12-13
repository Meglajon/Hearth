"""Browsing without the drive for the Photos screen: saving a preview of every photo,
opening a library from its saved details and previews when its drive is unplugged,
noticing when the drive comes back, and the bar that says how the previews are coming
along and offers to collect photos waiting for photo books.

A mixin for PhotosWidget (view.py), which owns the widgets used here.
"""
from __future__ import annotations

import logging
import os
from typing import Dict, List

from PySide6.QtCore import QTimer
from PySide6.QtWidgets import QHBoxLayout, QLabel, QMessageBox, QPushButton, QWidget

from . import offline
from .meta import PhotoMeta
from .previews import Analysis, PreviewMaker, preview_jobs

log = logging.getLogger("hearth.photos")

DRIVE_CHECK_MS = 3000   # how often to look for the drive; checking a folder costs nothing
PREVIEW_COUNTS_KEY = "preview_counts"   # setting: folder -> [photos with a saved preview, all]


class OfflineMixin:
    """Offline behaviour of the Photos screen."""

    # ================================================================ building
    def _build_drive_bar(self) -> QWidget:
        """The bar above the photos that says the drive is unplugged, or offers Collect."""
        bar = QWidget()
        bar.setObjectName("driveBar")
        bar.setStyleSheet("#driveBar { background: #1f3450; border-radius: 4px; }")
        row = QHBoxLayout(bar)
        row.setContentsMargins(10, 3, 4, 3)
        self.drive_bar_label = QLabel("")
        self.drive_bar_label.setWordWrap(True)
        self.drive_bar_label.setStyleSheet("color: #cfe2ff;")
        self.collect_btn = QPushButton("Collect now")
        self.collect_btn.setToolTip("Copy the photos you added to photo books while the drive "
                                    "was unplugged, at full size")
        self.collect_btn.clicked.connect(lambda *_: self.collect_waiting())
        row.addWidget(self.drive_bar_label, 1)
        row.addWidget(self.collect_btn)
        bar.setVisible(False)
        self.drive_bar = bar
        self._drive_timer = QTimer(self)
        self._drive_timer.setInterval(DRIVE_CHECK_MS)
        self._drive_timer.timeout.connect(self._check_drive)
        self._drive_timer.start()
        return bar

    # ================================================================ saving previews
    def start_previews(self) -> None:
        """Make sure every photo shown has a saved preview, in the background."""
        self.stop_previews()
        self._preview_token += 1
        jobs = preview_jobs(list(self.items.values()))
        for m in self.items.values():           # videos still go through the grid's queue
            if m.kind == "video" and self.thumbs.peek(m.path) is None:
                self.thumbs.request(m, urgent=False)
        if not jobs:
            return
        maker = PreviewMaker(self._preview_token, self.thumbs.cache_dir, jobs, self.root, self)
        maker.counted.connect(self._previews_counted)
        maker.progress.connect(self._previews_progress)
        maker.analysed.connect(self._previews_analysed)
        maker.finished.connect(self._previews_finished)
        self.preview_maker = maker
        maker.start()

    def stop_previews(self) -> None:
        maker = self.preview_maker
        if maker is not None:
            maker.stop()
            maker.wait(8000)
            self.preview_maker = None
            self._preview_progress = None

    def previews_busy(self) -> bool:
        """True while previews are still being saved."""
        return self.preview_maker is not None and self.preview_maker.isRunning()

    def _save_preview_counts(self, have: int, total: int) -> None:
        counts = dict(self.settings.get(PREVIEW_COUNTS_KEY, {}) or {})
        counts[self.root] = [have, total]
        self.settings.set(PREVIEW_COUNTS_KEY, counts)

    def _previews_counted(self, token: int, have: int, total: int) -> None:
        if token == self._preview_token:
            self._save_preview_counts(have, total)
            if have < total:
                self._preview_progress = (0, total - have)
                self._update_drive_bar()

    def _previews_progress(self, token: int, made: int, to_make: int) -> None:
        if token == self._preview_token:
            self._preview_progress = (made, to_make)
            self._update_drive_bar()

    def _previews_analysed(self, token: int, found: List[Analysis]) -> None:
        if token == self._preview_token:
            for path, sharp, dhash in found:
                self._analysed(path, sharp, dhash)

    def _previews_finished(self, token: int, have: int, total: int) -> None:
        if token != self._preview_token:
            return
        self._save_preview_counts(have, total)
        was_working = self._preview_progress is not None
        self._preview_progress = None
        self._update_drive_bar()
        if was_working:
            missing = total - have
            self.ctx.set_status(
                "Previews saved: you can look through these photos with the drive unplugged."
                if not missing else f"Previews saved, except {missing:,} photos that couldn't be read.")

    # ================================================================ going offline
    def _open_offline(self, folder: str) -> None:
        """Show a library whose drive is unplugged, from its saved details and previews."""
        prefix = folder if folder.endswith(os.sep) else folder + os.sep
        saved: Dict[str, PhotoMeta] = self.catalog.load_under(prefix)
        if not self.subfolders.isChecked():
            saved = offline.directly_in(saved, folder)
        self._cached = saved
        self.items = dict(saved)
        self._set_offline(True)
        self.progress.setVisible(False)
        self._library_changed()
        self.ctx.set_status(f"{len(self.items):,} photos from {folder} (saved previews - the "
                            "drive isn't plugged in)")

    def _set_offline(self, is_offline: bool) -> None:
        self.is_offline = is_offline
        self.delegate.is_offline = is_offline
        if not is_offline:
            self.thumbs.retry_failed()      # previews that failed may now be made
        self.grid.viewport().update()
        self._update_drive_bar()

    def _check_drive(self) -> None:
        """Every few seconds: notice the drive being unplugged or plugged back in."""
        if not self.root:
            return
        try:
            reachable = offline.is_reachable(self.root)
            if self.is_offline and reachable:
                self._drive_back()
            elif not self.is_offline and not reachable:
                self._drive_gone()
        except Exception:
            log.exception("Checking the drive for %s failed", self.root)

    def _drive_gone(self) -> None:
        """The drive was unplugged while its photos were open: carry on from what's saved."""
        self._scan_token += 1                   # anything the scan still sends is now stale
        self._stop_scan()                       # (the preview saver too)
        self._open_offline(self.root)
        self.ctx.set_status(f"Drive {offline.drive_of(self.root)} was unplugged - showing saved "
                            "previews. Plug it back in to carry on with the full photos.")

    def _drive_back(self) -> None:
        self.ctx.set_status(f"Drive {offline.drive_of(self.root)} is back - checking for changes…")
        self.open_folder(self.root)             # reads anything new, then the bar offers Collect

    def _needs_drive(self, doing: str) -> bool:
        """True (after telling the user) when the drive is unplugged, so `doing` - say,
        'rotate photos' - can't happen now."""
        if not self.is_offline:
            return False
        QMessageBox.information(self, "Photos", offline.drive_needed_message(doing, self.root))
        return True

    # ================================================================ the bar
    def _update_drive_bar(self) -> None:
        """Show the bar while the drive is unplugged, or while photos wait to be collected."""
        try:
            if self.is_offline:
                gap = offline.without_preview(self.settings.get(PREVIEW_COUNTS_KEY, {}) or {}, self.root)
                self.drive_bar_label.setText(offline.offline_banner(self.root, len(self.items), gap))
                self.collect_btn.setVisible(False)
                self.drive_bar.setVisible(True)
                return
            ready, _still = offline.ready_to_collect(self.catalog.collection_waiting())
            count = sum(len(v) for v in ready.values())
            parts = [offline.waiting_banner(count)] if count else []
            if self._preview_progress is not None:
                parts.append(offline.previews_banner(*self._preview_progress))
            self.drive_bar_label.setText("\n".join(parts))
            self.collect_btn.setVisible(count > 0)
            self.drive_bar.setVisible(bool(parts))
        except Exception:
            log.exception("Updating the drive bar failed")
