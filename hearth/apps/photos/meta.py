"""Reading what we need to know about a photo or video, without Qt.

The key fact for every file is *when it was taken*, and how much we trust that:

    exif      - written by the camera/phone at the moment of capture (best)
    video     - creation time stored inside an MP4/MOV file
    filename  - parsed from names like IMG_20260314_101523.jpg
    file      - the file's modified date (can change when files are copied)
"""
from __future__ import annotations

import os
import re
import struct
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Iterator, List, Optional, Tuple

from PIL import Image

try:  # optional: iPhone HEIC support
    import pillow_heif  # type: ignore

    pillow_heif.register_heif_opener()
    HEIF_OK = True
except Exception:  # pragma: no cover - depends on the machine
    HEIF_OK = False

IMAGE_EXTS = {".jpg", ".jpeg", ".png", ".gif", ".bmp", ".tif", ".tiff", ".webp", ".heic", ".heif"}
VIDEO_EXTS = {".mp4", ".mov", ".m4v", ".3gp", ".avi", ".mkv", ".mts"}
SKIP_DIR_PREFIX = ("_Hearth", "_LifeTools")      # our own trash folders, old and new names

TRUSTED_SOURCES = {"exif", "video", "filename"}


@dataclass
class PhotoMeta:
    path: str
    size: int = 0
    mtime: float = 0.0
    taken: Optional[datetime] = None      # naive local time
    date_source: str = "file"
    time_known: bool = True               # False when only the date is reliable
    width: int = 0
    height: int = 0
    make: str = ""
    model: str = ""
    lat: Optional[float] = None
    lon: Optional[float] = None
    kind: str = "image"                   # image | video
    origin: str = "other"                 # camera | screenshot | whatsapp | other
    flag: int = 0                         # 1 keep, -1 reject, 0 unmarked
    sharp: Optional[float] = None
    dhash: Optional[str] = None

    @property
    def name(self) -> str:
        return os.path.basename(self.path)

    @property
    def camera(self) -> str:
        label = " ".join(x for x in (self.make, self.model) if x).strip()
        # "Apple iPhone 14" is fine; "samsung SM-G991B" too. Avoid "Canon Canon EOS".
        if self.make and self.model.lower().startswith(self.make.lower()):
            label = self.model
        return label or "(no camera info)"

    @property
    def trusted(self) -> bool:
        return self.date_source in TRUSTED_SOURCES and self.time_known


# ----------------------------------------------------------------- walking

def iter_media(root: str, recursive: bool = True, include_videos: bool = True,
               unreadable: Optional[List[str]] = None) -> Iterator[Tuple[str, int, float]]:
    """Yield (path, size, mtime) for every media file under root. Folders that can't be
    read (a USB drive still waking up, say) are added to `unreadable`, so nobody takes
    their photos for deleted."""
    stack = [root]
    while stack:
        folder = stack.pop()
        try:
            entries = list(os.scandir(folder))
        except OSError:
            if unreadable is not None:
                unreadable.append(folder)
            continue
        for e in entries:
            try:
                if e.is_dir(follow_symlinks=False):
                    if recursive and not e.name.startswith((".", "$") + SKIP_DIR_PREFIX):
                        stack.append(e.path)
                    continue
                ext = os.path.splitext(e.name)[1].lower()
                if ext in IMAGE_EXTS or (include_videos and ext in VIDEO_EXTS):
                    if e.name.startswith("._"):      # macOS resource forks
                        continue
                    st = e.stat()
                    yield e.path, st.st_size, st.st_mtime
            except OSError:
                if unreadable is not None:
                    unreadable.append(e.path)
                continue


# ----------------------------------------------------------------- dates

_EXIF_DT = re.compile(r"(\d{4})[:\-/.](\d{2})[:\-/.](\d{2})[ T](\d{2}):(\d{2})(?::(\d{2}))?")

