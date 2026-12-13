"""Writing email: drafts, replies and forwards, checking addresses, and building the email
that gets sent. No GUI here, no network (sending is in smtp_client.py)."""
from __future__ import annotations

import mimetypes
import os
import re
import uuid
from collections import Counter
from dataclasses import asdict, dataclass, field
from datetime import datetime
from email.message import EmailMessage
from email.utils import formataddr, formatdate, getaddresses, make_msgid
from typing import Iterable, List, Optional, Tuple

from .reading import Original

MAX_ATTACHMENTS_BYTES = 25 * 1024 * 1024   # Gmail refuses emails with more than this attached
_ADDRESS = re.compile(r"^[^@\s<>(),;:\"]+@[A-Za-z0-9-]+(\.[A-Za-z0-9-]+)+$")
_REPLY_PREFIX = re.compile(r"^\s*(re|aw|sv)\s*:\s*", re.IGNORECASE)
_FORWARD_PREFIX = re.compile(r"^\s*(fwd?|fw)\s*:\s*", re.IGNORECASE)


class ComposeError(Exception):
    """Something wrong with an email before it's sent; the message is worded for the user."""


@dataclass
class Draft:
    """An email being written. Attachments are paths of files on this computer."""

    id: str = field(default_factory=lambda: uuid.uuid4().hex[:16])
    to: str = ""
    cc: str = ""
    bcc: str = ""
    subject: str = ""
    body: str = ""
    attachments: List[str] = field(default_factory=list)
    in_reply_to: str = ""          # Message-ID answered, so Gmail keeps the conversation together
    references: str = ""
    updated: str = ""              # when last saved, ISO format

    def is_empty(self) -> bool:
        """True when nothing has been written or attached yet."""
        return not any((self.to.strip(), self.cc.strip(), self.bcc.strip(), self.subject.strip(),
                        self.body.strip(), self.attachments))

    def to_dict(self) -> dict:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: dict) -> "Draft":
        """A draft from saved data, ignoring anything a newer Hearth added."""
        known = {k: v for k, v in data.items() if k in cls.__dataclass_fields__}
        known["attachments"] = [str(p) for p in known.get("attachments", [])]
        return cls(**known)


# ------------------------------------------------------------------ addresses

def split_addresses(text: str) -> List[Tuple[str, str]]:
    """(name, address) pairs from what was typed: commas, semicolons or new lines between."""
    cleaned = re.sub(r"[;\n]+", ",", text or "")
    return [(name.strip(' "\''), addr.strip()) for name, addr in getaddresses([cleaned])
            if name.strip() or addr.strip()]


def is_valid_address(address: str) -> bool:
    """A plausible email address (something@somewhere.tld)."""
    return bool(_ADDRESS.match(address or ""))


def check_addresses(text: str) -> Tuple[List[str], List[str]]:
    """(addresses ready for the email, the bits that aren't email addresses)."""
    good, bad = [], []
    for name, addr in split_addresses(text):
        if is_valid_address(addr):
            good.append(formataddr((name, addr)) if name else addr)
        else:
            bad.append(name or addr)
    return good, bad


def contacts(people: Iterable[Tuple[str, str]], limit: int = 2000) -> List[str]:
    """"Name <address>" for everyone in `people` (name, address), most often seen first,
    for suggesting addresses while typing."""
    counts: Counter = Counter()
    names = {}
    for name, addr in people:
        addr = (addr or "").strip().lower()
        if not is_valid_address(addr) or "noreply" in addr or "no-reply" in addr:
            continue
        counts[addr] += 1
        if name and name.strip() and addr not in names:
            names[addr] = name.strip()
    return [formataddr((names[a], a)) if a in names else a for a, _n in counts.most_common(limit)]


# ------------------------------------------------------------------ replies and forwards

def reply_subject(subject: str) -> str:
    """"Re: Lunch" for "Lunch", without piling up "Re: Re:"."""
    return "Re: " + _REPLY_PREFIX.sub("", subject or "").strip()


def forward_subject(subject: str) -> str:
    """"Fwd: Lunch" for "Lunch"."""
    return "Fwd: " + _FORWARD_PREFIX.sub("", subject or "").strip()


def quote(text: str) -> str:
    """Each line of the email answered, starting "> "."""
    return "\n".join(("> " + line) if line else ">" for line in (text or "").rstrip().splitlines())


def _when(original: Original) -> str:
    return original.date.strftime("%a %d %b %Y at %H:%M") if original.date else "an earlier date"


def _sender(original: Original) -> str:
    return formataddr((original.from_name, original.from_email)) if original.from_name \
        else original.from_email


def _join(pairs: Iterable[Tuple[str, str]]) -> str:
    return ", ".join(formataddr((n, a)) if n else a for n, a in pairs)


