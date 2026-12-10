"""The Mail tool: a read-only window onto Gmail, organised by what the email is for."""
from __future__ import annotations

import logging
import os
import re
from datetime import datetime
from typing import Dict, List, Optional

from PySide6.QtCore import QAbstractTableModel, QModelIndex, QSortFilterProxyModel, Qt, QThread, QTimer, QUrl, Signal
from PySide6.QtGui import QColor, QDesktopServices
from PySide6.QtWidgets import (QAbstractItemView, QCheckBox, QComboBox, QDialog, QDialogButtonBox,
                               QFileDialog, QFormLayout, QHBoxLayout, QInputDialog,
                               QLabel, QLineEdit, QListWidget, QListWidgetItem, QMenu, QMessageBox,
                               QPlainTextEdit, QProgressBar, QPushButton, QSplitter, QTableView,
                               QToolButton, QVBoxLayout, QWidget)

from ...core.paths import documents_dir
from . import classify as C
from .classify import Classifier, Msg
from .imap_client import (GmailClient, MailError, attachments_from_raw, gmail_link,
                          since_date, text_from_raw)
from .rules import load_user_rules, save_user_rules
from .store import MailStore
from .sync import PREVIEW_CATEGORIES, run_sync

log = logging.getLogger("hearth.mail")

try:
    import keyring  # type: ignore
except Exception:  # pragma: no cover - optional
    keyring = None

KEYRING_SERVICE = "Hearth-Gmail"
OLD_KEYRING_SERVICE = "LifeTools-Gmail"      # where the password was kept before the rename
MONTH_CHOICES = [("Last 6 months", 6), ("Last 12 months", 12), ("Last 2 years", 24),
                 ("Last 5 years", 60), ("Everything", 0)]

APP_PASSWORD_HELP = """<b>How to get a Gmail app password</b> (2 minutes, once)<br><br>
1. Go to <a href="https://myaccount.google.com/apppasswords">myaccount.google.com/apppasswords</a>
and sign in. (2-Step Verification must be switched on for your Google account - the page tells
you if it isn't.)<br>
2. Type a name such as <i>Hearth</i> and click <b>Create</b>.<br>
3. Google shows a 16-letter password. Copy it into the box above.<br><br>
An app password lets this program read your mail without ever seeing your real Google password.
Hearth opens your mailbox <b>read-only</b>: it cannot send, change or delete anything.
You can cancel the app password at any time from the same Google page."""


def money(value: Optional[float]) -> str:
    return "" if value is None else f"£{value:,.2f}"


def fmt_date(d) -> str:
    return d.strftime("%d %b %Y") if d else ""


# ------------------------------------------------------------------ background job

class Job(QThread):
    """Runs one function off the GUI thread. The function gets this job to report through."""

    progress = Signal(str, int, int)
    partial = Signal(str, object)
    finished_ok = Signal(object)
    failed = Signal(str)

    def __init__(self, fn, parent=None):
        super().__init__(parent)
        self.fn = fn
        self.stop_requested = False

    def run(self) -> None:
        try:
            self.finished_ok.emit(self.fn(self))
        except MailError as e:
            self.failed.emit(str(e))
        except Exception as e:
            log.exception("Mail job failed")
            self.failed.emit(f"Something went wrong: {e}")


# ------------------------------------------------------------------ table models

class TableModel(QAbstractTableModel):
    """Generic read-only table: rows are lists of (display, sort_value); payload per row."""

    def __init__(self, headers: List[str], parent=None):
        super().__init__(parent)
        self.headers = headers
        self.rows: List[List[tuple]] = []
        self.payloads: List[object] = []
        self.colours: List[Optional[QColor]] = []

    def set_rows(self, headers: List[str], rows: List[List[tuple]], payloads: List[object],
                 colours: Optional[List[Optional[QColor]]] = None) -> None:
        self.beginResetModel()
        self.headers = list(headers)
        self.rows, self.payloads = rows, payloads
        self.colours = colours or [None] * len(rows)
        self.endResetModel()

    def rowCount(self, parent=QModelIndex()) -> int:
        return 0 if parent.isValid() else len(self.rows)

    def columnCount(self, parent=QModelIndex()) -> int:
        return 0 if parent.isValid() else len(self.headers)

    def headerData(self, section, orientation, role=Qt.ItemDataRole.DisplayRole):
        if role == Qt.ItemDataRole.DisplayRole and orientation == Qt.Orientation.Horizontal:
            return self.headers[section]
        return None

    def data(self, index, role=Qt.ItemDataRole.DisplayRole):
        if not index.isValid():
            return None
        cell = self.rows[index.row()][index.column()]
        if role == Qt.ItemDataRole.DisplayRole:
            return cell[0]
        if role == Qt.ItemDataRole.UserRole:
            return cell[1]
        if role == Qt.ItemDataRole.ToolTipRole:
            return cell[0]
        if role == Qt.ItemDataRole.ForegroundRole:
            return self.colours[index.row()]
        return None

    def payload(self, row: int):
        return self.payloads[row] if 0 <= row < len(self.payloads) else None


