"""The window for writing an email: To, Cc, Bcc, subject, text and attachments. It saves
itself as a draft while you type, so closing it (or Hearth) never loses what you wrote.

A screen: the rules live in compose.py, saving in drafts.py, sending in the Mail screen."""
from __future__ import annotations

import logging
import os
from typing import List

from PySide6.QtCore import QStringListModel, Qt, QTimer, Signal
from PySide6.QtGui import QKeySequence, QShortcut
from PySide6.QtWidgets import (QCompleter, QFileDialog, QFormLayout, QHBoxLayout, QLabel,
                               QLineEdit, QListWidget, QListWidgetItem, QMessageBox,
                               QPlainTextEdit, QPushButton, QVBoxLayout, QWidget)

from ...core.text import human_size
from .compose import MAX_ATTACHMENTS_BYTES, Draft, attachments_size, problems
from .drafts import DraftStore

log = logging.getLogger("hearth.mail")

AUTOSAVE_MS = 4000          # save the draft this long after the last change


class AddressEdit(QLineEdit):
    """A line of email addresses that suggests people you've emailed as you type each one."""

    def __init__(self, contacts: List[str], parent=None):
        super().__init__(parent)
        self._completer = QCompleter(QStringListModel(contacts, self), self)
        self._completer.setCaseSensitivity(Qt.CaseSensitivity.CaseInsensitive)
        self._completer.setFilterMode(Qt.MatchFlag.MatchContains)
        self._completer.setWidget(self)
        self._completer.activated.connect(self._insert)
        self.textEdited.connect(self._suggest)
        self.setPlaceholderText("Names or email addresses, separated by commas")

    def _current_word(self) -> str:
        return self.text()[:self.cursorPosition()].split(",")[-1].strip()

    def _suggest(self, *_args) -> None:
        word = self._current_word()
        if len(word) < 2:
            self._completer.popup().hide()
            return
        self._completer.setCompletionPrefix(word)
        self._completer.complete()

    def _insert(self, chosen: str) -> None:
        before = self.text()[:self.cursorPosition()]
        after = self.text()[self.cursorPosition():]
        head = before.rsplit(",", 1)[0] + ", " if "," in before else ""
        self.setText(f"{head}{chosen}, {after.lstrip(', ')}".rstrip())
        self.setCursorPosition(len(head) + len(chosen) + 2)


