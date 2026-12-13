"""The Mail screen's helper thread: it keeps one connection to Gmail open, so opening an
email is quick, and makes the changes you ask for (read, star, archive, Bin) in order.

Requests are plain tuples put on a queue; answers come back as signals with plain data.
A worker; the rules about what to change live in the screen and imap_client.py."""
from __future__ import annotations

import logging
import queue
import time
from typing import Callable, Optional

from PySide6.QtCore import QThread, Signal

from .imap_client import FLAGGED, INBOX, SEEN, TRASH, MailError
from .reading import readable

log = logging.getLogger("hearth.mail")

IDLE_CLOSE_S = 120        # Gmail drops quiet connections; close ours first and reopen when needed

# requests
BODY = "body"             # ("body", uid): its text and attachment names -> body_ready
RAW = "raw"               # ("raw", uid, purpose): the whole email -> raw_ready
CHANGE = "change"         # ("change", what, uids, is_on): see _change -> changed


class MailboxWorker(QThread):
    """One Gmail connection on its own thread, serving reads and changes one at a time."""

    body_ready = Signal(int, str, object)       # uid, text, [attachment names]
    raw_ready = Signal(int, object, str)        # uid, raw bytes, purpose
    changed = Signal(str, object, bool)         # what, uids, is_on
    failed = Signal(str, object, str)           # request kind, the request, message for the user

    def __init__(self, open_client: Callable[[], object], parent=None):
        super().__init__(parent)
        self.open_client = open_client          # returns a connected GmailClient
        self._queue: "queue.Queue[Optional[tuple]]" = queue.Queue()
        self._client = None
        self._can_change = False

    def request(self, item: tuple) -> None:
        """Ask for something; the answer arrives as a signal."""
        self._queue.put(item)

    def stop(self) -> None:
        self._queue.put(None)

    def run(self) -> None:
        while True:
            try:
                item = self._queue.get(timeout=IDLE_CLOSE_S)
            except queue.Empty:
                self._close()
                continue
            if item is None:
                break
            self._serve(item)
        self._close()

    def _serve(self, item: tuple) -> None:
        for attempt in range(2):                # a dropped connection gets one fresh try
            try:
                self._handle(item)
                return
            except MailError as e:
                self._close()
                if attempt:
                    self.failed.emit(item[0], item, str(e))
            except Exception as e:              # connection reset, timeouts, imaplib errors
                self._close()
                if attempt:
                    log.warning("Mailbox request %s failed", item[0], exc_info=True)
                    self.failed.emit(item[0], item, f"Gmail didn't answer ({e}). Check the "
                                     "internet connection and try again.")
            time.sleep(0.2)

    def _connected(self):
        if self._client is None:
            self._client = self.open_client()
            self._can_change = False
        return self._client

    def _handle(self, item: tuple) -> None:
        kind = item[0]
        client = self._connected()
        if kind == BODY:
            text, names = readable(client.fetch_raw(item[1]))
            self.body_ready.emit(item[1], text, names)
        elif kind == RAW:
            self.raw_ready.emit(item[1], client.fetch_raw(item[1]), item[2])
        elif kind == CHANGE:
            uids, is_on = item[2], item[3]
            if not self._can_change:
                client.allow_changes()
                self._can_change = True
            self._change(client, item[1], uids, is_on)
            self.changed.emit(item[1], uids, is_on)

    @staticmethod
    def _change(client, what: str, uids, is_on: bool) -> None:
        if what == "seen":
            client.set_flag(uids, SEEN, is_on)
        elif what == "starred":
            client.set_flag(uids, FLAGGED, is_on)
        elif what == "inbox":                   # off = archive, on = back to the inbox
            client.set_label(uids, INBOX, is_on)
        elif what == "bin":
            client.set_label(uids, TRASH, True)
        else:
            raise ValueError(what)

    def _close(self) -> None:
        if self._client is not None:
            try:
                self._client.close()
            except Exception:
                pass
            self._client = None
