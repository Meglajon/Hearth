"""Layout helpers that keep every screen usable on small and scaled displays.

Shared by all tools:
  FlowLayout     a row of buttons that wraps onto a second line when it runs out of
                 room, instead of making the window wider than the screen
  ElidedLabel    a one-line label that shortens long text with "…" to fit, showing the
                 full text in its tooltip
  keep_together  a label and its control as one piece that never wraps apart
  fit_to_screen  keep a window's size and position on the screen it is shown on
"""
from __future__ import annotations

from typing import List, Optional

from PySide6.QtCore import QPoint, QRect, QSize, Qt
from PySide6.QtWidgets import QHBoxLayout, QLabel, QLayout, QLayoutItem, QSizePolicy, QWidget, QWidgetItem


class FlowLayout(QLayout):
    """Lays its widgets out left to right, starting a new row when one is full.

    The narrowest it ever needs to be is the width of its widest widget, so a long
    toolbar no longer sets a minimum width for the whole window.
    """

    def __init__(self, parent: Optional[QWidget] = None, spacing: int = 6) -> None:
        super().__init__(parent)
        self._items: List[QLayoutItem] = []
        self._gap = spacing

    # ---- QLayout's contract
    def addItem(self, item: QLayoutItem) -> None:
        self._items.append(item)

    def addWidget(self, widget: QWidget) -> None:      # noqa: N802 (Qt's name)
        """Add a widget at the end of the flow."""
        self.addChildWidget(widget)
        self.addItem(QWidgetItem(widget))
        self.invalidate()

    def addSpacing(self, size: int) -> None:            # noqa: N802 (Qt's name)
        """A fixed gap between two groups of widgets (dropped at the start of a row)."""
        spacer = QWidget()
        spacer.setFixedSize(size, 1)
        spacer.setObjectName("flowSpacer")
        self.addWidget(spacer)

    def count(self) -> int:
        return len(self._items)

    def itemAt(self, index: int) -> Optional[QLayoutItem]:
        return self._items[index] if 0 <= index < len(self._items) else None

    def takeAt(self, index: int) -> Optional[QLayoutItem]:
        return self._items.pop(index) if 0 <= index < len(self._items) else None

    def expandingDirections(self) -> Qt.Orientation:
        return Qt.Orientation(0)

    def hasHeightForWidth(self) -> bool:
        return True

    def heightForWidth(self, width: int) -> int:
        return self._arrange(QRect(0, 0, width, 0), move=False)

    def setGeometry(self, rect: QRect) -> None:
        super().setGeometry(rect)
        self._arrange(rect, move=True)

    def sizeHint(self) -> QSize:
        """Everything on one row."""
        m = self.contentsMargins()
        visible = [i for i in self._items if not i.isEmpty()]
        width = sum(i.sizeHint().width() for i in visible) + self._gap * max(0, len(visible) - 1)
        height = max((i.sizeHint().height() for i in visible), default=0)
        return QSize(width + m.left() + m.right(), height + m.top() + m.bottom())

    def minimumSize(self) -> QSize:
        """As narrow as the widest single widget."""
        m = self.contentsMargins()
        size = QSize()
        for item in self._items:
            if not item.isEmpty():
                size = size.expandedTo(item.minimumSize())
        return size + QSize(m.left() + m.right(), m.top() + m.bottom())

    # ---- placing the widgets
    def _arrange(self, rect: QRect, move: bool) -> int:
        """Place the widgets in rows within rect (or just measure). Returns the height."""
        m = self.contentsMargins()
        area = rect.adjusted(m.left(), m.top(), -m.right(), -m.bottom())
        rows: List[List[QLayoutItem]] = [[]]
        x = 0
        for item in self._items:
            if item.isEmpty():
                continue
            w = item.sizeHint().width()
            if rows[-1] and x + w > area.width():
                rows.append([])
                x = 0
            if not rows[-1] and _is_spacer(item):
                continue                            # a gap at the start of a row is pointless
            rows[-1].append(item)
            x += w + self._gap
        rows = [row for row in rows if row]
        y = area.y()
        for row in rows:
            row_h = max(i.sizeHint().height() for i in row)
            x = area.x()
            for item in row:
                hint = item.sizeHint()
                width = min(hint.width(), area.width())
                if move:                            # centred in the row's height
                    item.setGeometry(QRect(QPoint(x, y + (row_h - hint.height()) // 2),
                                           QSize(width, hint.height())))
                x += width + self._gap
            y += row_h + self._gap
        content = (y - self._gap - area.y()) if rows else 0
        return content + m.top() + m.bottom()


def _is_spacer(item: QLayoutItem) -> bool:
    w = item.widget()
    return w is not None and w.objectName() == "flowSpacer"


def flow_bar(name: str, margins: tuple = (8, 6, 8, 6)) -> tuple:
    """A toolbar widget whose buttons wrap onto more rows when needed.

    Returns (bar, layout). `name` is the object name the theme styles (e.g. "toolbar").
    """
    bar = QWidget()
    bar.setObjectName(name)
    flow = FlowLayout(bar)
    flow.setContentsMargins(*margins)
    policy = QSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Preferred)
    policy.setHeightForWidth(True)
    bar.setSizePolicy(policy)
    return bar, flow


