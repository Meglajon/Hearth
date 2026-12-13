"""Saving the names of the people in a photo into the photo file itself. No Qt here.

JPEGs get the names inside them, in their XMP block (see people_xmp.py). Only that
block changes: the picture and every other detail (date, camera, location) are copied
across byte for byte. Other files (HEIC, PNG, videos) get a small "sidecar" file
beside them instead, named like "IMG_0001.HEIC.xmp", which photo programs such as
digiKam and darktable read.

Rather than keeping a copy of every photo, each change is checked before it replaces
the photo: the new file is written next to it, read back from the disk, and only used
if the picture is identical and the names read back as intended. The photo's
modified date is kept, so it still sorts in the same place.
"""
from __future__ import annotations

import io
import logging
import os
import struct
import sys
from dataclasses import dataclass
from typing import Callable, Dict, List, Optional, Sequence, Tuple

from PIL import Image

from . import meta as _meta  # noqa: F401  (registers HEIC support if available)
from . import ops
from .people_xmp import (Box, PersonMark, XmpError, hearth_names, merge_people, packet, signature,
                         unique_names)

log = logging.getLogger("hearth.photos")

JPEG_START = b"\xff\xd8"
XMP_HEADER = b"http://ns.adobe.com/xap/1.0/\x00"
MAX_SEGMENT = 65533          # the most a JPEG block can hold after its two length bytes
APP0, APP1, SOS, EOI = 0xE0, 0xE1, 0xDA, 0xD9
STANDALONE = {0x01, *range(0xD0, 0xD8)}       # markers with no length after them
SIDECAR = ".xmp"
TEMP_ENDING = ".hearth-saving"                # the new file, while it's being checked
ORIENTATION, XP_KEYWORDS = 0x0112, 0x9C9E
IPTC_KEYWORDS = (2, 25)

WRITTEN, UNCHANGED, SKIPPED = "written", "unchanged", "skipped"
NOT_FOUND = "It wasn't found. Is the drive plugged in?"
SHOW_REASONS = 4                              # reasons listed when photos were left alone

Segment = Tuple[int, bytes]                   # (marker, the block's bytes, marker included)


class NamesError(Exception):
    """Why the names couldn't be saved into one photo, worded for the user."""


@dataclass
class SaveResult:
    """What happened to one photo. size and mtime are the photo's afterwards."""
    path: str
    status: str
    message: str = ""
    size: int = 0
    mtime: float = 0.0


# ================================================================ JPEG blocks

def split_jpeg(data: bytes) -> Tuple[List[Segment], bytes]:
    """A JPEG's blocks before the picture, and the picture data itself (from the
    start-of-scan marker to the end). Raises NamesError for a damaged file."""
    if data[:2] != JPEG_START:
        raise NamesError("It isn't a JPEG.")
    segments: List[Segment] = []
    pos = 2
    while pos + 2 <= len(data):
        if data[pos] != 0xFF:
            break
        marker = data[pos + 1]
        if marker == 0xFF:                       # a padding byte between blocks
            segments.append((marker, data[pos:pos + 1]))
            pos += 1
            continue
        if marker == SOS:
            return segments, data[pos:]
        if marker in STANDALONE:
            segments.append((marker, data[pos:pos + 2]))
            pos += 2
            continue
        if marker == EOI or pos + 4 > len(data):
            break
        length = struct.unpack(">H", data[pos + 2:pos + 4])[0]
        end = pos + 2 + length
        if length < 2 or end > len(data):
            break
        segments.append((marker, data[pos:end]))
        pos = end
    raise NamesError("The file looks damaged, so Hearth left it alone.")


def _is_xmp(segment: Segment) -> bool:
    marker, raw = segment
    return marker == APP1 and raw[4:4 + len(XMP_HEADER)] == XMP_HEADER


def _is_exif(segment: Segment) -> bool:
    marker, raw = segment
    return marker == APP1 and raw[4:10] == b"Exif\x00\x00"


def jpeg_xmp(data: bytes) -> Optional[str]:
    """The XMP text inside a JPEG, or None."""
    segments, _picture = split_jpeg(data)
    for segment in segments:
        if _is_xmp(segment):
            return segment[1][4 + len(XMP_HEADER):].decode("utf-8", errors="replace")
    return None


