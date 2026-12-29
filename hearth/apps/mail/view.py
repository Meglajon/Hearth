"""The Mail tool: a simple Gmail client - Inbox, writing and replying - that also sorts
email by what it's for and pulls out insurance documents, subscriptions and bills.

The email-client parts are in view_client.py; dialogs and the table model in widgets.py."""
from __future__ import annotations

import logging
import os
import re
from datetime import datetime
from typing import Dict, List, Optional

from PySide6.QtCore import QSortFilterProxyModel, Qt, QTimer, QUrl
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import (QAbstractItemView, QCheckBox, QFileDialog, QHBoxLayout,
                               QLabel, QLineEdit, QListWidget, QListWidgetItem, QMenu,
                               QMessageBox, QProgressBar, QPushButton, QSplitter, QTableView,
                               QTextBrowser, QToolButton, QVBoxLayout, QWidget)

from ...core.job import Job
from ...core.paths import documents_dir
from ...core.text import escape_html
from . import classify as C
from .classify import Classifier, Msg
from .compose import Draft
from .imap_client import (GmailClient, MailError, attachments_from_raw, gmail_link,
                          since_date)
from .rules import load_user_rules
from .store import LABELS_KNOWN, MailStore
from .sync import PREVIEW_CATEGORIES, run_sync
from .mailbox import RAW
from .reading import text_to_html
from .view_client import CLIENT_VIEWS, VIEW_DRAFTS, VIEW_INBOX, VIEW_SENT, ClientMixin
from .view_sorting import (SMART_VIEWS, VIEW_ALL, VIEW_ATTACH, VIEW_BILLS, VIEW_INSURANCE, VIEW_SUBS,
                           SortingMixin)
from .widgets import ConnectDialog, TableModel, money

log = logging.getLogger("hearth.mail")

try:
    import keyring  # type: ignore
except Exception:  # pragma: no cover - optional
    keyring = None

KEYRING_SERVICE = "Hearth-Gmail"
OLD_KEYRING_SERVICE = "LifeTools-Gmail"      # where the password was kept before the rename
FLAG_REFRESH = 3000      # newest emails whose read/star/inbox state is re-checked each sync


# ------------------------------------------------------------------ the tool



def open_gmail(address: str, password: str) -> GmailClient:
    """A connected Gmail client (used by the reading/changing thread)."""
    client = GmailClient(address, password)
    client.connect()
    return client


