"""Pieces of the Mail screen: the background job runner, the table model, and the
account and category-rules dialogs."""
from __future__ import annotations

import logging
from typing import List, Optional

from PySide6.QtCore import QAbstractTableModel, QModelIndex, Qt, QThread, Signal
from PySide6.QtGui import QColor, QFont
from PySide6.QtWidgets import (QCheckBox, QComboBox, QDialog, QDialogButtonBox, QFormLayout,
                               QLabel, QLineEdit, QMessageBox, QPlainTextEdit, QVBoxLayout)

from .imap_client import MailError

log = logging.getLogger("hearth.mail")


def money(value: Optional[float]) -> str:
    """£1,234.50, or "" when there's no amount."""
    return "" if value is None else f"£{value:,.2f}"


def fmt_date(d) -> str:
    """13 Dec 2026, or "" for no date."""
    return d.strftime("%d %b %Y") if d else ""

MONTH_CHOICES = [("Last 6 months", 6), ("Last 12 months", 12), ("Last 2 years", 24),
                 ("Last 5 years", 60), ("Everything", 0)]

APP_PASSWORD_HELP = """<b>How to get a Gmail app password</b> (2 minutes, once)<br><br>
1. Go to <a href="https://myaccount.google.com/apppasswords">myaccount.google.com/apppasswords</a>
and sign in. (2-Step Verification must be switched on for your Google account - the page tells
you if it isn't.)<br>
2. Type a name such as <i>Hearth</i> and click <b>Create</b>.<br>
3. Google shows a 16-letter password. Copy it into the box above.<br><br>
An app password lets Hearth read your mail and send the emails you write, without ever seeing
your real Google password. Hearth only changes your mailbox when you ask it to (marking read,
starring, archiving, or moving an email to Gmail's Bin), and never deletes anything for good.
You can cancel the app password at any time from the same Google page."""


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
        self.bold: List[bool] = []
        self._bold_font = QFont()
        self._bold_font.setBold(True)

    def set_rows(self, headers: List[str], rows: List[List[tuple]], payloads: List[object],
                 colours: Optional[List[Optional[QColor]]] = None,
                 bold: Optional[List[bool]] = None) -> None:
        """Replace everything shown. `bold` marks rows to stand out (unread emails)."""
        self.beginResetModel()
        self.headers = list(headers)
        self.rows, self.payloads = rows, payloads
        self.colours = colours or [None] * len(rows)
        self.bold = bold or [False] * len(rows)
        self.endResetModel()

    def set_cell(self, row: int, column: int, cell: tuple, is_bold: Optional[bool] = None) -> None:
        """Change one cell (and the row's boldness) in place, keeping the selection."""
        if not (0 <= row < len(self.rows)):
            return
        self.rows[row][column] = cell
        if is_bold is not None:
            self.bold[row] = is_bold
        self.dataChanged.emit(self.index(row, 0), self.index(row, len(self.headers) - 1))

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
        if role == Qt.ItemDataRole.FontRole and self.bold[index.row()]:
            return self._bold_font
        return None

    def payload(self, row: int):
        return self.payloads[row] if 0 <= row < len(self.payloads) else None


# ------------------------------------------------------------------ dialogs

class ConnectDialog(QDialog):
    """Gmail address, app password, how far back to sync, and how your emails are signed."""

    def __init__(self, address: str, months: int, can_remember: bool, parent=None,
                 name: str = "", signature: str = ""):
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
        self.your_name = QLineEdit(name)
        self.your_name.setPlaceholderText("e.g. Jo Bloggs - shown to the people you email")
        self.signature = QPlainTextEdit(signature)
        self.signature.setPlaceholderText("Added to the end of new emails (optional)")
        self.signature.setFixedHeight(64)
        form.addRow("Gmail address", self.address)
        form.addRow("App password", self.password)
        form.addRow("How far back", self.months)
        form.addRow("Your name", self.your_name)
        form.addRow("Signature", self.signature)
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