def with_xmp(data: bytes, xmp_packet: Optional[str]) -> bytes:
    """The JPEG with its XMP block replaced (or added, or taken out when
    xmp_packet is None). Every other byte is kept as it was."""
    segments, picture = split_jpeg(data)
    new_block: List[Segment] = []
    if xmp_packet is not None:
        body = XMP_HEADER + xmp_packet.encode("utf-8")
        if len(body) > MAX_SEGMENT:
            raise NamesError("The photo already holds too many details to add the names.")
        new_block = [(APP1, b"\xff\xe1" + struct.pack(">H", len(body) + 2) + body)]
    where = next((i for i, s in enumerate(segments) if _is_xmp(s)), None)
    if where is not None:
        segments[where:where + 1] = new_block
    else:
        # after the JFIF and EXIF blocks, where Windows and cameras put it
        leading = [i for i, s in enumerate(segments) if s[0] == APP0 or _is_exif(s)]
        at = leading[-1] + 1 if leading else 0
        segments[at:at] = new_block
    return JPEG_START + b"".join(raw for _marker, raw in segments) + picture


def is_same_picture(old: bytes, new: bytes) -> bool:
    """True when two JPEGs differ only in their XMP block: the same picture and the
    same date, camera and location details."""
    try:
        old_segments, old_picture = split_jpeg(old)
        new_segments, new_picture = split_jpeg(new)
    except NamesError:
        return False
    keep_old = [s for s in old_segments if not _is_xmp(s)]
    keep_new = [s for s in new_segments if not _is_xmp(s)]
    return old_picture == new_picture and keep_old == keep_new


# ================================================================ details from the picture

def _open_picture(data_or_path) -> Optional[Image.Image]:
    try:
        source = io.BytesIO(data_or_path) if isinstance(data_or_path, bytes) else data_or_path
        return Image.open(source)
    except Exception:
        return None                              # a video, or a format Pillow can't read


def shown_size(picture: Optional[Image.Image]) -> Optional[Tuple[int, int]]:
    """(width, height) of the picture the right way up, without decoding it."""
    if picture is None:
        return None
    width, height = picture.size
    try:
        if picture.getexif().get(ORIENTATION) in (5, 6, 7, 8):
            return height, width                 # stored on its side
    except Exception:
        pass
    return width, height


def older_keywords(picture: Optional[Image.Image]) -> List[str]:
    """Keywords kept the older ways (the IPTC block, and Windows' own EXIF tag), so
    they aren't hidden once the photo has an XMP keyword list."""
    if picture is None:
        return []
    found: List[str] = []
    try:
        from PIL import IptcImagePlugin
        value = (IptcImagePlugin.getiptcinfo(picture) or {}).get(IPTC_KEYWORDS)
        for item in value if isinstance(value, list) else [value] if value else []:
            found.append(_decode_iptc(item))
    except Exception:
        log.debug("Couldn't read IPTC keywords", exc_info=True)
    try:
        raw = picture.getexif().get(XP_KEYWORDS)
        if raw:
            raw = bytes(raw) if not isinstance(raw, (bytes, str)) else raw
            text = raw if isinstance(raw, str) else raw.decode("utf-16-le", errors="ignore")
            found += text.replace("\x00", "").split(";")
    except Exception:
        log.debug("Couldn't read Windows keywords", exc_info=True)
    return [k.strip() for k in found if k and k.strip()]


def _decode_iptc(value: bytes) -> str:
    try:
        return value.decode("utf-8")
    except UnicodeDecodeError:
        return value.decode("latin-1")


# ================================================================ saving

def sidecar_path(path: str) -> str:
    """Where a non-JPEG photo's names go: beside it, e.g. IMG_0001.HEIC.xmp."""
    return path + SIDECAR


def _read_all(path: str) -> bytes:
    # read the whole file first: on Windows an open file can't be replaced
    with open(path, "rb") as f:
        return f.read()


def _expected_names(marks: Sequence[PersonMark]) -> List[str]:
    return sorted(unique_names(m.name for m in marks), key=str.lower)