# 20260314_101523, 2026-03-14 10.15.23, Screenshot 2026-03-14 at 10.15.23 ...
_NAME_DT = re.compile(
    r"(?<!\d)(20\d{2}|19[89]\d)[-_.]?(0[1-9]|1[0-2])[-_.]?(0[1-9]|[12]\d|3[01])"
    r"(?:[-_ .T]|\sat\s)+([01]\d|2[0-3])[-_.:]?([0-5]\d)[-_.:]?([0-5]\d)(?!\d{3,})"
)
_NAME_D = re.compile(r"(?<!\d)(20\d{2}|19[89]\d)[-_.]?(0[1-9]|1[0-2])[-_.]?(0[1-9]|[12]\d|3[01])(?!\d)")


def parse_exif_datetime(value) -> Optional[datetime]:
    if not value:
        return None
    if isinstance(value, bytes):
        value = value.decode("ascii", "ignore")
    m = _EXIF_DT.search(str(value))
    if not m:
        return None
    y, mo, d, h, mi, s = (int(x) if x else 0 for x in m.groups())
    try:
        dt = datetime(y, mo, d, h, mi, s)
    except ValueError:
        return None
    return dt if 1980 <= dt.year <= 2100 else None


# Google Pixel names (PXL_20260511_123038874.jpg) carry UTC time plus milliseconds.
_PIXEL = re.compile(r"^PXL_(\d{4})(\d{2})(\d{2})_(\d{2})(\d{2})(\d{2})\d{3}(?!\d)")


def date_from_filename(name: str) -> Tuple[Optional[datetime], bool]:
    """Returns (datetime in local time, time_known)."""
    stem = os.path.splitext(name)[0]
    m = _PIXEL.match(stem)
    if m:
        try:
            utc = datetime(*(int(x) for x in m.groups()), tzinfo=timezone.utc)
            return utc.astimezone().replace(tzinfo=None), True
        except (ValueError, OSError):
            pass
    m = _NAME_DT.search(stem)
    if m:
        try:
            return datetime(*(int(x) for x in m.groups())), True
        except ValueError:
            pass
    m = _NAME_D.search(stem)
    if m:
        try:
            y, mo, d = (int(x) for x in m.groups())
            return datetime(y, mo, d, 12, 0, 0), False
        except ValueError:
            pass
    return None, False


def video_creation_time(path: str) -> Optional[datetime]:
    """Creation time from the 'mvhd' box of an MP4/MOV file, as naive local time."""
    try:
        with open(path, "rb") as f:
            end = os.fstat(f.fileno()).st_size
            moov = _find_box(f, 0, end, b"moov")
            if not moov:
                return None
            mvhd = _find_box(f, moov[0], moov[1], b"mvhd")
            if not mvhd:
                return None
            f.seek(mvhd[0])
            head = f.read(12)
            if len(head) < 12:
                return None
            if head[0] == 1:
                secs = struct.unpack(">Q", head[4:12])[0]
            else:
                secs = struct.unpack(">I", head[4:8])[0]
            if secs == 0:
                return None
            unix = secs - 2082844800          # 1904 epoch -> 1970 epoch
            if unix < 315532800:              # before 1980: not a real date
                return None
            return datetime.fromtimestamp(unix)
    except (OSError, struct.error, OverflowError, ValueError):
        return None


def _find_box(f, start: int, end: int, wanted: bytes) -> Optional[Tuple[int, int]]:
    """Find a box by type between start and end. Returns (payload_start, payload_end)."""
    pos = start
    while pos + 8 <= end:
        f.seek(pos)
        head = f.read(8)
        if len(head) < 8:
            return None
        size, kind = struct.unpack(">I4s", head)
        header = 8
        if size == 1:
            big = f.read(8)
            if len(big) < 8:
                return None
            size = struct.unpack(">Q", big)[0]
            header = 16
        elif size == 0:
            size = end - pos
        if size < header:
            return None
        if kind == wanted:
            return pos + header, min(pos + size, end)
        pos += size
    return None


