"""Freeing up space in a Google account: finding the emails that fill it, saving what's
attached to them, and moving them to Gmail's Bin. No GUI here.

Only email can be cleared from Hearth. Google doesn't let other programs delete from a
Google Photos library, and an app password doesn't open Drive, so for those two there are
links to the right Google pages (`google_page`).
"""
from __future__ import annotations

import os
from dataclasses import dataclass, field
from datetime import datetime
from typing import Callable, Iterable, List, Sequence, Tuple
from urllib.parse import quote

from ...core.text import human_size
from .imap_client import SENT, TRASH, GmailClient, MailError, attachments_from_raw, unique_path

PHOTO_TYPES = ("jpg", "jpeg", "png", "heic", "heif", "gif", "webp", "tif", "tiff", "bmp")
VIDEO_TYPES = ("mp4", "mov", "m4v", "avi", "mkv", "3gp", "wmv", "mpg")
INLINE_PICTURE_BYTES = 20_000     # smaller pictures inside an email are logos, not photos
HEADERS_STEP = 250                # emails looked up between checks for Stop
MOVE_STEP = 100                   # emails moved to the Bin at a time


def _any_type(types: Iterable[str]) -> str:
    return "(" + " OR ".join(f"filename:{t}" for t in types) + ")"


# (id, what the user sees, Gmail search). The photo search has a size limit because nearly
# every company email carries a small logo.
SEARCHES: List[Tuple[str, str, str]] = [
    ("photos", "Emails with photos", f"{_any_type(PHOTO_TYPES)} larger:200K -in:drafts"),
    ("videos", "Emails with videos", f"{_any_type(VIDEO_TYPES)} -in:drafts"),
    ("big", "Big emails (over 5 MB)", "larger:5M -in:drafts"),
    ("marketing", "Marketing over a year old", "category:promotions older_than:1y -in:drafts"),
]

PHOTOS, PHOTOS_BIN, TAKEOUT = "photos", "photos_bin", "takeout"
DRIVE, DRIVE_BIN, GMAIL_BIN, OVERVIEW = "drive", "drive_bin", "gmail_bin", "overview"
_PAGES = {
    PHOTOS: "https://photos.google.com/",
    PHOTOS_BIN: "https://photos.google.com/trash",
    TAKEOUT: "https://takeout.google.com/",
    DRIVE: "https://drive.google.com/drive/quota",          # every file, biggest first
    DRIVE_BIN: "https://drive.google.com/drive/trash",
    GMAIL_BIN: "https://mail.google.com/mail/",
    OVERVIEW: "https://one.google.com/storage",
}


@dataclass
class StorageItem:
    """One email that could be cleared out."""
    uid: int
    date: datetime
    who: str
    subject: str
    size: int
    is_starred: bool = False


@dataclass
class ScanResult:
    """What a search found, biggest first. `uidvalidity` is the mailbox numbering it used."""
    items: List[StorageItem] = field(default_factory=list)
    uidvalidity: str = ""
    is_complete: bool = True


@dataclass
class SaveResult:
    """What saving attachments did. `failed` holds the subjects of emails not saved."""
    files: int = 0
    failed: List[str] = field(default_factory=list)
    is_complete: bool = True


def google_page(page: str, address: str) -> str:
    """A link to one of Google's own storage pages, opened for this account."""
    link = f"{_PAGES[page]}?authuser={quote(address)}"
    return link + "#trash" if page == GMAIL_BIN else link


def total_size(items: Iterable[StorageItem]) -> int:
    """How many bytes these emails take up."""
    return sum(item.size for item in items)


def count_text(count: int) -> str:
    """'1 email', '2,310 emails'."""
    return "1 email" if count == 1 else f"{count:,} emails"


def usage_text(used: int, allowed: int) -> str:
    """'12.0 GB of 15.0 GB used (80%)'."""
    return f"{human_size(used)} of {human_size(allowed)} used ({used * 100 // allowed}%)"


def _to_item(rec: dict) -> StorageItem:
    is_sent = SENT in rec.get("labels", ())
    who = "To: " + str(rec.get("to", "")) if is_sent else rec["from_name"] or rec["from_email"]
    return StorageItem(rec["uid"], rec["date"], who, rec["subject"] or "(no subject)", rec["size"],
                       rec.get("starred", False))