def save_names(path: str, marks: Sequence[PersonMark]) -> SaveResult:
    """Save the names into the photo (or beside it), replacing names Hearth saved
    before. With no marks, Hearth's names are taken out again. Never raises: a photo
    that can't be changed is left as it was and the reason is in the result."""
    try:
        if not os.path.isfile(path):
            raise NamesError(NOT_FOUND)
        with open(path, "rb") as f:
            is_jpeg = f.read(2) == JPEG_START
        status = _save_into_jpeg(path, marks) if is_jpeg else _save_beside(path, marks)
        after = os.stat(path)
        return SaveResult(path, status, size=after.st_size, mtime=after.st_mtime)
    except (NamesError, XmpError) as e:
        return SaveResult(path, SKIPPED, str(e))
    except PermissionError:
        return SaveResult(path, SKIPPED, "Hearth wasn't allowed to change it. It may be open "
                                         "in another program, or set to read-only.")
    except OSError as e:
        log.warning("Couldn't save names into %s: %s", path, e)
        return SaveResult(path, SKIPPED, f"Couldn't save the names: {e.strerror or e}.")
    except Exception:
        log.exception("Saving names into %s failed", path)
        return SaveResult(path, SKIPPED, "Something went wrong; the details are in hearth.log.")


def _save_into_jpeg(path: str, marks: Sequence[PersonMark]) -> str:
    before = os.stat(path)
    data = _read_all(path)
    old_xmp = jpeg_xmp(data)
    if not marks and not hearth_names(old_xmp):
        return UNCHANGED                        # nothing of Hearth's in there to take out
    picture = _open_picture(data)
    new_xml = merge_people(old_xmp, marks, shown_size(picture), older_keywords(picture))
    new_data = with_xmp(data, packet(new_xml) if new_xml else None)
    if new_data == data:
        return UNCHANGED
    expected = _expected_names(marks)

    def reads_back(written: bytes) -> bool:
        names = sorted(hearth_names(jpeg_xmp(written)), key=str.lower)
        return is_same_picture(data, written) and names == expected

    _replace_checked(path, new_data, reads_back, before)
    _keep_times(path, before)
    return WRITTEN


def _save_beside(path: str, marks: Sequence[PersonMark]) -> str:
    side = sidecar_path(path)
    old_xmp = _read_all(side).decode("utf-8", errors="replace") if os.path.isfile(side) else None
    if not marks and not hearth_names(old_xmp):
        return UNCHANGED
    picture = _open_picture(path)
    new_xml = merge_people(old_xmp, marks, shown_size(picture))
    if new_xml is None:
        _removed, failed, _where = ops.trash([side])   # only Hearth's names were in it
        if failed:
            raise NamesError(f"Couldn't remove {os.path.basename(side)}: {failed[0][1]}")
        return WRITTEN
    new_data = packet(new_xml).encode("utf-8")
    expected = _expected_names(marks)
    before = os.stat(side) if old_xmp is not None else None
    _replace_checked(side, new_data,
                     lambda written: sorted(hearth_names(written.decode("utf-8")),
                                            key=str.lower) == expected, before)
    return WRITTEN


def _replace_checked(path: str, new_data: bytes, reads_back: Callable[[bytes], bool],
                     before: Optional[os.stat_result]) -> None:
    """Write new_data next to path, read it back from the disk, and only put it in
    path's place when it checks out and path hasn't changed meanwhile."""
    folder, name = os.path.split(path)
    temp = os.path.join(folder, name + TEMP_ENDING)
    try:
        with open(temp, "wb") as f:
            f.write(new_data)
            f.flush()
            os.fsync(f.fileno())
        written = _read_all(temp)
        if written != new_data or not reads_back(written):
            raise NamesError("The names didn't read back correctly, so the photo was left as it was.")
        if before is not None:
            now = os.stat(path)
            if (now.st_size, now.st_mtime_ns) != (before.st_size, before.st_mtime_ns):
                raise NamesError("It changed while Hearth was saving, so it was left as it was.")
        os.replace(temp, path)
    finally:
        if os.path.exists(temp):
            os.remove(temp)                      # Hearth's own unused copy, never the photo


def _keep_times(path: str, before: os.stat_result) -> None:
    """Put the photo's modified date (and on Windows its created date) back, so it
    sorts where it did."""
    os.utime(path, ns=(before.st_atime_ns, before.st_mtime_ns))
    if sys.platform == "win32":
        created = getattr(before, "st_birthtime", before.st_ctime)
        try:
            _set_created_time(path, created)
        except Exception:
            log.debug("Couldn't keep the created date of %s", path, exc_info=True)


