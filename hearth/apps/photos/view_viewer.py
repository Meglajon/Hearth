"""The big one-photo viewer of the Photos screen: opening it, stepping and marking in it.

A mixin for PhotosWidget (view.py), which owns the widgets used here.
"""
from __future__ import annotations

import logging

from PySide6.QtCore import QUrl
from PySide6.QtGui import QDesktopServices, QTransform
from PySide6.QtWidgets import QAbstractItemView


log = logging.getLogger("hearth.photos")


class ViewerMixin:
    """The big one-photo viewer of the Photos screen."""

    # ================================================================ viewer
    def open_viewer(self) -> None:
        if not self.model.items:
            return
        idx = self.grid.currentIndex()
        self.viewer_row = idx.row() if idx.isValid() else 0
        self._viewer_dirty = False
        if self.side_player is not None:
            self.side_player.release()
        self.side_stack.setCurrentWidget(self.side_canvas)
        self.pages.setCurrentIndex(1)
        self.viewer.setFocus()
        self._show_in_viewer()

    def _show_in_viewer(self) -> None:
        m = self.model.meta_at(self.viewer_row)
        if m is None:
            self.close_viewer()
            return
        position = f"{self.viewer_row + 1:,} / {len(self.model.items):,}"
        if self.is_offline:
            missing = ("No saved preview of this one yet.\nPlug the drive in to see it."
                       if self.thumbs.failed(m.path) else "")
            self.viewer.show_photo(m, self.thumbs.get(m), position, m.path in self.book_sources,
                                   is_offline=True, missing_text=missing)
            return
        self.viewer.show_photo(m, self.thumbs.peek(m.path), position, m.path in self.book_sources)
        if m.kind == "image":
            self._preview_timer.start()

    def _request_viewer_preview(self) -> None:
        m = self.model.meta_at(self.viewer_row)
        if (m is not None and m.kind == "image" and self.pages.currentIndex() == 1
                and not self.is_offline):
            self.thumbs.request_preview(m.path, 2000)

    def viewer_step(self, delta: int) -> None:
        row = max(0, min(len(self.model.items) - 1, self.viewer_row + delta))
        if row != self.viewer_row:
            self.viewer_row = row
            self._show_in_viewer()

    def viewer_action(self, action: str) -> None:
        m = self.model.meta_at(self.viewer_row)
        if m is None:
            return
        if action in ("keep", "reject", "clear"):
            self._set_flags([m], {"keep": 1, "reject": -1, "clear": 0}[action])
            self._viewer_dirty = True
            if self.viewer_row + 1 < len(self.model.items):
                self.viewer_step(1)
            else:
                self._show_in_viewer()
        elif action == "book":
            self.copy_to_book([m])
            self._show_in_viewer()
            self.viewer.setFocus()
        elif action in ("rotate_cw", "rotate_ccw"):
            if m.kind != "image":
                self.ctx.set_status("Videos can't be rotated here - only photos.")
                return
            big = self.viewer.canvas.image()
            if self._rotate([m], action == "rotate_cw"):
                self._show_in_viewer()
                if big is not None:                 # turn what's on screen straight away
                    turn = QTransform().rotate(90 if action == "rotate_cw" else -90)
                    self.viewer.canvas.set_image(big.transformed(turn))
            self.viewer.setFocus()
        elif action == "straighten":
            if self.straighten_current(m):
                self._show_in_viewer()
            self.viewer.setFocus()
        elif action == "external":
            if self._needs_drive("open the photo"):
                return
            if self.viewer.player is not None and self.viewer.player.is_playing():
                self.viewer.player.toggle()
            QDesktopServices.openUrl(QUrl.fromLocalFile(m.path))

    def close_viewer(self) -> None:
        self.viewer.stop_video()
        self.pages.setCurrentIndex(0)
        row = self.viewer_row
        if self._viewer_dirty and self.filter.uses_marks() and self.groups is None:
            self._refresh(keep_view=True)
        else:
            self.grid.viewport().update()
            self._update_counts()
        if 0 <= row < len(self.model.items):
            idx = self.model.index(row, 0)
            self.grid.setCurrentIndex(idx)
            self.grid.scrollTo(idx, QAbstractItemView.ScrollHint.EnsureVisible)
        self.grid.setFocus()
