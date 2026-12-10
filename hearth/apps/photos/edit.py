"""Turning photos the right way up, and straightening tilted ones. No GUI here.

Rotating by a quarter turn is lossless for most phone and camera JPEGs: only the
"which way up" note inside the file (the EXIF Orientation tag) is changed, the
picture itself is not touched, and rotating back undoes it exactly.

Straightening by a small angle has to redraw the picture, so it is saved again at
high quality, keeping the date, camera and location details. The original goes to
the Recycle Bin first, so it can always be restored.
"""
from __future__ import annotations

import io
import math
import os
import shutil
import struct
from typing import Optional, Tuple

from PIL import Image, ImageOps

from . import meta as _meta  # noqa: F401  (registers HEIC support if available)
from . import ops

ORIENTATION = 0x0112
# What the Orientation tag becomes after turning the picture a quarter turn clockwise
CLOCKWISE = {1: 6, 6: 3, 3: 8, 8: 1, 2: 7, 7: 4, 4: 5, 5: 2}
ANTICLOCKWISE = {v: k for k, v in CLOCKWISE.items()}
ROTATABLE = {".jpg", ".jpeg", ".png", ".tif", ".tiff", ".webp", ".bmp", ".heic", ".heif"}


class EditError(Exception):
    """A reason the edit couldn't be done, worded for the user."""


# ------------------------------------------------------------------ the EXIF tag, in place

def _find_orientation(path: str) -> Optional[Tuple[int, str]]:
    """(byte offset of the Orientation value, byte order) inside a JPEG, or None."""
    try:
        return _scan_for_orientation(path)
    except (struct.error, ValueError, IndexError):
        return None                                 # damaged EXIF: turn the pixels instead


def _scan_for_orientation(path: str) -> Optional[Tuple[int, str]]:
    with open(path, "rb") as f:
        if f.read(2) != b"\xff\xd8":
            return None
        while True:
            marker = f.read(2)
            if len(marker) < 2 or marker[0] != 0xFF:
                return None
            if marker[1] in (0xD9, 0xDA):          # end of image / start of picture data
                return None
            length_bytes = f.read(2)
            if len(length_bytes) < 2:
                return None
            length = struct.unpack(">H", length_bytes)[0]
            start = f.tell()
            if marker[1] == 0xE1:                  # APP1: may hold EXIF
                head = f.read(min(length - 2, 65533))
                if head[:6] == b"Exif\x00\x00":
                    tiff = head[6:]
                    order = tiff[:2]
                    if order not in (b"II", b"MM"):
                        return None
                    e = "<" if order == b"II" else ">"
                    ifd = struct.unpack(e + "I", tiff[4:8])[0]
                    if ifd + 2 > len(tiff):
                        return None
                    count = struct.unpack(e + "H", tiff[ifd:ifd + 2])[0]
                    for i in range(count):
                        entry = ifd + 2 + 12 * i
                        if entry + 12 > len(tiff):
                            return None
                        tag, kind, n = struct.unpack(e + "HHI", tiff[entry:entry + 8])
                        if tag == ORIENTATION and kind == 3 and n == 1:
                            return start + 6 + entry + 8, e
                    return None
            f.seek(start + length - 2)


def read_orientation(path: str) -> int:
    try:
        with Image.open(path) as im:
            value = im.getexif().get(ORIENTATION, 1)
            return value if value in CLOCKWISE else 1
    except Exception:
        return 1


def _write_orientation_in_place(path: str, value: int) -> bool:
    found = _find_orientation(path)
    if found is None:
        return False
    offset, e = found
    with open(path, "r+b") as f:
        f.seek(offset)
        f.write(struct.pack(e + "H", value))
    return True


def _open_fully(path: str) -> Image.Image:
    """Read the whole photo into memory, so no file handle is left open on it.

    (On Windows an open handle stops the finished picture being saved over the file.)
    """
    try:
        with open(path, "rb") as f:
            data = f.read()
        im = Image.open(io.BytesIO(data))
        im.load()
        return im
    except Exception as e:
        raise EditError(f"Couldn't open the photo: {e}") from e


# ------------------------------------------------------------------ saving a redrawn picture