def scan(client: GmailClient, query: str, on_progress: Callable[[str, int, int], None],
         should_stop: Callable[[], bool] = lambda: False) -> ScanResult:
    """Every email in the whole mailbox (not just what Hearth has synced) matching a Gmail
    search, biggest first. Changes nothing."""
    on_progress("Searching your whole mailbox…", 0, 0)
    uids = sorted(client.gmail_query(query), reverse=True)
    if not client.gmail_search:             # it answers "nothing found" when the search fails
        raise MailError("Gmail didn't answer the search. Try again in a moment.")
    result = ScanResult(uidvalidity=client.uidvalidity)
    for start in range(0, len(uids), HEADERS_STEP):
        if should_stop():
            result.is_complete = False
            break
        chunk = uids[start:start + HEADERS_STEP]
        result.items += [_to_item(rec) for rec in client.fetch_headers(chunk, batch=HEADERS_STEP)]
        on_progress("Looking at emails…", start + len(chunk), len(uids))
    result.items.sort(key=lambda item: item.size, reverse=True)
    return result


def _check_numbering(client: GmailClient, uidvalidity: str) -> None:
    """Refuse to touch emails by number if Gmail has renumbered them since the search."""
    if client.uidvalidity != uidvalidity:
        raise MailError("Gmail has rearranged the mailbox since you searched. Nothing was "
                        "changed: click Find and try again.")


def _write_attachments(folder: str, item: StorageItem, raw: bytes) -> int:
    """Save everything attached to one email. Returns how many files."""
    files = attachments_from_raw(raw, inline_pictures_from=INLINE_PICTURE_BYTES)
    for name, data in files:
        path = unique_path(os.path.join(folder, f"{item.date:%Y-%m-%d} {name}"))
        part = path + ".part"               # never leave half a photo under its real name
        try:
            with open(part, "wb") as f:
                f.write(data)
            os.replace(part, path)
        except OSError:
            if os.path.exists(part):
                os.remove(part)
            raise
    return len(files)


def save_attachments(client: GmailClient, items: Sequence[StorageItem], uidvalidity: str, folder: str,
                     on_saved: Callable[[int], None],
                     on_progress: Callable[[str, int, int], None],
                     should_stop: Callable[[], bool] = lambda: False) -> SaveResult:
    """Download these emails and save their photos and other attachments in `folder`.
    `on_saved(uid)` is called only once everything from that email is on the disk."""
    _check_numbering(client, uidvalidity)
    result = SaveResult()
    for done, item in enumerate(items):
        if should_stop():
            result.is_complete = False
            break
        on_progress("Saving attachments…", done, len(items))
        try:
            raw = client.fetch_raw(item.uid)
        except MailError:                   # this one has gone from Gmail; the rest may be fine
            result.failed.append(item.subject)
            continue
        try:
            written = _write_attachments(folder, item, raw)
        except OSError as e:
            raise MailError(f"Couldn't save to {folder}: {e.strerror or e}. Emails saved so far "
                            "are marked in the list.") from e
        if written:
            result.files += written
            on_saved(item.uid)
        else:
            result.failed.append(item.subject)
    return result


def move_to_bin(client: GmailClient, uids: Sequence[int], uidvalidity: str,
                on_moved: Callable[[List[int]], None],
                on_progress: Callable[[str, int, int], None],
                should_stop: Callable[[], bool] = lambda: False) -> int:
    """Move these emails to Gmail's Bin, a batch at a time. Returns how many were moved.
    `on_moved(uids)` is called after each batch, so what's done is known even if a later
    one fails."""
    _check_numbering(client, uidvalidity)
    client.allow_changes()
    moved = 0
    for start in range(0, len(uids), MOVE_STEP):
        if should_stop():
            break
        batch = list(uids[start:start + MOVE_STEP])
        client.set_label(batch, TRASH, True)
        moved += len(batch)
        on_moved(batch)
        on_progress("Moving to Gmail's Bin…", moved, len(uids))
    return moved
