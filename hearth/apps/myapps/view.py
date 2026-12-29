"""The My apps screen: a card for each app, and ways to add more."""
from __future__ import annotations

import logging
import os
from pathlib import Path
from typing import List, Optional

from PySide6.QtCore import QFileInfo, Qt, QUrl
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import (QDialog, QDialogButtonBox, QFileDialog, QFileIconProvider, QFrame,
                               QHBoxLayout, QInputDialog, QLabel, QListWidget, QListWidgetItem, QMenu,
                               QMessageBox, QPushButton, QScrollArea, QToolButton, QVBoxLayout, QWidget)

from ...core.job import Job
from ...core.layout import ElidedLabel, FlowLayout
from ...core.paths import documents_dir
from ...core.subapp import AppContext
from ...core.taskbar import hearth_folder
from . import shelf
from .shelf import AppLink

log = logging.getLogger("hearth.myapps")

CARD_WIDTH = 236                    # pixels
ICON_SIZE = 32                      # pixels
TITLE = "My apps"


class ChooseDialog(QDialog):
    """Ticks to choose which of the apps found should go on the list."""

    def __init__(self, found: List[AppLink], parent: Optional[QWidget] = None):
        super().__init__(parent)
        self.setWindowTitle("Find my apps")
        self.resize(560, 420)
        column = QVBoxLayout(self)
        column.addWidget(QLabel("Tick the ones to show in Hearth."))
        self.list = QListWidget()
        for link in found:
            item = QListWidgetItem(f"{link.name}\n{link.target}")
            item.setData(Qt.ItemDataRole.UserRole, link)
            item.setFlags(item.flags() | Qt.ItemFlag.ItemIsUserCheckable)
            item.setCheckState(Qt.CheckState.Checked)
            self.list.addItem(item)
        column.addWidget(self.list, 1)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Cancel)
        buttons.addButton("Add these", QDialogButtonBox.ButtonRole.AcceptRole)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        column.addWidget(buttons)

    def chosen(self) -> List[AppLink]:
        """The apps left ticked."""
        items = [self.list.item(row) for row in range(self.list.count())]
        return [item.data(Qt.ItemDataRole.UserRole) for item in items
                if item.checkState() == Qt.CheckState.Checked]