def reply_recipients(original: Original, my_address: str, reply_all: bool) -> Tuple[str, str]:
    """(To, Cc) for a reply: the sender (or their Reply-To); with reply_all, everyone else
    who got it too, leaving out you and repeats."""
    me = (my_address or "").lower()
    sent_by_me = original.from_email.lower() == me
    if sent_by_me:                               # replying to your own email: same people again
        to = list(original.to)
    else:
        to = list(original.reply_to) or [(original.from_name, original.from_email)]
    cc: List[Tuple[str, str]] = []
    if reply_all:
        cc = list(original.cc) + ([] if sent_by_me else list(original.to))
    seen = set()

    def keep(pair: Tuple[str, str]) -> bool:
        addr = pair[1].lower()
        if not addr or addr in seen or (addr == me and not sent_by_me):
            return False
        seen.add(addr)
        return True

    to = [p for p in to if keep(p)]
    cc = [p for p in cc if keep(p) and p[1].lower() != me]
    return _join(to), _join(cc)


def reply_draft(original: Original, my_address: str, reply_all: bool = False,
                signature: str = "") -> Draft:
    """A reply, with the email answered quoted underneath."""
    to, cc = reply_recipients(original, my_address, reply_all)
    body = (with_signature("", signature) + "\n\n"
            + f"On {_when(original)}, {_sender(original)} wrote:\n" + quote(original.text) + "\n")
    references = " ".join(x for x in (original.references, original.msgid) if x)
    return Draft(to=to, cc=cc, subject=reply_subject(original.subject), body=body,
                 in_reply_to=original.msgid, references=references)


def forward_draft(original: Original, attachment_paths: List[str], signature: str = "") -> Draft:
    """A forward: the email's details and text under a line, its attachments attached."""
    lines = ["", "---------- Forwarded message ----------", f"From: {_sender(original)}",
             f"Date: {_when(original)}", f"Subject: {original.subject}"]
    if original.to:
        lines.append(f"To: {_join(original.to)}")
    if original.cc:
        lines.append(f"Cc: {_join(original.cc)}")
    body = with_signature("", signature) + "\n" + "\n".join(lines) + "\n\n" + original.text + "\n"
    return Draft(subject=forward_subject(original.subject), body=body,
                 attachments=list(attachment_paths))


def with_signature(body: str, signature: str) -> str:
    """The body with the signature under it ("-- " line first, as email programs expect)."""
    signature = (signature or "").strip("\n")
    if not signature:
        return body
    return f"{body}\n\n-- \n{signature}"


# ------------------------------------------------------------------ building the email

def attachments_size(paths: Iterable[str]) -> int:
    """Total size of the files, in bytes (missing files count as 0)."""
    total = 0
    for path in paths:
        try:
            total += os.path.getsize(path)
        except OSError:
            pass
    return total


def problems(draft: Draft) -> List[str]:
    """What stops this draft being sent, in the user's words (empty when it can go)."""
    found = []
    to, bad_to = check_addresses(draft.to)
    cc, bad_cc = check_addresses(draft.cc)
    bcc, bad_bcc = check_addresses(draft.bcc)
    if not (to or cc or bcc):
        found.append("Who is it to? Type an email address in To.")
    bad = bad_to + bad_cc + bad_bcc
    if bad:
        found.append("These aren't email addresses: " + ", ".join(bad))
    missing = [os.path.basename(p) for p in draft.attachments if not os.path.isfile(p)]
    if missing:
        found.append("These attachments can't be found any more: " + ", ".join(missing))
    if attachments_size(draft.attachments) > MAX_ATTACHMENTS_BYTES:
        found.append("The attachments come to more than 25 MB, which Gmail won't send. "
                     "Take some off, or share big files another way.")
    return found


def build_message(draft: Draft, from_address: str, from_name: str = "",
                  now: Optional[datetime] = None) -> EmailMessage:
    """The email to send. Raises ComposeError (in the user's words) if it can't be sent."""
    found = problems(draft)
    if found:
        raise ComposeError("\n".join(found))
    msg = EmailMessage()
    msg["From"] = formataddr((from_name, from_address)) if from_name else from_address
    for header, text in (("To", draft.to), ("Cc", draft.cc)):
        good, _bad = check_addresses(text)
        if good:
            msg[header] = ", ".join(good)
    msg["Subject"] = draft.subject.strip()
    msg["Date"] = formatdate((now or datetime.now()).timestamp(), localtime=True)
    domain = from_address.split("@")[-1] if "@" in from_address else None
    msg["Message-ID"] = make_msgid(domain=domain)
    if draft.in_reply_to:
        msg["In-Reply-To"] = draft.in_reply_to
        msg["References"] = draft.references or draft.in_reply_to
    msg.set_content(draft.body or "")
    for path in draft.attachments:
        _attach(msg, path)
    return msg


def bcc_addresses(draft: Draft) -> List[str]:
    """Bare addresses of the Bcc people (who get it without being named in the email)."""
    return [addr for _name, addr in split_addresses(draft.bcc) if is_valid_address(addr)]


def _attach(msg: EmailMessage, path: str) -> None:
    kind, _encoding = mimetypes.guess_type(path)
    maintype, subtype = (kind or "application/octet-stream").split("/", 1)
    try:
        with open(path, "rb") as f:
            data = f.read()
    except OSError as e:
        raise ComposeError(f"Couldn't read the attachment {os.path.basename(path)}: "
                           f"{e.strerror or e}") from e
    msg.add_attachment(data, maintype=maintype, subtype=subtype, filename=os.path.basename(path))
