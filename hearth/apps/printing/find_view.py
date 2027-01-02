"""The Find designs screen: browse a 3D printing site, and keep what you download there.

find_window.py shows it, in a program of its own; see there for why it isn't inside Hearth."""
from __future__ import annotations

import logging
import shutil
from typing import Callable, List, Optional

from PySide6.QtCore import Qt, QUrl, Signal
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import (QComboBox, QHBoxLayout, QLabel, QLineEdit, QMessageBox, QPushButton,
                               QStackedLayout, QVBoxLayout, QWidget)

from ...core.choose import ChooseDialog
from ...core.gitcopy import UpdateError
from ...core.job import Job
from ...core.layout import flow_bar
from ...core.subapp import AppContext
from . import finds, webengine
from .finds import Added, Download, FindError

log = logging.getLogger("hearth.printing")

TITLE = "Find designs"
TIP = ("Found one you like? Press the site's own Download button. It goes straight into your parts library "
       "instead of the Downloads folder.")


class FindDesigns(QWidget):
    """A design site, and a strip underneath that says what was added to the library."""

    open_part = Signal(str)             # the user wants this part open in Workbench

    def __init__(self, ctx: AppContext, parent: Optional[QWidget] = None):
        super().__init__(parent)
        self.ctx = ctx
        self.browser = None             # a web_page.SiteBrowser, once it's wanted and possible
        self.job: Optional[Job] = None
        self.waiting: List[Download] = []
        self.last_part = ""
        self._build_ui()
        self._wire()

    def _build_ui(self) -> None:
        column = QVBoxLayout(self)
        column.setContentsMargins(0, 0, 0, 0)
        column.setSpacing(0)
        bar, row = flow_bar("toolbar")
        self.site_box = QComboBox()
        for site in finds.SITES:
            self.site_box.addItem(site.name, site)
        self.site_box.setCurrentText(self.ctx.settings.get("site", finds.SITES[0].name))
        self.words = QLineEdit()
        self.words.setPlaceholderText("What would you like to print?")
        self.words.setMinimumWidth(240)
        self.words.setClearButtonEnabled(True)
        self.search_button = QPushButton("Search")
        self.search_button.setObjectName("primary")
        self.back_button = QPushButton("Back")
        self.home_button = QPushButton("Front page")
        self.outside_button = QPushButton("Open in my browser")
        self.outside_button.setToolTip("Shows this page in your usual browser. Downloads there don't come "
                                       "here by themselves: use Open a design in Workbench for those.")
        for piece in (self.site_box, self.words, self.search_button, self.back_button, self.home_button,
                      self.outside_button):
            row.addWidget(piece)
        column.addWidget(bar)
        self.stack = QStackedLayout()
        self.stack.addWidget(self._build_fetch_panel())
        column.addLayout(self.stack, 1)
        column.addWidget(self._build_strip())

    def _build_fetch_panel(self) -> QWidget:
        panel = QWidget()
        column = QVBoxLayout(panel)
        column.setContentsMargins(36, 30, 36, 30)
        heading = QLabel("One thing to fetch first")
        heading.setObjectName("h2")
        why = QLabel("To show design sites, Hearth needs a web browser part. It is a one-off download of "
                     f"{webengine.DOWNLOAD_SIZE}, and comes from the same place as the rest of Hearth's parts.")
        why.setObjectName("muted")
        why.setWordWrap(True)
        self.fetch_button = QPushButton("Get it now")
        self.fetch_button.setObjectName("primary")
        column.addStretch(1)
        for piece in (heading, why):
            column.addWidget(piece)
        column.addSpacing(8)
        column.addWidget(self.fetch_button, 0, Qt.AlignmentFlag.AlignLeft)
        column.addStretch(2)
        return panel

    def _build_strip(self) -> QWidget:
        strip = QWidget()
        strip.setObjectName("actionbar")
        row = QHBoxLayout(strip)
        row.setContentsMargins(12, 8, 12, 8)
        self.message = QLabel(TIP)
        self.message.setWordWrap(True)
        self.message.setTextFormat(Qt.TextFormat.PlainText)     # names come from web pages
        self.part_button = QPushButton("Open in Workbench")
        self.part_button.setObjectName("primary")
        self.part_button.setToolTip("Choose its size and settings, and put it on the SD card.")
        self.part_button.hide()
        row.addWidget(self.message, 1)
        row.addWidget(self.part_button)
        return strip

    def _wire(self) -> None:
        self.search_button.clicked.connect(self.search)
        self.words.returnPressed.connect(self.search)
        self.site_box.activated.connect(self._site_chosen)
        self.back_button.clicked.connect(lambda: self.browser and self.browser.view.back())
        self.home_button.clicked.connect(lambda: self._go(self._site().home))
        self.outside_button.clicked.connect(self.open_outside)
        self.fetch_button.clicked.connect(self.fetch_browser)
        self.part_button.clicked.connect(lambda: self.open_part.emit(self.last_part))

    # ===== the site
    def start(self) -> None:
        """Show the site, or what has to be fetched first. Called when the window opens, and after fetching it."""
        if self.browser is not None:
            return
        is_ready = webengine.is_ready()
        for piece in (self.search_button, self.words, self.back_button, self.home_button):
            piece.setEnabled(is_ready)
        self.message.setText(TIP if is_ready else "")
        if is_ready:
            self._make_browser()

    def _make_browser(self) -> None:
        try:
            from .web_page import SiteBrowser
            browser = SiteBrowser(self.ctx.data_dir, self)
        except Exception:
            log.exception("The web browser part won't start")
            self._say("The web browser part won't start. Close this window and open it again. "
                      "Until then, Open in my browser still works.")
            return
        browser.caught.connect(self._caught)
        browser.told.connect(self._say)
        self.browser = browser
        self.stack.addWidget(browser)
        self.stack.setCurrentWidget(browser)
        self._go(finds.address_for(self._site(), self.words.text()))

    def _site(self) -> finds.Site:
        return self.site_box.currentData()

    def _site_chosen(self) -> None:
        self.ctx.settings.set("site", self._site().name)
        self.search()

    def search(self) -> None:
        """Look for what's typed on the chosen site; with nothing typed, its front page."""
        self._go(finds.address_for(self._site(), self.words.text()))

    def look_for(self, words: str) -> None:
        """Search the chosen site for `words`."""
        self.words.setText(words)
        self.search()

    def _go(self, address: str) -> None:
        if self.browser is not None:
            self.browser.go(address)

    def open_outside(self) -> None:
        """Show the same page in the user's usual browser."""
        address = self.browser.address() if self.browser else finds.address_for(self._site(), self.words.text())
        QDesktopServices.openUrl(QUrl(address))

    # ===== the strip
    def _say(self, message: str, part_id: str = "") -> None:
        self.message.setText(message or TIP)
        self.last_part = part_id
        self.part_button.setVisible(bool(part_id))

    # ===== adding to the library
    def _caught(self, download: Download) -> None:
        self.waiting.append(download)
        self._add_next()

    def _add_next(self) -> None:
        if self.job is not None or not self.waiting:
            return
        download = self.waiting.pop(0)
        try:
            only = self._choose_pieces(download)
        except FindError as error:
            self._say(str(error))
            self._tidy(download)
            return
        if only == []:
            self._say(f"{download.title} wasn't added.")
            self._tidy(download)
            return
        self._say(f"Adding {download.title} to your library…")
        self._run(lambda job: finds.add_to_library(download, only), self._added,
                  lambda message: self._say(message), lambda: self._tidy(download))

    def _choose_pieces(self, download: Download) -> Optional[List[str]]:
        """Which designs in a ZIP to keep. None means all there is."""
        if download.file.suffix.lower() != ".zip":
            return None
        pieces = finds.pieces_in_zip(download.file)
        if not pieces:
            raise FindError("There are no 3D designs in that download.")
        if len(pieces) == 1:
            return pieces
        dialog = ChooseDialog(TITLE, f"{download.title} comes in {len(pieces)} pieces. Tick the ones to keep.",
                              [(piece.split("/")[-1], piece) for piece in pieces], self)
        return dialog.chosen() if dialog.exec() else []

    def _added(self, result: Added) -> None:
        what = result.names[0] if len(result.names) == 1 else f"{len(result.names)} pieces"
        verb = "is" if len(result.names) == 1 else "are"
        self._say(f"{what} {verb} in your library." + (f" But {result.problem}" if result.problem else ""),
                  result.part_id)

    def _tidy(self, download: Download) -> None:
        shutil.rmtree(download.file.parent, ignore_errors=True)     # Hearth's own temporary folder

    # ===== background work
    def _run(self, work: Callable[[Job], object], done: Callable, failed: Callable[[str], None],
             afterwards: Callable[[], None]) -> None:
        self.job = Job(work, self, worded_for_user=(FindError, UpdateError))
        self.job.finished_ok.connect(done)
        self.job.failed.connect(failed)

        def ended() -> None:
            self.job.deleteLater()
            self.job = None
            afterwards()
            self._add_next()
        self.job.finished.connect(ended)
        self.job.start()

    def fetch_browser(self) -> None:
        """Download the web browser part, then show the site."""
        if self.job is not None:
            return
        self.fetch_button.setEnabled(False)
        self.fetch_button.setText("Downloading… this takes a few minutes")
        self._run(lambda job: webengine.fetch(), lambda _nothing: self.start(),
                  lambda message: QMessageBox.warning(self, TITLE, message), self._fetch_ended)

    def _fetch_ended(self) -> None:
        self.fetch_button.setEnabled(True)
        self.fetch_button.setText("Get it now")

    def stop(self) -> None:
        """The window is closing: let a part being added finish, then put the web page away."""
        if self.job is not None:
            self.job.wait()
        if self.browser is not None:
            self.browser.stop()
