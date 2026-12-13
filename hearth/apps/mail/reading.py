"""Reading one whole email: who it's from and to, its text, and its attachments, plus the
text turned into simple HTML with clickable links. No GUI here."""
from __future__ import annotations

import email
import email.policy
import re
from dataclasses import dataclass, field
from datetime import datetime
from email.utils import getaddresses, parsedate_to_datetime
from html import escape
from typing import List, Optional, Tuple

from .imap_client import attachments_from_raw, text_from_raw

FULL_TEXT_LIMIT = 200_000     # characters of an email kept; more is a mailing-list digest
_LINK = re.compile(r"(https?://[^\s<>\"']+[^\s<>\"'.,;:!?)\]])|(www\.[^\s<>\"']+[^\s<>\"'.,;:!?)\]])"
                   r"|([\w.+-]+@[\w-]+(?:\.[\w-]+)+)")


@dataclass
class Original:
    """An email being replied to or forwarded."""

    from_name: str = ""
    from_email: str = ""
    reply_to: List[Tuple[str, str]] = field(default_factory=list)   # (name, address)
    to: List[Tuple[str, str]] = field(default_factory=list)
    cc: List[Tuple[str, str]] = field(default_factory=list)
    date: Optional[datetime] = None
    subject: str = ""
    msgid: str = ""             # with its <angle brackets>
    references: str = ""
    text: str = ""
    attachments: List[Tuple[str, bytes]] = field(default_factory=list)


def _addresses(msg, header: str) -> List[Tuple[str, str]]:
    values = [str(v) for v in msg.get_all(header, [])]
    return [(name.strip(' "\''), addr.strip()) for name, addr in getaddresses(values) if addr]


def parse_original(raw: bytes) -> Original:
    """The parts of a complete raw email needed to reply to it or forward it."""
    msg = email.message_from_bytes(raw, policy=email.policy.default)
    senders = _addresses(msg, "From")
    name, addr = senders[0] if senders else ("", "")
    when = None
    try:
        if msg.get("Date"):
            when = parsedate_to_datetime(str(msg.get("Date")))
            when = when.astimezone().replace(tzinfo=None) if when.tzinfo else when
    except (TypeError, ValueError):
        when = None
    return Original(from_name=name, from_email=addr.lower(), reply_to=_addresses(msg, "Reply-To"),
                    to=_addresses(msg, "To"), cc=_addresses(msg, "Cc"), date=when,
                    subject=" ".join(str(msg.get("Subject", "")).split()),
                    msgid=str(msg.get("Message-ID", "")).strip(),
                    references=" ".join(str(msg.get("References", "")).split()),
                    text=text_from_raw(raw, limit=FULL_TEXT_LIMIT),
                    attachments=attachments_from_raw(raw))


def readable(raw: bytes) -> Tuple[str, List[str]]:
    """(text, attachment file names) of a complete raw email, for showing it."""
    text = text_from_raw(raw, limit=FULL_TEXT_LIMIT)
    try:
        names = [name for name, _data in attachments_from_raw(raw)]
    except Exception:
        names = []
    return text or "(This email has no text - it may be just a picture or an attachment.)", names


def text_to_html(text: str) -> str:
    """Plain email text as HTML that keeps its line breaks, with web and email addresses
    made into links."""
    out: List[str] = []
    last = 0
    for found in _LINK.finditer(text or ""):
        out.append(escape(text[last:found.start()]))
        link = found.group(0)
        if found.group(3):
            target = "mailto:" + link
        elif found.group(2):
            target = "https://" + link
        else:
            target = link
        out.append(f'<a href="{escape(target)}">{escape(link)}</a>')
        last = found.end()
    out.append(escape((text or "")[last:]))
    return ("<div style='white-space: pre-wrap; font-family: inherit'>" + "".join(out) + "</div>")
