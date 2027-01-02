"""A pretend Gmail for tests and the self-test: it answers IMAP commands in exactly the
shapes Python's imaplib returns, and keeps read marks, stars and labels like Gmail does.
No GUI here, and no network."""
from __future__ import annotations

from datetime import datetime, timedelta
from email.message import EmailMessage
from email.utils import format_datetime
from typing import Dict, List, Optional, Set, Tuple

from .imap_client import FLAGGED, INBOX, SEEN, SENT, TRASH, GmailClient

ME = "me@example.com"


class FakeMessage:
    """One email in the pretend mailbox."""

    def __init__(self, raw: bytes, flags: Set[str], labels: List[str], has_att: bool):
        self.raw, self.flags, self.labels, self.has_att = raw, set(flags), list(labels), has_att

    @property
    def headers(self) -> bytes:
        return self.raw.split(b"\n\n", 1)[0] + b"\n\n"


class FakeImap:
    """Stands in for imaplib.IMAP4_SSL connected to Gmail's All Mail."""

    def __init__(self, messages: Dict[int, FakeMessage]):
        self.messages = messages
        self.binned: Dict[int, FakeMessage] = {}
        self.readonly = True
        self.calls: List[tuple] = []

    def select(self, folder, readonly=False):
        self.readonly = readonly
        return "OK", [str(len(self.messages)).encode()]

    def getquotaroot(self, _folder):
        return "OK", [[b'"[Gmail]/All Mail" ""'], [b'"" (STORAGE 12582912 15728640)']]

    def uid(self, cmd, *args):
        self.calls.append((cmd, args))
        if cmd == "SEARCH":
            return self._search(args)
        if cmd == "FETCH":
            return self._fetch(args[0], args[1])
        if cmd == "STORE":
            return self._store(args[0], args[1], args[2])
        return "NO", [b"unknown command"]

    def _search(self, args) -> tuple:
        if args[0] == "SINCE":
            return "OK", [" ".join(str(u) for u in sorted(self.messages)).encode()]
        wanted = [u for u, m in self.messages.items() if m.has_att and
                  ("has:attachment" in args[1] or ("filename:jpg" in args[1] and b".jpg" in m.raw))]
        return "OK", [" ".join(str(u) for u in wanted).encode()]

    def _state(self, uid: int) -> bytes:
        m = self.messages[uid]
        labels = " ".join(label if label.startswith("\\") else f'"{label}"' for label in m.labels)
        return f"X-GM-LABELS ({labels}) FLAGS ({' '.join(sorted(m.flags))})".encode()

    def _fetch(self, uid_set: str, items: str) -> tuple:
        out: list = []
        for n, uid in enumerate((int(x) for x in uid_set.split(",")), 1):
            if uid not in self.messages:
                continue                        # like Gmail: unknown ids are simply skipped
            m = self.messages[uid]
            if "HEADER.FIELDS" in items:
                head = (f"{n} (X-GM-THRID {7000 + uid} UID {uid} ".encode() + self._state(uid)
                        + f" RFC822.SIZE {len(m.raw)} INTERNALDATE \"13-Nov-2026 10:00:00 +0000\" "
                          f"BODY[HEADER.FIELDS (X)] {{{len(m.headers)}}}".encode())
                out += [(head, m.headers), b")"]
            elif "BODY" in items:
                out += [(f"{n} (UID {uid} BODY[] {{{len(m.raw)}}}".encode(), m.raw), b")"]
            else:
                out.append(f"{n} (UID {uid} ".encode() + self._state(uid) + b")")
        return "OK", out

    def _store(self, uid_set: str, item: str, value: str) -> tuple:
        if self.readonly:
            return "NO", [b"Mailbox is read-only"]
        names = value.strip("()").split()
        for uid in (int(x) for x in uid_set.split(",")):
            m = self.messages.get(uid)
            if m is None:
                continue
            if item.endswith("X-GM-LABELS"):
                if TRASH in names and item.startswith("+"):
                    self.binned[uid] = self.messages.pop(uid)
                    continue
                for name in names:
                    if item.startswith("+") and name not in m.labels:
                        m.labels.append(name)
                    elif item.startswith("-") and name in m.labels:
                        m.labels.remove(name)
            else:
                m.flags = m.flags | set(names) if item.startswith("+") else m.flags - set(names)
        return "OK", [b"done"]

    def close(self) -> None:
        pass

    def logout(self) -> None:
        pass


def fake_client_class(imap: FakeImap) -> type:
    """A GmailClient that talks to `imap` instead of Gmail."""

    class FakeGmailClient(GmailClient):
        def connect(self) -> None:
            self.imap = imap
            self.folder, self.uidvalidity = '"[Gmail]/All Mail"', "1"
            imap.select(self.folder, readonly=True)

    return FakeGmailClient


def _email(sender: str, to: str, subject: str, text: str, when: datetime,
           attachment: Optional[Tuple[str, bytes]] = None, msgid: str = "") -> bytes:
    msg = EmailMessage()
    msg["From"], msg["To"], msg["Subject"] = sender, to, subject
    msg["Date"] = format_datetime(when.astimezone())
    msg["Message-ID"] = msgid or f"<{abs(hash((subject, when)))}@example.com>"
    msg.set_content(text)
    if attachment:
        msg.add_attachment(attachment[1], maintype="application", subtype="pdf", filename=attachment[0])
    return msg.as_bytes()


def sample_mailbox(now: Optional[datetime] = None) -> Dict[int, FakeMessage]:
    """A small mailbox: an unread email from a friend, a read insurance document with a
    PDF, a starred receipt, an archived one, and one you sent."""
    now = now or datetime.now()
    day = timedelta(days=1)
    specs = [
        (901, "Admiral <documents@admiral.com>", ME, "Your home insurance policy documents",
         "Hello,\n\nYour premium is £312.40 and your policy renews on 5 January 2027.\n",
         now - 2 * day, ("Policy schedule.pdf", b"%PDF-1.4 self-test"), {SEEN}, [INBOX]),
        (902, "Spotify <no-reply@spotify.com>", ME, "Your Spotify payment receipt",
         "Thanks. We charged £11.99 to your card.\n", now - 3 * day, None, {SEEN, FLAGGED}, [INBOX]),
        (903, "Ann Smith <ann@example.org>", f"{ME}, Bob <bob@example.net>", "Lunch on Friday?",
         "Are you free for lunch on Friday? See https://example.org/cafe\n\nAnn\n",
         now - timedelta(hours=4), None, set(), [INBOX, "\\Important"]),
        (904, "Old Club <news@club.example>", ME, "Club newsletter",
         "Nothing much happened.\n", now - 9 * day, None, {SEEN}, []),
        (905, f"Me <{ME}>", "Ann Smith <ann@example.org>", "Re: Holiday photos",
         "Here they are!\n", now - 5 * day, ("Beach.jpg", b"\xff\xd8 self-test"), {SEEN}, [SENT]),
    ]
    out = {}
    for uid, sender, to, subject, text, when, attachment, flags, labels in specs:
        raw = _email(sender, to, subject, text, when, attachment, f"<sample-{uid}@example.com>")
        out[uid] = FakeMessage(raw, flags, labels, attachment is not None)
    return out


class FakeSmtpLog:
    """Records what would have been sent, standing in for smtp_client.send_message."""

    def __init__(self, fail_with: str = ""):
        self.sent: List[tuple] = []
        self.fail_with = fail_with

    def __call__(self, address, password, message, bcc=None, **_kw) -> None:
        if self.fail_with:
            from .imap_client import MailError
            raise MailError(self.fail_with)
        self.sent.append((address, message, list(bcc or [])))