class ComposeWindow(QWidget):
    """Writing one email. Asks the Mail screen to send it with `send_wanted`."""

    send_wanted = Signal(object)          # the Draft, already checked
    closed = Signal(str)                  # draft id: the Drafts list may have changed

    def __init__(self, draft: Draft, store: DraftStore, contacts: List[str], from_text: str,
                 parent=None):
        super().__init__(parent, Qt.WindowType.Window)
        self.draft, self.store = draft, store
        self.is_done = False              # sent or discarded: nothing left to save
        self.is_dirty = False
        # a new email that still holds only what it opened with (say, the signature) isn't
        # worth keeping in Drafts
        self._untouched = None if store.load(draft.id) else (draft.to, draft.body)
        self.setWindowTitle(draft.subject or "New email")
        self.setAcceptDrops(True)
        self.resize(760, 640)
        self._build_ui(contacts, from_text)
        self._fill()
        self._wire()

    # ===== building
    def _build_ui(self, contacts: List[str], from_text: str) -> None:
        col = QVBoxLayout(self)
        form = QFormLayout()
        self.to = AddressEdit(contacts)
        self.cc = AddressEdit(contacts)
        self.bcc = AddressEdit(contacts)
        self.bcc.setToolTip("People here get the email without the others seeing their address.")
        self.subject = QLineEdit()
        self.copies_btn = QPushButton("Cc / Bcc")
        self.copies_btn.setToolTip("Copy other people in")
        to_row = QHBoxLayout()
        to_row.addWidget(self.to, 1)
        to_row.addWidget(self.copies_btn)
        form.addRow("From", QLabel(from_text))
        form.addRow("To", to_row)
        form.addRow("Cc", self.cc)
        form.addRow("Bcc", self.bcc)
        form.addRow("Subject", self.subject)
        self.form = form
        col.addLayout(form)
        self.body = QPlainTextEdit()
        col.addWidget(self.body, 1)
        col.addLayout(self._build_attachments())
        col.addLayout(self._build_buttons())

    def _build_attachments(self) -> QHBoxLayout:
        row = QHBoxLayout()
        self.attach_list = QListWidget()
        self.attach_list.setFixedHeight(62)
        self.attach_list.setToolTip("Drop files on this window to attach them.")
        side = QVBoxLayout()
        self.attach_btn = QPushButton("Attach files…")
        self.unattach_btn = QPushButton("Remove")
        self.attach_label = QLabel("")
        self.attach_label.setObjectName("muted")
        for widget in (self.attach_btn, self.unattach_btn, self.attach_label):
            side.addWidget(widget)
        row.addWidget(self.attach_list, 1)
        row.addLayout(side)
        return row

    def _build_buttons(self) -> QHBoxLayout:
        row = QHBoxLayout()
        self.send_btn = QPushButton("Send (Ctrl+Enter)")
        self.send_btn.setObjectName("primary")
        self.save_btn = QPushButton("Save draft (Ctrl+S)")
        self.discard_btn = QPushButton("Discard…")
        self.discard_btn.setObjectName("danger")
        self.status = QLabel("")
        self.status.setObjectName("muted")
        row.addWidget(self.send_btn)
        row.addWidget(self.save_btn)
        row.addWidget(self.status, 1)
        row.addWidget(self.discard_btn)
        return row

    def _fill(self) -> None:
        d = self.draft
        self.to.setText(d.to)
        self.cc.setText(d.cc)
        self.bcc.setText(d.bcc)
        self.subject.setText(d.subject)
        self.body.setPlainText(d.body)
        self._show_copies(bool(d.cc or d.bcc))
        self._fill_attachments()
        if d.to:
            self.body.setFocus()
            self.body.moveCursor(self.body.textCursor().MoveOperation.Start)
        else:
            self.to.setFocus()

    def _wire(self) -> None:
        for edit in (self.to, self.cc, self.bcc, self.subject):
            edit.textChanged.connect(self._changed)
        self.body.textChanged.connect(self._changed)
        self.subject.textChanged.connect(lambda text: self.setWindowTitle(text or "New email"))
        self.copies_btn.clicked.connect(lambda *_: self._show_copies(True))
        self.attach_btn.clicked.connect(lambda *_: self.choose_attachments())
        self.unattach_btn.clicked.connect(lambda *_: self.remove_attachment())
        self.send_btn.clicked.connect(lambda *_: self.send())
        self.save_btn.clicked.connect(lambda *_: self.save(announce=True))
        self.discard_btn.clicked.connect(lambda *_: self.discard())
        for keys in ("Ctrl+Return", "Ctrl+Enter"):
            QShortcut(QKeySequence(keys), self, activated=self.send)
        QShortcut(QKeySequence("Ctrl+S"), self, activated=lambda: self.save(announce=True))
        self._autosave = QTimer(self)
        self._autosave.setSingleShot(True)
        self._autosave.setInterval(AUTOSAVE_MS)
        self._autosave.timeout.connect(self.save)

    def _show_copies(self, is_shown: bool) -> None:
        for edit in (self.cc, self.bcc):
            edit.setVisible(is_shown)
            self.form.labelForField(edit).setVisible(is_shown)
        self.copies_btn.setVisible(not is_shown)

    # ===== attachments
    def _fill_attachments(self) -> None:
        self.attach_list.clear()
        for path in self.draft.attachments:
            size = os.path.getsize(path) if os.path.isfile(path) else 0
            item = QListWidgetItem(f"📎 {os.path.basename(path)}  ({human_size(size)})"
                                   if size else f"⚠ {os.path.basename(path)} (missing)")
            item.setToolTip(path)
            self.attach_list.addItem(item)
        total = attachments_size(self.draft.attachments)
        self.attach_list.setVisible(bool(self.draft.attachments))
        self.unattach_btn.setVisible(bool(self.draft.attachments))
        self.attach_label.setText(f"{human_size(total)} of 25 MB" if total else "")
        self.attach_label.setStyleSheet("color: #e5534b" if total > MAX_ATTACHMENTS_BYTES else "")

    def add_attachments(self, paths: List[str]) -> None:
        """Attach these files (left where they are; read when the email is sent)."""
        added = [p for p in paths if os.path.isfile(p) and p not in self.draft.attachments]
        if added:
            self.draft.attachments.extend(added)
            self._fill_attachments()
            self._changed()

    def choose_attachments(self) -> None:
        paths, _filter = QFileDialog.getOpenFileNames(self, "Attach files")
        self.add_attachments(paths)

    def remove_attachment(self) -> None:
        row = self.attach_list.currentRow()
        if 0 <= row < len(self.draft.attachments):
            del self.draft.attachments[row]
            self._fill_attachments()
            self._changed()

    def dragEnterEvent(self, event) -> None:      # noqa: N802 (Qt's name)
        if event.mimeData().hasUrls():
            event.acceptProposedAction()

    def dropEvent(self, event) -> None:           # noqa: N802 (Qt's name)
        self.add_attachments([url.toLocalFile() for url in event.mimeData().urls()
                              if url.isLocalFile()])

    # ===== saving
    def _changed(self, *_args) -> None:
        self.is_dirty = True
        self.status.setText("")
        self._autosave.start()

    def current_draft(self) -> Draft:
        """The draft as it stands in the boxes."""
        d = self.draft
        d.to, d.cc, d.bcc = self.to.text(), self.cc.text(), self.bcc.text()
        d.subject, d.body = self.subject.text(), self.body.toPlainText()
        return d

    def is_untouched(self) -> bool:
        """True when there is nothing worth keeping: empty, or a new email left as it opened."""
        draft = self.current_draft()
        if draft.is_empty():
            return True
        opened_with = self._untouched
        return (opened_with is not None and (draft.to, draft.body) == opened_with
                and not any((draft.cc.strip(), draft.bcc.strip(), draft.subject.strip(),
                             draft.attachments)))

    def save(self, announce: bool = False) -> bool:
        """Save the draft (quietly, unless `announce`). False if it couldn't be saved."""
        if self.is_done:
            return True
        draft = self.current_draft()
        try:
            if self.is_untouched():
                self.store.delete(draft.id)
            else:
                self.store.save(draft)
        except OSError:
            log.exception("Saving a draft failed")
            self.status.setText("Couldn't save the draft - is the disk full?")
            return False
        self.is_dirty = False
        if announce:
            self.status.setText("Saved in Drafts.")
        return True

    def discard(self) -> None:
        if not self.is_untouched() and QMessageBox.question(
                self, "Discard", "Throw this email away? It won't be kept in Drafts."
        ) != QMessageBox.StandardButton.Yes:
            return
        self.is_done = True
        self.store.delete(self.draft.id)
        self.close()

    # ===== sending
    def send(self) -> None:
        """Check the email, then ask the Mail screen to send it."""
        if self.is_done or not self.send_btn.isEnabled():
            return
        draft = self.current_draft()
        found = problems(draft)
        if found:
            QMessageBox.information(self, "Send", "\n\n".join(found))
            return
        if not draft.subject.strip() and QMessageBox.question(
                self, "Send", "Send it without a subject?") != QMessageBox.StandardButton.Yes:
            self.subject.setFocus()
            return
        self.save()
        self.set_sending(True)
        self.send_wanted.emit(draft)

    def set_sending(self, is_sending: bool) -> None:
        for widget in (self.send_btn, self.save_btn, self.discard_btn, self.attach_btn,
                       self.unattach_btn):
            widget.setEnabled(not is_sending)
        self.status.setText("Sending…" if is_sending else "")

    def sent_ok(self) -> None:
        """The email has gone: forget the draft and close."""
        self.is_done = True
        self.store.delete(self.draft.id)
        self.close()

    def send_failed(self, message: str) -> None:
        self.set_sending(False)
        self.status.setText("Not sent - kept in Drafts.")
        QMessageBox.warning(self, "Not sent", message)

    def closeEvent(self, event) -> None:          # noqa: N802 (Qt's name)
        self._autosave.stop()
        if not self.is_done and not self.save():
            if QMessageBox.question(self, "Close", "The draft couldn't be saved. Close anyway "
                                    "and lose it?") != QMessageBox.StandardButton.Yes:
                event.ignore()
                return
        self.closed.emit(self.draft.id)
        super().closeEvent(event)
