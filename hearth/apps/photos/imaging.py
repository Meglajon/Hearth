"""Thumbnail decoding and cheap image analysis (sharpness, look-alike hash). No Qt here."""
from __future__ import annotations

import hashlib
import os
from pathlib import Path
from typing import Optional, Tuple

from PIL import Image, ImageFilter, ImageOps, ImageStat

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


def thumb_cache_path(cache_dir: Path, path: str, size: int, mtime: float) -> Path:
    """Where a thumbnail is kept: by file name and size, not location.

    So the same photo in two places (your Desktop folder and a backup drive, or a
    photo-book copy) shares one thumbnail, and moving a folder or plugging a drive
    in under a different letter doesn't mean starting again.
    """
    name = os.path.basename(path).lower()
    key = hashlib.sha1(f"{name}|{size}|{THUMB_SIZE}".encode("utf-8")).hexdigest()
    return Path(cache_dir) / key[:2] / (key + ".jpg")


def find_cached(cache_dir: Path, path: str, size: int, mtime: float) -> Optional[Path]:
    for cp in (thumb_cache_path(cache_dir, path, size, mtime),
               legacy_cache_path(cache_dir, path, size, mtime)):
        if cp.exists():
            return cp
    return None


def get_thumb(cache_dir: Path, path: str, size: int, mtime: float
              ) -> Tuple[Image.Image, bool]:
    """Return (thumbnail, was_cached). Creates and stores the thumbnail if needed."""
    cp = find_cached(cache_dir, path, size, mtime)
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
    im = load_scaled(path, THUMB_SIZE)
    try:
        cp.parent.mkdir(parents=True, exist_ok=True)
        tmp = cp.with_suffix(f".{os.getpid()}.tmp")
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
