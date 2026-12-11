"""The thumbnail grid: a virtualised list that only ever paints what is on screen."""
from __future__ import annotations

from typing import Dict, List, Optional, Set

from PySide6.QtCore import QAbstractListModel, QModelIndex, QRect, QSize, Qt, Signal
from PySide6.QtGui import QColor, QFont, QPainter, QPen, QPixmap, QPolygon
from PySide6.QtCore import QPoint
from PySide6.QtWidgets import QAbstractItemView, QListView, QStyle, QStyledItemDelegate

from .meta import PhotoMeta
from .thumbs import ThumbStore

TILE_MIN, TILE_MAX, TILE_DEFAULT = 70, 400, 170
CAPTION_H = 18
PAD = 4

C_TILE = QColor("#26282c")
C_TILE_SEL = QColor("#2d4f7c")
C_BORDER_SEL = QColor("#4c9aff")
C_TEXT = QColor("#c9ccd1")
C_MUTED = QColor("#7d838c")
C_KEEP = QColor("#3fb96b")
C_REJECT = QColor("#e5534b")
C_BOOK = QColor("#4c9aff")
C_PLACEHOLDER = QColor("#303338")

MetaRole = Qt.ItemDataRole.UserRole


def caption_for(m: PhotoMeta) -> str:
    if m.taken is None:
        return ""
    if not m.time_known:
        return m.taken.strftime("%a %d %b %Y") + "  (time?)"
    text = m.taken.strftime("%a %d %b %Y  %H:%M")
    return text if m.date_source != "file" else text + " *"


def tooltip_for(m: PhotoMeta) -> str:
    source = {"exif": "camera timestamp", "video": "video timestamp",
              "filename": "date in the file name", "file": "file modified date (less reliable)"}
    lines = [m.name]
    if m.taken:
        lines.append(m.taken.strftime("%A %d %B %Y, %H:%M:%S") + f"  ({source.get(m.date_source, '')})")
    if m.width:
        lines.append(f"{m.width} × {m.height}   {m.size / 1e6:.1f} MB")
    else:
        lines.append(f"{m.size / 1e6:.1f} MB")
    lines.append(m.camera)
    return "\n".join(lines)


class PhotoModel(QAbstractListModel):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.items: List[PhotoMeta] = []
        self._rows: Dict[str, int] = {}

    def set_items(self, items: List[PhotoMeta]) -> None:
        self.beginResetModel()
        self.items = items
        self._rows = {m.path: i for i, m in enumerate(items)}
        self.endResetModel()

    def rowCount(self, parent=QModelIndex()) -> int:
        return 0 if parent.isValid() else len(self.items)

    def data(self, index, role=Qt.ItemDataRole.DisplayRole):
        if not index.isValid() or not (0 <= index.row() < len(self.items)):
            return None
        m = self.items[index.row()]
        if role == MetaRole:
            return m
        if role == Qt.ItemDataRole.ToolTipRole:
            return tooltip_for(m)
        return None

    def row_of(self, path: str) -> int:
        return self._rows.get(path, -1)

    def meta_at(self, row: int) -> Optional[PhotoMeta]:
        return self.items[row] if 0 <= row < len(self.items) else None

    def touch(self, path: str) -> None:
        row = self._rows.get(path, -1)
        if row >= 0:
            idx = self.index(row, 0)
            self.dataChanged.emit(idx, idx)

    def touch_all(self) -> None:
        if self.items:
            self.dataChanged.emit(self.index(0, 0), self.index(len(self.items) - 1, 0))