# ------------------------------------------------------------------ dialogs

class ConnectDialog(QDialog):
    def __init__(self, address: str, months: int, can_remember: bool, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Connect to Gmail")
        self.setMinimumWidth(520)
        col = QVBoxLayout(self)
        form = QFormLayout()
        self.address = QLineEdit(address)
        self.address.setPlaceholderText("you@gmail.com")
        self.password = QLineEdit()
        self.password.setEchoMode(QLineEdit.EchoMode.Password)
        self.password.setPlaceholderText("16-letter app password (not your Google password)")
        self.months = QComboBox()
        for label, value in MONTH_CHOICES:
            self.months.addItem(label, value)
        idx = self.months.findData(months)
        self.months.setCurrentIndex(idx if idx >= 0 else 2)
        self.remember = QCheckBox("Remember the app password on this computer "
                                  "(kept in your system's secure password store)")
        self.remember.setChecked(can_remember)
        self.remember.setEnabled(can_remember)
        if not can_remember:
            self.remember.setText("Remembering the password needs the 'keyring' package - "
                                  "you'll be asked each time for now")
        form.addRow("Gmail address", self.address)
        form.addRow("App password", self.password)
        form.addRow("How far back", self.months)
        col.addLayout(form)
        col.addWidget(self.remember)
        help_label = QLabel(APP_PASSWORD_HELP)
        help_label.setWordWrap(True)
        help_label.setTextFormat(Qt.TextFormat.RichText)
        help_label.setOpenExternalLinks(True)
        help_label.setObjectName("card")
        help_label.setContentsMargins(12, 10, 12, 10)
        col.addWidget(help_label)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok
                                   | QDialogButtonBox.StandardButton.Cancel)
        buttons.button(QDialogButtonBox.StandardButton.Ok).setText("Connect and sync")
        buttons.accepted.connect(self._check)
        buttons.rejected.connect(self.reject)
        col.addWidget(buttons)

    def _check(self) -> None:
        if "@" not in self.address.text() or len(self.password.text().replace(" ", "")) < 8:
            QMessageBox.warning(self, "Connect to Gmail",
                                "Enter your Gmail address and the app password.")
            return
        self.accept()


class RulesDialog(QDialog):
    """Edit the user's own keywords and senders for one category."""

    def __init__(self, name: str, extra: dict, parent=None):
        super().__init__(parent)
        self.setWindowTitle(f"Rules for '{name}'")
        self.setMinimumSize(520, 420)
        col = QVBoxLayout(self)
        note = QLabel("Add your own rules on top of the built-in ones. One per line.<br>"
                      "<b>Subject words</b>: an email whose subject contains one of these is filed here.<br>"
                      "<b>Senders</b>: part of an address or name, e.g. <i>stmarys</i> or "
                      "<i>octopus.energy</i>. Start with * to match anywhere in the address.")
        note.setWordWrap(True)
        note.setTextFormat(Qt.TextFormat.RichText)
        col.addWidget(note)
        col.addWidget(QLabel("Subject words or phrases"))
        self.keywords = QPlainTextEdit("\n".join(extra.get("keywords", [])))
        col.addWidget(self.keywords)
        col.addWidget(QLabel("Senders"))
        self.senders = QPlainTextEdit("\n".join(extra.get("senders", [])))
        col.addWidget(self.senders)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Save
                                   | QDialogButtonBox.StandardButton.Cancel)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        col.addWidget(buttons)

    def result_rules(self) -> dict:
        def lines(widget):
            return [x.strip() for x in widget.toPlainText().splitlines() if x.strip()]
        return {"keywords": lines(self.keywords), "senders": lines(self.senders)}


# ------------------------------------------------------------------ the tool

