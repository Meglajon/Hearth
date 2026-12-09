"""Read-only Gmail access over IMAP.

Why IMAP + an app password rather than Google's OAuth API: no Google Cloud
project to set up, nothing but Python's standard library, and the mailbox is
opened read-only so this code *cannot* change, send or delete email.
"""
from __future__ import annotations

import email
import email.policy
import imaplib
import re
from datetime import datetime, timedelta
from email.header import decode_header, make_header
from email.utils import parseaddr, parsedate_to_datetime
from html import unescape
from typing import Callable, Dict, Iterable, List, Optional, Set, Tuple

imaplib._MAXLINE = 20_000_000      # big mailboxes return very long UID lists

HOST = "imap.gmail.com"
PORT = 993
_MONTHS = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"]
_HEADER_FIELDS = "FROM TO SUBJECT DATE MESSAGE-ID LIST-UNSUBSCRIBE"


class MailError(Exception):
    """An error with a message that is safe and useful to show the user."""


def imap_date(d) -> str:
    return f"{d.day:02d}-{_MONTHS[d.month - 1]}-{d.year}"


# ------------------------------------------------------------------ parsing (pure)

def group_fetch_response(data: Iterable) -> List[Tuple[bytes, bytes]]:
    """Turn imaplib's FETCH result into [(attribute text, literal bytes)] per message.

    imaplib returns a flat list where each message with a literal is a tuple
    ``(b'1 (UID 5 ... {123}', b'<123 bytes>')`` followed by a bytes item with
    whatever came after the literal (often just ``b')'``).
    """
    out: List[List[bytes]] = []
    for item in data or []:
        if isinstance(item, tuple) and len(item) >= 2:
            out.append([item[0] or b"", item[1] or b""])
        elif isinstance(item, (bytes, bytearray)) and out:
            out[-1][0] += b" " + bytes(item)
    return [(a, b) for a, b in out]


_UID = re.compile(rb"\bUID (\d+)")
_THRID = re.compile(rb"X-GM-THRID (\d+)")
_SIZE = re.compile(rb"RFC822\.SIZE (\d+)")
_INTERNAL = re.compile(rb'INTERNALDATE "([^"]+)"')


def _decode_header_value(raw) -> str:
    if raw is None:
        return ""
    try:
        text = str(make_header(decode_header(str(raw))))
    except Exception:
        text = str(raw)
    return re.sub(r"\s+", " ", text).strip()


def _to_local_naive(dt: datetime) -> datetime:
    if dt.tzinfo is None:
        return dt
    return dt.astimezone().replace(tzinfo=None)


def parse_header_item(attrs: bytes, literal: bytes) -> Optional[dict]:
    """One message's FETCH attributes + header block -> plain dict (or None if unusable)."""
    m = _UID.search(attrs)
    if not m:
        return None
    rec: Dict[str, object] = {"uid": int(m.group(1))}
    t = _THRID.search(attrs)
    rec["thrid"] = t.group(1).decode() if t else ""
    s = _SIZE.search(attrs)
    rec["size"] = int(s.group(1)) if s else 0

    msg = email.message_from_bytes(literal, policy=email.policy.compat32)
    name, addr = parseaddr(_decode_header_value(msg.get("From")))
    rec["from_name"] = name.strip(' "\'')
    rec["from_email"] = addr.lower()
    rec["subject"] = _decode_header_value(msg.get("Subject"))
    rec["msgid"] = _decode_header_value(msg.get("Message-ID")).strip("<> ")
    rec["unsub"] = bool(msg.get("List-Unsubscribe"))

    when: Optional[datetime] = None
    try:
        if msg.get("Date"):
            when = _to_local_naive(parsedate_to_datetime(str(msg.get("Date"))))
    except Exception:
        when = None
    if when is None or not (1990 <= when.year <= 2100):
        i = _INTERNAL.search(attrs)
        if i:
            try:
                when = _to_local_naive(datetime.strptime(i.group(1).decode().strip(),
                                                         "%d-%b-%Y %H:%M:%S %z"))
            except ValueError:
                when = None
    if when is None:
        return None
    rec["date"] = when
    return rec


_TAG = re.compile(r"(?is)<(script|style|head).*?</\1>|<[^>]+>")


def html_to_text(html: str) -> str:
    text = _TAG.sub(" ", html)
    return re.sub(r"[ \t\r\f\v ​‌͏]+", " ", unescape(text))


