"""The 3D printing screen: open Workbench, and a card for every part in the library. Finding
designs on the web has a window of its own: find_window.py."""
from __future__ import annotations

import logging
import subprocess
import sys
from pathlib import Path
from typing import List, Optional, Tuple

from PySide6.QtCore import Qt, QTimer, QUrl
from PySide6.QtGui import QDesktopServices, QImage, QPixmap
from PySide6.QtWidgets import (QFrame, QHBoxLayout, QLabel, QLineEdit, QMessageBox, QPushButton, QScrollArea,
                               QVBoxLayout, QWidget)

from ...core.job import Job
from ...core.layout import ElidedLabel, FlowLayout
from ...core.subapp import AppContext
from . import parts
from .parts import Part

log = logging.getLogger("hearth.printing")

CARD_WIDTH = 236                    # pixels
PICTURE_HEIGHT = 150                # pixels
START_CHECK_MS = 2500               # Workbench has stopped by now if it can't start
LOOK_AGAIN_MS = 4000                # how often the library is re-read while on screen

LoadedPart = Tuple[Part, Optional[QImage]]


def _load(folder: Path) -> List[LoadedPart]:
    """Every part with its picture, shrunk to fit its card. Runs off the GUI thread."""
    loaded = []
    for part in parts.list_parts(folder):
        image = QImage(str(part.picture)) if part.picture else QImage()
        if image.isNull():
            loaded.append((part, None))
            continue
        # twice the size shown, so that it's still sharp on a high-resolution screen
        loaded.append((part, image.scaled(2 * (CARD_WIDTH - 24), 2 * PICTURE_HEIGHT,
                                          Qt.AspectRatioMode.KeepAspectRatio,
                                          Qt.TransformationMode.SmoothTransformation)))
    return loaded


