"""Stop the mouse wheel changing drop-downs, number boxes, date/time boxes and sliders
that you merely scroll past.

They only respond to the wheel after you have clicked into them.  Until then the
wheel passes straight through to whatever is behind them, so panels and lists
scroll as you'd expect.  Installed once for the whole application, so every tool
(and every dialog) gets it automatically.
"""
from __future__ import annotations

from PySide6.QtCore import QEvent, QObject, Qt
from PySide6.QtWidgets import QAbstractSpinBox, QComboBox, QSlider

GUARDED = (QComboBox, QAbstractSpinBox, QSlider)   # QAbstractSpinBox covers date, time and number boxes
_WHEEL = QEvent.Type.Wheel
_POLISH = QEvent.Type.Polish


class WheelGuard(QObject):
    def eventFilter(self, obj, event) -> bool:
        kind = event.type()
        if kind == _WHEEL:
            if isinstance(obj, GUARDED) and not obj.hasFocus():
                # Not ours to handle: ignoring it lets Qt pass the wheel on to the parent,
                # so the panel or list underneath scrolls instead.
                event.ignore()
                return True
        elif kind == _POLISH:
            if isinstance(obj, GUARDED):
                # The default lets the wheel itself give these boxes focus, which would
                # defeat the guard. Click or Tab still focus them.
                obj.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        return False


_installed = None


def install(app) -> WheelGuard:
    """Install once per application (calling again is harmless)."""
    global _installed
    if _installed is None:
        _installed = WheelGuard(app)
        app.installEventFilter(_installed)
    return _installed
