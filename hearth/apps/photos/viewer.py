"""The single-photo viewer: one photo fitted to the window, with keys for culling,
rotating and stepping through the grid."""
from __future__ import annotations

from typing import Optional

from PySide6.QtCore import QSize, Qt, Signal
from PySide6.QtGui import QColor, QImage, QPainter, QPixmap
from PySide6.QtWidgets import QPushButton, QStackedWidget, QVBoxLayout, QWidget

from ...core.layout import ElidedLabel, flow_bar
from .meta import PhotoMeta
from .qt_values import key_code
from .video import VIDEO_OK, VideoPlayer


class ImageCanvas(QWidget):
    """Paints one image, fitted to the widget."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self._image: Optional[QImage] = None
        self._pix: Optional[QPixmap] = None
        self._pix_key = None
        self.message = ""
        self.setMinimumSize(200, 150)

    def image(self) -> Optional[QImage]:
        return self._image

    def set_image(self, image: Optional[QImage], message: str = "") -> None:
        self._image = image if image is not None and not image.isNull() else None
        self._pix = None
        self.message = message
        self.update()

    def paintEvent(self, _event) -> None:
        p = QPainter(self)
        p.fillRect(self.rect(), QColor("#141516"))
        if self._image is None:
            if self.message:
                p.setPen(QColor("#9aa0a8"))
                p.drawText(self.rect(), Qt.AlignmentFlag.AlignCenter, self.message)
            p.end()
            return
        dpr = float(self.devicePixelRatioF())
        key = (self.width(), self.height(), dpr)
        if self._pix is None or self._pix_key != key:
            target = QSize(max(1, int(self.width() * dpr)), max(1, int(self.height() * dpr)))
            scaled = self._image.scaled(target, Qt.AspectRatioMode.KeepAspectRatio,
                                        Qt.TransformationMode.SmoothTransformation)
            self._pix = QPixmap.fromImage(scaled)
            self._pix.setDevicePixelRatio(dpr)
            self._pix_key = key
        w = int(round(self._pix.width() / dpr))
        h = int(round(self._pix.height() / dpr))
        p.drawPixmap((self.width() - w) // 2, (self.height() - h) // 2, self._pix)
        p.end()


class Viewer(QWidget):
    """Full-window view of one photo with culling keys. Emits what the user asks for."""

    closed = Signal()
    step = Signal(int)               # -1 previous, +1 next
    action = Signal(str)             # keep | reject | clear | book

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        col = QVBoxLayout(self)
        col.setContentsMargins(0, 0, 0, 0)
        col.setSpacing(0)
        bar, row = flow_bar("toolbar")          # wraps on a small screen
        back = QPushButton("←  Back to grid (Esc)")
        back.clicked.connect(lambda *_: self.closed.emit())
        prev_btn = QPushButton("◀")
        next_btn = QPushButton("▶")
        prev_btn.clicked.connect(lambda *_: self.step.emit(-1))
        next_btn.clicked.connect(lambda *_: self.step.emit(1))
        self.title = ElidedLabel("", max_width=520, min_width=120)
        self.title.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        keep = QPushButton("✓ Keep (K)")
        keep.setObjectName("keep")
        reject = QPushButton("✕ Reject (X)")
        reject.setObjectName("reject")
        clear = QPushButton("Clear (U)")
        book = QPushButton("Add to photo book (C)")
        turn_left = QPushButton("⟲ Rotate left")
        turn_left.setToolTip("Turn a quarter turn anticlockwise (L)")
        turn_right = QPushButton("Rotate right ⟳")
        turn_right.setToolTip("Turn a quarter turn clockwise (R)")
        level = QPushButton("Straighten… (S)")
        turn_left.clicked.connect(lambda *_: self.action.emit("rotate_ccw"))
        turn_right.clicked.connect(lambda *_: self.action.emit("rotate_cw"))
        level.clicked.connect(lambda *_: self.action.emit("straighten"))
        keep.clicked.connect(lambda *_: self.action.emit("keep"))
        reject.clicked.connect(lambda *_: self.action.emit("reject"))
        clear.clicked.connect(lambda *_: self.action.emit("clear"))
        book.clicked.connect(lambda *_: self.action.emit("book"))
        for b in (back, prev_btn, next_btn, keep, reject, clear, book, turn_left, turn_right, level):
            b.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        row.addWidget(back)
        row.addWidget(prev_btn)
        row.addWidget(next_btn)
        row.addWidget(self.title)
        row.addWidget(keep)
        row.addWidget(reject)
        row.addWidget(clear)
        row.addWidget(book)
        row.addSpacing(10)
        row.addWidget(turn_left)
        row.addWidget(turn_right)
        row.addWidget(level)
        self.canvas = ImageCanvas()
        self.stack = QStackedWidget()
        self.stack.addWidget(self.canvas)
        self.player = None
        if VIDEO_OK:
            self.player = VideoPlayer()
            self.player.failed.connect(self._video_failed)
            self.stack.addWidget(self.player)
        col.addWidget(bar)
        col.addWidget(self.stack, 1)
        self.path = ""
        self.is_video = False

    def show_photo(self, meta: PhotoMeta, quick: Optional[QImage], position: str,
                   in_book: bool, is_offline: bool = False, missing_text: str = "") -> None:
        """Show one photo: `quick` (its thumbnail) at once, the full picture when
        set_full_image() brings it. Offline, the thumbnail is all there is, and
        `missing_text` is shown when there isn't one."""
        self.path = meta.path
        mark = {1: "   ✓ KEEP", -1: "   ✕ REJECT"}.get(meta.flag, "")
        when = meta.taken.strftime("%A %d %B %Y, %H:%M") if meta.taken else ""
        book = "   [in photo book]" if in_book else ""
        saved = "   (saved preview - drive not plugged in)" if is_offline else ""
        self.title.setText(f"  {position}     {meta.name}     {when}{mark}{book}{saved}")
        self.is_video = meta.kind == "video"
        if is_offline:
            self.stop_video()
            self.stack.setCurrentWidget(self.canvas)
            self.canvas.set_image(quick, missing_text or "Loading…")
            return
        if self.is_video and self.player is not None:
            self.stack.setCurrentWidget(self.player)
            self.player.load(meta.path, autoplay=True)
            return
        self.stop_video()
        self.stack.setCurrentWidget(self.canvas)
        if self.is_video:
            self.canvas.set_image(quick, "Video - press O to play it in your default player")
        else:
            self.canvas.set_image(quick, "Loading…")

    def stop_video(self) -> None:
        if self.player is not None:
            self.player.release()

    def _video_failed(self, path: str, message: str) -> None:
        if path == self.path:
            self.player.release()
            self.stack.setCurrentWidget(self.canvas)
            self.canvas.set_image(None, f"{message}\nPress O to open it in your default player.")

    def set_full_image(self, path: str, image: QImage) -> None:
        if path == self.path and not image.isNull():
            self.canvas.set_image(image)

    def keyPressEvent(self, event) -> None:
        key = event.key()
        table = {
            key_code(Qt.Key.Key_Escape): lambda: self.closed.emit(),
            key_code(Qt.Key.Key_Return): lambda: self.closed.emit(),
            key_code(Qt.Key.Key_Enter): lambda: self.closed.emit(),
            key_code(Qt.Key.Key_Space): self._space,
            key_code(Qt.Key.Key_Right): lambda: self.step.emit(1),
            key_code(Qt.Key.Key_Down): lambda: self.step.emit(1),
            key_code(Qt.Key.Key_Left): lambda: self.step.emit(-1),
            key_code(Qt.Key.Key_Up): lambda: self.step.emit(-1),
            key_code(Qt.Key.Key_Backspace): lambda: self.step.emit(-1),
            key_code(Qt.Key.Key_K): lambda: self.action.emit("keep"),
            key_code(Qt.Key.Key_P): lambda: self.action.emit("keep"),
            key_code(Qt.Key.Key_X): lambda: self.action.emit("reject"),
            key_code(Qt.Key.Key_Delete): lambda: self.action.emit("reject"),
            key_code(Qt.Key.Key_U): lambda: self.action.emit("clear"),
            key_code(Qt.Key.Key_C): lambda: self.action.emit("book"),
            key_code(Qt.Key.Key_O): lambda: self.action.emit("external"),
            key_code(Qt.Key.Key_R): lambda: self.action.emit("rotate_cw"),
            key_code(Qt.Key.Key_L): lambda: self.action.emit("rotate_ccw"),
            key_code(Qt.Key.Key_S): lambda: self.action.emit("straighten"),
        }
        fn = table.get(key_code(key))
        if fn:
            fn()
            event.accept()
        else:
            super().keyPressEvent(event)

    def _space(self) -> None:
        if self.is_video and self.player is not None and self.player.path:
            self.player.toggle()            # Space plays/pauses a video
        else:
            self.step.emit(1)

    def wheelEvent(self, event) -> None:
        delta = event.angleDelta().y()
        if delta:
            self.step.emit(-1 if delta > 0 else 1)
        event.accept()
