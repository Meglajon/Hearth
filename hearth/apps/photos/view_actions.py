"""Smaller actions of the Photos screen: the right-click menu, opening in other apps,
the map, the work pattern and place, the thumbnail cache and the shortcuts help.

A mixin for PhotosWidget (view.py), which owns the widgets used here.
"""
from __future__ import annotations

import logging
import os
import shutil
import subprocess
import sys

from PySide6.QtCore import Qt, QUrl
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import QMenu, QMessageBox

from . import filters
from .filters import distance_m
from .work_pattern import WorkPatternDialog

log = logging.getLogger("hearth.photos")

SHORTCUTS_HELP = """<b>In the grid</b><br>
Arrow keys - move &nbsp;·&nbsp; Shift+arrows / Shift+click - select a range &nbsp;·&nbsp; Ctrl+click - add to selection<br>
Ctrl+A - select everything shown<br>
<b>X</b> or Delete - mark Reject &nbsp;·&nbsp; <b>K</b> or P - mark Keep &nbsp;·&nbsp; <b>U</b> - clear the mark<br>
<b>C</b> - copy to the current photo book<br>
<b>R</b> / <b>L</b> - rotate right / left (lossless for phone photos) &nbsp;·&nbsp; <b>S</b> - straighten…<br>
Space, Enter or double-click - open the big viewer &nbsp;·&nbsp; <b>O</b> - open in your default app<br>
Ctrl + mouse wheel, or Ctrl + / Ctrl - &nbsp;- change thumbnail size<br><br>
<b>In the big viewer</b><br>
← → or mouse wheel - previous / next &nbsp;·&nbsp; X, K, U, C - as above, then moves to the next photo<br>
Esc or Enter - back to the grid<br><br>
Nothing is deleted until you press <b>Delete rejected…</b>, and then files go to the Recycle Bin."""


def add_menu_item(menu: QMenu, text: str, fn) -> None:
    """Add an item to a menu that calls fn when chosen."""
    action = menu.addAction(text)
    action.triggered.connect(fn)


