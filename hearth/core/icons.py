"""Pictures for the shell and the Home page: the Hearth logo and each tool's icon, drawn
sharp on high-DPI screens. (The pictures themselves come from hearth/make_icons.py.)"""
from __future__ import annotations

from pathlib import Path
from typing import Optional

from PySide6.QtCore import QSize, Qt
from PySide6.QtGui import QIcon, QPixmap


def scaled_pixmap(path: Path, size: int, device_pixel_ratio: float = 1.0) -> QPixmap:
    """The picture at `path`, smoothly scaled to `size` logical pixels for this screen."""
    ratio = device_pixel_ratio or 1.0
    pixmap = QPixmap(str(path)).scaled(int(size * ratio), int(size * ratio),
                                       Qt.AspectRatioMode.KeepAspectRatio,
                                       Qt.TransformationMode.SmoothTransformation)
    pixmap.setDevicePixelRatio(ratio)
    return pixmap


def tool_icon(app) -> Optional[QIcon]:
    """A tool's icon.png as a QIcon, or None when it only has an emoji."""
    path = app.icon_path()
    if path is None:
        return None
    icon = QIcon(str(path))
    # without this Qt tints the highlighted sidebar row's picture until it looks faded
    icon.addFile(str(path), QSize(), QIcon.Mode.Selected)
    return icon