def text_from_raw(raw: bytes, limit: int = 20000) -> str:
    """Readable text from a (possibly cut-off) raw email: prefers plain text, else HTML."""
    try:
        msg = email.message_from_bytes(raw, policy=email.policy.default)
    except Exception:
        return ""
    plain, html = "", ""
    parts = msg.walk() if msg.is_multipart() else [msg]
    for part in parts:
        ctype = part.get_content_type()
        if ctype not in ("text/plain", "text/html"):
            continue
        if part.get_content_disposition() == "attachment":
            continue
        try:
            payload = part.get_payload(decode=True) or b""
            charset = part.get_content_charset() or "utf-8"
            try:
                text = payload.decode(charset, "replace")
            except LookupError:
                text = payload.decode("utf-8", "replace")
        except Exception:
            continue
        if ctype == "text/plain" and not plain:
            plain = text
        elif ctype == "text/html" and not html:
            html = html_to_text(text)
    text = plain.strip() or html.strip()
    text = re.sub(r"\n\s*\n\s*\n+", "\n\n", text)
    return text[:limit]


def attachments_from_raw(raw: bytes) -> List[Tuple[str, bytes]]:
    """[(filename, bytes)] for every real attachment in a complete raw email."""
    msg = email.message_from_bytes(raw, policy=email.policy.default)
    out: List[Tuple[str, bytes]] = []
    for part in msg.walk():
        if part.is_multipart():
            continue
        filename = part.get_filename()
        if not filename:
            continue
        if part.get_content_disposition() == "inline" and part.get_content_maintype() == "image":
            continue                               # logos and signature images
        try:
            data = part.get_payload(decode=True)
        except Exception:
            data = None
        if data:
            out.append((safe_filename(filename), data))
    return out


def safe_filename(name: str) -> str:
    name = re.sub(r'[\\/:*?"<>|\r\n\t]+', "_", name).strip(" .")
    return name[:150] or "attachment"


# ------------------------------------------------------------------ the connection

