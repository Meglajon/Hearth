"""Browsing without the drive for the Photos screen: opening a library from its saved
details and previews when its drive is unplugged, noticing when the drive comes back, and
the bar that offers to collect photos waiting for photo books.

A mixin for PhotosWidget (view.py), which owns the widgets used here.
"""
from __future__ import annotations

import logging
import os
from typing import Dict

from PySide6.QtCore import QTimer
from PySide6.QtWidgets import QHBoxLayout, QLabel, QMessageBox, QPushButton, QWidget

from . import offline
from .meta import PhotoMeta

log = logging.getLogger("hearth.photos")

DRIVE_CHECK_MS = 3000   # how often to look for the drive; checking a folder costs nothing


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
        self._stop_scan()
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
                self.drive_bar_label.setText(offline.offline_banner(self.root, len(self.items)))
                self.collect_btn.setVisible(False)
                self.drive_bar.setVisible(True)
                return
            ready, _still = offline.ready_to_collect(self.catalog.collection_waiting())
            count = sum(len(v) for v in ready.values())
            self.drive_bar_label.setText(offline.waiting_banner(count))
            self.collect_btn.setVisible(count > 0)
            self.drive_bar.setVisible(count > 0)
        except Exception:
            log.exception("Updating the drive bar failed")