class MailWidget(ClientMixin, SortingMixin, QWidget):
    """The Mail screen."""

    def __init__(self, ctx, parent=None):
        super().__init__(parent)
        self.ctx = ctx
        self.settings = ctx.settings
        self.rules_path = ctx.data_dir / "mail_rules.json"
        self.user_rules = load_user_rules(self.rules_path)
        self.classifier = Classifier(self.user_rules)
        self.address = self.settings.get("address", "")
        self.password = ""
        self.store: Optional[MailStore] = None
        self.msgs: List[Msg] = []
        self.by_uid: Dict[int, Msg] = {}
        self.job: Optional[Job] = None
        self.view_id = VIEW_INBOX
        self.drill = ""                         # sender key when drilling into an overview row
        self.current: Optional[Msg] = None
        self.body_cache: Dict[int, str] = {}
        self.attachment_names: Dict[int, List[str]] = {}
        self.last_saved: List[str] = []
        self.is_quiet_job = False               # a background check: no pop-ups if it fails
        self._init_client()

        self._build_ui()
        self._wire()
        self._wire_client()
        self._search_timer = QTimer(self)
        self._search_timer.setSingleShot(True)
        self._search_timer.setInterval(180)
        self._search_timer.timeout.connect(self._show_view)
        if self.address:
            self._open_store()
        self._reload()

    # ================================================================ UI
    def _build_ui(self) -> None:
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)

        bar = QWidget()
        bar.setObjectName("toolbar")
        row = QHBoxLayout(bar)
        row.setContentsMargins(8, 6, 8, 6)
        self.connect_btn = QPushButton("Connect to Gmail…")
        self.connect_btn.setObjectName("primary")
        self.sync_btn = QPushButton("Sync now")
        self.stop_btn = QPushButton("Stop")
        self.stop_btn.setVisible(False)
        self.account_label = QLabel("")
        self.account_label.setObjectName("muted")
        self.account_label.setWordWrap(True)      # a long status mustn't widen the window
        self.account_label.setMinimumWidth(160)
        self.progress = QProgressBar()
        self.progress.setFixedWidth(180)
        self.progress.setVisible(False)
        self.search = QLineEdit()
        self.search.setPlaceholderText("Search sender, subject or text…")
        self.search.setClearButtonEnabled(True)
        self.search.setFixedWidth(280)
        self.hide_promos = QCheckBox("Hide marketing")
        self.hide_promos.setChecked(bool(self.settings.get("hide_promos", True)))
        self.hide_promos.setToolTip("Leave out emails Gmail files under Promotions and Social.")
        self.connect_btn.setObjectName("")
        row.addWidget(self._build_new_button())
        row.addWidget(self.connect_btn)
        row.addWidget(self.sync_btn)
        row.addWidget(self.stop_btn)
        row.addWidget(self.account_label, 1)
        row.addWidget(self.progress)
        row.addWidget(self.hide_promos)
        row.addWidget(self.search)
        outer.addWidget(bar)

        split = QSplitter(Qt.Orientation.Horizontal)

        left = QWidget()
        lcol = QVBoxLayout(left)
        lcol.setContentsMargins(8, 8, 4, 8)
        self.views = QListWidget()
        self.views.setMinimumWidth(215)
        self.views.setMaximumWidth(290)
        lcol.addWidget(self.views, 1)
        self.rules_btn = QToolButton()
        self.rules_btn.setText("Categories ▾")
        self.rules_btn.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
        rules_menu = QMenu(self.rules_btn)
        self.act_new_cat = rules_menu.addAction("New category…")
        self.act_edit_cat = rules_menu.addAction("Edit rules for the selected category…")
        self.act_del_cat = rules_menu.addAction("Delete the selected (custom) category")
        self.rules_btn.setMenu(rules_menu)
        lcol.addWidget(self.rules_btn)
        split.addWidget(left)

        right = QSplitter(Qt.Orientation.Vertical)
        top = QWidget()
        tcol = QVBoxLayout(top)
        tcol.setContentsMargins(4, 8, 8, 4)
        self.heading = QLabel("")
        self.heading.setObjectName("h2")
        self.summary = QLabel("")
        self.summary.setWordWrap(True)
        self.summary.setObjectName("muted")
        self.back_btn = QPushButton("← Back to overview")
        self.back_btn.setVisible(False)
        hrow = QHBoxLayout()
        hrow.addWidget(self.heading, 1)
        hrow.addWidget(self.back_btn)
        tcol.addLayout(hrow)
        tcol.addWidget(self.summary)

        self.model = TableModel([])
        self.proxy = QSortFilterProxyModel(self)
        self.proxy.setSourceModel(self.model)
        self.proxy.setSortRole(Qt.ItemDataRole.UserRole)
        self.table = QTableView()
        self.table.setModel(self.proxy)
        self.table.setSortingEnabled(True)
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table.setAlternatingRowColors(True)
        self.table.setShowGrid(False)
        self.table.setWordWrap(False)
        self.table.verticalHeader().setVisible(False)
        self.table.verticalHeader().setDefaultSectionSize(26)
        self.table.horizontalHeader().setStretchLastSection(True)
        self.table.horizontalHeader().setHighlightSections(False)
        self.table.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        tcol.addWidget(self.table, 1)
        right.addWidget(top)

        bottom = QWidget()
        bcol = QVBoxLayout(bottom)
        bcol.setContentsMargins(4, 4, 8, 8)
        self.detail_head = QLabel("Select an email to read it here.")
        self.detail_head.setWordWrap(True)
        self.detail_head.setTextFormat(Qt.TextFormat.RichText)
        self.detail_head.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        bcol.addWidget(self.detail_head)
        bcol.addWidget(self._build_reader_bar())
        self.body = QTextBrowser()
        self.body.setOpenLinks(False)           # links open in the browser, mailto: in Hearth
        bcol.addWidget(self.body, 1)
        right.addWidget(bottom)
        right.setStretchFactor(0, 3)
        right.setStretchFactor(1, 2)
        right.setSizes([520, 320])

        split.addWidget(right)
        split.setStretchFactor(0, 0)
        split.setStretchFactor(1, 1)
        outer.addWidget(split, 1)

    def _wire(self) -> None:
        self.connect_btn.clicked.connect(lambda *_: self.connect_account())
        self.sync_btn.clicked.connect(lambda *_: self.sync())
        self.stop_btn.clicked.connect(lambda *_: self._stop_job())
        self.search.textChanged.connect(lambda *_: self._search_timer.start())
        self.hide_promos.toggled.connect(self._promos_toggled)
        self.views.currentRowChanged.connect(self._view_chosen)
        self.table.selectionModel().currentRowChanged.connect(lambda *_: self._row_chosen())
        self.table.doubleClicked.connect(lambda *_: self._row_activated())
        self.table.customContextMenuRequested.connect(self._context_menu)
        self.back_btn.clicked.connect(lambda *_: self._back())
        self.act_new_cat.triggered.connect(lambda *_: self.new_category())
        self.act_edit_cat.triggered.connect(lambda *_: self.edit_category())
        self.act_del_cat.triggered.connect(lambda *_: self.delete_category())

    # ================================================================ data
    def _db_path(self):
        safe = re.sub(r"[^a-z0-9]+", "_", self.address.lower()).strip("_") or "mail"
        return self.ctx.data_dir / f"{safe}.sqlite"

    def _open_store(self) -> None:
        if self.store is not None:
            self.store.close()
        self.store = MailStore(self._db_path())

    def _reload(self) -> None:
        """Re-read everything from the local database and rebuild the screen."""
        self.msgs = self.store.all() if self.store else []
        self.by_uid = {m.uid: m for m in self.msgs}
        if self.address:
            last = self.store.get("last_sync") if self.store else ""
            when = f"last synced {last}" if last else "not synced yet"
            self.account_label.setText(f"  {self.address}  ·  {len(self.msgs):,} emails  ·  {when}")
            self.connect_btn.setText("Account…")
        else:
            self.account_label.setText("  Not connected. Nothing leaves this computer: email is "
                                       "read straight from Gmail and kept in a local file.")
        self.sync_btn.setEnabled(bool(self.address))
        self._refresh_lists(keep_place=True)

    def _refresh_lists(self, keep_place: bool = False) -> None:
        """Rebuild the list on the left and the emails shown; with keep_place, the same
        email stays selected (or the one now in its row, after it was archived)."""
        row = self.table.currentIndex().row()
        self._rebuild_views()
        self._show_view()
        if keep_place and self.current is None and row >= 0 and self.proxy.rowCount():
            self.table.selectRow(min(row, self.proxy.rowCount() - 1))

    def _gmail_factory(self):
        address, password = self.address, self.password
        return lambda: open_gmail(address, password)

    def _visible_msgs(self) -> List[Msg]:
        msgs = [m for m in self.msgs if not m.is_draft]
        if self.hide_promos.isChecked():
            return [m for m in msgs if not (m.promo or m.social)]
        return msgs

    def _rebuild_views(self) -> None:
        keep = self.view_id
        counts: Dict[str, int] = {}
        for m in self._received():
            counts[m.category] = counts.get(m.category, 0) + 1
        self.views.blockSignals(True)
        self.views.clear()

        def add(view_id: str, text: str, enabled: bool = True) -> None:
            item = QListWidgetItem(text)
            item.setData(Qt.ItemDataRole.UserRole, view_id)
            if not enabled:
                item.setFlags(Qt.ItemFlag.NoItemFlags)
            self.views.addItem(item)

        for view_id, text in self.client_view_labels():
            add(view_id, text)
        add(VIEW_ALL, f"🗂   All mail  ({len(self._visible_msgs()):,})")
        add("", "— Find it fast —", enabled=False)
        for view_id, label in SMART_VIEWS:
            add(view_id, label)
        add("", "— Categories —", enabled=False)
        for cat in self.classifier.categories:
            n = counts.get(cat["id"], 0)
            add("c:" + cat["id"], f"{cat['icon']}   {cat['name']}  ({n:,})")
        add("c:other", f"✉   Everything else  ({counts.get('other', 0):,})")

        row = 0
        for i in range(self.views.count()):
            if self.views.item(i).data(Qt.ItemDataRole.UserRole) == keep:
                row = i
                break
        self.views.setCurrentRow(row)
        self.views.blockSignals(False)
        self.view_id = self.views.item(row).data(Qt.ItemDataRole.UserRole)

    # ================================================================ views
    def _view_chosen(self, row: int) -> None:
        item = self.views.item(row)
        if item is None:
            return
        view_id = item.data(Qt.ItemDataRole.UserRole)
        if not view_id:
            return
        self.view_id = view_id
        self.drill = ""
        self._show_view()

    def _promos_toggled(self, on: bool) -> None:
        self.settings.set("hide_promos", bool(on))
        self._rebuild_views()
        self._show_view()

    def _back(self) -> None:
        self.drill = ""
        self._show_view()

    def _show_view(self) -> None:
        query = self.search.text().strip()
        self.back_btn.setVisible(bool(self.drill))
        was = self.current
        overview = self.view_id in (VIEW_INSURANCE, VIEW_SUBS, VIEW_BILLS) and not self.drill and not query
        if self.view_id == VIEW_DRAFTS and not self.drill:
            self.show_drafts()
        elif overview:
            if self.view_id == VIEW_INSURANCE:
                self._show_insurance()
            else:
                self._show_recurring(self.view_id == VIEW_SUBS)
        else:
            self._show_messages(query)
        self._set_current(None)
        if isinstance(was, Msg):                # stay on the email being read
            for row in range(self.model.rowCount()):
                if isinstance(self.model.payload(row), Msg) and self.model.payload(row).uid == was.uid:
                    self.table.selectRow(self.proxy.mapFromSource(self.model.index(row, 0)).row())
                    break

    def _messages_for_view(self) -> List[Msg]:
        msgs = self._visible_msgs()
        if self.drill:
            # drilling into one sender shows everything from them, marketing included
            return [m for m in self.msgs if C.sender_key(m) == self.drill]
        v = self.view_id
        if v in CLIENT_VIEWS:
            return self.client_messages(v)
        msgs = self._received() if v != VIEW_ALL else msgs
        if v == VIEW_ALL:
            return msgs
        if v == VIEW_ATTACH:
            return [m for m in msgs if m.has_att]
        if v == VIEW_INSURANCE:
            return [m for m in msgs if m.category == "insurance"]
        if v == VIEW_SUBS:
            return [m for m in msgs if m.category == "subscriptions"]
        if v == VIEW_BILLS:
            return [m for m in msgs if m.category == "bills"]
        if v.startswith("c:"):
            return [m for m in msgs if m.category == v[2:]]
        return msgs

    def _view_title(self) -> str:
        item = self.views.currentItem()
        text = item.text() if item else ""
        return re.sub(r"\s+\([^)]*\)$", "", text).strip()

    def _show_messages(self, query: str) -> None:
        msgs = self._messages_for_view()
        if query:
            msgs = C.search(msgs, query)
        rows, payloads, bold = [], [], []
        names = self.classifier.names
        is_sent = self.view_id == VIEW_SENT and not self.drill
        for m in msgs:
            who = (m.to_text or "(no one)") if is_sent else m.sender_label
            rows.append([
                ("★" if m.starred else "", int(m.starred)),
                (m.date.strftime("%d %b %Y  %H:%M"), m.date.timestamp()),
                (who, who.lower()),
                (m.subject, m.subject.lower()),
                (names.get(m.category, m.category), names.get(m.category, m.category)),
                (money(m.amount), m.amount if m.amount is not None else -1.0),
                ("📎" if m.has_att else "", 1 if m.has_att else 0),
            ])
            payloads.append(m)
            bold.append(not m.seen)
        self._set_table(["★", "Date", "To" if is_sent else "From", "Subject", "Category", "Amount", "📎"],
                        rows, payloads, widths=[28, 135, 200, 520, 140, 80, 40],
                        sort=(1, Qt.SortOrder.DescendingOrder), bold=bold)
        title = self._view_title()
        if self.drill:
            title = f"Everything from {self.drill}"
        if query:
            title += f"  ·  search: “{query}”"
        self.heading.setText(title)
        self.summary.setText(f"{len(msgs):,} emails. Click a column heading to sort.")

    def _set_table(self, headers, rows, payloads, colours=None, widths=None, sort=None,
                   bold=None) -> None:
        header = self.table.horizontalHeader()
        self.table.setSortingEnabled(False)
        self.model.set_rows(headers, rows, payloads, colours, bold)
        if widths:
            for i, w in enumerate(widths[:-1]):
                self.table.setColumnWidth(i, w)
        # sort=None keeps the order the rows were given in (column -1 = unsorted)
        column, order = sort if sort is not None else (-1, Qt.SortOrder.AscendingOrder)
        header.setSortIndicator(column, order)
        self.table.setSortingEnabled(True)

    # ================================================================ selection
    def _payload_at_current(self):
        idx = self.table.currentIndex()
        if not idx.isValid():
            return None
        return self.model.payload(self.proxy.mapToSource(idx).row())

    def _row_chosen(self) -> None:
        payload = self._payload_at_current()
        if isinstance(payload, Draft):
            self.current = None
            self._show_draft(payload)
        elif isinstance(payload, tuple):
            self._set_current(payload[2])
        else:
            self._set_current(payload)

    def _row_activated(self) -> None:
        payload = self._payload_at_current()
        if isinstance(payload, Draft):
            self.open_draft(payload)
        elif isinstance(payload, tuple):
            self.drill = payload[1]
            self._show_view()
        elif isinstance(payload, Msg):
            self.body.setFocus()

    def _set_current(self, m: Optional[Msg]) -> None:
        self.current = m
        self._read_timer.stop()
        self._show_buttons(msg=m)
        if m is None:
            self._open_timer.stop()
            self.detail_head.setText("Select an email to read it here.")
            self.body.setPlainText("")
            return
        cat = self.classifier.names.get(m.category, m.category)
        flags = []
        if m.has_att:
            flags.append("has attachments")
        if m.promo:
            flags.append("marketing")
        if m.amount is not None:
            flags.append(f"amount mentioned {money(m.amount)}")
        extra = ("  ·  " + "  ·  ".join(flags)) if flags else ""
        saved = self.saved_body(m)
        to_line = f"To: {escape_html(m.to_text)}<br>" if m.to_text else ""
        files = ""
        if saved is not None and saved[1]:
            files = "<br>📎 " + escape_html(", ".join(saved[1]))
        self.detail_head.setText(
            f"<b>{escape_html(m.subject) or '(no subject)'}</b><br>"
            f"{escape_html(m.from_name)} &lt;{escape_html(m.from_email)}&gt;<br>{to_line}"
            f"<span style='color:#9aa0a8'>{m.date.strftime('%A %d %B %Y, %H:%M')}  ·  "
            f"filed under {escape_html(cat)}{extra}</span>{files}")
        if saved is not None:
            self._open_timer.stop()
            self.body.setHtml(text_to_html(saved[0]))
        else:
            self.body.setPlainText((m.snippet + "\n\n" if m.snippet else "") + "Opening the email…")
            self._open_timer.start()
        if not m.seen:
            self._read_timer.start()

    def _context_menu(self, pos) -> None:
        idx = self.table.indexAt(pos)
        if not idx.isValid() or self.current is None:
            return
        menu = QMenu(self)
        for text, fn in (("Reply", self.reply), ("Reply all", lambda: self.reply(reply_all=True)),
                         ("Forward", self.forward), ("Archive", self.archive),
                         ("Delete (to the Bin)", self.move_to_bin),
                         ("Mark read / unread", self.toggle_read), ("Star / unstar", self.toggle_star),
                         ("Open in Gmail", self.open_in_gmail),
                         ("Save attachments…", self.save_attachments),
                         ("Always file this sender under…", self.file_sender),
                         ("Show everything from this sender", self.show_sender)):
            action = menu.addAction(text)
            action.triggered.connect(lambda *_, fn=fn: fn())
        menu.exec(self.table.viewport().mapToGlobal(pos))

    def show_sender(self) -> None:
        if self.current is not None:
            self.drill = C.sender_key(self.current)
            self._show_view()

    # ================================================================ account & sync
    def _saved_password(self) -> str:
        if keyring is None or not self.address:
            return ""
        try:
            saved = keyring.get_password(KEYRING_SERVICE, self.address)
            if not saved:
                saved = keyring.get_password(OLD_KEYRING_SERVICE, self.address)
                if saved:                    # move it across to the new name
                    keyring.set_password(KEYRING_SERVICE, self.address, saved)
            return saved or ""
        except Exception:
            return ""

    def connect_account(self) -> None:
        dlg = ConnectDialog(self.address, int(self.settings.get("months", 24)),
                            keyring is not None, self, name=self.settings.get("your_name", ""),
                            signature=self.settings.get("signature", ""))
        if not dlg.exec():
            return
        new_address = dlg.address.text().strip()
        self.password = dlg.password.text().replace(" ", "")
        self.settings.set("months", int(dlg.months.currentData()))
        self.settings.set("your_name", dlg.your_name.text().strip())
        self.settings.set("signature", dlg.signature.toPlainText().rstrip())
        self._stop_mailbox()                    # it was signed in with the old details
        if new_address.lower() != self.address.lower():
            self.address = new_address
            self.settings.set("address", new_address)
            self._open_store()
        if keyring is not None:
            try:
                if dlg.remember.isChecked():
                    keyring.set_password(KEYRING_SERVICE, self.address, self.password)
                else:
                    keyring.delete_password(KEYRING_SERVICE, self.address)
            except Exception:
                pass
        self._reload()
        self.sync()

    def _busy(self) -> bool:
        return self.job is not None and self.job.isRunning()

    def _start_job(self, fn, on_done, label: str) -> None:
        if self._busy():
            self.ctx.set_status("Still working on the previous request…")
            return
        self.job = Job(fn, self, worded_for_user=(MailError,))
        self.job.progress.connect(self._job_progress)
        self.job.partial.connect(self._job_partial)
        self.job.finished_ok.connect(on_done)
        self.job.failed.connect(self._job_failed)
        self.job.finished.connect(self._job_ended)
        self.progress.setRange(0, 0)
        self.progress.setVisible(True)
        self.stop_btn.setVisible(True)
        self.sync_btn.setEnabled(False)
        self.ctx.set_status(label)
        self.job.start()

    def _stop_job(self) -> None:
        if self.job is not None:
            self.job.stop_requested = True
            self.ctx.set_status("Stopping…")

    def _job_progress(self, text: str, done: int, total: int) -> None:
        if total > 0:
            self.progress.setRange(0, total)
            self.progress.setValue(done)
            self.ctx.set_status(f"{text} {done:,} of {total:,}")
        else:
            self.progress.setRange(0, 0)
            self.ctx.set_status(text)

    def _job_partial(self, kind: str, data) -> None:
        if self.store is None:
            return
        if kind == "messages":
            self.store.upsert(data)
        elif kind == "previews":
            self.store.set_previews(data)
        elif kind == "flags":
            self.store.set_flags({uid: state for uid, state in data.items()
                                  if not self.is_recently_changed(uid)})

    def _job_failed(self, message: str) -> None:
        self.ctx.set_status("Gmail: " + message.splitlines()[0])
        if not self.is_quiet_job:
            QMessageBox.warning(self, "Gmail", message)

    def _job_ended(self) -> None:
        self.progress.setVisible(False)
        self.stop_btn.setVisible(False)
        self.sync_btn.setEnabled(bool(self.address))

    def sync(self, quiet: bool = False) -> None:
        """Fetch what's new from Gmail. quiet: a background check - no dialogs."""
        if not self.address:
            if not quiet:
                self.connect_account()
            return
        if not self.password:
            self.password = self._saved_password()
        if not self.password:
            if not quiet:
                self.connect_account()
            return
        if self._busy():
            return
        if self.store is None:
            self._open_store()
        address, password = self.address, self.password
        classifier = Classifier(self.user_rules)          # private copy for the worker thread
        known = self.store.known_uids()
        validity = self.store.get("uidvalidity")
        months = int(self.settings.get("months", 24))
        pending = self.store.unpreviewed(PREVIEW_CATEGORIES, 400)
        if self.store.get(LABELS_KNOWN) == "1":
            refresh = self.store.newest_uids(FLAG_REFRESH)
        else:                                   # first sync since Hearth learnt about the Inbox
            refresh = sorted(known, reverse=True)
        self.is_quiet_job = quiet

        def work(job: Job) -> dict:
            job.progress.emit("Signing in to Gmail…", 0, 0)
            with GmailClient(address, password) as client:
                return run_sync(
                    client, classifier, known, months, validity,
                    on_messages=lambda msgs: job.partial.emit("messages", msgs),
                    on_previews=lambda items: job.partial.emit("previews", items),
                    on_progress=lambda text, d, t: job.progress.emit(text, d, t),
                    pending_previews=pending,
                    should_stop=lambda: job.stop_requested,
                    refresh_flags=refresh,
                    on_flags=lambda states: job.partial.emit("flags", states))

        self._start_job(work, self._sync_done, "Checking for new mail…" if quiet
                        else "Connecting to Gmail…")

    def _sync_done(self, summary: dict) -> None:
        if self.store is None:
            return
        if summary.get("reset"):
            # Gmail renumbered the mailbox: drop rows that were not just re-downloaded
            self.store.remove_missing(summary.get("window_uids", set()))
        elif not summary.get("stopped") and summary.get("window_uids") is not None:
            since = since_date(int(self.settings.get("months", 24)))
            self.store.remove_missing(summary["window_uids"],
                                      datetime(since.year, since.month, since.day))
        self.store.put("uidvalidity", summary.get("uidvalidity", ""))
        if not summary.get("stopped"):
            self.store.put(LABELS_KNOWN, "1")
        self.store.put("last_sync", datetime.now().strftime("%d %b %Y %H:%M"))
        self._reload()
        note = "" if summary.get("gmail_search", True) else \
            " (attachment and marketing flags unavailable on this account)"
        state = "Stopped early - run Sync again to finish. " if summary.get("stopped") else ""
        self.ctx.set_status(f"{state}Gmail synced: {summary.get('new', 0):,} new emails, "
                            f"{len(self.msgs):,} in total{note}.")

    # ================================================================ single-email actions
    def open_in_gmail(self) -> None:
        m = self.current
        if m is not None:
            QDesktopServices.openUrl(QUrl(gmail_link(self.address, m.msgid, m.thrid)))

    def _need_password(self) -> bool:
        if not self.password:
            self.password = self._saved_password()
        if not self.password:
            QMessageBox.information(self, "Gmail", "Connect to Gmail first (top left) so this "
                                    "email can be downloaded.")
            return False
        return True

    def save_attachments(self, folder: str = "", open_after: bool = True) -> None:
        m = self.current
        if m is None or not self._need_password():
            return
        if folder:
            self._download_attachments(m, folder, open_after)
            return
        base = self.settings.get("attach_dir", "") or os.path.join(str(documents_dir()), "Hearth")
        cat = self.classifier.names.get(m.category, "Other")
        suggested = os.path.join(base, C.safe_name(cat), C.safe_name(C.pretty_sender([m]) or "Sender"))
        try:
            os.makedirs(suggested, exist_ok=True)
        except OSError:
            suggested = str(documents_dir())
        folder = QFileDialog.getExistingDirectory(self, "Save attachments to…", suggested)
        if not folder:
            _remove_if_empty(suggested)
            return
        if os.path.normpath(folder) != os.path.normpath(suggested):
            _remove_if_empty(suggested)
        self._download_attachments(m, folder, True)

    def _download_attachments(self, m: Msg, folder: str, open_after: bool) -> None:
        if not self._ensure_mailbox():
            QMessageBox.information(self, "Gmail", "Connect to Gmail first (top left).")
            return
        self.attachment_targets[m.uid] = (folder, open_after, m.date.strftime("%Y-%m-%d"))
        self._waiting_raw[m.uid] = "attachments"
        self.ctx.set_status("Downloading attachments…")
        self.mailbox.request((RAW, m.uid, "attachments"))

    def save_attachment_files(self, uid: int, raw: bytes) -> None:
        """The email has arrived: save its attachments where the user chose."""
        folder, open_after, stamp = self.attachment_targets.pop(uid, ("", False, ""))
        if not folder:
            return
        saved = []
        try:
            for name, data in attachments_from_raw(raw):
                path = _unique(os.path.join(folder, f"{stamp} {name}"))
                with open(path, "wb") as f:
                    f.write(data)
                saved.append(path)
        except OSError as e:
            log.exception("Saving attachments failed")
            QMessageBox.warning(self, "Gmail", f"The attachments couldn't be saved: {e.strerror or e}")
            return
        if not saved:
            QMessageBox.information(self, "Gmail", "No downloadable attachments were found "
                                    "in that email (the document may be a link instead - "
                                    "use 'Open in Gmail').")
            return
        self.ctx.set_status(f"{len(saved)} attachment(s) saved to {folder}")
        self.last_saved = saved
        if open_after:
            QDesktopServices.openUrl(QUrl.fromLocalFile(folder))

    def shutdown(self) -> None:
        self.shutdown_client()
        if self.job is not None and self.job.isRunning():
            self.job.stop_requested = True
            self.job.wait(5000)
        if self.store is not None:
            self.store.close()



def _unique(path: str) -> str:
    if not os.path.exists(path):
        return path
    stem, ext = os.path.splitext(path)
    n = 2
    while os.path.exists(f"{stem} ({n}){ext}"):
        n += 1
    return f"{stem} ({n}){ext}"


def _remove_if_empty(folder: str) -> None:
    try:
        os.removedirs(folder)
    except OSError:
        pass
