"""The Hearth shell: one window, a sidebar of sub-apps, and nothing else.

Every tool is a package under ``hearth/apps``.  The shell discovers them at
start-up, builds each tool's screen the first time it is opened, and keeps a
broken tool from taking the others down with it.
"""
from __future__ import annotations

import logging
import sys
import traceback
from typing import Dict, List, Optional

from pathlib import Path

from PySide6.QtCore import Qt, QTimer
from PySide6.QtGui import QIcon, QPixmap
from PySide6.QtWidgets import (QApplication, QHBoxLayout, QLabel, QListWidget, QListWidgetItem,
                               QMainWindow, QMessageBox, QPlainTextEdit, QStackedWidget,
                               QVBoxLayout, QWidget)

from . import APP_NAME, __version__
from .core.layout import fit_to_screen
from .core.paths import data_dir
from .core.settings import Settings
from .core.subapp import SubApp, discover
from .core import stallwatch, wheelguard
from .core.theme import apply_theme

log = logging.getLogger("hearth")


class MainWindow(QMainWindow):
    def __init__(self, settings: Settings):
        super().__init__()
        self.settings = settings
        self.setWindowTitle(APP_NAME)
        self.resize(1500, 900)
        self._widgets: Dict[int, QWidget] = {}

        central = QWidget()
        row = QHBoxLayout(central)
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(0)

        side = QWidget()
        side.setFixedWidth(160)
        side_col = QVBoxLayout(side)
        side_col.setContentsMargins(0, 0, 0, 0)
        side_col.setSpacing(0)
        title = QLabel(APP_NAME)
        title.setObjectName("appTitle")
        logo = QLabel()
        logo.setObjectName("appTitle")
        icon_path = Path(__file__).with_name("icon.png")
        if icon_path.exists():
            dpr = self.devicePixelRatioF() or 1.0
            pix = QPixmap(str(icon_path)).scaled(int(34 * dpr), int(34 * dpr),
                                                 Qt.AspectRatioMode.KeepAspectRatio,
                                                 Qt.TransformationMode.SmoothTransformation)
            pix.setDevicePixelRatio(dpr)
            logo.setPixmap(pix)
        logo.setContentsMargins(14, 14, 0, 6)
        title.setContentsMargins(0, 14, 14, 6)
        head = QWidget()
        head.setObjectName("appHead")
        head_row = QHBoxLayout(head)
        head_row.setContentsMargins(0, 0, 0, 0)
        head_row.setSpacing(8)
        head_row.addWidget(logo)
        head_row.addWidget(title, 1)
        version = QLabel(f"version {__version__}")
        version.setObjectName("appVersion")
        self.sidebar = QListWidget()
        self.sidebar.setObjectName("sidebar")
        self.sidebar.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        side_col.addWidget(head)
        side_col.addWidget(version)
        side_col.addWidget(self.sidebar, 1)

        self.stack = QStackedWidget()
        row.addWidget(side)
        row.addWidget(self.stack, 1)
        self.setCentralWidget(central)
        self.statusBar().showMessage("Ready")

        self.apps, self.load_errors = discover(settings, self.set_status, self)
        for app in self.apps:
            item = QListWidgetItem(f"{app.icon}   {app.name}")
            item.setToolTip(app.description)
            self.sidebar.addItem(item)
        self.sidebar.currentRowChanged.connect(self._activate)

        geo = settings.get("shell.geometry")
        if isinstance(geo, list) and len(geo) == 4:
            try:
                self.setGeometry(*[int(v) for v in geo])
            except Exception:
                pass
        fit_to_screen(self)             # a size saved on a bigger monitor may not fit this one
        if settings.get("shell.maximized", True):
            self.setWindowState(self.windowState() | Qt.WindowState.WindowMaximized)

        if self.apps:
            last = settings.get("shell.last_app", "")
            start = next((i for i, a in enumerate(self.apps) if a.id == last), 0)
            self.sidebar.setCurrentRow(start)
        if self.load_errors:
            QTimer.singleShot(300, self._report_load_errors)

    # ---- for sub-apps
    def set_status(self, message: str) -> None:
        self.statusBar().showMessage(message)

    def open_app(self, app_id: str) -> Optional[SubApp]:
        for i, a in enumerate(self.apps):
            if a.id == app_id:
                self.sidebar.setCurrentRow(i)
                return a
        return None

    def widget_for(self, app_id: str) -> Optional[QWidget]:
        for i, a in enumerate(self.apps):
            if a.id == app_id:
                return self._widgets.get(i)
        return None

    # ---- internals
    def _activate(self, row: int) -> None:
        if row < 0 or row >= len(self.apps):
            return
        app = self.apps[row]
        if row not in self._widgets:
            try:
                widget = app.create_widget(self.stack)
            except Exception:
                log.exception("Could not open %s", app.name)
                widget = _error_page(app.name, traceback.format_exc())
            self._widgets[row] = widget
            self.stack.addWidget(widget)
        self.stack.setCurrentWidget(self._widgets[row])
        self.settings.set("shell.last_app", app.id)
        try:
            app.on_activate()
        except Exception:
            log.exception("on_activate failed for %s", app.name)

    def _report_load_errors(self) -> None:
        names = ", ".join(n for n, _ in self.load_errors)
        box = QMessageBox(self)
        box.setIcon(QMessageBox.Icon.Warning)
        box.setWindowTitle(APP_NAME)
        box.setText(f"These tools could not be loaded: {names}")
        box.setDetailedText("\n\n".join(t for _, t in self.load_errors))
        box.exec()

    def closeEvent(self, event) -> None:
        for app in self.apps:
            try:
                app.on_close()
            except Exception:
                log.exception("on_close failed for %s", app.name)
        self.settings.set("shell.maximized", bool(self.isMaximized()))
        if not self.isMaximized():
            g = self.geometry()
            self.settings.set("shell.geometry", [g.x(), g.y(), g.width(), g.height()])
        super().closeEvent(event)