def _set_created_time(path: str, created: float) -> None:
    import ctypes
    from ctypes import wintypes
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel32.CreateFileW.restype = wintypes.HANDLE
    kernel32.CreateFileW.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD,
                                     wintypes.LPVOID, wintypes.DWORD, wintypes.DWORD,
                                     wintypes.HANDLE]
    write_attributes, share_all, open_existing = 0x100, 0x7, 3
    handle = kernel32.CreateFileW(path, write_attributes, share_all, None, open_existing, 0, None)
    if handle in (None, wintypes.HANDLE(-1).value):
        raise ctypes.WinError(ctypes.get_last_error())
    try:
        # Windows counts time in 100-nanosecond steps from 1601
        ticks = int((created + 11644473600) * 10_000_000)
        stamp = wintypes.FILETIME(ticks & 0xFFFFFFFF, ticks >> 32)
        if not kernel32.SetFileTime(handle, ctypes.byref(stamp), None, None):
            raise ctypes.WinError(ctypes.get_last_error())
    finally:
        kernel32.CloseHandle(handle)


# ================================================================ a run over many photos

@dataclass
class NamesJob:
    """One photo to save names into: who's in it, and what was saved into it before
    as (fingerprint, size, modified), or None."""
    path: str
    marks: List[PersonMark]
    record: Optional[Tuple[str, int, float]] = None

    @property
    def signature(self) -> str:
        """The fingerprint of these names; empty when names are being taken out."""
        return signature(self.marks) if self.marks else ""


@dataclass
class JobOutcome:
    """What happened to one photo, and its (size, modified) before it was changed."""
    job: NamesJob
    result: SaveResult
    before: Tuple[int, float]


def is_up_to_date(job: NamesJob, size: int, mtime: float) -> bool:
    """True when the photo already holds exactly these names and hasn't changed since,
    so it needn't be read or written again."""
    if job.record is None:
        return not job.marks
    saved_signature, saved_size, saved_mtime = job.record
    return (saved_signature == job.signature and saved_size == size
            and abs(saved_mtime - mtime) < 0.001)


def run_job(job: NamesJob) -> JobOutcome:
    """Save (or take out) the names for one photo, skipping it when it's up to date."""
    try:
        before = os.stat(job.path)
    except OSError:
        return JobOutcome(job, SaveResult(job.path, SKIPPED, NOT_FOUND), (0, 0.0))
    stamp = (before.st_size, before.st_mtime)
    if is_up_to_date(job, *stamp):
        return JobOutcome(job, SaveResult(job.path, UNCHANGED, size=stamp[0], mtime=stamp[1]), stamp)
    return JobOutcome(job, save_names(job.path, job.marks), stamp)


def make_jobs(marks: Dict[str, List[Tuple[str, Optional[Box]]]],
              saved: Dict[str, Tuple[str, int, float]]) -> List[NamesJob]:
    """A job for every photo with names to save, and every photo names were saved into
    before (so names since taken away come out), in path order so a hard drive reads
    them in turn."""
    return [NamesJob(path, [PersonMark(name, box) for name, box in marks.get(path, [])],
                     saved.get(path))
            for path in sorted(set(marks) | set(saved))]


def describe_run(outcomes: Sequence[JobOutcome], is_taking_out: bool, is_stopped: bool) -> str:
    """A few plain lines saying how saving the names went."""
    written = sum(1 for o in outcomes if o.result.status == WRITTEN)
    unchanged = sum(1 for o in outcomes if o.result.status == UNCHANGED)
    reasons: Dict[str, int] = {}
    for outcome in outcomes:
        if outcome.result.status == SKIPPED:
            reasons[outcome.result.message] = reasons.get(outcome.result.message, 0) + 1
    did = "Took Hearth's names out of" if is_taking_out else "Saved names into"
    lines = [f"{did} {_photos(written)}."]
    if is_stopped:
        lines[0] = "Stopped. " + lines[0]
    if unchanged:
        lines.append(f"{_photos(unchanged).capitalize()} already up to date.")
    if reasons:
        lines.append(f"{_photos(sum(reasons.values())).capitalize()} left as they were:")
        for reason, count in sorted(reasons.items(), key=lambda item: -item[1])[:SHOW_REASONS]:
            lines.append(f"  • {count:,} – {reason}")
        lines.append("Each one is listed in hearth.log.")
    return "\n".join(lines)


def _photos(count: int) -> str:
    return f"{count:,} photo" + ("" if count == 1 else "s")