VIEW_ALL, VIEW_INSURANCE, VIEW_SUBS, VIEW_BILLS, VIEW_ATTACH = "all", "v:ins", "v:subs", "v:bills", "v:att"
SMART_VIEWS = [
    (VIEW_INSURANCE, "🛡   Insurance documents"),
    (VIEW_SUBS, "🔁   Subscriptions"),
    (VIEW_BILLS, "💡   Regular bills"),
    (VIEW_ATTACH, "📎   With attachments"),
]


class MailWidget(QWidget):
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
        self.view_id = VIEW_ALL
        self.drill = ""                         # sender key when drilling into an overview row
        self.current: Optional[Msg] = None
        self.body_cache: Dict[int, str] = {}
        self.last_saved: List[str] = []

        self._build_ui()
        self._wire()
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
        self.table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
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
        brow = QHBoxLayout()
        self.gmail_btn = QPushButton("Open in Gmail")
        self.attach_btn = QPushButton("Save attachments…")
        self.file_btn = QPushButton("Always file this sender under…")
        self.full_btn = QPushButton("Load full text")
        for b in (self.gmail_btn, self.attach_btn, self.file_btn, self.full_btn):
            b.setEnabled(False)
            brow.addWidget(b)
        brow.addStretch(1)
        bcol.addLayout(brow)
        self.body = QPlainTextEdit()
        self.body.setReadOnly(True)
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
        self.gmail_btn.clicked.connect(lambda *_: self.open_in_gmail())
        self.attach_btn.clicked.connect(lambda *_: self.save_attachments())
        self.file_btn.clicked.connect(lambda *_: self.file_sender())
        self.full_btn.clicked.connect(lambda *_: self.load_full_text())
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
            self.account_label.setText(f"  {self.address}  ·  {len(self.msgs):,} emails  ·  {when}"
                                       "  ·  read-only")
            self.connect_btn.setText("Account…")
        else:
            self.account_label.setText("  Not connected. Nothing leaves this computer: email is "
                                       "read straight from Gmail and kept in a local file.")
        self.sync_btn.setEnabled(bool(self.address))
        self._rebuild_views()
        self._show_view()

    def _visible_msgs(self) -> List[Msg]:
        if self.hide_promos.isChecked():
            return [m for m in self.msgs if not (m.promo or m.social)]
        return self.msgs

    def _rebuild_views(self) -> None:
        keep = self.view_id
        counts: Dict[str, int] = {}
        for m in self._visible_msgs():
            counts[m.category] = counts.get(m.category, 0) + 1
        self.views.blockSignals(True)
        self.views.clear()

        def add(view_id: str, text: str, enabled: bool = True) -> None:
            item = QListWidgetItem(text)
            item.setData(Qt.ItemDataRole.UserRole, view_id)
            if not enabled:
                item.setFlags(Qt.ItemFlag.NoItemFlags)
            self.views.addItem(item)

        add(VIEW_ALL, f"📥   All mail  ({len(self._visible_msgs()):,})")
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
        overview = self.view_id in (VIEW_INSURANCE, VIEW_SUBS, VIEW_BILLS) and not self.drill and not query
        if overview:
            if self.view_id == VIEW_INSURANCE:
                self._show_insurance()
            else:
                self._show_recurring(self.view_id == VIEW_SUBS)
        else:
            self._show_messages(query)
        self._set_current(None)

    def _messages_for_view(self) -> List[Msg]:
        msgs = self._visible_msgs()
        if self.drill:
            # drilling into one sender shows everything from them, marketing included
            return [m for m in self.msgs if C.sender_key(m) == self.drill]
        v = self.view_id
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
        return re.sub(r"\s+\([\d,]+\)$", "", text).strip()

    def _show_messages(self, query: str) -> None:
        msgs = self._messages_for_view()
        if query:
            msgs = C.search(msgs, query)
        rows, payloads = [], []
        names = self.classifier.names
        for m in msgs:
            rows.append([
                (m.date.strftime("%d %b %Y  %H:%M"), m.date.timestamp()),
                (m.sender_label, m.sender_label.lower()),
                (m.subject, m.subject.lower()),
                (names.get(m.category, m.category), names.get(m.category, m.category)),
                (money(m.amount), m.amount if m.amount is not None else -1.0),
                ("📎" if m.has_att else "", 1 if m.has_att else 0),
            ])
            payloads.append(m)
        self._set_table(["Date", "From", "Subject", "Category", "Amount", "📎"], rows, payloads,
                        widths=[135, 200, 520, 140, 80, 40], sort=(0, Qt.SortOrder.DescendingOrder))
        title = self._view_title()
        if self.drill:
            title = f"Everything from {self.drill}"
        if query:
            title += f"  ·  search: “{query}”"
        self.heading.setText(title)
        self.summary.setText(f"{len(msgs):,} emails. Click a column heading to sort.")

    def _show_insurance(self) -> None:
        rows_in = C.insurance_overview(self._visible_msgs())
        rows, payloads, colours = [], [], []
        today = datetime.now().date()
        for r in rows_in:
            doc = r.latest_doc
            soon = r.renewal is not None and 0 <= (r.renewal - today).days <= 45
            rows.append([
                (r.provider, r.provider.lower()),
                (r.kind, r.kind),
                (fmt_date(doc.date), doc.date.timestamp()),
                (doc.subject, doc.subject.lower()),
                ("📎" if doc.has_att else "", 1 if doc.has_att else 0),
                (fmt_date(r.renewal), r.renewal.toordinal() if r.renewal else 0),
                (money(r.amount), r.amount if r.amount is not None else -1.0),
                (str(r.count), r.count),
            ])
            payloads.append(("row", r.key, doc))
            colours.append(QColor("#e0a030") if soon else None)
        self._set_table(["Insurer", "Cover", "Latest document", "Subject", "📎", "Renewal mentioned",
                         "Amount mentioned", "Emails"], rows, payloads, colours,
                        widths=[170, 90, 120, 430, 40, 140, 130, 60],
                        sort=(2, Qt.SortOrder.DescendingOrder))
        self.heading.setText("Insurance documents - the latest from each insurer")
        self.summary.setText(
            f"{len(rows_in)} policies found (quotes and marketing left out). Select a row to read "
            "the latest document email; 'Save attachments' saves the PDFs; double-click a row for "
            "every email from that insurer. Renewal dates and amounts are read from the email "
            "text, so check them against the document. Amber = renewal within 45 days.")

    def _show_recurring(self, subscriptions: bool) -> None:
        cats = ("subscriptions",) if subscriptions else ("bills",)
        rows_in = C.recurring_overview(self._visible_msgs(), categories=cats, discover=subscriptions)
        rows, payloads, colours = [], [], []
        status_colour = {"Active": None, "Possibly lapsed": QColor("#e0a030"),
                         "Lapsed?": QColor("#7d838c"), "Cancelled": QColor("#7d838c")}
        for r in rows_in:
            yearly = r.yearly_cost
            rows.append([
                (r.name, r.name.lower()),
                (r.status, r.status),
                (r.frequency, r.per_year),
                (money(r.amount), r.amount if r.amount is not None else -1.0),
                (money(yearly), yearly if yearly is not None else -1.0),
                (fmt_date(r.last.date), r.last.date.timestamp()),
                (fmt_date(r.next_due), r.next_due.toordinal() if r.next_due else 0),
                (str(r.count), r.count),
                ("" if r.known_service else "spotted by pattern", 0 if r.known_service else 1),
            ])
            payloads.append(("row", r.key, r.last))
            colours.append(status_colour.get(r.status))
        self._set_table(["Service", "Status", "How often", "Last amount", "Per year", "Last email",
                         "Next expected", "Payments seen", "Note"], rows, payloads, colours,
                        widths=[210, 120, 120, 100, 100, 110, 120, 110, 140], sort=None)
        total, counted, skipped = C.yearly_total(rows_in)
        what = "Subscriptions" if subscriptions else "Regular bills"
        self.heading.setText(f"{what} - worked out from receipts and billing emails")
        text = (f"{len(rows_in)} found. Active ones with a price: about {money(total)} a year "
                f"({money(total / 12)} a month) across {counted}.")
        if skipped:
            text += f" {skipped} more are active but no price was found in the emails."
        text += (" These are estimates read from email text - a guide to what to check, not an "
                 "exact figure. Double-click a row to see the emails behind it.")
        self.summary.setText(text)

    def _set_table(self, headers, rows, payloads, colours=None, widths=None, sort=None) -> None:
        header = self.table.horizontalHeader()
        self.table.setSortingEnabled(False)
        self.model.set_rows(headers, rows, payloads, colours)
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
        if isinstance(payload, tuple):
            self._set_current(payload[2])
        else:
            self._set_current(payload)

    def _row_activated(self) -> None:
        payload = self._payload_at_current()
        if isinstance(payload, tuple):
            self.drill = payload[1]
            self._show_view()
        elif payload is not None:
            self.open_in_gmail()

    def _set_current(self, m: Optional[Msg]) -> None:
        self.current = m
        has = m is not None
        for b in (self.gmail_btn, self.file_btn):
            b.setEnabled(has)
        self.attach_btn.setEnabled(has and m.has_att)
        self.full_btn.setEnabled(has)
        if not has:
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
        self.detail_head.setText(
            f"<b>{_esc(m.subject) or '(no subject)'}</b><br>"
            f"{_esc(m.from_name)} &lt;{_esc(m.from_email)}&gt;<br>"
            f"<span style='color:#9aa0a8'>{m.date.strftime('%A %d %B %Y, %H:%M')}  ·  "
            f"filed under {_esc(cat)}{extra}</span>")
        text = self.body_cache.get(m.uid) or m.snippet
        self.body.setPlainText(text or "(The text of this email hasn't been downloaded. "
                               "Click 'Load full text', or 'Open in Gmail'.)")

    def _context_menu(self, pos) -> None:
        idx = self.table.indexAt(pos)
        if not idx.isValid() or self.current is None:
            return
        menu = QMenu(self)
        for text, fn in (("Open in Gmail", self.open_in_gmail),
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
                            keyring is not None, self)
        if not dlg.exec():
            return
        new_address = dlg.address.text().strip()
        self.password = dlg.password.text().replace(" ", "")
        self.settings.set("months", int(dlg.months.currentData()))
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
        self.job = Job(fn, self)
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

    def _job_failed(self, message: str) -> None:
        self.ctx.set_status("Gmail: " + message.splitlines()[0])
        QMessageBox.warning(self, "Gmail", message)

    def _job_ended(self) -> None:
        self.progress.setVisible(False)
        self.stop_btn.setVisible(False)
        self.sync_btn.setEnabled(bool(self.address))

    def sync(self) -> None:
        if not self.address:
            self.connect_account()
            return
        if not self.password:
            self.password = self._saved_password()
        if not self.password:
            self.connect_account()
            return
        if self.store is None:
            self._open_store()
        address, password = self.address, self.password
        classifier = Classifier(self.user_rules)          # private copy for the worker thread
        known = self.store.known_uids()
        validity = self.store.get("uidvalidity")
        months = int(self.settings.get("months", 24))
        pending = self.store.unpreviewed(PREVIEW_CATEGORIES, 400)

        def work(job: Job) -> dict:
            job.progress.emit("Signing in to Gmail (read-only)…", 0, 0)
            with GmailClient(address, password) as client:
                return run_sync(
                    client, classifier, known, months, validity,
                    on_messages=lambda msgs: job.partial.emit("messages", msgs),
                    on_previews=lambda items: job.partial.emit("previews", items),
                    on_progress=lambda text, d, t: job.progress.emit(text, d, t),
                    pending_previews=pending,
                    should_stop=lambda: job.stop_requested)

        self._start_job(work, self._sync_done, "Connecting to Gmail…")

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

    def load_full_text(self) -> None:
        m = self.current
        if m is None or not self._need_password():
            return
        address, password, uid = self.address, self.password, m.uid

        def work(job: Job):
            job.progress.emit("Downloading the email…", 0, 0)
            with GmailClient(address, password) as client:
                return uid, text_from_raw(client.fetch_raw(uid), limit=200000)

        def done(result) -> None:
            got_uid, text = result
            self.body_cache[got_uid] = text or "(This email has no readable text.)"
            if self.current is not None and self.current.uid == got_uid:
                self.body.setPlainText(self.body_cache[got_uid])
            self.ctx.set_status("Email loaded.")

        self._start_job(work, done, "Downloading the email…")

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
        address, password, uid = self.address, self.password, m.uid
        stamp = m.date.strftime("%Y-%m-%d")

        def work(job: Job):
            job.progress.emit("Downloading attachments…", 0, 0)
            with GmailClient(address, password) as client:
                raw = client.fetch_raw(uid)
            saved = []
            for name, data in attachments_from_raw(raw):
                path = _unique(os.path.join(folder, f"{stamp} {name}"))
                with open(path, "wb") as f:
                    f.write(data)
                saved.append(path)
            return saved

        def done(saved) -> None:
            if not saved:
                QMessageBox.information(self, "Gmail", "No downloadable attachments were found "
                                        "in that email (the document may be a link instead - "
                                        "use 'Open in Gmail').")
                return
            self.ctx.set_status(f"{len(saved)} attachment(s) saved to {folder}")
            self.last_saved = saved
            if open_after:
                QDesktopServices.openUrl(QUrl.fromLocalFile(folder))

        self._start_job(work, done, "Downloading attachments…")

    # ================================================================ rules
    def _save_rules(self) -> None:
        save_user_rules(self.rules_path, self.user_rules)
        self.classifier = Classifier(self.user_rules)
        if self.store is not None:
            changed = []
            for m in self.msgs:
                cat = self.classifier.classify(m.from_name, m.from_email, m.subject)
                if cat != m.category:
                    m.category = cat
                    changed.append((m.uid, cat))
            if changed:
                self.store.set_categories(changed)
            self.ctx.set_status(f"Rules saved. {len(changed):,} emails re-filed.")
        self._rebuild_views()
        self._show_view()

    def file_sender(self) -> None:
        m = self.current
        if m is None:
            return
        names = [c["name"] for c in self.classifier.categories] + ["Everything else"]
        ids = [c["id"] for c in self.classifier.categories] + ["other"]
        current = ids.index(m.category) if m.category in ids else 0
        choice, ok = QInputDialog.getItem(
            self, "File this sender", f"Always file email from {m.from_email} under:",
            names, current, False)
        if not ok:
            return
        domain = C.sender_domain(m.from_email)
        key = m.from_email.lower()
        if C.sender_key(m) == domain:
            whole = QMessageBox.question(
                self, "File this sender",
                f"Apply to every address at {domain}?\n\n"
                f"Yes = everything from {domain}\nNo = only {m.from_email}",
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No)
            if whole == QMessageBox.StandardButton.Yes:
                key = "@" + domain
        self.user_rules.setdefault("sender_overrides", {})[key] = ids[names.index(choice)]
        self._save_rules()

    def _selected_category(self) -> Optional[dict]:
        if not self.view_id.startswith("c:"):
            return None
        cid = self.view_id[2:]
        return next((c for c in self.classifier.categories if c["id"] == cid), None)

    def new_category(self) -> None:
        name, ok = QInputDialog.getText(self, "New category", "Name (e.g. Scouts, Allotment, Car club):")
        name = (name or "").strip()
        if not ok or not name:
            return
        cid = re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-") or "custom"
        existing = {c["id"] for c in self.classifier.categories} | {"other"}
        base, n = cid, 2
        while cid in existing:
            cid, n = f"{base}-{n}", n + 1
        dlg = RulesDialog(name, {}, self)
        if not dlg.exec():
            return
        rules = dlg.result_rules()
        self.user_rules.setdefault("custom_categories", []).append(
            {"id": cid, "name": name, "icon": "📁", "senders": rules["senders"],
             "keywords": rules["keywords"]})
        self.view_id = "c:" + cid
        self._save_rules()

    def edit_category(self) -> None:
        cat = self._selected_category()
        if cat is None:
            QMessageBox.information(self, "Categories", "Select a category in the list on the "
                                    "left first.")
            return
        custom = next((c for c in self.user_rules.get("custom_categories", [])
                       if c["id"] == cat["id"]), None)
        extra = custom if custom is not None else self.user_rules.setdefault("extra", {}).get(cat["id"], {})
        dlg = RulesDialog(cat["name"], extra, self)
        if not dlg.exec():
            return
        rules = dlg.result_rules()
        if custom is not None:
            custom["keywords"], custom["senders"] = rules["keywords"], rules["senders"]
        else:
            self.user_rules.setdefault("extra", {})[cat["id"]] = rules
        self._save_rules()

    def delete_category(self) -> None:
        cat = self._selected_category()
        customs = self.user_rules.get("custom_categories", [])
        if cat is None or not any(c["id"] == cat["id"] for c in customs):
            QMessageBox.information(self, "Categories", "Select one of your own categories first. "
                                    "Built-in categories can't be deleted.")
            return
        self.user_rules["custom_categories"] = [c for c in customs if c["id"] != cat["id"]]
        self.user_rules["sender_overrides"] = {k: v for k, v in self.user_rules.get(
            "sender_overrides", {}).items() if v != cat["id"]}
        self.view_id = VIEW_ALL
        self._save_rules()

    def shutdown(self) -> None:
        if self.job is not None and self.job.isRunning():
            self.job.stop_requested = True
            self.job.wait(5000)
        if self.store is not None:
            self.store.close()


def _esc(text: str) -> str:
    return (text or "").replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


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