def keep_together(*widgets: QWidget, spacing: int = 4) -> QWidget:
    """Wrap widgets that belong together (a label and its control) into one piece,
    so a FlowLayout never puts them on different rows."""
    group = QWidget()
    row = QHBoxLayout(group)
    row.setContentsMargins(0, 0, 0, 0)
    row.setSpacing(spacing)
    for w in widgets:
        row.addWidget(w)
    return group


class ElidedLabel(QLabel):
    """A one-line label that shortens long text with "…" rather than growing.

    It asks for at most `max_width` pixels, can shrink to `min_width`, and its tooltip
    always holds the full text.
    """

    def __init__(self, text: str = "", max_width: int = 360, min_width: int = 80,
                 parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self._full = ""
        self._max = max_width
        self.setMinimumWidth(min_width)
        self.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Fixed)
        self.setText(text)

    def setText(self, text: str) -> None:              # noqa: N802 (Qt's name)
        self._full = text or ""
        self.setToolTip(self._full if self._full else "")
        self.updateGeometry()
        self._show_fitted()

    def full_text(self) -> str:
        """The whole text, however much of it fits on screen."""
        return self._full

    def sizeHint(self) -> QSize:
        width = self.fontMetrics().horizontalAdvance(self._full) + 8
        return QSize(max(self.minimumWidth(), min(width, self._max)), super().sizeHint().height())

    def minimumSizeHint(self) -> QSize:
        return QSize(self.minimumWidth(), super().minimumSizeHint().height())

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        self._show_fitted()

    def showEvent(self, event) -> None:
        super().showEvent(event)
        self._show_fitted()             # the real width counts only from now on

    def _show_fitted(self) -> None:
        width = max(10, self.width() if self.isVisible() else self.sizeHint().width())
        shown = self.fontMetrics().elidedText(self._full, Qt.TextElideMode.ElideMiddle, width - 4)
        super().setText(shown)


def fit_to_screen(window: QWidget) -> None:
    """Keep a window no bigger than its screen's free area, and fully on it.

    Used at start-up: a size saved on a bigger monitor (or the default size) can be
    larger than a laptop screen, which leaves part of the window out of reach.
    """
    screen = window.screen()
    if screen is None:
        return
    free = screen.availableGeometry()
    geo = window.geometry()
    width = min(geo.width(), free.width())
    height = min(geo.height(), free.height())
    x = min(max(geo.x(), free.x()), free.right() - width + 1)
    y = min(max(geo.y(), free.y()), free.bottom() - height + 1)
    window.setGeometry(x, y, width, height)