class MyAppsWidget(QWidget):
    """The user's own apps, each with a button to open it."""

    def __init__(self, ctx: AppContext, parent: Optional[QWidget] = None):
        super().__init__(parent)
        self.ctx = ctx
        self.job: Optional[Job] = None
        self.links = shelf.load(ctx.settings.get("apps", []))
        self._build_ui()
        self._wire()
        self._show_cards()

    def _build_ui(self) -> None:
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        outer.addWidget(scroll)
        body = QWidget()
        scroll.setWidget(body)
        column = QVBoxLayout(body)
        column.setContentsMargins(36, 30, 36, 30)
        column.setSpacing(14)
        title = QLabel(TITLE)
        title.setObjectName("h1")
        intro = QLabel("Your other programs, games and web pages. Each opens in its own window.")
        intro.setObjectName("muted")
        intro.setWordWrap(True)
        self.find_button = QPushButton("Find my apps")
        self.find_button.setObjectName("primary")
        self.find_button.setToolTip("Looks in Documents\\GitHub, and at the web pages on your GitHub account.")
        self.file_button = QPushButton("Add a program…")
        self.web_button = QPushButton("Add a web page…")
        buttons = QHBoxLayout()
        for button in (self.find_button, self.file_button, self.web_button):
            buttons.addWidget(button)
        buttons.addStretch(1)
        self.empty = QLabel("Nothing here yet. Find my apps looks for them for you.")
        self.empty.setObjectName("muted")
        self.cards = QWidget()
        self.flow = FlowLayout(self.cards, spacing=14)
        self.flow.setContentsMargins(0, 0, 0, 0)
        column.addWidget(title)
        column.addWidget(intro)
        column.addLayout(buttons)
        column.addWidget(self.empty)
        column.addWidget(self.cards)
        column.addStretch(1)

    def _wire(self) -> None:
        self.find_button.clicked.connect(self.find_apps)
        self.file_button.clicked.connect(self.add_file)
        self.web_button.clicked.connect(self.add_web_page)

    # ===== the cards
    def _set_links(self, links: List[AppLink]) -> None:
        self.links = links
        self.ctx.settings.set("apps", shelf.dump(links))
        self._show_cards()

    def _show_cards(self) -> None:
        while self.flow.count():
            card = self.flow.takeAt(0).widget()
            card.hide()
            card.deleteLater()
        for link in self.links:
            self.flow.addWidget(self._card(link))
        self.empty.setVisible(not self.links)
        self.cards.setVisible(bool(self.links))
        self.cards.updateGeometry()

    def _card(self, link: AppLink) -> QFrame:
        card = QFrame()
        card.setObjectName("card")
        card.setFixedWidth(CARD_WIDTH)
        column = QVBoxLayout(card)
        column.setContentsMargins(12, 12, 12, 12)
        picture = QLabel("🌐")
        picture.setStyleSheet("font-size: 24px;")
        if link.kind == shelf.FILE:
            icon = QFileIconProvider().icon(QFileInfo(link.target))
            picture.setPixmap(icon.pixmap(ICON_SIZE, ICON_SIZE))
        picture.setFixedSize(ICON_SIZE + 6, ICON_SIZE)      # so that every card is the same height
        name = ElidedLabel(link.name)
        name.setObjectName("h2")
        name.setToolTip(link.target)
        button = QPushButton("Open")
        button.setObjectName("primary")
        button.clicked.connect(lambda: self.open_app(link))
        top, bottom = QHBoxLayout(), QHBoxLayout()
        top.addWidget(picture)
        top.addWidget(name, 1)
        bottom.addWidget(button, 1)
        bottom.addWidget(self._more_button(link))
        column.addLayout(top)
        column.addLayout(bottom)
        return card

    def _more_button(self, link: AppLink) -> QToolButton:
        more = QToolButton()
        more.setText("⋯")
        more.setToolTip("Rename, or take off this list")
        more.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
        menu = QMenu(more)
        menu.addAction("Rename…", lambda: self.rename(link))
        if link.kind == shelf.FILE:
            menu.addAction("Show its folder", lambda: self._open_folder(link))
        menu.addAction("Take off this list", lambda: self.take_off(link))
        more.setMenu(menu)
        return more

    # ===== opening and changing
    def open_app(self, link: AppLink) -> None:
        """Open an app, or say why it won't."""
        if not shelf.exists(link):
            QMessageBox.warning(self, TITLE, f"{link.name} isn't where it was:\n{link.target}\n\nIf it has "
                                "moved, take it off this list and add it again.")
            return
        self.ctx.set_status(f"Opening {link.name}…")
        if link.kind == shelf.WEB:
            QDesktopServices.openUrl(QUrl(link.target))
            return
        try:
            shelf.start_file(link.target)
        except OSError:
            log.exception("Couldn't open %s", link.target)
            QMessageBox.warning(self, TITLE, f"Windows couldn't open {link.name}:\n{link.target}")

    def _open_folder(self, link: AppLink) -> None:
        QDesktopServices.openUrl(QUrl.fromLocalFile(os.path.dirname(link.target)))

    def rename(self, link: AppLink) -> None:
        """Ask for a new name for an app's card."""
        name, ok = QInputDialog.getText(self, TITLE, "Name:", text=link.name)
        if ok and name.strip():
            new = AppLink(name.strip(), link.kind, link.target)
            self._set_links([new if each == link else each for each in self.links])

    def take_off(self, link: AppLink) -> None:
        """Take an app off the list. The app itself stays where it is."""
        self._set_links([each for each in self.links if each != link])
        self.ctx.set_status(f"{link.name} is off the list. The app itself hasn't been touched.")

    # ===== adding
    def add_file(self) -> None:
        """Choose a program, shortcut or any other file to put on the list."""
        path, _ = QFileDialog.getOpenFileName(self, "Add a program", str(documents_dir()),
                                              "Programs (*.exe *.bat *.cmd *.pyw *.lnk *.html);;All files (*)")
        if path:
            self._set_links(shelf.add(self.links, [AppLink(shelf.name_from(Path(path).stem), shelf.FILE,
                                                           os.path.normpath(path))]))

    def add_web_page(self) -> None:
        """Ask for a web address, then a name for it."""
        text, ok = QInputDialog.getText(self, TITLE, "Web address:")
        if not ok or not text.strip():
            return
        address = shelf.web_address(text)
        if address is None:
            QMessageBox.warning(self, TITLE, "That doesn't look like a web address. It should be like "
                                "https://example.com/page")
            return
        name, ok = QInputDialog.getText(self, TITLE, "Name:", text=QUrl(address).host())
        if ok and name.strip():
            self._set_links(shelf.add(self.links, [AppLink(name.strip(), shelf.WEB, address)]))

    def find_apps(self) -> None:
        """Look for apps on this computer and on GitHub, in the background."""
        if self.job is not None:
            return
        self.find_button.setEnabled(False)
        self.find_button.setText("Looking…")
        github, hearth = documents_dir() / "GitHub", Path(hearth_folder())
        self.job = Job(lambda job: shelf.find_on_computer(github, hearth) + shelf.find_on_web(), self)
        self.job.finished_ok.connect(self._found)
        self.job.failed.connect(lambda message: QMessageBox.warning(self, TITLE, message))
        self.job.finished.connect(self._looking_done)
        self.job.start()

    def _looking_done(self) -> None:
        self.job.deleteLater()
        self.job = None
        self.find_button.setEnabled(True)
        self.find_button.setText("Find my apps")

    def _found(self, found: List[AppLink]) -> None:
        new = shelf.add(self.links, found)[len(self.links):]
        if not new:
            QMessageBox.information(self, TITLE, "No new apps were found. Add a program lets you choose one.")
            return
        dialog = ChooseDialog(new, self)
        if dialog.exec():
            self._set_links(shelf.add(self.links, dialog.chosen()))

    def stop(self) -> None:
        """Hearth is closing: wait for a search that's under way."""
        if self.job is not None:
            self.job.wait()
