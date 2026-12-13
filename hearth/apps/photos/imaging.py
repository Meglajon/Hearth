"""Thumbnail decoding and cheap image analysis (sharpness, look-alike hash). No Qt here."""
from __future__ import annotations

import hashlib
import io
import os
import threading
from pathlib import Path
from typing import Optional, Tuple

from PIL import ExifTags, Image, ImageFilter, ImageOps, ImageStat

from . import meta as _meta  # noqa: F401  (registers HEIC support if available)

THUMB_SIZE = 400          # long edge of cached thumbnails, in pixels
_LAPLACE = ImageFilter.Kernel((3, 3), [0, 1, 0, 1, -4, 1, 0, 1, 0], scale=1, offset=128)

Image.MAX_IMAGE_PIXELS = 400_000_000   # panoramas are fine; still guards against bombs


def load_scaled(path: str, max_edge: int) -> Image.Image:
    """Open an image, rotated the right way up, no bigger than max_edge on its long side.

    JPEGs are decoded directly at reduced size (``draft``), which is what makes
    12-megapixel phone photos thumbnail in a few milliseconds.
    """
    im = Image.open(path)
    try:
        im.draft("RGB", (max_edge, max_edge))
    except Exception:
        pass
    im = ImageOps.exif_transpose(im)
    im.thumbnail((max_edge, max_edge), Image.Resampling.BILINEAR
                 if max(im.size) > max_edge * 3 else Image.Resampling.LANCZOS)
    if im.mode != "RGB":
        if im.mode in ("RGBA", "LA", "P"):
            im = im.convert("RGBA")
            bg = Image.new("RGB", im.size, (32, 32, 36))
            bg.paste(im, mask=im.split()[-1])
            im = bg
        else:
            im = im.convert("RGB")
    return im


def legacy_cache_path(cache_dir: Path, path: str, size: int, mtime: float) -> Path:
    """Where version 1.0 kept a thumbnail (tied to the file's exact location)."""
    key = hashlib.sha1(f"{path}|{size}|{int(mtime * 1000)}|{THUMB_SIZE}".encode("utf-8")).hexdigest()
    return Path(cache_dir) / key[:2] / (key + ".jpg")


_ORIENT_OPS = {2: Image.Transpose.FLIP_LEFT_RIGHT, 3: Image.Transpose.ROTATE_180,
               4: Image.Transpose.FLIP_TOP_BOTTOM, 5: Image.Transpose.TRANSPOSE,
               6: Image.Transpose.ROTATE_270, 7: Image.Transpose.TRANSVERSE,
               8: Image.Transpose.ROTATE_90}
PREVIEW_MIN_EDGE = 300          # built-in previews smaller than this aren't sharp enough


def embedded_preview(path: str, min_edge: int = PREVIEW_MIN_EDGE) -> Optional[Image.Image]:
    """The small preview most phones and cameras store inside a JPEG, the right way up.

    Reading it touches only the first few kilobytes of the file instead of all of it,
    which is what makes browsing a big library on a USB hard drive quick. Returns None
    when there isn't one, it's too small, or its shape doesn't match the photo (some
    edited files keep a stale preview).
    """
    if os.path.splitext(path)[1].lower() not in (".jpg", ".jpeg"):
        return None
    try:
        with Image.open(path) as im:
            raw = im.info.get("exif") or b""
            if not raw.startswith(b"Exif\x00\x00"):
                return None
            exif = im.getexif()
            try:
                ifd1 = exif.get_ifd(ExifTags.IFD.IFD1)
            except Exception:
                return None
            offset, length = ifd1.get(0x0201), ifd1.get(0x0202)
            if not offset or not length or 6 + offset + length > len(raw):
                return None
            preview = Image.open(io.BytesIO(raw[6 + offset:6 + offset + length]))
            preview.load()
            if max(preview.size) < min_edge:
                return None
            main_ratio = im.width / im.height
            if abs(preview.width / preview.height - main_ratio) > 0.02 * main_ratio:
                return None                      # letterboxed or stale: don't trust it
            orientation = exif.get(0x0112, 1)
        preview = preview.convert("RGB")
        if orientation in _ORIENT_OPS:
            preview = preview.transpose(_ORIENT_OPS[orientation])
        if max(preview.size) > THUMB_SIZE:
            preview.thumbnail((THUMB_SIZE, THUMB_SIZE), Image.Resampling.LANCZOS)
        return preview
    except Exception:
        return None


