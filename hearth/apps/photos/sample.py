"""Makes a small fake photo library, used by the automated tests and --selftest."""
from __future__ import annotations

import os
import random
from datetime import datetime
from typing import Dict, Optional, Tuple

from PIL import Image, ImageDraw, ImageFilter

WORK_PLACE = (52.0830, 0.4380)      # arbitrary point used as "work" in tests
HOME_PLACE = (52.0990, 0.4950)


def _to_dms(value: float) -> Tuple[float, float, float]:
    value = abs(value)
    d = int(value)
    m = int((value - d) * 60)
    s = round((value - d - m / 60) * 3600, 2)
    return float(d), float(m), s


def make_photo(path: str, taken: Optional[datetime], seed: int = 0, make: str = "Apple",
               model: str = "iPhone 14", gps: Optional[Tuple[float, float]] = None,
               blur: bool = False, size=(640, 480)) -> None:
    rnd = random.Random(seed)
    im = Image.new("RGB", size, (rnd.randrange(40, 215), rnd.randrange(40, 215), rnd.randrange(40, 215)))
    d = ImageDraw.Draw(im)
    for _ in range(40):
        x, y = rnd.randrange(size[0]), rnd.randrange(size[1])
        w, h = rnd.randrange(10, 160), rnd.randrange(10, 160)
        d.rectangle([x, y, x + w, y + h], fill=(rnd.randrange(256), rnd.randrange(256), rnd.randrange(256)))
    if blur:
        im = im.filter(ImageFilter.GaussianBlur(9))
    ext = os.path.splitext(path)[1].lower()
    if ext == ".png":
        im.save(path)
        return
    exif = Image.Exif()
    if make:
        exif[0x010F] = make
        exif[0x0110] = model
    if taken:
        exif.get_ifd(0x8769)[0x9003] = taken.strftime("%Y:%m:%d %H:%M:%S")
    if gps:
        g = exif.get_ifd(0x8825)
        g[1] = "N" if gps[0] >= 0 else "S"
        g[2] = _to_dms(gps[0])
        g[3] = "E" if gps[1] >= 0 else "W"
        g[4] = _to_dms(gps[1])
    im.save(path, "JPEG", quality=85, exif=exif)


UNDATED_FILE_TIME = datetime(2026, 3, 11, 12, 0).timestamp()  # a Wednesday


def build_library(root: str) -> Dict[str, str]:
    """Create a library with known contents. Returns {label: path}."""
    os.makedirs(root, exist_ok=True)
    sub = os.path.join(root, "phone")
    os.makedirs(sub, exist_ok=True)
    out: Dict[str, str] = {}

    def add(label, name, taken, folder=root, **kw):
        p = os.path.join(folder, name)
        make_photo(p, taken, seed=len(out) + 1, **kw)
        if taken is None:
            # an undated photo falls back to its file time; pin it to a weekday so the
            # weekday filters give the same answer whatever day the tests run on
            os.utime(p, (UNDATED_FILE_TIME, UNDATED_FILE_TIME))
        out[label] = p

    # --- work time (Mon-Fri 08:00-17:00), 2026
    add("work_tue", "IMG_0001.jpg", datetime(2026, 3, 10, 10, 30), gps=WORK_PLACE)
    add("work_wed", "IMG_0002.jpg", datetime(2026, 3, 11, 14, 5), gps=WORK_PLACE)
    add("work_fri", "IMG_0003.jpg", datetime(2026, 3, 13, 8, 0), folder=sub)
    add("work_blurry", "IMG_0004.jpg", datetime(2026, 3, 12, 11, 0), blur=True)
    # --- personal
    add("evening", "IMG_0010.jpg", datetime(2026, 3, 10, 18, 45), gps=HOME_PLACE)
    add("early", "IMG_0011.jpg", datetime(2026, 3, 11, 7, 20))
    add("saturday", "IMG_0012.jpg", datetime(2026, 3, 14, 11, 0), gps=HOME_PLACE)
    add("sunday", "IMG_0013.jpg", datetime(2026, 3, 15, 15, 30), folder=sub)
    add("good_friday", "IMG_0014.jpg", datetime(2026, 4, 3, 10, 0))            # bank holiday
    add("holiday_week", "IMG_0015.jpg", datetime(2026, 8, 5, 10, 0))           # a Wednesday off
    add("wife_weekday", "IMG_0016.jpg", datetime(2026, 3, 10, 11, 0), make="samsung", model="SM-G991B")
    # --- awkward ones
    add("no_exif", "holiday scan.jpg", None, make="")
    add("screenshot", "Screenshot_20260310-101500.png", None)
    add("whatsapp", "IMG-20260310-WA0003.jpg", None, make="")
    # --- duplicates & a burst
    import shutil
    dup = os.path.join(sub, "IMG_0012 - Copy.jpg")
    shutil.copy2(out["saturday"], dup)
    out["saturday_copy"] = dup
    burst_a = os.path.join(root, "IMG_0020.jpg")
    make_photo(burst_a, datetime(2026, 5, 2, 12, 0, 0), seed=99)
    out["burst_a"] = burst_a
    # same picture re-saved slightly smaller = visually identical, different bytes
    burst_b = os.path.join(root, "IMG_0021.jpg")
    with Image.open(burst_a) as im:
        ex = Image.Exif()
        ex[0x010F] = "Apple"
        ex[0x0110] = "iPhone 14"
        ex.get_ifd(0x8769)[0x9003] = "2026:05:02 12:00:02"
        im.resize((600, 450)).save(burst_b, "JPEG", quality=70, exif=ex)
    out["burst_b"] = burst_b
    return out