class ActionsMixin:
    """The right-click menu and smaller actions of the Photos screen."""

    # ================================================================ misc actions
    def _context_menu(self, pos) -> None:
        idx = self.grid.indexAt(pos)
        if not idx.isValid():
            return
        if not self.grid.selectionModel().isSelected(idx):
            self.grid.setCurrentIndex(idx)
        n = len(self._selected())
        menu = QMenu(self)
        add_menu_item(menu, f"✓ Keep ({n})", lambda *_: self.mark(1))
        add_menu_item(menu, f"✕ Reject ({n})", lambda *_: self.mark(-1))
        add_menu_item(menu, "Clear mark", lambda *_: self.mark(0))
        menu.addSeparator()
        add_menu_item(menu, "Copy to photo book", lambda *_: self.copy_to_book())
        menu.addSeparator()
        add_menu_item(menu, "Rotate right (R)", lambda *_: self.rotate_selected(True))
        add_menu_item(menu, "Rotate left (L)", lambda *_: self.rotate_selected(False))
        add_menu_item(menu, "Straighten… (S)", lambda *_: self.straighten_current())
        add_menu_item(menu, "Move to…", lambda *_: self.move_selected())
        menu.addSeparator()
        add_menu_item(menu, "Select everything from the same day", lambda *_: self.select_same_day())
        add_menu_item(menu, "Open big viewer", lambda *_: self.open_viewer())
        add_menu_item(menu, "Open in default app", lambda *_: self.open_external())
        add_menu_item(menu, "Show in folder", lambda *_: self.reveal())
        menu.exec(self.grid.viewport().mapToGlobal(pos))

    def open_external(self) -> None:
        m = self._current()
        if m is not None and not self._needs_drive("open the photo"):
            QDesktopServices.openUrl(QUrl.fromLocalFile(m.path))

    def reveal(self) -> None:
        m = self._current()
        if m is None or self._needs_drive("show the photo's folder"):
            return
        try:
            if sys.platform.startswith("win"):
                subprocess.Popen(["explorer", "/select,", os.path.normpath(m.path)])
            elif sys.platform == "darwin":
                subprocess.Popen(["open", "-R", m.path])
            else:
                QDesktopServices.openUrl(QUrl.fromLocalFile(os.path.dirname(m.path)))
        except OSError:
            QDesktopServices.openUrl(QUrl.fromLocalFile(os.path.dirname(m.path)))

    def open_map(self) -> None:
        m = self._current()
        if m is not None and m.lat is not None:
            QDesktopServices.openUrl(QUrl(f"https://www.google.com/maps?q={m.lat:.6f},{m.lon:.6f}"))

    def edit_pattern(self) -> None:
        dlg = WorkPatternDialog(self.pattern, self)
        if dlg.exec():
            self.filter.refresh_pattern()
            self._schedule_refresh()

    def set_place_from_selected(self) -> None:
        m = self._current()
        if m is None or m.lat is None:
            QMessageBox.information(
                self, "Work location",
                "Select a photo that has a location recorded (most phone photos do), "
                "taken at your workplace, then click this again.")
            return
        self.pattern.place = (m.lat, m.lon)
        self.pattern.save()
        self.filter.refresh_pattern()
        near = sum(1 for x in self.items.values() if x.lat is not None
                   and distance_m(x.lat, x.lon, m.lat, m.lon) <= self.pattern.radius)
        self.ctx.set_status(f"Work location set from {m.name}. {near:,} photos in this folder "
                            f"were taken within {self.pattern.radius} m of it.")
        self._update_info()
        self._schedule_refresh()

    def detect_work_place(self, ask: bool = True):
        """Suggest the work location from where working-hours photos cluster."""
        p = self.pattern
        found = filters.suggest_work_place(self.items.values(), p.days, p.start, p.end, p.days_off)
        if not ask:
            return found
        if found is None:
            QMessageBox.information(
                self, "Work location",
                "Couldn't work it out from this folder - there aren't enough working-hours "
                "photos with a location in one place.\n\nSelect a photo you took at work and "
                "click 'Use selected photo' instead.")
            return None
        lat, lon, count, days = found
        box = QMessageBox(self)
        box.setWindowTitle("Work location")
        box.setIcon(QMessageBox.Icon.Question)
        box.setText(f"{count:,} of your working-hours photos, on {days} different days, were "
                    f"taken around one spot ({lat:.4f}, {lon:.4f}).\n\nUse that as your work location?")
        yes = box.addButton("Yes, that's work", QMessageBox.ButtonRole.AcceptRole)
        see = box.addButton("Show on map first", QMessageBox.ButtonRole.ActionRole)
        box.addButton("No", QMessageBox.ButtonRole.RejectRole)
        box.exec()
        clicked = box.clickedButton()
        if clicked is see:
            QDesktopServices.openUrl(QUrl(f"https://www.google.com/maps?q={lat:.6f},{lon:.6f}"))
            again = QMessageBox.question(
                self, "Work location", "Is the place on the map your workplace?",
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No)
            if again != QMessageBox.StandardButton.Yes:
                return None
        elif clicked is not yes:
            return None
        self.pattern.place = (lat, lon)
        self.pattern.save()
        self.filter.refresh_pattern()
        self.ctx.set_status("Work location set. Choose 'Taken at work' under Where to use it.")
        self._update_info()
        self._schedule_refresh()
        return found

    def show_work_place(self) -> None:
        if self.pattern.place:
            lat, lon = self.pattern.place
            QDesktopServices.openUrl(QUrl(f"https://www.google.com/maps?q={lat:.6f},{lon:.6f}"))

    def clear_thumb_cache(self) -> None:
        answer = QMessageBox.question(
            self, "Clear thumbnail cache",
            "Remove all saved thumbnails? They are rebuilt automatically when needed. "
            "Your photos are not touched.",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No)
        if answer == QMessageBox.StandardButton.Yes:
            shutil.rmtree(self.thumbs.cache_dir, ignore_errors=True)
            self.ctx.set_status("Thumbnail cache cleared.")

    def show_shortcuts(self) -> None:
        box = QMessageBox(self)
        box.setWindowTitle("Keyboard shortcuts")
        box.setTextFormat(Qt.TextFormat.RichText)
        box.setText(SHORTCUTS_HELP)
        box.exec()
