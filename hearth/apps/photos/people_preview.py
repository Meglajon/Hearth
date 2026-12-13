"""The photo beside the faces in the People window, with the chosen face outlined.

A screen widget. Its size never depends on the photo shown: it fills the room the
window gives it and scales each photo to fit, so moving from a tall photo to a wide
one doesn't make the window's columns jump about.
"""
from __future__ import annotations

from typing import Optional, Tuple

from PySide6.QtCore import QRectF, QSize, Qt
from PySide6.QtGui import QColor, QImage, QPainter, QPen
from PySide6.QtWidgets import QSizePolicy, QWidget

FACE_OUTLINE = "#ffcc33"
BACKGROUND = "#1b1d21"
TEXT_COLOUR = "#9aa0a8"

Box = Tuple[float, float, float, float]     # x, y, width, height as parts of the photo (0-1)


def fit_rect(image_size: QSize, room: QSize) -> QRectF:
    """Where a picture of `image_size` goes to fill `room` as far as it can without
    being cropped or stretched, centred."""
    if image_size.isEmpty() or room.isEmpty():
        return QRectF()
    scale = min(room.width() / image_size.width(), room.height() / image_size.height())
    width, height = image_size.width() * scale, image_size.height() * scale
    return QRectF((room.width() - width) / 2, (room.height() - height) / 2, width, height)


class FacePhoto(QWidget):
    """A photo with one face outlined, or a line of text when there's no photo."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self._image: Optional[QImage] = None
        self._box: Optional[Box] = None
        self._text = ""
        self.setMinimumSize(200, 180)
        # Ignored: the photo never asks for more room, so the columns stay where you put them
        self.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Ignored)

    def sizeHint(self) -> QSize:
        return QSize(300, 320)

    def show_photo(self, image: QImage, box: Optional[Box]) -> None:
        """Show a photo, outlining the face at `box`."""
        self._image, self._box, self._text = image, box, ""
        self.update()

    def show_text(self, text: str) -> None:
        """Show words instead of a photo (or nothing, with "")."""
        self._image, self._box, self._text = None, None, text
        self.update()

    def text(self) -> str:
        return self._text

    def has_photo(self) -> bool:
        return self._image is not None

    def paintEvent(self, event) -> None:            # noqa: N802 (Qt's name)
        painter = QPainter(self)
        painter.fillRect(self.rect(), QColor(BACKGROUND))
        if self._image is None or self._image.isNull():
            painter.setPen(QColor(TEXT_COLOUR))
            painter.drawText(self.rect().adjusted(12, 12, -12, -12),
                             Qt.AlignmentFlag.AlignCenter | Qt.TextFlag.TextWordWrap, self._text)
            return
        painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
        target = fit_rect(self._image.size(), self.size())
        painter.drawImage(target, self._image)
        if self._box is not None:
            x, y, w, h = self._box
            painter.setPen(QPen(QColor(FACE_OUTLINE), 3))
            painter.drawRect(QRectF(target.x() + x * target.width(), target.y() + y * target.height(),
                                    w * target.width(), h * target.height()))