class PhotoDelegate(QStyledItemDelegate):
    def __init__(self, thumbs: ThumbStore, parent=None):
        super().__init__(parent)
        self.thumbs = thumbs
        self.tile = TILE_DEFAULT
        self.show_captions = True
        self.fast = False                       # quick scaling while the zoom slider moves
        self.in_book: Set[str] = set()
        self.is_offline = False                 # the library's drive is unplugged
        self._scaled: Dict[str, QPixmap] = {}
        self._scaled_key = None
        self._caption_font = QFont()
        self._caption_font.setPointSizeF(8.0)

    def cell_size(self) -> QSize:
        extra = CAPTION_H if self.show_captions else 0
        return QSize(self.tile + 2 * PAD + 4, self.tile + 2 * PAD + 4 + extra)

    def sizeHint(self, option, index) -> QSize:
        return self.cell_size()

    def clear_scaled(self) -> None:
        self._scaled.clear()

    def drop(self, path: str) -> None:
        self._scaled.pop(path, None)

    def _pixmap(self, m: PhotoMeta, box: QSize, dpr: float) -> Optional[QPixmap]:
        key = (box.width(), box.height(), dpr, self.fast)
        if key != self._scaled_key:
            self._scaled.clear()
            self._scaled_key = key
        pix = self._scaled.get(m.path)
        if pix is not None:
            return pix
        img = self.thumbs.get(m)
        if img is None:
            return None
        mode = (Qt.TransformationMode.FastTransformation if self.fast
                else Qt.TransformationMode.SmoothTransformation)
        target = QSize(max(1, int(box.width() * dpr)), max(1, int(box.height() * dpr)))
        scaled = img.scaled(target, Qt.AspectRatioMode.KeepAspectRatio, mode)
        pix = QPixmap.fromImage(scaled)
        pix.setDevicePixelRatio(dpr)
        if len(self._scaled) > 2500:
            self._scaled.clear()
        self._scaled[m.path] = pix
        return pix

    def paint(self, painter: QPainter, option, index) -> None:
        m = index.data(MetaRole)
        if m is None:
            return
        painter.save()
        try:
            self._paint(painter, option, m)
        finally:
            painter.restore()

    def _paint(self, painter: QPainter, option, m: PhotoMeta) -> None:
        cell = option.rect.adjusted(2, 2, -2, -2)
        selected = bool(option.state & QStyle.StateFlag.State_Selected)
        painter.fillRect(cell, C_TILE_SEL if selected else C_TILE)

        caption_h = CAPTION_H if self.show_captions else 0
        box = QRect(cell.left() + PAD, cell.top() + PAD,
                    cell.width() - 2 * PAD, cell.height() - 2 * PAD - caption_h)
        dpr = float(painter.device().devicePixelRatioF()) if painter.device() else 1.0

        drawn = box
        pix = self._pixmap(m, box.size(), dpr)
        if pix is not None:
            w = int(round(pix.width() / pix.devicePixelRatio()))
            h = int(round(pix.height() / pix.devicePixelRatio()))
            x = box.left() + (box.width() - w) // 2
            y = box.top() + (box.height() - h) // 2
            painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, not self.fast)
            painter.drawPixmap(x, y, pix)
            drawn = QRect(x, y, w, h)
            if m.kind == "video":
                self._draw_play(painter, drawn, small=True)
        else:
            painter.fillRect(box, C_PLACEHOLDER)
            if m.kind == "video":
                self._draw_play(painter, box, small=False)
            elif self.thumbs.failed(m.path):
                painter.setPen(C_MUTED)
                text = "not saved yet" if self.is_offline else "no preview"
                painter.drawText(box, Qt.AlignmentFlag.AlignCenter, text)

        if m.flag == -1:
            painter.fillRect(drawn, QColor(229, 83, 75, 90))
            self._badge(painter, drawn, C_REJECT, "✕", left=True)
        elif m.flag == 1:
            self._badge(painter, drawn, C_KEEP, "✓", left=True)
        if m.path in self.in_book:
            self._badge(painter, drawn, C_BOOK, "B", left=False)

        if self.show_captions:
            painter.setFont(self._caption_font)
            painter.setPen(C_TEXT if m.trusted else C_MUTED)
            cap = QRect(cell.left(), cell.bottom() - caption_h, cell.width(), caption_h)
            text = caption_for(m) if self.tile >= 120 else (m.taken.strftime("%a %H:%M") if m.taken else "")
            painter.drawText(cap, Qt.AlignmentFlag.AlignCenter, text)

        if selected:
            pen = QPen(C_BORDER_SEL)
            pen.setWidth(2)
            painter.setPen(pen)
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.drawRect(cell.adjusted(1, 1, -1, -1))

    def _badge(self, painter: QPainter, area: QRect, colour: QColor, text: str, left: bool) -> None:
        size = 18 if self.tile >= 110 else 13
        x = area.left() + 4 if left else area.right() - size - 3
        r = QRect(x, area.top() + 4, size, size)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(colour)
        painter.drawEllipse(r)
        painter.setPen(QColor("#ffffff"))
        f = QFont()
        f.setBold(True)
        f.setPointSizeF(8.5 if size >= 18 else 6.5)
        painter.setFont(f)
        painter.drawText(r, Qt.AlignmentFlag.AlignCenter, text)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, False)

    def _draw_play(self, painter: QPainter, box: QRect, small: bool) -> None:
        """A round play badge in the middle of a video's picture."""
        d = max(16, min(box.width(), box.height()) // (4 if small else 3))
        d = min(d, 64)
        cx, cy = box.center().x(), box.center().y()
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QColor(0, 0, 0, 140))
        painter.drawEllipse(QRect(cx - d // 2, cy - d // 2, d, d))
        s = d // 4
        tri = QPolygon([QPoint(cx - s + s // 3, cy - s), QPoint(cx - s + s // 3, cy + s),
                        QPoint(cx + s + s // 3, cy)])
        painter.setBrush(QColor("#ffffff"))
        painter.drawPolygon(tri)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, False)


def _code(key) -> int:
    try:
        return key
    except TypeError:
        return int(key.value)


_KEY_ACTIONS = {
    _code(Qt.Key.Key_X): "reject", _code(Qt.Key.Key_Delete): "reject",
    _code(Qt.Key.Key_K): "keep", _code(Qt.Key.Key_P): "keep",
    _code(Qt.Key.Key_U): "clear", _code(Qt.Key.Key_C): "book", _code(Qt.Key.Key_O): "external",
    _code(Qt.Key.Key_R): "rotate_cw", _code(Qt.Key.Key_L): "rotate_ccw",
    _code(Qt.Key.Key_S): "straighten",
    _code(Qt.Key.Key_Space): "open", _code(Qt.Key.Key_Return): "open",
    _code(Qt.Key.Key_Enter): "open",
}


class GridView(QListView):
    """Icon grid with keyboard culling keys and Ctrl+wheel zoom."""

    key_action = Signal(str)          # keep | reject | clear | book | open | external | rotate_* | straighten
    zoom_step = Signal(int)           # +1 / -1

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("grid")
        # List mode laid out left-to-right with wrapping looks the same as icon mode
        # but lays out large libraries much faster (all cells are the same size).
        self.setViewMode(QListView.ViewMode.ListMode)
        self.setFlow(QListView.Flow.LeftToRight)
        self.setResizeMode(QListView.ResizeMode.Adjust)
        self.setMovement(QListView.Movement.Static)
        self.setUniformItemSizes(True)
        self.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)
        self.setVerticalScrollMode(QAbstractItemView.ScrollMode.ScrollPerPixel)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.setWrapping(True)
        self.setSpacing(0)
        self.setMouseTracking(False)
        self.verticalScrollBar().setSingleStep(40)
        self.doubleClicked.connect(lambda _idx: self.key_action.emit("open"))

    def keyPressEvent(self, event) -> None:
        key = _code(event.key())
        mods = event.modifiers()
        plain = not (mods & (Qt.KeyboardModifier.ControlModifier | Qt.KeyboardModifier.AltModifier
                             | Qt.KeyboardModifier.MetaModifier))
        if plain and key in _KEY_ACTIONS:
            self.key_action.emit(_KEY_ACTIONS[key])
            event.accept()
            return
        if mods & Qt.KeyboardModifier.ControlModifier:
            if key in (_code(Qt.Key.Key_Plus), _code(Qt.Key.Key_Equal)):
                self.zoom_step.emit(1)
                event.accept()
                return
            if key == _code(Qt.Key.Key_Minus):
                self.zoom_step.emit(-1)
                event.accept()
                return
        super().keyPressEvent(event)

    def wheelEvent(self, event) -> None:
        if event.modifiers() & Qt.KeyboardModifier.ControlModifier:
            delta = event.angleDelta().y()
            if delta:
                self.zoom_step.emit(1 if delta > 0 else -1)
            event.accept()
            return
        super().wheelEvent(event)

    def selected_rows(self) -> List[int]:
        return sorted(i.row() for i in self.selectionModel().selectedIndexes())
