"""The My apps screen: a card for each app in its group, updating them, and ways to add more.

The cards are in cards.py; finding and updating apps is in refresh.py, catalogue.py and shelf.py."""
from __future__ import annotations

import logging
import os
import time
from dataclasses import replace
from pathlib import Path
from typing import Callable, Dict, List, Optional

from PySide6.QtCore import Qt, QUrl
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import (QDialog, QDialogButtonBox, QFileDialog, QInputDialog, QLabel, QListWidget,
                               QListWidgetItem, QMenu, QMessageBox, QPushButton, QScrollArea, QToolButton,
                               QVBoxLayout, QWidget)

from ...core.job import Job
from ...core.layout import FlowLayout, flow_bar
from ...core.paths import documents_dir
from ...core.subapp import AppContext
from ...core.taskbar import hearth_folder
from . import browser, cards, catalogue, refresh, shelf
from .cards import AppCard
from .refresh import CopyState, Refreshed
from .shelf import AppLink

log = logging.getLogger("hearth.myapps")

TITLE = "My apps"
REFRESH_EVERY_S = 30 * 60           # coming back to this screen sooner doesn't look again
CLOSING_WAIT_MS = 1500              # how long closing Hearth waits for a check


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
    """The user's own apps, each with a card to open and update it."""

    def __init__(self, ctx: AppContext, parent: Optional[QWidget] = None):
        super().__init__(parent)
        self.ctx = ctx
        self.job: Optional[Job] = None
        self.is_updating = False
        self.refreshed_at: Optional[float] = None
        self.links = shelf.load(ctx.settings.get("apps", []))
        self.states: Dict[str, CopyState] = {}          # by the copy's folder
        self.pictures = ctx.data_dir / "pictures"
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
        intro = QLabel("Your games, programs and web pages. Each opens in its own window.")
        intro.setObjectName("muted")
        intro.setWordWrap(True)
        self.empty = QLabel("Nothing here yet. Check for updates looks for your apps on GitHub.")
        self.empty.setObjectName("muted")
        self.note = QLabel("")
        self.note.setObjectName("muted")
        self.note.setWordWrap(True)
        self.groups = QVBoxLayout()
        self.groups.setSpacing(10)
        column.addWidget(title)
        column.addWidget(intro)
        column.addWidget(self._build_buttons())
        column.addWidget(self.note)
        column.addWidget(self.empty)
        column.addLayout(self.groups)
        column.addStretch(1)

    def _build_buttons(self) -> QWidget:
        bar, row = flow_bar("appbuttons", margins=(0, 0, 0, 0))
        self.check_button = QPushButton("Check for updates")
        self.check_button.setToolTip("Looks on GitHub for new apps on your home page, newer versions of "
                                     "the copies on this computer, and a newer Hearth.")
        self.update_button = QPushButton("Update all")
        self.update_button.setObjectName("primary")
        self.add_button = QToolButton()
        self.add_button.setText("Add ▾")
        self.add_button.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
        menu = QMenu(self.add_button)
        self.act_find = menu.addAction("Find programs on this computer…")
        self.act_file = menu.addAction("A program…")
        self.act_web = menu.addAction("A web page…")
        menu.addSeparator()
        self.act_put_back = menu.addAction("Put back the ones I took off")
        self.add_button.setMenu(menu)
        for widget in (self.update_button, self.check_button, self.add_button):
            row.addWidget(widget)
        return bar

    def _wire(self) -> None:
        self.check_button.clicked.connect(lambda *_: self.check_for_updates())
        self.update_button.clicked.connect(lambda *_: self.update_copies(self.waiting()))
        self.act_find.triggered.connect(lambda *_: self.find_apps())
        self.act_file.triggered.connect(lambda *_: self.add_file())
        self.act_web.triggered.connect(lambda *_: self.add_web_page())
        self.act_put_back.triggered.connect(lambda *_: self.put_back())

    # ===== the cards
    def _set_links(self, links: List[AppLink]) -> None:
        self.links = links
        self.ctx.settings.set("apps", shelf.dump(links))
        self._show_cards()

    def _show_cards(self) -> None:
        while self.groups.count():
            widget = self.groups.takeAt(0).widget()
            widget.hide()
            widget.deleteLater()
        for section, links in shelf.by_section(self.links).items():
            heading = QLabel(section)
            heading.setObjectName("h2")
            self.groups.addWidget(heading)
            holder = QWidget()
            flow = FlowLayout(holder, spacing=14)
            flow.setContentsMargins(0, 0, 0, 8)
            for link in links:
                flow.addWidget(self._card(link))
            self.groups.addWidget(holder)
        self.empty.setVisible(not self.links)
        self._show_buttons()

    def _card(self, link: AppLink) -> AppCard:
        picture = catalogue.picture_path(link, self.pictures) if link.picture else None
        card = AppCard(link, picture, self.states.get(link.folder))
        card.asked.connect(self._asked)
        return card

    def waiting(self) -> List[str]:
        """The folders of the copies that have something newer on GitHub."""
        return sorted(folder for folder in shelf.folders_of(self.links)
                      if folder in self.states and self.states[folder].waiting)

    def _show_buttons(self) -> None:
        waiting, is_busy = len(self.waiting()), self.job is not None
        self.update_button.setVisible(waiting > 0)
        self.update_button.setText("Update it" if waiting == 1 else f"Update all {waiting}")
        for button in (self.update_button, self.check_button, self.add_button):
            button.setEnabled(not is_busy)
        self.act_put_back.setEnabled(bool(self._hidden()))

    def _asked(self, what: str, link: AppLink) -> None:
        """A card's button or menu was used."""
        actions = {cards.OPEN: self.open_app, cards.OPEN_TAB: self._open_tab, cards.OPEN_COPY: self._open_copy,
                   cards.SHOW_FOLDER: self._open_folder, cards.RENAME: self.rename,
                   cards.TAKE_OFF: self.take_off, cards.UPDATE: lambda app: self.update_copies([app.folder])}
        try:
            actions[what](link)
        except Exception:
            log.exception("My apps: %s failed for %s", what, link.target)
            QMessageBox.warning(self, TITLE, f"That didn't work for {link.name}. The details are in hearth.log.")

    # ===== opening and changing
    def open_app(self, link: AppLink) -> None:
        """Open an app in a window of its own, or say why it won't."""
        if not shelf.exists(link):
            QMessageBox.warning(self, TITLE, f"{link.name} isn't where it was:\n{link.target}\n\nIf it has "
                                "moved, take it off this list and add it again.")
            return
        self.ctx.set_status(f"Opening {link.name}…")
        if link.kind == shelf.WEB:
            if not browser.open_window(link.target):
                self._open_tab(link)
            return
        try:
            shelf.start_file(link.target)
        except OSError:
            log.exception("Couldn't open %s", link.target)
            QMessageBox.warning(self, TITLE, f"Windows couldn't open {link.name}:\n{link.target}")

    def _open_tab(self, link: AppLink) -> None:
        QDesktopServices.openUrl(QUrl(link.target))

    def _open_copy(self, link: AppLink) -> None:
        starter = shelf.find_starter(Path(link.folder))
        if starter is None:
            QMessageBox.information(self, TITLE, f"There's nothing to start in {link.folder}")
            return
        self.open_app(AppLink(link.name, shelf.FILE, str(starter)))

    def _open_folder(self, link: AppLink) -> None:
        QDesktopServices.openUrl(QUrl.fromLocalFile(link.folder or os.path.dirname(link.target)))

    def rename(self, link: AppLink) -> None:
        """Ask for a new name for an app's card."""
        name, ok = QInputDialog.getText(self, TITLE, "Name:", text=link.name)
        if ok and name.strip():
            self._set_links([replace(each, name=name.strip()) if each == link else each for each in self.links])

    def _hidden(self) -> List[str]:
        return [str(key) for key in self.ctx.settings.get("taken_off", [])]

    def take_off(self, link: AppLink) -> None:
        """Take an app off the list, and keep it off. The app itself stays where it is."""
        self.ctx.settings.set("taken_off", sorted({*self._hidden(), shelf.key_of(link)}))
        self._set_links([each for each in self.links if each != link])
        self.ctx.set_status(f"{link.name} is off the list. The app itself hasn't been touched.")

    def put_back(self) -> None:
        """Forget which apps were taken off, and look for them again."""
        self.ctx.settings.set("taken_off", [])
        self.check_for_updates()

    # ===== adding
    def _add(self, links: List[AppLink]) -> None:
        added = {shelf.key_of(link) for link in links}
        self.ctx.settings.set("taken_off", [key for key in self._hidden() if key not in added])
        self._set_links(shelf.add(self.links, links))

    def add_file(self) -> None:
        """Choose a program, shortcut or any other file to put on the list."""
        path, _ = QFileDialog.getOpenFileName(self, "Add a program", str(documents_dir()),
                                              "Programs (*.exe *.bat *.cmd *.pyw *.lnk *.html);;All files (*)")
        if path:
            self._add([AppLink(shelf.name_from(Path(path).stem), shelf.FILE, os.path.normpath(path))])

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
            self._add([AppLink(name.strip(), shelf.WEB, address)])

    def find_apps(self) -> None:
        """Look for programs in the folders GitHub Desktop keeps, in the background."""
        github, hearth = documents_dir() / "GitHub", Path(hearth_folder())
        self._start(lambda job: shelf.find_on_computer(github, hearth), self._found, "Looking…")

    def _found(self, found: List[AppLink]) -> None:
        # a web app's own copy is on its card already
        have = shelf.folders_of(self.links)
        fresh = [link for link in found
                 if not (shelf.is_page_file(link) and os.path.dirname(link.target) in have)]
        new = shelf.add(self.links, fresh)[len(self.links):]
        if not new:
            QMessageBox.information(self, TITLE, "No new programs were found. Add, then A program lets you "
                                    "choose one.")
            return
        dialog = ChooseDialog(new, self)
        if dialog.exec():
            self._add(dialog.chosen())

    # ===== keeping up to date
    def refresh_if_due(self) -> None:
        """Look for new apps and updates, unless that was done a little while ago."""
        if self.refreshed_at is None or time.monotonic() - self.refreshed_at > REFRESH_EVERY_S:
            self._refresh()

    def check_for_updates(self) -> None:
        """Look now, for Hearth itself too."""
        hearth_button = getattr(self.ctx.main_window, "update_button", None)
        if hearth_button is not None:
            hearth_button.check_quietly()
        self._refresh()

    def _refresh(self) -> None:
        links, hidden = list(self.links), self._hidden()
        github, hearth, pictures = documents_dir() / "GitHub", Path(hearth_folder()), self.pictures
        self._start(lambda job: refresh.refresh(links, hidden, github, hearth, pictures,
                                                should_stop=lambda: job.stop_requested),
                    self._refreshed, "Checking for new apps and updates…")

    def _refreshed(self, result: Refreshed) -> None:
        self.refreshed_at = time.monotonic()
        self.states = result.states
        self._set_links(result.links)
        self.note.setText(result.note or self._standing())

    def _standing(self) -> str:
        """How up to date everything is, in a sentence."""
        waiting = len(self.waiting())
        if waiting:
            return "1 update is ready." if waiting == 1 else f"{waiting} updates are ready."
        if any(state.problem for state in self.states.values()):
            return "Some copies on this PC couldn't be checked. Point at a card's status to see why."
        return "Everything is up to date."

    def update_copies(self, folders: List[str]) -> None:
        """Bring these copies on this computer up to date with GitHub."""
        if not folders or self.job is not None:
            return
        self.is_updating = True

        def work(job: Job) -> List[str]:
            return refresh.update(folders, lambda folder: job.partial.emit("updated", folder))

        self._start(work, self._updated, "Updating…")

    def _updated(self, problems: List[str]) -> None:
        self._show_cards()
        self.note.setText("Some couldn't be updated." if problems else self._standing())
        if problems:
            QMessageBox.warning(self, TITLE, "\n\n".join(problems))

    def _partly_done(self, kind: str, folder: str) -> None:
        if kind == "updated":
            self.states[folder] = CopyState()

    # ===== working in the background
    def _start(self, work: Callable[[Job], object], done: Callable[[object], None], says: str) -> None:
        if self.job is not None:
            return
        self.job = Job(work, self)
        self.job.partial.connect(self._partly_done)
        self.job.finished_ok.connect(lambda result: self._ended(lambda: done(result)))
        self.job.failed.connect(lambda message: self._ended(lambda: self.note.setText(message)))
        self.job.finished.connect(self.job.deleteLater)
        self.note.setText(says)
        self._show_buttons()
        self.job.start()

    def _ended(self, then: Callable[[], None]) -> None:
        self.job, self.is_updating = None, False
        self.note.setText("")
        self._show_buttons()
        then()

    def stop(self) -> None:
        """Hearth is closing. A check is abandoned; an update is always allowed to finish."""
        job = self.job
        if job is None:
            return
        job.stop_requested = True
        if self.is_updating:
            job.wait()
        elif not job.wait(CLOSING_WAIT_MS):
            job.terminate()
            job.wait()