class GmailClient:
    def __init__(self, address: str, app_password: str, host: str = HOST, port: int = PORT):
        self.address = address.strip()
        self.password = app_password.replace(" ", "")
        self.host, self.port = host, port
        self.imap: Optional[imaplib.IMAP4_SSL] = None
        self.folder = ""
        self.uidvalidity = ""
        self.gmail_search = True

    def __enter__(self):
        self.connect()
        return self

    def __exit__(self, *exc):
        self.close()

    def connect(self) -> None:
        try:
            self.imap = imaplib.IMAP4_SSL(self.host, self.port, timeout=60)
        except Exception as e:
            raise MailError(f"Couldn't reach Gmail ({e}). Check the internet connection.") from e
        try:
            self.imap.login(self.address, self.password)
        except imaplib.IMAP4.error as e:
            raise MailError(
                "Gmail refused the sign-in. Use a 16-character App Password "
                "(not your normal Google password) - see 'How do I get an app password?'. "
                f"Gmail said: {_err_text(e)}") from e
        self.folder = self._find_all_mail()
        typ, data = self.imap.select(self.folder, readonly=True)
        if typ != "OK":
            raise MailError(f"Couldn't open the mailbox {self.folder}: {_err_text(data)}")
        try:
            typ, data = self.imap.response("UIDVALIDITY")
            self.uidvalidity = (data[0] or b"").decode() if data and data[0] else ""
        except Exception:
            self.uidvalidity = ""

    def close(self) -> None:
        if self.imap is not None:
            try:
                self.imap.close()
            except Exception:
                pass
            try:
                self.imap.logout()
            except Exception:
                pass
            self.imap = None

    def _find_all_mail(self) -> str:
        """Gmail's 'All Mail' folder has a different name per language; find it by its flag."""
        try:
            typ, data = self.imap.list()
        except Exception:
            return "INBOX"
        for line in data or []:
            if not isinstance(line, bytes):
                continue
            m = re.match(rb'\((?P<flags>[^)]*)\) (?:"[^"]*"|NIL) (?P<name>.+)$', line.strip())
            if m and b"\\All" in m.group("flags"):
                name = m.group("name").decode("utf-8", "replace").strip()
                return name if name.startswith('"') else f'"{name}"'
        return "INBOX"

    # ---- searching
    def _uid_search(self, *criteria: str) -> List[int]:
        typ, data = self.imap.uid("SEARCH", *criteria)
        if typ != "OK":
            raise MailError(f"Gmail search failed: {_err_text(data)}")
        uids: List[int] = []
        for chunk in data or []:
            if chunk:
                uids.extend(int(x) for x in chunk.split())
        return uids

    def uids_since(self, since) -> List[int]:
        return self._uid_search("SINCE", imap_date(since))

    def gmail_query(self, query: str) -> Set[int]:
        """UIDs matching a Gmail search (same syntax as the Gmail search box)."""
        if not self.gmail_search:
            return set()
        try:
            return set(self._uid_search("X-GM-RAW", '"' + query.replace('"', '\\"') + '"'))
        except Exception:
            self.gmail_search = False          # not a Gmail server / extension unavailable
            return set()

    # ---- fetching
    def fetch_headers(self, uids: List[int], batch: int = 250,
                      on_batch: Optional[Callable[[List[dict], int, int], None]] = None
                      ) -> List[dict]:
        out: List[dict] = []
        items = f"(UID X-GM-THRID RFC822.SIZE INTERNALDATE BODY.PEEK[HEADER.FIELDS ({_HEADER_FIELDS})])"
        fallback = f"(UID RFC822.SIZE INTERNALDATE BODY.PEEK[HEADER.FIELDS ({_HEADER_FIELDS})])"
        total = len(uids)
        for i in range(0, total, batch):
            chunk = uids[i:i + batch]
            uid_set = ",".join(str(u) for u in chunk)
            typ, data = self.imap.uid("FETCH", uid_set, items if self.gmail_search else fallback)
            if typ != "OK":
                typ, data = self.imap.uid("FETCH", uid_set, fallback)
                if typ != "OK":
                    raise MailError(f"Couldn't download message headers: {_err_text(data)}")
            recs = []
            for attrs, literal in group_fetch_response(data):
                rec = parse_header_item(attrs, literal)
                if rec:
                    recs.append(rec)
            out.extend(recs)
            if on_batch:
                on_batch(recs, min(i + batch, total), total)
        return out

    def fetch_previews(self, uids: List[int], nbytes: int = 24000, batch: int = 20,
                       on_batch: Optional[Callable[[Dict[int, str], int, int], None]] = None
                       ) -> Dict[int, str]:
        """First part of each message as readable text (enough to find amounts and dates)."""
        out: Dict[int, str] = {}
        total = len(uids)
        for i in range(0, total, batch):
            chunk = uids[i:i + batch]
            typ, data = self.imap.uid("FETCH", ",".join(str(u) for u in chunk),
                                      f"(UID BODY.PEEK[]<0.{nbytes}>)")
            got: Dict[int, str] = {}
            if typ == "OK":
                for attrs, literal in group_fetch_response(data):
                    m = _UID.search(attrs)
                    if m:
                        got[int(m.group(1))] = text_from_raw(literal)
            out.update(got)
            if on_batch:
                on_batch(got, min(i + batch, total), total)
        return out

    def fetch_raw(self, uid: int) -> bytes:
        typ, data = self.imap.uid("FETCH", str(uid), "(UID BODY.PEEK[])")
        if typ != "OK":
            raise MailError(f"Couldn't download that email: {_err_text(data)}")
        for attrs, literal in group_fetch_response(data):
            return literal
        raise MailError("That email is no longer in the mailbox.")


def _err_text(e) -> str:
    if isinstance(e, (list, tuple)) and e:
        e = e[0]
    if isinstance(e, Exception) and e.args:
        e = e.args[0]
    if isinstance(e, bytes):
        e = e.decode("utf-8", "replace")
    return str(e)


def gmail_link(address: str, msgid: str, thrid: str = "") -> str:
    """A link that opens this exact email in Gmail in the browser."""
    from urllib.parse import quote
    base = f"https://mail.google.com/mail/?authuser={quote(address)}"
    if msgid:
        return f"{base}#search/rfc822msgid%3A{quote(msgid, safe='')}"
    if thrid:
        return f"{base}#all/{int(thrid):x}"
    return base


def since_date(months: int, today: Optional[datetime] = None):
    today = today or datetime.now()
    if months <= 0:
        return datetime(1990, 1, 1).date()
    return (today - timedelta(days=int(months * 30.44))).date()