# ----------------------------------------------------------------- reading

def _gps_to_deg(value, ref) -> Optional[float]:
    try:
        d, m, s = (float(x) for x in value)
        deg = d + m / 60.0 + s / 3600.0
        if isinstance(ref, bytes):
            ref = ref.decode("ascii", "ignore")
        if str(ref).strip().upper() in ("S", "W"):
            deg = -deg
        if -180.0 <= deg <= 180.0 and (d or m or s):
            return deg
    except Exception:
        pass
    return None


def _clean(text) -> str:
    if isinstance(text, bytes):
        text = text.decode("utf-8", "ignore")
    return str(text or "").replace("\x00", "").strip()


def read_meta(path: str, size: Optional[int] = None, mtime: Optional[float] = None) -> PhotoMeta:
    """Read everything we filter on. Never raises: unreadable files fall back to file dates."""
    if size is None or mtime is None:
        st = os.stat(path)
        size, mtime = st.st_size, st.st_mtime
    name = os.path.basename(path)
    ext = os.path.splitext(name)[1].lower()
    meta = PhotoMeta(path=path, size=size, mtime=mtime)
    meta.kind = "video" if ext in VIDEO_EXTS else "image"

    taken: Optional[datetime] = None
    if meta.kind == "video":
        taken = video_creation_time(path)
        if taken:
            meta.date_source = "video"
    else:
        try:
            with Image.open(path) as im:
                meta.width, meta.height = im.size
                exif = im.getexif()
                if exif:
                    orient = exif.get(0x0112)
                    if orient in (5, 6, 7, 8):
                        meta.width, meta.height = meta.height, meta.width
                    meta.make = _clean(exif.get(0x010F))
                    meta.model = _clean(exif.get(0x0110))
                    try:
                        sub = exif.get_ifd(0x8769)
                    except Exception:
                        sub = {}
                    taken = (parse_exif_datetime(sub.get(0x9003))
                             or parse_exif_datetime(sub.get(0x9004))
                             or parse_exif_datetime(exif.get(0x0132)))
                    if taken:
                        meta.date_source = "exif"
                    try:
                        gps = exif.get_ifd(0x8825)
                    except Exception:
                        gps = {}
                    if gps:
                        lat = _gps_to_deg(gps.get(2), gps.get(1))
                        lon = _gps_to_deg(gps.get(4), gps.get(3))
                        if lat is not None and lon is not None:
                            meta.lat, meta.lon = lat, lon
        except Exception:
            pass   # unreadable/unsupported image: still listed, dated by name or file

    if taken is None:
        named, time_known = date_from_filename(name)
        file_dt = datetime.fromtimestamp(mtime)
        if named is not None:
            meta.date_source = "filename"
            if time_known:
                taken = named
            elif file_dt.date() == named.date():
                taken = file_dt            # date confirmed by the name, time from the file
                meta.time_known = True
                meta.date_source = "filename"
            else:
                taken = named
                meta.time_known = False
        else:
            taken = file_dt
            meta.date_source = "file"
    meta.taken = taken
    meta.origin = classify_origin(name, ext, meta)
    return meta


_WHATSAPP = re.compile(r"(^|[^a-z])(IMG|VID|PTT|AUD)-\d{8}-WA\d+", re.I)


def classify_origin(name: str, ext: str, meta: PhotoMeta) -> str:
    low = name.lower()
    if "screenshot" in low or "screen shot" in low or "screen_shot" in low or "screen recording" in low:
        return "screenshot"
    if _WHATSAPP.search(name) or "whatsapp" in low:
        return "whatsapp"
    if meta.make or meta.model:
        return "camera"
    if meta.kind == "video" and meta.date_source == "video":
        return "camera"
    if ext == ".png" and meta.date_source != "exif":
        return "screenshot"
    return "other"
