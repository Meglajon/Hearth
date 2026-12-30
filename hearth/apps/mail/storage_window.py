"""The Free up space window: how full the Google account is, the emails taking up room, and
the way to Google's own pages for Google Photos and Drive.

A screen: the rules live in storage.py. It has its own Gmail connection, so a long clear-out
doesn't hold up reading email."""
from __future__ import annotations

import logging
import os
from typing import Callable, List, Optional, Set

from PySide6.QtCore import QSortFilterProxyModel, Qt, QUrl, Signal
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import (QAbstractItemView, QComboBox, QFileDialog, QHBoxLayout, QLabel,
                               QMessageBox, QProgressBar, QPushButton, QTableView, QTabWidget,
                               QVBoxLayout, QWidget)

from ...core.job import Job
from ...core.layout import flow_bar
from ...core.paths import documents_dir
from ...core.text import human_size
from . import storage as S
from .imap_client import MailError
from .widgets import TableModel, fmt_date

log = logging.getLogger("hearth.mail")

HEADERS = ["Size", "Date", "From", "Subject", "★", "Saved"]
SAVED_COLUMN = 5
STOP_WAIT_MS = 5000        # how long closing waits for the current email to finish

PHOTOS_TEXT = """<p><b>Google doesn't let any other program delete photos from Google Photos</b>,
so this part is done on Google's website. The buttons below open the right pages.</p>
<ol>
<li><b>Get a copy first.</b> Click <b>Download a copy</b>, choose <b>Deselect all</b>, tick only
<b>Google Photos</b>, and follow the steps. Google emails you when the download is ready, which
can take hours or days. Open a few of the photos to check them before going on.</li>
<li><b>Look after your phone.</b> If your phone uses Google Photos with backup switched on,
deleting a photo on the website <b>deletes it from the phone too</b>. Copy anything you want to
keep off the phone first.</li>
<li><b>Delete.</b> Click <b>Open Google Photos</b>. Click the tick on the first photo, scroll
down, then hold <b>Shift</b> and click the tick on the last one: everything between is selected.
Click the bin at the top. With a big library, do a year or so at a time.</li>
<li><b>Empty the bin.</b> The space only comes back once Google Photos' own bin is emptied.
<b>After that the photos can't be got back.</b></li>
</ol>"""

DRIVE_TEXT = """<p>Hearth's app password opens your email only, not Google Drive, so this part is
done on Google's website.</p>
<ul>
<li><b>Biggest files first</b> lists everything in your Drive that uses space, largest at the
top. Click one, hold <b>Shift</b> and click another to select everything between, then press
<b>Delete</b>.</li>
<li>To find only pictures, type <b>type:image</b> in Drive's search box (or <b>type:video</b>).</li>
<li><b>Empty Drive's bin</b> afterwards: files in it still use space. Once it's emptied they
can't be got back.</li>
</ul>"""


