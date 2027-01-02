"""The Find designs window, a small program of its own beside Hearth:

    python -m hearth.apps.printing.find_window [words to search for]

It is separate because it holds a whole web browser. Inside Hearth's window that would crash
(wheelguard.py looks at every object in the program, which the browser can't survive), and a
fault in a web page could take Hearth with it. Hearth sees new parts by re-reading the library.
"""
from __future__ import annotations

import logging
import sys
import time
from typing import List, Optional

from PySide6.QtCore import QObject, Qt, Signal
from PySide6.QtGui import QIcon
from PySide6.QtNetwork import QLocalServer, QLocalSocket
from PySide6.QtWidgets import QApplication, QMessageBox, QVBoxLayout, QWidget
from shiboken6 import delete

from ... import APP_NAME
from ...core import taskbar
from ...core.paths import app_data_dir, app_icon_path
from ...core.settings import Settings
from ...core.subapp import AppContext
from ...core.theme import apply_theme
from . import parts
from .find_view import TITLE, FindDesigns

log = logging.getLogger("hearth.printing")

MEETING_PLACE = "hearth-find-designs"   # where a second copy finds the first
ANSWER_MS = 500                         # a first copy answers well within this
HEARD_MS = 3000                         # but it may be busy drawing a page before it reads


def pass_on(words: str, place: str = MEETING_PLACE) -> bool:
    """Give the words to a window that's already open, and have it come to the front. False
    when there isn't one."""
    socket = QLocalSocket()
    socket.connectToServer(place)
    if not socket.waitForConnected(ANSWER_MS):
        return False
    taskbar.let_another_window_forward()
    socket.write(words.encode("utf-8") + b"\n")
    socket.waitForBytesWritten(ANSWER_MS)
    socket.waitForReadyRead(HEARD_MS)       # leaving before it's read would lose it on Windows
    socket.disconnectFromServer()
    return True


class Doorbell(QObject):
    """Hears from later copies of this program. Emits `rung` with the words each was given."""

    rung = Signal(str)

    def __init__(self, parent: Optional[QObject] = None, place: str = MEETING_PLACE):
        super().__init__(parent)
        self.server = QLocalServer(self)
        self.server.setSocketOptions(QLocalServer.SocketOption.UserAccessOption)
        QLocalServer.removeServer(place)        # one left behind by a crash
        if not self.server.listen(place):
            log.warning("Find designs can't be reached by later copies: %s", self.server.errorString())
        self.server.newConnection.connect(self._answer)

    def _answer(self) -> None:
        """Read one caller's words, say so and let it go, all at once: keeping callers around to
        hear from later has crashed Qt."""
        socket = self.server.nextPendingConnection()
        if socket is None:
            return
        deadline = time.monotonic() + ANSWER_MS / 1000
        while not socket.canReadLine() and time.monotonic() < deadline:
            if not socket.waitForReadyRead(50):     # on Windows this can give up too soon
                time.sleep(0.01)
        words = bytes(socket.readLine()).decode("utf-8", "replace").strip()
        socket.write(b"heard\n")
        socket.waitForBytesWritten(ANSWER_MS)
        socket.close()
        delete(socket)
        self.rung.emit(words)


class FindWindow(QWidget):
    """Find designs as a window."""

    def __init__(self, ctx: AppContext):
        super().__init__()
        self.setWindowTitle(f"{TITLE} - {APP_NAME}")
        self.resize(1180, 820)
        self.find = FindDesigns(ctx, self)
        self.find.open_part.connect(self._open_part)
        self.ctx = ctx
        column = QVBoxLayout(self)
        column.setContentsMargins(0, 0, 0, 0)
        column.addWidget(self.find)

    def come_forward(self, words: str) -> None:
        """Show the window in front, looking for `words` if there are any."""
        self.setWindowState(self.windowState() & ~Qt.WindowState.WindowMinimized)
        self.show()
        self.raise_()
        self.activateWindow()
        if words:
            self.find.look_for(words)

    def _open_part(self, part_id: str) -> None:
        try:
            parts.start_workbench(sys.executable, self.ctx.data_dir, f"part={part_id}")
        except OSError:
            log.exception("Couldn't start Workbench")
            QMessageBox.warning(self, TITLE, "Workbench couldn't start. Open it from Hearth's 3D printing screen.")

    def closeEvent(self, event) -> None:
        self.find.stop()
        super().closeEvent(event)


def main(argv: Optional[List[str]] = None) -> int:
    """Open the window, or hand over to the one that's already open."""
    words = " ".join(argv if argv is not None else sys.argv[1:])
    folder = app_data_dir("printing")
    logging.basicConfig(filename=str(folder / "find-designs.log"), level=logging.INFO,
                        format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    taskbar.set_app_id()                        # the same taskbar button as Hearth
    QApplication.setAttribute(Qt.ApplicationAttribute.AA_ShareOpenGLContexts)   # the browser needs it
    app = QApplication(sys.argv[:1])
    if pass_on(words):
        return 0
    app.setApplicationName(APP_NAME)
    app.setWindowIcon(QIcon(str(app_icon_path())))
    apply_theme(app)
    # its own settings file: two programs writing Hearth's would lose each other's changes
    ctx = AppContext("printing", Settings(folder / "find-designs.json").scoped("find"), folder)
    window = FindWindow(ctx)
    bell = Doorbell(window)
    bell.rung.connect(window.come_forward)
    window.find.words.setText(words)
    window.find.start()                         # before it shows: adding a browser later makes it blink
    window.show()
    return app.exec()


if __name__ == "__main__":
    sys.exit(main())
