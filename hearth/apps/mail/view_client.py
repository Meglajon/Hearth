"""The email-client half of the Mail screen: Inbox, Starred, Sent and Drafts; reading whole
emails; writing, replying and forwarding; archiving, the Bin, read/unread and stars; and
checking for new mail every few minutes.

A mixin for MailWidget (view.py), which owns the widgets used here. The rules live in
compose.py, reading.py and drafts.py; Gmail is reached through mailbox.py and smtp_client.py.
"""
from __future__ import annotations

import logging
import time
from typing import Dict, List, Optional, Tuple

from PySide6.QtCore import QEvent, Qt, QTimer, QUrl
from PySide6.QtGui import QDesktopServices, QKeySequence, QShortcut
from PySide6.QtWidgets import QMenu, QMessageBox, QPushButton, QToolButton, QWidget

from ...core.job import Job
from ...core.layout import flow_bar
from ...core.text import escape_html
from . import smtp_client
from .classify import Msg
from .compose import (ComposeError, Draft, bcc_addresses, build_message, contacts, forward_draft,
                      reply_draft, with_signature)
from .compose_window import ComposeWindow
from .drafts import DraftStore
from .imap_client import INBOX, SENT, MailError
from .mailbox import BODY, CHANGE, RAW, MailboxWorker
from .reading import parse_original
from .storage_window import StorageWindow

log = logging.getLogger("hearth.mail")

VIEW_INBOX, VIEW_STARRED, VIEW_SENT, VIEW_DRAFTS = "inbox", "starred", "sent", "drafts"
CLIENT_VIEWS = (VIEW_INBOX, VIEW_STARRED, VIEW_SENT, VIEW_DRAFTS)
CHECK_EVERY_MS = 5 * 60 * 1000     # how often to look for new mail while Hearth is open
FIRST_CHECK_MS = 4000              # ...and the first look, soon after opening
MARK_READ_MS = 1500                # an email shown this long counts as read
OPEN_DELAY_MS = 200                # wait for arrow keys to settle before downloading an email
RECENT_CHANGE_S = 180              # a sync's older news doesn't undo a change you just made