def thumb_cache_path(cache_dir: Path, path: str, size: int, mtime: float) -> Path:
    """Where a thumbnail is kept: by file name and size, not location.

    So the same photo in two places (your Desktop folder and a backup drive, or a
    photo-book copy) shares one thumbnail, and moving a folder or plugging a drive
    in under a different letter doesn't mean starting again.
    """
    name = os.path.basename(path).lower()
    key = hashlib.sha1(f"{name}|{size}|{THUMB_SIZE}".encode("utf-8")).hexdigest()
    return Path(cache_dir) / key[:2] / (key + ".jpg")


def carry_thumb(cache_dir: Path, path: str, old_size: int, new_size: int) -> None:
    """A photo's file grew but its picture didn't change (names were saved into it):
    keep its thumbnail under the new size too, rather than making it again."""
    old = thumb_cache_path(cache_dir, path, old_size, 0.0)
    new = thumb_cache_path(cache_dir, path, new_size, 0.0)
    if old == new or not old.exists() or new.exists():
        return
    try:
        new.parent.mkdir(parents=True, exist_ok=True)
        new.write_bytes(old.read_bytes())    # a copy: a backup of the photo may still match the old one
    except OSError:
        pass                                 # it's only a cache: the thumbnail is made again


def find_cached(cache_dir: Path, path: str, size: int, mtime: float) -> Optional[Path]:
    for cp in (thumb_cache_path(cache_dir, path, size, mtime),
               legacy_cache_path(cache_dir, path, size, mtime)):
        if cp.exists():
            return cp
    return None


def get_thumb(cache_dir: Path, path: str, size: int, mtime: float, fresh: bool = False
              ) -> Tuple[Image.Image, bool]:
    """Return (thumbnail, was_cached). Creates and stores the thumbnail if needed.

    fresh=True ignores any stored thumbnail and makes a new one from the file (after the
    photo has been rotated or straightened, when the stored one is out of date).
    """
    cp = None if fresh else find_cached(cache_dir, path, size, mtime)
    if cp is not None:
        try:
            im = Image.open(cp)
            im.load()
            return im.convert("RGB"), True
        except Exception:
            try:
                cp.unlink()
            except OSError:
                pass
    cp = thumb_cache_path(cache_dir, path, size, mtime)
    im = embedded_preview(path) or load_scaled(path, THUMB_SIZE)
    try:
        cp.parent.mkdir(parents=True, exist_ok=True)
        # one temporary name per thread: the grid and the preview saver may make the same
        # preview at the same moment, and two writers in one file would spoil it
        tmp = cp.with_suffix(f".{os.getpid()}.{threading.get_ident()}.tmp")
        im.save(tmp, "JPEG", quality=82)
        os.replace(tmp, cp)
    except OSError:
        pass   # a read-only or full disk just means no cache
    return im, False


def sharpness(im: Image.Image) -> float:
    """Variance of the Laplacian on a small greyscale copy. Low = soft or blurry.

    Only meaningful when compared with other photos from the same library.
    """
    g = im.convert("L")
    g.thumbnail((256, 256))
    return float(ImageStat.Stat(g.filter(_LAPLACE)).var[0])


def dhash(im: Image.Image) -> str:
    """64-bit difference hash; near-identical photos differ in only a few bits."""
    g = im.convert("L").resize((9, 8), Image.Resampling.BILINEAR)
    px = g.tobytes()
    bits = 0
    for row in range(8):
        base = row * 9
        for col in range(8):
            bits = (bits << 1) | (1 if px[base + col] > px[base + col + 1] else 0)
    return f"{bits:016x}"


def analyse(im: Image.Image) -> Tuple[Optional[float], Optional[str]]:
    try:
        return sharpness(im), dhash(im)
    except Exception:
        return None, None