class PrintingWidget(QWidget):
    """Workbench's front door inside Hearth."""

    def __init__(self, ctx: AppContext, parent: Optional[QWidget] = None):
        super().__init__(parent)
        self.ctx = ctx
        self.job: Optional[Job] = None
        self.shown: Optional[List[Part]] = None
        self.workbench: Optional[subprocess.Popen] = None
        self._build_ui()
        self._wire()

    def _build_ui(self) -> None:
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        outer.addWidget(scroll)
        body = QWidget()
        scroll.setWidget(body)
        column = QVBoxLayout(body)
        column.setContentsMargins(36, 30, 36, 30)
        column.setSpacing(14)
        title = QLabel("3D printing")
        title.setObjectName("h1")
        intro = QLabel("Workbench prepares designs, fills the printer's SD card and holds the manual. "
                       "Every part you prepare, or download from Find designs, is kept below.")
        intro.setObjectName("muted")
        intro.setWordWrap(True)
        self.open_button = QPushButton("Open Workbench")
        self.open_button.setObjectName("primary")
        self.folder_button = QPushButton("Open library folder")
        self.folder_button.setToolTip("The designs and print files, as ordinary files in Documents.")
        buttons = QHBoxLayout()
        for button in (self.open_button, self.folder_button):
            buttons.addWidget(button)
        buttons.addStretch(1)
        find_heading = QLabel("Find something to print")
        find_heading.setObjectName("h2")
        self.find_words = QLineEdit()
        self.find_words.setPlaceholderText("Such as: cable clip, plant pot, drawer divider")
        self.find_words.setMaximumWidth(420)
        self.find_button = QPushButton("Find designs")
        self.find_button.setToolTip("Browse Thingiverse, Printables or MakerWorld. What you download there "
                                    "goes straight into your parts library.")
        find_row = QHBoxLayout()
        find_row.addWidget(self.find_words, 1)
        find_row.addWidget(self.find_button)
        find_row.addStretch(1)
        heading = QLabel("Parts library")
        heading.setObjectName("h2")
        self.empty = QLabel("Nothing here yet. Open Workbench: the first parts appear once it has started.")
        self.empty.setObjectName("muted")
        self.empty.setWordWrap(True)
        self.cards = QWidget()
        self.flow = FlowLayout(self.cards, spacing=14)
        self.flow.setContentsMargins(0, 0, 0, 0)
        for piece in (title, intro):
            column.addWidget(piece)
        column.addLayout(buttons)
        column.addSpacing(8)
        column.addWidget(find_heading)
        column.addLayout(find_row)
        column.addSpacing(8)
        for piece in (heading, self.empty, self.cards):
            column.addWidget(piece)
        column.addStretch(1)

    def _wire(self) -> None:
        self.open_button.clicked.connect(lambda: self.open_workbench())
        self.find_button.clicked.connect(self.open_find)
        self.find_words.returnPressed.connect(self.open_find)
        self.folder_button.clicked.connect(self.open_folder)
        self.look_again = QTimer(self)          # Workbench may have added something
        self.look_again.setInterval(LOOK_AGAIN_MS)
        self.look_again.timeout.connect(self._refresh_if_visible)
        self.look_again.start()

    # ===== the library
    def _refresh_if_visible(self) -> None:
        if self.isVisible():
            self.refresh()

    def refresh(self) -> None:
        """Read the library again in the background, and redraw it if it has changed."""
        if self.job is not None:
            return
        folder = parts.library_dir()
        self.job = Job(lambda job: _load(folder), self)
        self.job.finished_ok.connect(self._show)
        self.job.failed.connect(self.ctx.set_status)
        self.job.finished.connect(self._reading_done)
        self.job.start()

    def _reading_done(self) -> None:
        self.job.deleteLater()
        self.job = None

    def _show(self, loaded: List[LoadedPart]) -> None:
        found = [part for part, _ in loaded]
        if found == self.shown:
            return
        self.shown = found
        while self.flow.count():
            card = self.flow.takeAt(0).widget()
            card.hide()
            card.deleteLater()
        for part, image in loaded:
            self.flow.addWidget(self._card(part, image))
        self.empty.setVisible(not loaded)
        self.cards.setVisible(bool(loaded))
        self.cards.updateGeometry()

    def _card(self, part: Part, image: Optional[QImage]) -> QFrame:
        card = QFrame()
        card.setObjectName("card")
        card.setFixedWidth(CARD_WIDTH)
        column = QVBoxLayout(card)
        column.setContentsMargins(12, 12, 12, 12)
        picture = QLabel("No picture")
        picture.setObjectName("muted")
        picture.setAlignment(Qt.AlignmentFlag.AlignCenter)
        picture.setFixedHeight(PICTURE_HEIGHT)
        if image is not None:
            pixmap = QPixmap.fromImage(image)
            pixmap.setDevicePixelRatio(2)
            picture.setPixmap(pixmap)
        name = ElidedLabel(part.name)
        name.setObjectName("h2")
        history = QLabel(parts.describe(part))
        history.setObjectName("muted")
        history.setWordWrap(True)
        history.setMinimumHeight(2 * history.fontMetrics().lineSpacing())   # so cards line up
        history.setAlignment(Qt.AlignmentFlag.AlignTop)
        for piece in (picture, name, history):
            column.addWidget(piece)
        column.addLayout(self._card_buttons(part))
        return card

    def _card_buttons(self, part: Part) -> QHBoxLayout:
        if not part.is_prepared:
            ready = QPushButton("Get ready to print")
            ready.setObjectName("primary")
            ready.setToolTip("Opens the design in Workbench, to choose its size and settings.")
            ready.clicked.connect(lambda: self.open_workbench(f"part={part.id}"))
            row = QHBoxLayout()
            row.addWidget(ready, 1)
            return row
        again = QPushButton("Print again")
        again.setObjectName("primary")
        again.setToolTip("Opens Workbench ready to put this part on the SD card, with the same settings.")
        again.clicked.connect(lambda: self.open_workbench(f"again={part.id}"))
        change = QPushButton("Open")
        change.setEnabled(part.has_design)
        change.setToolTip("Opens the design in Workbench, to change its size or settings."
                          if part.has_design else "Only the finished print file was kept for this one.")
        change.clicked.connect(lambda: self.open_workbench(f"part={part.id}"))
        row = QHBoxLayout()
        row.addWidget(again, 1)
        row.addWidget(change)
        return row

    # ===== Workbench
    def open_workbench(self, where: str = "") -> None:
        """Open Workbench's window at `where` (see parts.workbench_command)."""
        try:
            self.workbench = parts.start_workbench(sys.executable, self.ctx.data_dir, where)
        except OSError:
            log.exception("Couldn't start Workbench")
            self._could_not_start()
            return
        self.ctx.set_status("Opening Workbench in its own window…")
        QTimer.singleShot(START_CHECK_MS, self._check_started)

    def _check_started(self) -> None:
        if self.workbench is not None and self.workbench.poll():    # stopped, with an error
            log.error("Workbench stopped with code %s", self.workbench.returncode)
            self._could_not_start()

    def _could_not_start(self) -> None:
        QMessageBox.warning(self, "3D printing", "Workbench couldn't start. Close Hearth and open it again. "
                            "If it still won't, the reason is in workbench-output.txt in this folder:\n"
                            f"{self.ctx.data_dir}")

    def open_find(self) -> None:
        """Open the Find designs window, looking for what's typed."""
        try:
            parts.start_find_window(sys.executable, self.find_words.text().strip())
        except OSError:
            log.exception("Couldn't open Find designs")
            QMessageBox.warning(self, "3D printing", "Find designs couldn't open. Close Hearth, open it "
                                "again and have another go.")
            return
        self.ctx.set_status("Opening Find designs in its own window…")

    def open_folder(self) -> None:
        """Show the library in File Explorer."""
        folder = parts.library_dir()
        if not folder.is_dir():
            QMessageBox.information(self, "3D printing", "The library folder is made the first time "
                                    "Workbench is opened.")
            return
        QDesktopServices.openUrl(QUrl.fromLocalFile(str(folder)))

    def stop(self) -> None:
        """Hearth is closing. Workbench carries on by itself: it may be running the printer."""
        self.look_again.stop()
        if self.job is not None:
            self.job.wait()