class ClientMixin:
    """Email-client behaviour of the Mail screen."""

    # ================================================================ setting up
    def _init_client(self) -> None:
        """Call before the UI is built."""
        self.drafts = DraftStore(self.ctx.data_dir / "drafts")
        self.is_closing = False           # one-shot timers may still fire while Hearth closes
        self.mailbox: Optional[MailboxWorker] = None
        self.compose_windows: Dict[str, ComposeWindow] = {}
        self.storage_window: Optional[StorageWindow] = None
        self.sending: Dict[str, Job] = {}
        self._waiting_raw: Dict[int, str] = {}           # uid -> reply / reply_all / forward
        self.attachment_targets: Dict[int, tuple] = {}   # uid -> (folder, open it?, date stamp)
        self._changed_at: Dict[int, float] = {}          # uid -> when you last changed it
        self._undo: Optional[Tuple[str, List[int], bool]] = None
        self._read_timer = self._timer(MARK_READ_MS, self._mark_current_read)
        self._open_timer = self._timer(OPEN_DELAY_MS, self.load_full_text)
        self._check_timer = self._timer(CHECK_EVERY_MS, self._check_for_mail, single=False)

    def _timer(self, ms: int, slot, single: bool = True) -> QTimer:
        timer = QTimer(self)
        timer.setSingleShot(single)
        timer.setInterval(ms)
        timer.timeout.connect(slot)
        return timer

    def _build_new_button(self) -> QPushButton:
        self.new_btn = QPushButton("✏ New email")
        self.new_btn.setObjectName("primary")
        self.new_btn.setToolTip("Write a new email (N)")
        self.new_btn.clicked.connect(lambda *_: self.new_email())
        return self.new_btn

    def _build_storage_button(self) -> QPushButton:
        self.storage_btn = QPushButton("🧹 Free up space…")
        self.storage_btn.setToolTip("See how full your Google account is, and clear out photos, "
                                    "videos and big emails.")
        self.storage_btn.clicked.connect(lambda *_: self.open_storage())
        return self.storage_btn

    def _build_reader_bar(self) -> QWidget:
        """The buttons above the email being read."""
        bar, row = flow_bar("readerbar", margins=(0, 2, 0, 2))
        self.reply_btn = QPushButton("↩ Reply (R)")
        self.reply_all_btn = QPushButton("Reply all (A)")
        self.forward_btn = QPushButton("Forward (F)")
        self.archive_btn = QPushButton("Archive (E)")
        self.archive_btn.setToolTip("Take it out of the Inbox. It stays in All mail and searches.")
        self.bin_btn = QPushButton("Delete")
        self.bin_btn.setToolTip("Move it to Gmail's Bin (Delete key). Gmail empties the Bin "
                                "after 30 days, so it can be got back until then.")
        self.read_btn = QPushButton("Mark unread (U)")
        self.star_btn = QPushButton("☆ Star (S)")
        self.attach_btn = QPushButton("Save attachments…")
        self.open_draft_btn = QPushButton("Open draft")
        self.delete_draft_btn = QPushButton("Delete draft")
        self.more_btn = QToolButton()
        self.more_btn.setText("More ▾")
        self.more_btn.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
        more = QMenu(self.more_btn)
        self.act_gmail = more.addAction("Open in Gmail")
        self.act_file = more.addAction("Always file this sender under…")
        self.act_sender = more.addAction("Show everything from this sender")
        self.more_btn.setMenu(more)
        self.message_buttons = [self.reply_btn, self.reply_all_btn, self.forward_btn,
                                self.archive_btn, self.bin_btn, self.read_btn, self.star_btn,
                                self.attach_btn, self.more_btn]
        for widget in self.message_buttons + [self.open_draft_btn, self.delete_draft_btn]:
            row.addWidget(widget)
        return bar

    def _wire_client(self) -> None:
        self.reply_btn.clicked.connect(lambda *_: self.reply())
        self.reply_all_btn.clicked.connect(lambda *_: self.reply(reply_all=True))
        self.forward_btn.clicked.connect(lambda *_: self.forward())
        self.archive_btn.clicked.connect(lambda *_: self.archive())
        self.bin_btn.clicked.connect(lambda *_: self.move_to_bin())
        self.read_btn.clicked.connect(lambda *_: self.toggle_read())
        self.star_btn.clicked.connect(lambda *_: self.toggle_star())
        self.attach_btn.clicked.connect(lambda *_: self.save_attachments())
        self.open_draft_btn.clicked.connect(lambda *_: self.open_draft())
        self.delete_draft_btn.clicked.connect(lambda *_: self.delete_draft())
        self.act_gmail.triggered.connect(lambda *_: self.open_in_gmail())
        self.act_file.triggered.connect(lambda *_: self.file_sender())
        self.act_sender.triggered.connect(lambda *_: self.show_sender())
        self.body.anchorClicked.connect(self._link_clicked)
        self.table.installEventFilter(self)
        for keys, slot in (("Ctrl+N", self.new_email), ("Ctrl+Z", self.undo)):
            QShortcut(QKeySequence(keys), self, activated=slot,
                      context=Qt.ShortcutContext.WidgetWithChildrenShortcut)
        self._check_timer.start()
        QTimer.singleShot(FIRST_CHECK_MS, self._check_for_mail)

    # ================================================================ which emails
    def _received(self) -> List[Msg]:
        """Emails others sent you (what categories and overviews are made from)."""
        return [m for m in self._visible_msgs() if not m.is_sent]

    def _labels_known(self) -> bool:
        return any(m.labels for m in self.msgs)

    def client_messages(self, view_id: str) -> List[Msg]:
        """The emails in Inbox, Starred or Sent."""
        if view_id == VIEW_INBOX:
            if not self._labels_known():        # before the first sync of this version
                return self._received()
            return [m for m in self._visible_msgs() if m.is_in_inbox]
        if view_id == VIEW_STARRED:
            return [m for m in self.msgs if m.starred and not m.is_draft]
        if view_id == VIEW_SENT:
            return [m for m in self.msgs if SENT in m.labels and not m.is_draft]
        return []

    def client_view_labels(self) -> List[Tuple[str, str]]:
        """(view id, text) for the top of the list on the left."""
        unread = sum(1 for m in self.client_messages(VIEW_INBOX) if not m.seen)
        drafts = self.drafts.count()
        return [(VIEW_INBOX, "📥   Inbox" + (f"  ({unread:,} unread)" if unread else "")),
                (VIEW_STARRED, "⭐   Starred"),
                (VIEW_SENT, "📤   Sent"),
                (VIEW_DRAFTS, "📝   Drafts" + (f"  ({drafts})" if drafts else ""))]

    def _selected_msgs(self) -> List[Msg]:
        rows = sorted({self.proxy.mapToSource(i).row() for i in self.table.selectionModel().selectedRows()})
        picked = [self.model.payload(r) for r in rows]
        found = [m for m in picked if isinstance(m, Msg)]
        if not found and isinstance(self.current, Msg):
            found = [self.current]
        return found

    # ================================================================ drafts list
    def show_drafts(self) -> None:
        """The Drafts view: emails being written, newest first."""
        drafts = self.drafts.all()
        rows = [[(d.updated.replace("T", "  ")[:17], d.updated), (d.to or "(nobody yet)", d.to.lower()),
                 (d.subject or "(no subject)", d.subject.lower()),
                 ("📎" if d.attachments else "", len(d.attachments))] for d in drafts]
        self._set_table(["Last changed", "To", "Subject", "📎"], rows, list(drafts),
                        widths=[150, 260, 520, 40], sort=None)
        self.heading.setText("Drafts")
        self.summary.setText(f"{len(drafts)} emails being written, kept on this computer. "
                             "Double-click one (or Enter) to carry on writing it.")

    def _show_draft(self, draft: Draft) -> None:
        self._show_buttons(is_draft=True)
        self.detail_head.setText(f"<b>{escape_html(draft.subject) or '(no subject)'}</b><br>"
                                 f"Draft to {escape_html(draft.to) or 'nobody yet'}")
        self.body.setPlainText(draft.body)

    def open_draft(self, draft: Optional[Draft] = None) -> None:
        """Carry on writing a draft (the one selected, if none is given)."""
        draft = draft or self._payload_at_current()
        if not isinstance(draft, Draft):
            return
        latest = self.drafts.load(draft.id) or draft
        self._open_compose(latest)

    def delete_draft(self) -> None:
        draft = self._payload_at_current()
        if not isinstance(draft, Draft):
            return
        if QMessageBox.question(self, "Drafts", f"Delete the draft “{draft.subject or 'no subject'}”?"
                                ) != QMessageBox.StandardButton.Yes:
            return
        window = self.compose_windows.get(draft.id)
        if window is not None:
            window.is_done = True
            window.close()
        self.drafts.delete(draft.id)
        self._refresh_lists()

    # ================================================================ reading
    def _show_buttons(self, is_draft: bool = False, msg: Optional[Msg] = None) -> None:
        for widget in self.message_buttons:
            widget.setVisible(not is_draft)
            widget.setEnabled(msg is not None)
        self.open_draft_btn.setVisible(is_draft)
        self.delete_draft_btn.setVisible(is_draft)
        if msg is not None:
            self.attach_btn.setEnabled(msg.has_att)
            self.archive_btn.setEnabled(msg.is_in_inbox or not self._labels_known())
            self.read_btn.setText("Mark unread (U)" if msg.seen else "Mark read (U)")
            self.star_btn.setText("★ Starred (S)" if msg.starred else "☆ Star (S)")

    def saved_body(self, m: Msg) -> Optional[Tuple[str, List[str]]]:
        """The whole email's (text, attachment names) if it's been downloaded before."""
        if m.uid in self.body_cache:
            return self.body_cache[m.uid], self.attachment_names.get(m.uid, [])
        saved = self.store.body(m.uid) if self.store is not None else None
        if saved is not None:
            self.body_cache[m.uid], self.attachment_names[m.uid] = saved
        return saved

    def _ensure_mailbox(self) -> bool:
        """Start the Gmail connection thread if it isn't running. False without a password."""
        if not self.password:
            self.password = self._saved_password()
        if not self.address or not self.password:
            return False
        if self.mailbox is None or not self.mailbox.isRunning():
            self.mailbox = MailboxWorker(self._gmail_factory(), self)
            self.mailbox.body_ready.connect(self._body_ready)
            self.mailbox.raw_ready.connect(self._raw_ready)
            self.mailbox.failed.connect(self._mailbox_failed)
            self.mailbox.start()
        return True

    def _stop_mailbox(self) -> None:
        if self.mailbox is not None:
            self.mailbox.stop()
            self.mailbox.wait(5000)
            self.mailbox = None

    def load_full_text(self) -> None:
        """Download the whole of the email being read (once; it's kept for next time)."""
        m = self.current
        if not isinstance(m, Msg) or self.saved_body(m) is not None:
            return
        if not self._ensure_mailbox():
            self.body.setPlainText((m.snippet or "") + "\n\n(Connect to Gmail - top left - to "
                                   "read the whole email.)")
            return
        self.mailbox.request((BODY, m.uid))

    def _body_ready(self, uid: int, text: str, names: list) -> None:
        self.body_cache[uid], self.attachment_names[uid] = text, list(names)
        try:
            if self.store is not None:
                self.store.save_body(uid, text, names)
        except Exception:
            log.exception("Keeping an email's text failed")
        if isinstance(self.current, Msg) and self.current.uid == uid:
            self._set_current(self.current)

    def _mark_current_read(self) -> None:
        m = self.current
        if isinstance(m, Msg) and not m.seen:
            self._change("seen", [m], True)

    def _link_clicked(self, url: QUrl) -> None:
        if url.scheme() == "mailto":
            self.new_email(to=url.path())
        else:
            QDesktopServices.openUrl(url)

    # ================================================================ writing
    def new_email(self, to: str = "") -> None:
        """Open an empty email (to someone, if given)."""
        draft = Draft(to=to, body=with_signature("", self.settings.get("signature", "")))
        self._open_compose(draft)

    def reply(self, reply_all: bool = False) -> None:
        """Answer the email being read (everyone on it, with reply_all)."""
        self._fetch_original("reply_all" if reply_all else "reply")

    def forward(self) -> None:
        """Send the email being read on to someone else, attachments included."""
        self._fetch_original("forward")

    def _fetch_original(self, purpose: str) -> None:
        m = self.current
        if not isinstance(m, Msg):
            return
        if not self._ensure_mailbox():
            QMessageBox.information(self, "Mail", "Connect to Gmail first (top left).")
            return
        self._waiting_raw[m.uid] = purpose
        self.ctx.set_status("Getting the email…")
        self.mailbox.request((RAW, m.uid, purpose))

    def _raw_ready(self, uid: int, raw: bytes, purpose: str) -> None:
        if self._waiting_raw.pop(uid, None) != purpose:
            return
        if purpose == "attachments":
            self.save_attachment_files(uid, raw)
            return
        try:
            original = parse_original(raw)
            signature = self.settings.get("signature", "")
            if purpose == "forward":
                draft = Draft()
                folder = self.drafts.files_dir(draft.id)
                paths = []
                for name, data in original.attachments:
                    path = folder / name
                    path.write_bytes(data)
                    paths.append(str(path))
                draft = forward_draft(original, paths, signature)
                draft.id = folder.name
            else:
                draft = reply_draft(original, self.address, purpose == "reply_all", signature)
        except Exception:
            log.exception("Preparing a %s failed", purpose)
            QMessageBox.warning(self, "Mail", "That email couldn't be prepared. The details "
                                "are in hearth.log.")
            return
        self.ctx.set_status("")
        self._open_compose(draft)

    def _open_compose(self, draft: Draft) -> None:
        window = self.compose_windows.get(draft.id)
        if window is None:
            people = contacts((m.from_name, m.from_email) for m in self.msgs)
            name = self.settings.get("your_name", "")
            from_text = f"{name} <{self.address}>" if name else (self.address or "(not connected)")
            window = ComposeWindow(draft, self.drafts, people, from_text, self)
            window.send_wanted.connect(self._send)
            window.closed.connect(self._compose_closed)
            self.compose_windows[draft.id] = window
        window.show()
        window.raise_()
        window.activateWindow()

    def _compose_closed(self, draft_id: str) -> None:
        self.compose_windows.pop(draft_id, None)
        self._refresh_lists()

    # ================================================================ sending
    def _send(self, draft: Draft) -> None:
        window = self.compose_windows.get(draft.id)
        if not self.password:
            self.password = self._saved_password()
        if not self.address or not self.password:
            if window is not None:
                window.send_failed("Connect to Gmail first (Account… at the top of Mail). "
                                   "Your email is kept in Drafts.")
            return
        try:
            message = build_message(draft, self.address, self.settings.get("your_name", ""))
        except ComposeError as e:
            if window is not None:
                window.send_failed(str(e))
            return
        address, password, bcc = self.address, self.password, bcc_addresses(draft)

        def work(job: Job) -> str:
            smtp_client.send_message(address, password, message, bcc)
            return draft.id

        job = Job(work, self, worded_for_user=(MailError,))
        job.finished_ok.connect(self._sent)
        job.failed.connect(lambda text, draft_id=draft.id: self._send_failed(draft_id, text))
        self.sending[draft.id] = job
        self.ctx.set_status("Sending…")
        job.start()

    def _sent(self, draft_id: str) -> None:
        self.sending.pop(draft_id, None)
        window = self.compose_windows.get(draft_id)
        if window is not None:
            window.sent_ok()
        self.drafts.delete(draft_id)
        self.ctx.set_status("Sent. It's in Sent mail.")
        self._refresh_lists()
        QTimer.singleShot(5000, self._check_for_mail)       # bring it into Sent

    def _send_failed(self, draft_id: str, message: str) -> None:
        self.sending.pop(draft_id, None)
        window = self.compose_windows.get(draft_id)
        self.ctx.set_status("The email wasn't sent - it's kept in Drafts.")
        if window is not None:
            window.send_failed(message)
        else:
            QMessageBox.warning(self, "Not sent", message + "\n\nIt's kept in Drafts.")
        self._refresh_lists()

    # ================================================================ tidying up
    def archive(self) -> None:
        """Take the selected emails out of the Inbox (Ctrl+Z puts them back)."""
        msgs = [m for m in self._selected_msgs() if m.is_in_inbox]
        if msgs:
            self._change("inbox", msgs, False)
            self.ctx.set_status(f"Archived {_count(msgs)}. Ctrl+Z to undo.")

    def move_to_bin(self) -> None:
        """Move the selected emails to Gmail's Bin (it keeps them for 30 days)."""
        msgs = self._selected_msgs()
        if msgs:
            self._change("bin", msgs, True)
            self.ctx.set_status(f"Moved {_count(msgs)} to Gmail's Bin. It's kept there for "
                                "30 days if you need it back.")

    # ================================================================ freeing up space
    def open_storage(self) -> None:
        """Show the Free up space window."""
        if not self._ensure_mailbox():
            QMessageBox.information(self, "Mail", "Connect to Gmail first (top left).")
            return
        if self.storage_window is None:
            window = StorageWindow(self.address, self._gmail_factory(), self.settings, self)
            window.moved.connect(lambda uids, w=window: self._storage_moved(w, uids))
            self.storage_window = window
        self.storage_window.show()
        self.storage_window.raise_()
        self.storage_window.activateWindow()

    def _storage_moved(self, window: StorageWindow, uids: List[int]) -> None:
        """Emails went to the Bin from the Free up space window: drop them here too."""
        if window is not self.storage_window or self.store is None:
            return                              # it belonged to another account
        now = time.monotonic()
        for uid in uids:
            self._changed_at[uid] = now
        self._apply_locally("bin", [self.by_uid[u] for u in uids if u in self.by_uid], True)
        self._refresh_lists(keep_place=True)

    def _drop_storage_window(self) -> None:
        """Close the Free up space window for good (Hearth is closing, or the account changed)."""
        window, self.storage_window = self.storage_window, None
        if window is not None:
            window.shutdown()

    def toggle_read(self) -> None:
        msgs = self._selected_msgs()
        if msgs:
            self._read_timer.stop()
            self._change("seen", msgs, not all(m.seen for m in msgs))

    def toggle_star(self) -> None:
        msgs = self._selected_msgs()
        if msgs:
            self._change("starred", msgs, not all(m.starred for m in msgs))

    def undo(self) -> None:
        """Undo the last archive, read/unread or star."""
        if self._undo is None:
            return
        what, uids, is_on = self._undo
        msgs = [self.by_uid[u] for u in uids if u in self.by_uid]
        self._undo = None
        if msgs:
            self._change(what, msgs, is_on, can_undo=False)
            self.ctx.set_status("Undone.")

    def _change(self, what: str, msgs: List[Msg], is_on: bool, can_undo: bool = True) -> None:
        """Change emails here at once, and in Gmail in the background."""
        if not self._ensure_mailbox():
            QMessageBox.information(self, "Mail", "Connect to Gmail first (top left).")
            return
        uids = [m.uid for m in msgs]
        now = time.monotonic()
        for uid in uids:
            self._changed_at[uid] = now
        self._apply_locally(what, msgs, is_on)
        if can_undo and what != "bin":
            self._undo = (what, uids, not is_on)
        self.mailbox.request((CHANGE, what, uids, is_on))
        self._refresh_lists(keep_place=True)

    def _apply_locally(self, what: str, msgs: List[Msg], is_on: bool) -> None:
        uids = [m.uid for m in msgs]
        if what == "seen":
            for m in msgs:
                m.seen = is_on
            self.store.set_seen(uids, is_on)
        elif what == "starred":
            for m in msgs:
                m.starred = is_on
            self.store.set_starred(uids, is_on)
        elif what == "inbox":
            for m in msgs:
                rest = tuple(label for label in m.labels if label != INBOX)
                m.labels = rest + ((INBOX,) if is_on else ())
            self.store.set_labels({m.uid: m.labels for m in msgs})
        elif what == "bin":
            self.store.forget(uids)
            gone = set(uids)
            self.msgs = [m for m in self.msgs if m.uid not in gone]
            for uid in uids:
                self.by_uid.pop(uid, None)

    def _mailbox_failed(self, kind: str, request: tuple, message: str) -> None:
        self.ctx.set_status("Gmail: " + message.splitlines()[0])
        if kind == BODY:
            if isinstance(self.current, Msg) and self.current.uid == request[1]:
                self.body.setPlainText((self.current.snippet or "") + "\n\n(" + message + ")")
        elif kind == RAW:
            self._waiting_raw.pop(request[1], None)
            self.attachment_targets.pop(request[1], None)
            QMessageBox.warning(self, "Mail", message)
        else:
            QMessageBox.warning(self, "Mail", "That change didn't reach Gmail: " + message
                                + "\n\nHearth will catch up with Gmail at the next check.")

    def is_recently_changed(self, uid: int) -> bool:
        """True for an email you changed a moment ago (a sync's older news is ignored)."""
        when = self._changed_at.get(uid)
        return when is not None and time.monotonic() - when < RECENT_CHANGE_S

    # ================================================================ keys and checking
    def eventFilter(self, watched, event) -> bool:   # noqa: N802 (Qt's name)
        if watched is self.table and event.type() == QEvent.Type.KeyPress:
            if self._table_key(event):
                return True
        return super().eventFilter(watched, event)

    def _table_key(self, event) -> bool:
        if event.modifiers() & ~(Qt.KeyboardModifier.ShiftModifier | Qt.KeyboardModifier.KeypadModifier):
            return False
        key = event.key()
        if key in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
            self._row_activated()
            return True
        if isinstance(self._payload_at_current(), Draft):
            if key == Qt.Key.Key_Delete:
                self.delete_draft()
                return True
            return False
        actions = {Qt.Key.Key_R: self.reply, Qt.Key.Key_A: lambda: self.reply(reply_all=True),
                   Qt.Key.Key_F: self.forward, Qt.Key.Key_E: self.archive,
                   Qt.Key.Key_Delete: self.move_to_bin, Qt.Key.Key_U: self.toggle_read,
                   Qt.Key.Key_S: self.toggle_star, Qt.Key.Key_N: self.new_email}
        action = actions.get(key)
        if action is None:
            return False
        action()
        return True

    def _check_for_mail(self) -> None:
        """Look for new email quietly (no pop-ups) when nothing else is happening."""
        if self.is_closing:
            return
        if self.address and not self._busy() and (self.password or self._saved_password()):
            self.sync(quiet=True)

    def shutdown_client(self) -> None:
        """Hearth is closing: save open drafts, let sends finish, close the connection."""
        self.is_closing = True
        for timer in (self._check_timer, self._read_timer, self._open_timer):
            timer.stop()
        for window in list(self.compose_windows.values()):
            window.close()
        for job in list(self.sending.values()):
            job.wait(30000)
        self._drop_storage_window()
        self._stop_mailbox()


def _count(msgs: List[Msg]) -> str:
    return "1 email" if len(msgs) == 1 else f"{len(msgs):,} emails"