def _save_redrawn(path: str, image: Image.Image, original: Image.Image) -> None:
    """Write `image` over `path`, keeping the original's details, via a temporary file."""
    ext = os.path.splitext(path)[1].lower()
    exif = original.getexif()
    exif[ORIENTATION] = 1                           # the pixels are now the right way up
    kwargs = {}
    icc = original.info.get("icc_profile")
    if icc:
        kwargs["icc_profile"] = icc
    tmp = path + ".hearth-tmp"
    try:
        if ext in (".jpg", ".jpeg"):
            image.convert("RGB").save(tmp, "JPEG", quality=95, subsampling=0, optimize=True,
                                      exif=exif.tobytes(), **kwargs)
        elif ext in (".heic", ".heif"):
            image.save(tmp, format="HEIF", quality=95, exif=exif.tobytes(), **kwargs)
        elif ext in (".tif", ".tiff"):
            image.save(tmp, "TIFF", exif=exif.tobytes(), **kwargs)
        elif ext == ".webp":
            image.save(tmp, "WEBP", quality=95, exif=exif.tobytes(), **kwargs)
        elif ext == ".png":
            image.save(tmp, "PNG", **kwargs)
        elif ext == ".bmp":
            image.save(tmp, "BMP")
        else:
            raise EditError(f"Saving {ext} files isn't supported.")
        os.replace(tmp, path)
    except EditError:
        raise
    except Exception as e:
        raise EditError(f"Couldn't save the picture: {e}") from e
    finally:
        if os.path.exists(tmp):
            os.remove(tmp)


def keep_original(path: str) -> str:
    """Put a copy of the file in the Recycle Bin before it is changed. Returns where it went."""
    stem, ext = os.path.splitext(path)
    copy = ops.unique_dest(os.path.dirname(path), os.path.basename(stem) + " (before edit)" + ext)
    shutil.copy2(path, copy)
    removed, failed, where = ops.trash([copy], fallback_root=os.path.dirname(path))
    if failed:
        raise EditError(f"Couldn't keep a copy of the original: {failed[0][1]}")
    return where


# ------------------------------------------------------------------ quarter turns

def rotate(path: str, clockwise: bool = True) -> str:
    """Turn a photo a quarter turn. Returns 'lossless' or 'redrawn'."""
    ext = os.path.splitext(path)[1].lower()
    if ext not in ROTATABLE:
        raise EditError("Only photos can be rotated here, not videos.")
    table = CLOCKWISE if clockwise else ANTICLOCKWISE
    if ext in (".jpg", ".jpeg"):
        current = read_orientation(path)
        if _write_orientation_in_place(path, table[current]):
            if read_orientation(path) != table[current]:
                raise EditError("The change wasn't kept - the drive may be read-only "
                                "or the file locked by another program.")
            return "lossless"
    # no Orientation tag to change (or not a JPEG): turn the pixels themselves
    original = _open_fully(path)
    if ext not in (".png", ".bmp"):
        keep_original(path)
    upright = ImageOps.exif_transpose(original)
    turned = upright.transpose(Image.Transpose.ROTATE_270 if clockwise else Image.Transpose.ROTATE_90)
    _save_redrawn(path, turned, original)
    return "redrawn"


# ------------------------------------------------------------------ straightening

def crop_scale(width: int, height: int, degrees: float) -> float:
    """How much of each side survives when a picture is turned by `degrees` and cropped
    to the largest rectangle of the same shape that has no empty corners."""
    a = math.radians(abs(degrees))
    c, s = math.cos(a), math.sin(a)
    if a == 0:
        return 1.0
    return min(width / (width * c + height * s), height / (width * s + height * c))


def straightened(image: Image.Image, degrees: float) -> Image.Image:
    """Turn by `degrees` (positive = clockwise) and crop away the empty corners."""
    if abs(degrees) < 0.01:
        return image
    w, h = image.size
    turned = image.rotate(-degrees, resample=Image.Resampling.BICUBIC, expand=True)
    k = crop_scale(w, h, degrees)
    cw, ch = max(1, int(w * k)), max(1, int(h * k))
    left = (turned.width - cw) // 2
    top = (turned.height - ch) // 2
    return turned.crop((left, top, left + cw, top + ch))


def straighten(path: str, degrees: float) -> str:
    """Straighten a photo and save it, keeping the original in the Recycle Bin.

    Returns where the original was put.
    """
    ext = os.path.splitext(path)[1].lower()
    if ext not in ROTATABLE:
        raise EditError("Only photos can be straightened here, not videos.")
    original = _open_fully(path)
    where = keep_original(path)
    upright = ImageOps.exif_transpose(original)
    _save_redrawn(path, straightened(upright, degrees), original)
    return where
