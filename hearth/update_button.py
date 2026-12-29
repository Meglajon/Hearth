"""The update button at the foot of the sidebar: looks for a new version on GitHub, shows
what's new, installs it and restarts Hearth. The work itself is in core/updates.py."""
from __future__ import annotations

import logging
import subprocess
import sys
from pathlib import Path
from typing import Optional

from PySide6.QtCore import QTimer
from PySide6.QtWidgets import QApplication, QMessageBox, QPushButton, QWidget

from . import APP_NAME, __version__
from .core import taskbar, updates
from .core.job import Job
from .core.paths import data_dir
from .core.settings import Settings

log = logging.getLogger("hearth")

CHECK_AGAIN_MS = 6 * 60 * 60 * 1000     # Hearth is often left open for days
CLOSING_WAIT_MS = 1500                  # how long closing Hearth waits for a check
NEWEST_SHOWN = 8                        # changes listed before "and more"


class UpdateButton(QPushButton):
    """'Check for updates', which turns into 'Update to 1.15.0' when there is one."""

    def __init__(self, settings: Settings, parent: Optional[QWidget] = None):
        super().__init__(parent)
        self.settings = settings
        self.found: Optional[updates.Update] = None
        self.job: Optional[Job] = None
        self.is_installing = False
        self.setObjectName("updateButton")
        self._show_idle()
        self.clicked.connect(self._pressed)
        self.timer = QTimer(self)
        self.timer.setInterval(CHECK_AGAIN_MS)
        self.timer.timeout.connect(self.check_quietly)
        self.timer.start()

    def stop(self) -> None:
        """Called when Hearth closes. A check is abandoned; an update being installed is
        always allowed to finish."""
        self.timer.stop()
        if self.job is None or not self.job.isRunning():
            return
        if self.is_installing:
            self.job.wait()
        elif not self.job.wait(CLOSING_WAIT_MS):
            self.job.terminate()
            self.job.wait()

    # ===== what the button says
    def _show_idle(self) -> None:
        self.setText("Check for updates")
        self.setToolTip(f"You have {APP_NAME} {__version__}. Looks for a newer version on GitHub.")
        self._mark_ready(False)

    def _mark_ready(self, is_ready: bool) -> None:
        self.setProperty("ready", is_ready)
        self.style().unpolish(self)     # Qt only re-reads the style sheet when asked to
        self.style().polish(self)

    # ===== checking
    def check_quietly(self) -> None:
        """Look for an update without bothering anyone if there isn't one, or no internet."""
        self._start(lambda job: updates.find_update(), self._checked, lambda message: self._show_idle())

    def _pressed(self) -> None:
        if self.found:
            self._offer(self.found)
            return
        self.setText("Checking…")
        self._start(lambda job: updates.find_update(), self._checked_aloud, self._failed)

    def _start(self, work, done, failed) -> None:
        if self.job is not None and self.job.isRunning():
            return
        self.job = Job(work, self, worded_for_user=(updates.UpdateError,))
        self.job.finished_ok.connect(done)
        self.job.failed.connect(failed)
        self.job.start()

    def _checked(self, found: Optional[updates.Update]) -> None:
        self.found = found
        if found is None:
            self._show_idle()
            return
        self.setText(f"Update to {found.version}")
        self.setToolTip("A newer version of Hearth is ready. Click to see what's new.")
        self._mark_ready(True)

    def _checked_aloud(self, found: Optional[updates.Update]) -> None:
        self._checked(found)
        if found is None:
            QMessageBox.information(self, APP_NAME, f"You have the latest version, {__version__}.")
        else:
            self._offer(found)

    # ===== installing
    def _offer(self, found: updates.Update) -> None:
        listed = "\n".join(f"•  {change}" for change in found.changes[:NEWEST_SHOWN])
        more = "\n…and more" if len(found.changes) > NEWEST_SHOWN else ""
        box = QMessageBox(self)
        box.setWindowTitle(f"Update {APP_NAME}")
        box.setText(f"{APP_NAME} {found.version} is ready. You have {__version__}.")
        box.setInformativeText((f"What's new:\n{listed}{more}\n\n" if listed else "")
                               + "Your settings, photos, mail and parts library aren't touched. "
                                 "Hearth restarts when it's done.")
        update = box.addButton("Update now", QMessageBox.ButtonRole.AcceptRole)
        box.addButton("Later", QMessageBox.ButtonRole.RejectRole)
        box.exec()
        if box.clickedButton() is update:
            self._install()

    def _install(self) -> None:
        self.is_installing = True
        self.setEnabled(False)
        self.setText("Updating…")
        folder, backup = Path(taskbar.hearth_folder()), data_dir() / "previous version"
        self._start(lambda job: updates.install(folder, backup), self._installed, self._failed)

    def _installed(self, _nothing: object) -> None:
        self.is_installing = False
        self.setText("Restarting…")
        try:
            subprocess.Popen([taskbar.pythonw_for(sys.executable), "-m", "hearth"],
                             cwd=taskbar.hearth_folder())
        except OSError:
            log.exception("Couldn't restart Hearth")
            QMessageBox.information(self, APP_NAME, "Hearth is updated. Close it and open it again.")
            return
        self.window().close()
        QApplication.quit()

    def _failed(self, message: str) -> None:
        self.is_installing = False
        self.setEnabled(True)
        if self.found:
            self._checked(self.found)
        else:
            self._show_idle()
        QMessageBox.warning(self, APP_NAME, message)
