"""Shared test helpers: the Qt application and the Photos screen on a sample library."""
from __future__ import annotations

import os
import shutil
import tempfile
import time
from pathlib import Path

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")


def _use_real_letters() -> None:
    """Give the hidden test screen Windows' own font. Without one every letter is drawn as a
    wide box, and nothing seems to fit. Just the one font: loading them all takes seconds."""
    fonts = Path(tempfile.gettempdir()) / "hearth-test-fonts"
    fonts.mkdir(exist_ok=True)
    for name in ("segoeui.ttf", "segoeuib.ttf"):
        source = Path(os.environ.get("WINDIR", r"C:\Windows")) / "Fonts" / name
        if source.exists() and not (fonts / name).exists():
            shutil.copy(source, fonts / name)
    os.environ.setdefault("QT_QPA_FONTDIR", str(fonts))


if os.name == "nt":
    _use_real_letters()


def _allow_web_pages() -> None:
    """As the real Hearth does: web pages can only be shown if this is set before the app exists."""
    from PySide6.QtCore import QCoreApplication, Qt

    if QCoreApplication.instance() is None:
        QCoreApplication.setAttribute(Qt.ApplicationAttribute.AA_ShareOpenGLContexts)


@pytest.fixture(scope="session", autouse=True)
def _web_pages_allowed():
    try:
        _allow_web_pages()
    except ImportError:
        pass                            # no Qt here: the tests that need it are skipped


@pytest.fixture(scope="module")
def app():
    QtWidgets = pytest.importorskip("PySide6.QtWidgets")
    return QtWidgets.QApplication.instance() or QtWidgets.QApplication([])


def wait_for(app, until, seconds: float = 20.0) -> bool:
    """Let Qt run until `until()` is true; False if it took longer than `seconds`."""
    end = time.time() + seconds
    while time.time() < end:
        app.processEvents()
        if until():
            return True
        time.sleep(0.01)
    return False


@pytest.fixture
def photos(app, tmp_path, monkeypatch):
    """The Photos screen showing the sample library on a pretend external drive, with
    previews saved and a photo book called Holiday."""
    from PySide6.QtWidgets import QMessageBox

    from hearth.apps.photos.sample import build_library
    from hearth.apps.photos.view import PhotosWidget
    from hearth.core.settings import ScopedSettings, Settings
    from hearth.core.subapp import AppContext

    told = []
    monkeypatch.setattr(QMessageBox, "information", lambda *a, **k: told.append(a[2]))
    monkeypatch.setattr(QMessageBox, "warning", lambda *a, **k: told.append(a[2]))
    lib = str(tmp_path / "drive" / "Photos")
    build_library(lib)
    book = tmp_path / "Photo Books" / "Holiday"
    book.mkdir(parents=True)
    settings = ScopedSettings(Settings(tmp_path / "settings.json"), "photos")
    settings.set("books", [str(book)])
    settings.set("book", str(book))
    status = []
    ctx = AppContext("photos", settings, tmp_path / "data", set_status=status.append)
    widget = PhotosWidget(ctx)
    widget.told, widget.status, widget.lib, widget.book_dir = told, status, lib, str(book)
    widget.open_folder(lib)
    assert wait_for(app, lambda: widget.scan is not None and not widget.scan.isRunning()
                    and widget.items)
    app.processEvents()
    assert wait_for(app, lambda: widget.thumbs.pending_count() == 0 and not widget.previews_busy())
    app.processEvents()                             # previews saved
    yield widget
    widget.shutdown()
