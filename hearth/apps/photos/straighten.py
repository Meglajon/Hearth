"""The Straighten window: turn a tilted photo by a small angle, with a grid to line up
the horizon, and see exactly what will be kept before saving."""
from __future__ import annotations

from PySide6.QtCore import QPointF, QRectF, Qt, Signal
from PySide6.QtGui import QColor, QImage, QPainter, QPainterPath, QPen, QPixmap, QTransform
from PySide6.QtWidgets import (QDialog, QDoubleSpinBox, QHBoxLayout, QLabel, QPushButton, QSlider,
                               QVBoxLayout, QWidget)

from .edit import crop_scale

MAX_ANGLE = 20.0


class StraightenCanvas(QWidget):
    def __init__(self, image: QImage, parent=None):
        super().__init__(parent)
        self.pix = QPixmap.fromImage(image)
        self.angle = 0.0
        self.setMinimumSize(640, 440)

    def set_angle(self, degrees: float) -> None:
        self.angle = degrees
        self.update()

    def paintEvent(self, _event) -> None:
        p = QPainter(self)
        p.fillRect(self.rect(), QColor("#141516"))
        p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, True)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        w, h = self.pix.width(), self.pix.height()
        if not w or not h:
            p.end()
            return
        # fit the unturned picture in the window, with a margin
        scale = min((self.width() - 40) / w, (self.height() - 40) / h)
        cx, cy = self.width() / 2, self.height() / 2
        t = QTransform()
        t.translate(cx, cy)
        t.rotate(self.angle)
        t.scale(scale, scale)
        t.translate(-w / 2, -h / 2)
        p.setTransform(t)
        p.drawPixmap(0, 0, self.pix)
        p.resetTransform()

        # what will be kept: same shape as the photo, no empty corners
        k = crop_scale(w, h, self.angle)
        kw, kh = w * scale * k, h * scale * k
        keep = QRectF(cx - kw / 2, cy - kh / 2, kw, kh)
        shade = QPainterPath()
        shade.addRect(QRectF(self.rect()))
        inner = QPainterPath()
        inner.addRect(keep)
        p.fillPath(shade.subtracted(inner), QColor(0, 0, 0, 150))

        grid = QPen(QColor(255, 255, 255, 110))
        grid.setWidthF(1.0)
        p.setPen(grid)
        for i in range(1, 6):                          # fine grid to line things up against
            x = keep.left() + keep.width() * i / 6
            y = keep.top() + keep.height() * i / 6
            p.drawLine(QPointF(x, keep.top()), QPointF(x, keep.bottom()))
            p.drawLine(QPointF(keep.left(), y), QPointF(keep.right(), y))
        edge = QPen(QColor("#ffffff"))
        edge.setWidthF(1.5)
        p.setPen(edge)
        p.drawRect(keep)
        p.end()


class StraightenDialog(QDialog):
    """Returns the chosen angle in degrees (positive = clockwise) via angle()."""

    saved = Signal(float)

    def __init__(self, image: QImage, name: str, parent=None):
        super().__init__(parent)
        self.setWindowTitle(f"Straighten - {name}")
        self.resize(1100, 820)
        col = QVBoxLayout(self)
        self.canvas = StraightenCanvas(image)
        col.addWidget(self.canvas, 1)

        row = QHBoxLayout()
        row.addWidget(QLabel("Turn"))
        self.slider = QSlider(Qt.Orientation.Horizontal)
        self.slider.setRange(int(-MAX_ANGLE * 10), int(MAX_ANGLE * 10))
        self.slider.setValue(0)
        self.slider.setToolTip("Drag until the horizon or a wall lines up with the grid.\n"
                               "Arrow keys nudge it by 0.1°, Page Up/Down by 1°.")
        self.spin = QDoubleSpinBox()
        self.spin.setRange(-MAX_ANGLE, MAX_ANGLE)
        self.spin.setDecimals(1)
        self.spin.setSingleStep(0.1)
        self.spin.setSuffix("°")
        reset = QPushButton("Reset")
        row.addWidget(self.slider, 1)
        row.addWidget(self.spin)
        row.addWidget(reset)
        col.addLayout(row)

        note = QLabel("Straightening crops the edges slightly (the bright frame shows what is kept) "
                      "and saves the photo again at high quality, keeping its date, camera and "
                      "location. The original goes to the Recycle Bin, so it can be restored.")
        if ".MP." in name.upper() or name.upper().endswith(".MP.JPG"):
            note.setText(note.text() + " This is a motion photo: the saved photo keeps the still "
                         "picture only; the moving clip stays with the original.")
        note.setWordWrap(True)
        note.setObjectName("muted")
        col.addWidget(note)
        buttons = QHBoxLayout()
        buttons.addStretch(1)
        cancel = QPushButton("Cancel")
        self.save_btn = QPushButton("Save straightened photo")
        self.save_btn.setObjectName("primary")
        self.save_btn.setEnabled(False)
        buttons.addWidget(cancel)
        buttons.addWidget(self.save_btn)
        col.addLayout(buttons)

        self.slider.valueChanged.connect(lambda v: self._set(v / 10.0, from_slider=True))
        self.spin.valueChanged.connect(lambda v: self._set(v, from_slider=False))
        reset.clicked.connect(lambda *_: self._set(0.0, from_slider=False))
        cancel.clicked.connect(lambda *_: self.reject())
        self.save_btn.clicked.connect(lambda *_: self.accept())
        self.slider.setFocus()

    def _set(self, degrees: float, from_slider: bool) -> None:
        degrees = round(max(-MAX_ANGLE, min(MAX_ANGLE, degrees)), 1)
        self.slider.blockSignals(True)
        self.spin.blockSignals(True)
        self.slider.setValue(int(round(degrees * 10)))
        self.spin.setValue(degrees)
        self.slider.blockSignals(False)
        self.spin.blockSignals(False)
        self.canvas.set_angle(degrees)
        self.save_btn.setEnabled(abs(degrees) >= 0.05)

    def angle(self) -> float:
        return round(self.spin.value(), 1)