def _error_page(name: str, details: str) -> QWidget:
    page = QWidget()
    col = QVBoxLayout(page)
    col.setContentsMargins(24, 24, 24, 24)
    head = QLabel(f"{name} couldn't start")
    head.setObjectName("h1")
    text = QPlainTextEdit(details)
    text.setReadOnly(True)
    col.addWidget(head)
    col.addWidget(QLabel("The other tools are unaffected. The details below say what went wrong."))
    col.addWidget(text, 1)
    return page


def setup_logging() -> str:
    path = data_dir() / "hearth.log"
    try:
        if path.exists() and path.stat().st_size > 2_000_000:
            path.unlink()
    except OSError:
        pass
    logging.basicConfig(filename=str(path), level=logging.INFO,
                        format="%(asctime)s %(levelname)s %(name)s: %(message)s")

    def hook(exc_type, exc, tb):
        log.error("Unhandled error", exc_info=(exc_type, exc, tb))
        sys.__excepthook__(exc_type, exc, tb)

    sys.excepthook = hook
    return str(path)


def create_app(argv: Optional[List[str]] = None) -> QApplication:
    app = QApplication.instance() or QApplication(argv if argv is not None else sys.argv)
    app.setApplicationName(APP_NAME)
    app.setOrganizationName(APP_NAME)
    icon = Path(__file__).with_name("icon.ico")
    if not icon.exists():
        icon = Path(__file__).with_name("icon.png")
    if icon.exists():
        app.setWindowIcon(QIcon(str(icon)))
    if sys.platform.startswith("win"):
        try:   # show Hearth's own icon in the taskbar rather than Python's
            import ctypes
            ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID("Hearth.Desktop")
        except Exception:
            pass
    apply_theme(app)
    wheelguard.install(app)
    stallwatch.install(app)
    return app


def main(argv: Optional[List[str]] = None) -> int:
    argv = list(sys.argv if argv is None else argv)
    setup_logging()
    app = create_app(argv)
    settings = Settings(data_dir() / "settings.json")
    window = MainWindow(settings)
    window.show()
    folder = next((a for a in argv[1:] if not a.startswith("-")), None)
    if folder:
        photos = window.open_app("photos")
        widget = window.widget_for("photos")
        if photos is not None and widget is not None:
            QTimer.singleShot(0, lambda: widget.open_folder(folder))
    return app.exec()
