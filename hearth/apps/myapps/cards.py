"""One app's card on the My apps screen: its picture, name, how up to date it is, and its
buttons. Tells the screen what was asked for through signals."""
from __future__ import annotations

from pathlib import Path
from typing import Optional

from PySide6.QtCore import QFileInfo, QRectF, Qt, Signal
from PySide6.QtGui import QColor, QPainter, QPainterPath, QPixmap
from PySide6.QtWidgets import (QFileIconProvider, QFrame, QHBoxLayout, QLabel, QMenu, QPushButton,
                               QToolButton, QVBoxLayout, QWidget)

from ...core.layout import ElidedLabel
from ...core.theme import RAISED
from . import shelf
from .refresh import CopyState
from .shelf import AppLink

CARD_WIDTH = 236                    # pixels
PICTURE_WIDTH, PICTURE_HEIGHT = 210, 118      # pixels: the home page's pictures are 16 by 9
ICON_SIZE = 48                      # pixels, for an app with no picture
OPEN, OPEN_TAB, OPEN_COPY, SHOW_FOLDER = "open", "tab", "copy", "folder"
UPDATE, RENAME, TAKE_OFF = "update", "rename", "take off"


def status_text(link: AppLink, state: Optional[CopyState]) -> str:
    """How up to date an app is, in a few words."""
    if state is not None and state.waiting:
        return "Update ready for your copy"
    if state is not None and state.problem:
        return "Couldn't check your copy"
    if state is not None:
        return "Up to date"
    return "Always the newest version" if link.kind == shelf.WEB else "On this computer"


class AppCard(QFrame):
    """The card for one app."""

    asked = Signal(str, object)       # what for (OPEN, RENAME…), the app

    def __init__(self, link: AppLink, picture: Optional[Path], state: Optional[CopyState],
                 parent: Optional[QWidget] = None):
        super().__init__(parent)
        self.link, self.state = link, state
        self.setObjectName("card")
        self.setFixedWidth(CARD_WIDTH)
        self._build_ui(picture)

    def _build_ui(self, picture: Optional[Path]) -> None:
        column = QVBoxLayout(self)
        column.setContentsMargins(12, 12, 12, 12)
        shown = QLabel()
        shown.setFixedSize(PICTURE_WIDTH, PICTURE_HEIGHT)
        shown.setPixmap(self._picture(picture))
        name = ElidedLabel(self.link.name)
        name.setObjectName("h2")
        name.setToolTip("\n\n".join(text for text in (self.link.name, self.link.about, self.link.target) if text))
        self.status = ElidedLabel(status_text(self.link, self.state))
        self.status.setObjectName("muted")
        if self.state is not None and self.state.problem:
            self.status.setToolTip(self.state.problem)
        button = QPushButton("Open")
        button.setObjectName("primary")
        button.clicked.connect(lambda: self.asked.emit(OPEN, self.link))
        row = QHBoxLayout()
        row.addWidget(button, 1)
        if self.state is not None and self.state.waiting:
            newer = QPushButton("Update")
            newer.setToolTip("Bring the copy on this computer up to date with GitHub")
            newer.clicked.connect(lambda: self.asked.emit(UPDATE, self.link))
            row.addWidget(newer)
        row.addWidget(self._more_button())
        for widget in (shown, name, self.status):
            column.addWidget(widget)
        column.addLayout(row)

    def _picture(self, path: Optional[Path]) -> QPixmap:
        """The app's picture with rounded corners, or its icon or first letter on a plain tile."""
        ratio = self.devicePixelRatioF()
        tile = QPixmap(int(PICTURE_WIDTH * ratio), int(PICTURE_HEIGHT * ratio))
        tile.setDevicePixelRatio(ratio)
        tile.fill(Qt.GlobalColor.transparent)
        area = QRectF(0, 0, PICTURE_WIDTH, PICTURE_HEIGHT)
        shape = QPainterPath()
        shape.addRoundedRect(area, 5, 5)
        painter = QPainter(tile)
        painter.setRenderHints(QPainter.RenderHint.Antialiasing | QPainter.RenderHint.SmoothPixmapTransform)
        painter.setClipPath(shape)
        painter.fillRect(area, QColor(RAISED))
        photo = QPixmap(str(path)) if path is not None and path.exists() else QPixmap()
        if not photo.isNull():
            fitted = photo.scaled(tile.size(), Qt.AspectRatioMode.KeepAspectRatioByExpanding,
                                  Qt.TransformationMode.SmoothTransformation)
            fitted.setDevicePixelRatio(ratio)
            painter.drawPixmap(0, 0, fitted)
        elif self.link.kind == shelf.FILE:
            icon = QFileIconProvider().icon(QFileInfo(self.link.target))
            icon.paint(painter, (PICTURE_WIDTH - ICON_SIZE) // 2, (PICTURE_HEIGHT - ICON_SIZE) // 2,
                       ICON_SIZE, ICON_SIZE)
        else:
            font = painter.font()
            font.setPixelSize(ICON_SIZE)
            painter.setFont(font)
            painter.setPen(self.palette().text().color())
            painter.drawText(area, Qt.AlignmentFlag.AlignCenter, self.link.name[:1].upper())
        painter.end()
        return tile

    def _more_button(self) -> QToolButton:
        more = QToolButton()
        more.setText("⋯")
        more.setToolTip("Other ways to open it, rename it, or take it off this list")
        more.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
        menu = QMenu(more)
        choices = []
        if self.link.kind == shelf.WEB:
            choices.append(("Open in a browser tab", OPEN_TAB))
            if self.link.folder:
                choices.append(("Open the copy on this computer", OPEN_COPY))
        if self.link.folder or self.link.kind == shelf.FILE:
            choices.append(("Show its folder", SHOW_FOLDER))
        choices += [("Rename…", RENAME), ("Take off this list", TAKE_OFF)]
        for text, what in choices:
            menu.addAction(text, lambda what=what: self.asked.emit(what, self.link))
        more.setMenu(menu)
        return more