class StorageWindow(QWidget):
    """Finds what fills a Google account and clears out email. Tells the Mail screen which
    emails have gone with `moved`."""

    moved = Signal(object)                # [uid] now in Gmail's Bin

    def __init__(self, address: str, open_client: Callable[[], object], settings, parent=None):
        super().__init__(parent, Qt.WindowType.Window)
        self.address, self.open_client, self.settings = address, open_client, settings
        self.items: List[S.StorageItem] = []
        self.uidvalidity = ""
        self.saved: Set[int] = set()      # emails whose attachments are on this computer
        self.job: Optional[Job] = None
        self.setWindowTitle("Free up space")
        self.resize(900, 640)
        self._build_ui()
        self._wire()
        self._refresh()

    # ===== building
    def _build_ui(self) -> None:
        col = QVBoxLayout(self)
        row = QHBoxLayout()
        self.usage_label = QLabel(f"{self.address}  ·  click Find to see how full it is")
        self.usage_label.setObjectName("h2")
        self.usage_bar = QProgressBar()
        self.usage_bar.setRange(0, 100)
        self.usage_bar.setFixedWidth(200)
        self.usage_bar.setVisible(False)
        self.overview_btn = QPushButton("What's using it?")
        self.overview_btn.setToolTip("Opens Google's page showing how much Gmail, Drive and "
                                     "Photos each use.")
        row.addWidget(self.usage_label, 1)
        row.addWidget(self.usage_bar)
        row.addWidget(self.overview_btn)
        col.addLayout(row)
        self.tabs = QTabWidget()
        self.tabs.addTab(self._build_email_tab(), "Email")
        self.tabs.addTab(self._build_links_tab(PHOTOS_TEXT, (
            ("1. Download a copy", S.TAKEOUT), ("3. Open Google Photos", S.PHOTOS),
            ("4. Open its bin", S.PHOTOS_BIN))), "Google Photos")
        self.tabs.addTab(self._build_links_tab(DRIVE_TEXT, (
            ("Biggest files first", S.DRIVE), ("Open Drive's bin", S.DRIVE_BIN))), "Google Drive")
        col.addWidget(self.tabs, 1)

    def _build_email_tab(self) -> QWidget:
        tab = QWidget()
        col = QVBoxLayout(tab)
        bar, row = flow_bar("actionbar")
        self.choice = QComboBox()
        for search_id, label, _query in S.SEARCHES:
            self.choice.addItem(label, search_id)
        self.find_btn = QPushButton("Find")
        self.find_btn.setObjectName("primary")
        self.select_btn = QPushButton("Select all")
        self.save_btn = QPushButton("Save attachments…")
        self.save_btn.setToolTip("Save the photos and other files in the selected emails to a "
                                 "folder on this computer.")
        self.bin_btn = QPushButton("Move to Bin…")
        self.bin_btn.setObjectName("danger")
        self.bin_btn.setToolTip("Move the selected emails, and everything in them, to Gmail's Bin.")
        self.empty_btn = QPushButton("Open Gmail's Bin")
        self.empty_btn.setToolTip("Emails in the Bin still use space until Gmail empties it after "
                                  "30 days, or you click 'Empty bin now' there.")
        self.stop_btn = QPushButton("Stop")
        for widget in (self.choice, self.find_btn, self.select_btn, self.save_btn, self.bin_btn,
                       self.empty_btn, self.stop_btn):
            row.addWidget(widget)
        col.addWidget(bar)
        self.model = TableModel(HEADERS)
        self.proxy = QSortFilterProxyModel(self)
        self.proxy.setSourceModel(self.model)
        self.proxy.setSortRole(Qt.ItemDataRole.UserRole)
        self.table = QTableView()
        self.table.setModel(self.proxy)
        self.table.setSortingEnabled(True)
        self.table.sortByColumn(0, Qt.SortOrder.DescendingOrder)
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)
        self.table.setAlternatingRowColors(True)
        self.table.setShowGrid(False)
        self.table.setWordWrap(False)
        self.table.verticalHeader().setVisible(False)
        self.table.horizontalHeader().setHighlightSections(False)
        self.table.horizontalHeader().setStretchLastSection(True)
        for column, width in enumerate((80, 100, 200, 350, 30)):
            self.table.setColumnWidth(column, width)
        col.addWidget(self.table, 1)
        self.status = QLabel("Choose what to look for and click Find. It searches your whole "
                             "mailbox and changes nothing.")
        self.status.setWordWrap(True)
        self.progress = QProgressBar()
        col.addWidget(self.status)
        col.addWidget(self.progress)
        return tab

    def _build_links_tab(self, text: str, links: tuple) -> QWidget:
        tab = QWidget()
        col = QVBoxLayout(tab)
        words = QLabel(text)
        words.setWordWrap(True)
        words.setTextFormat(Qt.TextFormat.RichText)
        col.addWidget(words)
        bar, row = flow_bar("actionbar")
        for label, page in links:
            button = QPushButton(label)
            button.clicked.connect(lambda *_, page=page: self.open_page(page))
            row.addWidget(button)
        col.addWidget(bar)
        col.addStretch(1)
        return tab

    def _wire(self) -> None:
        self.find_btn.clicked.connect(lambda *_: self.find())
        self.select_btn.clicked.connect(lambda *_: self.table.selectAll())
        self.save_btn.clicked.connect(lambda *_: self.save())
        self.bin_btn.clicked.connect(lambda *_: self.move_to_bin())
        self.stop_btn.clicked.connect(lambda *_: self._stop())
        self.empty_btn.clicked.connect(lambda *_: self.open_page(S.GMAIL_BIN))
        self.overview_btn.clicked.connect(lambda *_: self.open_page(S.OVERVIEW))
        self.table.selectionModel().selectionChanged.connect(lambda *_: self._show_selection())

    def open_page(self, page: str) -> None:
        """Open one of Google's pages in the web browser."""
        QDesktopServices.openUrl(QUrl(S.google_page(page, self.address)))

    # ===== the list
    def _show_items(self) -> None:
        rows = [[(human_size(i.size), i.size), (fmt_date(i.date), i.date.timestamp()),
                 (i.who, i.who.lower()), (i.subject, i.subject.lower()),
                 ("★" if i.is_starred else "", int(i.is_starred)),
                 ("Saved" if i.uid in self.saved else "", int(i.uid in self.saved))]
                for i in self.items]
        self.model.set_rows(HEADERS, rows, list(self.items))
        self._refresh()

    def selected(self) -> List[S.StorageItem]:
        """The emails picked in the list."""
        rows = self.table.selectionModel().selectedRows()
        return [self.model.payload(self.proxy.mapToSource(index).row()) for index in rows]

    def _is_busy(self) -> bool:
        return self.job is not None

    def _refresh(self) -> None:
        """Buttons and progress to match what's going on."""
        is_busy, picked = self._is_busy(), bool(self.selected())
        self.find_btn.setEnabled(not is_busy)
        self.choice.setEnabled(not is_busy)
        self.select_btn.setEnabled(not is_busy and bool(self.items))
        self.save_btn.setEnabled(not is_busy and picked)
        self.bin_btn.setEnabled(not is_busy and picked)
        self.stop_btn.setVisible(is_busy)
        self.progress.setVisible(is_busy)

    def _show_selection(self) -> None:
        self._refresh()
        if self._is_busy() or not self.items:
            return
        picked = self.selected()
        if picked:
            self.status.setText(f"{S.count_text(len(picked))} selected, "
                                f"{human_size(S.total_size(picked))}.")
        else:
            self.status.setText(self._found_text())

    def _found_text(self) -> str:
        return (f"{S.count_text(len(self.items))}, {human_size(S.total_size(self.items))} in all. "
                "Select the ones to clear out (Ctrl or Shift for several).")

    # ===== working in the background
    def _start(self, work: Callable[[Job], object], on_done: Callable[[object], None]) -> None:
        self.job = Job(work, self, worded_for_user=(MailError,))
        self.job.progress.connect(self._show_progress)
        self.job.partial.connect(self._partly_done)
        self.job.finished_ok.connect(lambda result: self._ended(lambda: on_done(result)))
        self.job.failed.connect(lambda message: self._ended(lambda: self._failed(message)))
        self.progress.setRange(0, 0)
        self._refresh()
        self.job.start()

    def _ended(self, then: Callable[[], None]) -> None:
        self.job = None
        self._refresh()
        then()

    def _failed(self, message: str) -> None:
        self.status.setText(message)
        QMessageBox.warning(self, "Free up space", message)

    def _show_progress(self, text: str, done: int, total: int) -> None:
        self.progress.setRange(0, total)
        self.progress.setValue(done)
        self.status.setText(f"{text} {done:,} of {total:,}" if total else text)

    def _stop(self) -> None:
        if self.job is not None:
            self.job.stop_requested = True
            self.status.setText("Stopping…")

    def _partly_done(self, kind: str, data) -> None:
        if kind == "usage":
            self._show_usage(data)
        elif kind == "saved":
            self.saved.add(data)
            for row, item in enumerate(self.items):
                if item.uid == data:
                    self.model.set_cell(row, SAVED_COLUMN, ("Saved", 1))
        elif kind == "moved":
            gone = set(data)
            self.items = [i for i in self.items if i.uid not in gone]
            self._show_items()
            self.moved.emit(list(data))

    def _show_usage(self, usage: Optional[tuple]) -> None:
        self.usage_bar.setVisible(usage is not None)
        if usage is None:
            self.usage_label.setText(f"{self.address}  ·  Gmail didn't say how full it is")
            return
        self.usage_label.setText(f"{self.address}  ·  {S.usage_text(*usage)}")
        self.usage_bar.setValue(min(100, usage[0] * 100 // usage[1]))

    # ===== find, save, move
    def find(self) -> None:
        """Search the whole mailbox for the chosen kind of email."""
        if self._is_busy():
            return
        query = S.SEARCHES[self.choice.currentIndex()][2]
        open_client = self.open_client
        self.items = []
        self._show_items()

        def work(job: Job) -> S.ScanResult:
            job.progress.emit("Signing in to Gmail…", 0, 0)
            with open_client() as client:
                job.partial.emit("usage", client.quota())
                return S.scan(client, query, job.progress.emit, lambda: job.stop_requested)

        self._start(work, self._found)

    def _found(self, result: S.ScanResult) -> None:
        if result.uidvalidity != self.uidvalidity:
            self.saved.clear()              # Gmail renumbered: old marks mean other emails
        self.items, self.uidvalidity = result.items, result.uidvalidity
        self._show_items()
        if not self.items:
            self.status.setText("Nothing like that in your mailbox.")
            return
        early = "" if result.is_complete else "Stopped early, so there may be more. "
        self.status.setText(early + self._found_text())

    def save(self, folder: str = "") -> None:
        """Save what's attached to the selected emails (asks where, if not told)."""
        picked = self.selected()
        if self._is_busy() or not picked:
            return
        if not folder:
            start = self.settings.get("storage_dir", "") or str(documents_dir())
            folder = QFileDialog.getExistingDirectory(self, "Save photos and attachments to…", start)
            if not folder:
                return
            self.settings.set("storage_dir", folder)
        open_client, uidvalidity = self.open_client, self.uidvalidity

        def work(job: Job) -> S.SaveResult:
            job.progress.emit("Signing in to Gmail…", 0, 0)
            with open_client() as client:
                return S.save_attachments(client, picked, uidvalidity, folder,
                                          lambda uid: job.partial.emit("saved", uid),
                                          job.progress.emit, lambda: job.stop_requested)

        self._start(work, lambda result: self._saved(result, folder))

    def _saved(self, result: S.SaveResult, folder: str) -> None:
        text = f"{result.files:,} files saved to {os.path.normpath(folder)}."
        if not result.is_complete:
            text = "Stopped early. " + text
        if result.failed:
            text += (f" Nothing was saved from {S.count_text(len(result.failed))}: those have a "
                     "blank in the Saved column. Look at them in Gmail before deleting.")
        self.status.setText(text)

    def move_to_bin(self) -> None:
        """Move the selected emails to Gmail's Bin, after checking with the user."""
        picked = self.selected()
        if self._is_busy() or not picked or not self._confirm(picked):
            return
        uids = [item.uid for item in picked]
        open_client, uidvalidity = self.open_client, self.uidvalidity

        def work(job: Job) -> int:
            job.progress.emit("Signing in to Gmail…", 0, 0)
            with open_client() as client:
                return S.move_to_bin(client, uids, uidvalidity,
                                     lambda batch: job.partial.emit("moved", batch),
                                     job.progress.emit, lambda: job.stop_requested)

        self._start(work, self._binned)

    def _confirm(self, picked: List[S.StorageItem]) -> bool:
        text = (f"Move {S.count_text(len(picked))} ({human_size(S.total_size(picked))}) to Gmail's "
                "Bin?\n\nThe whole email goes, not just its photos. Gmail deletes what's in the "
                "Bin for good after 30 days.")
        unsaved = sum(1 for item in picked if item.uid not in self.saved)
        if unsaved:
            text += (f"\n\nYou haven't saved the attachments from {S.count_text(unsaved)} of these "
                     "in this window. Use 'Save attachments…' first if you want to keep them.")
        buttons = QMessageBox.StandardButton
        return QMessageBox.question(self, "Free up space", text, buttons.Yes | buttons.No,
                                    buttons.No) == buttons.Yes

    def _binned(self, moved: int) -> None:
        self.status.setText(f"Moved {S.count_text(moved)} to Gmail's Bin. The space comes back when "
                            "the Bin is emptied: in 30 days by itself, or now with Open Gmail's Bin.")

    # ===== closing
    def closeEvent(self, event) -> None:   # noqa: N802 (Qt's name)
        self._stop()
        super().closeEvent(event)

    def shutdown(self) -> None:
        """Stop any work and close (Hearth is closing, or the account has changed)."""
        job = self.job
        self.close()
        if job is not None:
            job.wait(STOP_WAIT_MS)
