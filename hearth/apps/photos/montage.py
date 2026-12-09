"""Photo montages for printing (e.g. a calendar: a cover plus one page per month).

No GUI here. Three steps:
  choose()  - pick the best handful of photos: spread across different days, no
              copies, no look-alike shots, photos marked Keep first.
  layout()  - arrange them to fill the page, either in justified rows (whole photos,
              very little cropping) or an even grid.
  render()  - draw the page at print resolution (300 dpi).
"""
from __future__ import annotations

import calendar
import itertools
import math
import os
import random
import re
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from typing import Callable, Dict, List, Optional, Sequence, Tuple

from PIL import Image, ImageDraw, ImageFont, ImageOps

from .dupes import hamming
from .meta import PhotoMeta

DPI = 300
MM = DPI / 25.4                                     # pixels per millimetre at 300 dpi

PAGES: Dict[str, Tuple[float, float]] = {           # name -> (width mm, height mm)
    "A4 landscape": (297, 210),
    "A4 portrait": (210, 297),
    "A3 landscape": (420, 297),
    "A3 portrait": (297, 420),
    "Square 30 cm": (300, 300),
}
BACKGROUNDS = {"White": (255, 255, 255), "Black": (0, 0, 0), "Cream": (246, 240, 228),
               "Charcoal": (40, 42, 46)}
LOOKALIKE = 10                                      # dhash bits: below this, "the same shot"


def page_pixels(name: str) -> Tuple[int, int]:
    w, h = PAGES[name]
    return int(round(w * MM)), int(round(h * MM))


# ------------------------------------------------------------------ copies

_COPY_SUFFIX = re.compile(r"(~\d+|\s*\(\d+\)|\s*-\s*copy(\s*\(\d+\))?|\s+copy|[-_]edited|"
                          r"_exported_\d+(_\d+)?)$", re.I)


def base_name(name: str) -> str:
    """'PXL_2026..._123.MP~2.jpg', 'IMG_1 (1).jpg', 'IMG_1 - Copy.jpg' -> the original's name."""
    stem = os.path.splitext(name)[0].lower()
    while True:
        shorter = _COPY_SUFFIX.sub("", stem)
        if shorter == stem:
            return stem
        stem = shorter


def quality(m: PhotoMeta) -> tuple:
    """Sort key: the copy most worth keeping sorts first."""
    edited = base_name(m.name) != os.path.splitext(m.name)[0].lower()
    return (-(m.flag == 1), -(m.width * m.height), -(m.sharp or 0.0), edited, m.path)


def collapse_copies(metas: Sequence[PhotoMeta]) -> List[PhotoMeta]:
    """One photo from each set of copies (same original name, or identical-looking)."""
    groups: Dict[str, List[PhotoMeta]] = defaultdict(list)
    for m in metas:
        groups[base_name(m.name)].append(m)
    keep = [sorted(g, key=quality)[0] for g in groups.values()]
    # identical pictures under unrelated names (e.g. a WhatsApp re-save)
    out: List[PhotoMeta] = []
    seen: List[str] = []
    for m in sorted(keep, key=quality):
        if m.dhash and m.kind == "image" and any(hamming(m.dhash, h) <= 2 for h in seen):
            continue
        if m.dhash and m.kind == "image":
            seen.append(m.dhash)
        out.append(m)
    keep_paths = {m.path for m in out}
    return [m for m in metas if m.path in keep_paths]


def collapse_lookalikes(metas: Sequence[PhotoMeta], max_gap_seconds: int = 180) -> List[PhotoMeta]:
    """One photo from each burst of similar shots taken moments apart (the best one)."""
    from .dupes import similar_groups
    groups = similar_groups(metas, max_distance=LOOKALIKE, window=40, max_gap_seconds=max_gap_seconds)
    drop = set()
    for g in groups:
        best = sorted(g, key=quality)[0]
        drop.update(m.path for m in g if m is not best)
    return [m for m in metas if m.path not in drop]


# ------------------------------------------------------------------ choosing

def choose(pool: Sequence[PhotoMeta], count: int, seed: int = 0, prefer_keep: bool = True,
           avoid_similar: bool = True) -> List[PhotoMeta]:
    """Pick up to `count` photos worth printing, spread across as many days as possible.

    Never picks videos, rejected photos, or two copies of the same photo; with
    avoid_similar, never two look-alike shots. Photos marked Keep go in first.
    The seed changes which photos win when it's a close call ("Shuffle").
    """
    rnd = random.Random(seed)
    photos = [m for m in pool if m.kind == "image" and m.flag != -1 and m.taken is not None]
    photos = collapse_copies(photos)
    if not photos or count <= 0:
        return []
    sharp = sorted(m.sharp for m in photos if m.sharp is not None)

    def sharp_rank(m: PhotoMeta) -> float:
        if m.sharp is None or not sharp:
            return 0.5
        lo, hi = 0, len(sharp)
        while lo < hi:
            mid = (lo + hi) // 2
            if sharp[mid] < m.sharp:
                lo = mid + 1
            else:
                hi = mid
        return lo / max(1, len(sharp) - 1)

    jitter = {m.path: rnd.random() for m in photos}

    def score(m: PhotoMeta) -> float:
        s = 1.2 * sharp_rank(m) + 0.9 * jitter[m.path]
        if m.width * m.height >= 2_000_000:
            s += 0.6                                  # big enough to print well
        if m.origin in ("screenshot", "whatsapp"):
            s -= 1.5
        if prefer_keep and m.flag == 1:
            s += 10.0
        return s

    by_day: Dict[object, List[PhotoMeta]] = defaultdict(list)
    for m in photos:
        by_day[m.taken.date()].append(m)
    for day in by_day:
        by_day[day].sort(key=score, reverse=True)
    days = sorted(by_day)

    chosen: List[PhotoMeta] = []
    chosen_hashes: List[int] = []
    as_int = {m.path: int(m.dhash, 16) for m in photos if m.dhash}

    def clash(m: PhotoMeta) -> bool:
        h = as_int.get(m.path)
        if not avoid_similar or h is None:
            return False
        return any(bin(h ^ c).count("1") <= LOOKALIKE for c in chosen_hashes)

    def add(m: PhotoMeta) -> None:
        chosen.append(m)
        if m.path in as_int:
            chosen_hashes.append(as_int[m.path])

    def take_from(day) -> bool:
        lst = by_day[day]
        while lst:
            m = lst.pop(0)
            if not clash(m):
                add(m)
                return True
        return False

    if prefer_keep:                                   # favourites first, still spread out
        keeps = sorted((m for m in photos if m.flag == 1), key=score, reverse=True)
        for m in keeps:
            if len(chosen) >= count:
                break
            if not clash(m):
                add(m)
                by_day[m.taken.date()].remove(m)

    # first pass: days spread evenly across the period, so one busy day doesn't win
    remaining = count - len(chosen)
    used = {m.taken.date() for m in chosen}
    free_days = [d for d in days if d not in used]
    if remaining > 0 and free_days:
        if len(free_days) > remaining:
            step = len(free_days) / remaining
            offset = rnd.random() * step
            first = [free_days[min(len(free_days) - 1, int(offset + i * step))] for i in range(remaining)]
        else:
            first = list(free_days)
        for day in first:
            if len(chosen) >= count:
                break
            take_from(day)
    # further passes: everything else, best first, still one per day per round
    while len(chosen) < count:
        progressed = False
        for day in days:
            if len(chosen) >= count:
                break
            if by_day[day] and take_from(day):
                progressed = True
        if not progressed:
            break
    return sorted(chosen, key=lambda m: (m.taken, m.path))


# ------------------------------------------------------------------ layout

@dataclass
class Cell:
    x: int
    y: int
    w: int
    h: int


def _aspect(m: PhotoMeta) -> float:
    if m.width and m.height:
        return max(0.25, min(4.0, m.width / m.height))
    return 1.5


def _partitions(aspects: Sequence[float], rows: int) -> List[List[int]]:
    """Split a sequence into `rows` runs whose aspect sums are as even as possible."""
    n = len(aspects)
    target = sum(aspects) / rows
    inf = float("inf")
    prefix = [0.0]
    for a in aspects:
        prefix.append(prefix[-1] + a)
    # cost[r][i]: best cost for the first i items in r rows
    cost = [[inf] * (n + 1) for _ in range(rows + 1)]
    back = [[0] * (n + 1) for _ in range(rows + 1)]
    cost[0][0] = 0.0
    for r in range(1, rows + 1):
        for i in range(r, n + 1):
            for j in range(r - 1, i):
                c = cost[r - 1][j] + (prefix[i] - prefix[j] - target) ** 2
                if c < cost[r][i]:
                    cost[r][i] = c
                    back[r][i] = j
    out: List[List[int]] = []
    i = n
    for r in range(rows, 0, -1):
        j = back[r][i]
        out.append(list(range(j, i)))
        i = j
    return out[::-1]


def layout(metas: Sequence[PhotoMeta], width: int, height: int, gap: int,
           style: str = "justified") -> List[Cell]:
    """Cells (one per photo, same order) filling a width x height area.

    "justified": rows of whole photos at their own shapes, scaled so the page is
    filled; any small mismatch is taken up by trimming the photos very slightly.
    "grid": equal cells in rows and columns.
    """
    n = len(metas)
    if n == 0:
        return []
    aspects = [_aspect(m) for m in metas]
    if style == "grid":
        return _grid(n, aspects, width, height, gap)

    # Photos go in date order; with only a few, other orders are tried too when they
    # fill the page noticeably better.
    orders = [list(range(n))]
    if n <= 6:
        orders += [list(o) for o in itertools.permutations(range(n)) if list(o) != orders[0]]
    best = None
    if n > 30:                                        # big mosaics: fast row-filling instead
        parts, heights = _greedy_rows(aspects, width, height, gap)
        best = (0.0, parts, heights)
        orders = []
    for k, order in enumerate(orders):
        a = [aspects[i] for i in order]
        for rows in range(1, min(n, 10) + 1):
            parts = _partitions(a, rows)
            heights = [(width - gap * (len(p) - 1)) / sum(a[i] for i in p) for p in parts]
            total = sum(heights) + gap * (rows - 1)
            fit = abs(math.log(total / height)) + (0.0 if k == 0 else 0.03)
            if best is None or fit < best[0] - 1e-9:
                best = (fit, [[order[i] for i in p] for p in parts], heights)
    _fit, parts, heights = best
    rows = len(parts)
    usable_h = height - gap * (rows - 1)
    f = usable_h / sum(heights)                       # >1: rows a bit short; <1: a bit tall
    # Trim photos by at most 30%; beyond that, keep their shape and leave space instead.
    limit = 1.30
    x_scale = 1.0
    if f > limit:
        f = limit
    elif f < 1 / limit:
        x_scale = f * limit                           # narrower rows, centred
        f = 1 / limit
    cells: List[Optional[Cell]] = [None] * n
    row_heights = [h * f * x_scale for h in heights]
    used_h = sum(row_heights) + gap * (rows - 1)
    y = (height - used_h) / 2
    for p, rh in zip(parts, row_heights):
        row_w = (width - gap * (len(p) - 1)) * x_scale
        x = (width - row_w - gap * (len(p) - 1)) / 2 if x_scale < 1 else 0.0
        s = sum(aspects[i] for i in p)
        for i in p:
            w = row_w * aspects[i] / s
            cells[i] = Cell(int(round(x)), int(round(y)), max(1, int(round(w))), max(1, int(round(rh))))
            x += w + gap
        y += rh + gap
    # rounding: make each full-width row end exactly at the edge
    _snap_rows(cells, parts, width, x_scale)
    return cells


def _rows_for(aspects: Sequence[float], width: int, gap: int, target: float) -> List[List[int]]:
    """Fill rows left to right until each is about `target` pixels tall at full width."""
    parts: List[List[int]] = []
    row: List[int] = []
    s = 0.0
    for i, a in enumerate(aspects):
        row.append(i)
        s += a
        if s * target + gap * (len(row) - 1) >= width:
            # close the row here, or before this photo if that is nearer the target height
            without = s - a
            if len(row) > 1 and abs((width - gap * (len(row) - 2)) / without - target) < \
                    abs((width - gap * (len(row) - 1)) / s - target):
                row.pop()
                parts.append(row)
                row, s = [i], a
            else:
                parts.append(row)
                row, s = [], 0.0
    if row:
        if parts and s * target < 0.5 * width:        # a short last row joins the one before
            parts[-1].extend(row)
        else:
            parts.append(row)
    return parts


def _greedy_rows(aspects: Sequence[float], width: int, height: int, gap: int):
    """Pick the row height whose rows add up closest to the page height."""
    def total(parts):
        hs = [(width - gap * (len(p) - 1)) / sum(aspects[i] for i in p) for p in parts]
        return sum(hs) + gap * (len(parts) - 1), hs

    lo, hi = height / len(aspects), float(height)
    best = None
    for _ in range(40):
        mid = (lo + hi) / 2
        parts = _rows_for(aspects, width, gap, mid)
        t, hs = total(parts)
        fit = abs(math.log(t / height))
        if best is None or fit < best[0]:
            best = (fit, parts, hs)
        if t > height:
            hi = mid                                  # too tall overall: lower rows, more per row
        else:
            lo = mid
    return best[1], best[2]


def _snap_rows(cells: List[Cell], parts: List[List[int]], width: int, x_scale: float) -> None:
    if x_scale < 1:
        return
    for p in parts:
        last = cells[p[-1]]
        last.w = max(1, width - last.x)


def _grid(n: int, aspects: Sequence[float], width: int, height: int, gap: int) -> List[Cell]:
    target = sorted(aspects)[len(aspects) // 2]       # typical photo shape
    best = None
    for cols in range(1, n + 1):
        rows = math.ceil(n / cols)
        cw = (width - gap * (cols - 1)) / cols
        ch = (height - gap * (rows - 1)) / rows
        if cw < 2 or ch < 2:
            continue                                  # gaps alone would fill the page
        empty = rows * cols - n
        score = abs(math.log((cw / ch) / target)) + 0.35 * empty
        if best is None or score < best[0]:
            best = (score, cols, rows, cw, ch)
    if best is None:                                  # absurdly many photos: no gaps then
        return _grid(n, aspects, width, height, 0) if gap else [Cell(0, 0, 1, 1)] * n
    _s, cols, rows, cw, ch = best
    cells: List[Cell] = []
    for i in range(n):
        r, c = divmod(i, cols)
        in_row = cols if r < rows - 1 else n - cols * (rows - 1)
        offset = (cols - in_row) * (cw + gap) / 2           # centre a short last row
        x = offset + c * (cw + gap)
        y = r * (ch + gap)
        cells.append(Cell(int(round(x)), int(round(y)), max(1, int(round(cw))), max(1, int(round(ch)))))
    return cells


# ------------------------------------------------------------------ drawing

@dataclass
class MontageSpec:
    page: str = "A4 landscape"
    margin_mm: float = 5.0
    gap_mm: float = 2.0
    background: str = "White"
    style: str = "justified"
    title: str = ""                                   # e.g. "January 2026"; empty = none
    scale: float = 1.0                                 # <1 for quick previews


@dataclass
class Montage:
    title: str
    label: str                                         # file name, e.g. "2026-01 January"
    pool: List[PhotoMeta] = field(default_factory=list)
    chosen: List[PhotoMeta] = field(default_factory=list)
    seed: int = 0


def _font(size: int):
    for name in ("segoeui.ttf", "arial.ttf", "DejaVuSans.ttf", "Arial.ttf", "Helvetica.ttc"):
        for folder in ("", os.path.join(os.environ.get("WINDIR", "C:\\Windows"), "Fonts"),
                       "/usr/share/fonts/truetype/dejavu", "/Library/Fonts", "/System/Library/Fonts"):
            try:
                return ImageFont.truetype(os.path.join(folder, name) if folder else name, size)
            except OSError:
                continue
    try:
        return ImageFont.load_default(size)
    except TypeError:                                  # very old Pillow
        return ImageFont.load_default()


def full_loader(target: Tuple[int, int], path: str) -> Image.Image:
    """Open a photo just big enough for a cell (decoding a large JPEG at reduced size)."""
    im = Image.open(path)
    try:
        im.draft("RGB", (int(target[0] * 1.3), int(target[1] * 1.3)))
    except Exception:
        pass
    im = ImageOps.exif_transpose(im)
    return im.convert("RGB")


def render(chosen: Sequence[PhotoMeta], spec: MontageSpec,
           loader: Callable[[Tuple[int, int], str], Image.Image] = full_loader,
           progress: Optional[Callable[[int, int], None]] = None,
           workers: int = 6) -> Image.Image:
    pw, ph = page_pixels(spec.page)
    s = spec.scale
    W, H = max(1, int(pw * s)), max(1, int(ph * s))
    bg = BACKGROUNDS.get(spec.background, (255, 255, 255))
    page = Image.new("RGB", (W, H), bg)
    margin = int(spec.margin_mm * MM * s)
    gap = int(spec.gap_mm * MM * s)
    top = margin
    if spec.title:
        band = int(H * 0.085)
        font = _font(int(band * 0.62))
        draw = ImageDraw.Draw(page)
        dark = sum(bg) < 3 * 128
        draw.text((W / 2, margin + band / 2), spec.title, fill=(235, 235, 235) if dark else (40, 40, 40),
                  font=font, anchor="mm")
        top = margin + band
    area_w, area_h = W - 2 * margin, H - top - margin
    cells = layout(chosen, area_w, area_h, gap, spec.style)

    def load(i: int) -> Optional[Image.Image]:
        c = cells[i]
        try:
            im = loader((c.w, c.h), chosen[i].path)
            return ImageOps.fit(im, (c.w, c.h), Image.Resampling.LANCZOS, centering=(0.5, 0.42))
        except Exception:
            return None

    # Photos are opened several at a time (decoding JPEGs runs in parallel), placed in order.
    with ThreadPoolExecutor(max_workers=workers) as pool:
        for k, im in enumerate(pool.map(load, range(len(cells)))):
            c = cells[k]
            if im is not None:
                page.paste(im, (margin + c.x, top + c.y))
            else:
                ImageDraw.Draw(page).rectangle([margin + c.x, top + c.y, margin + c.x + c.w,
                                                top + c.y + c.h], fill=(128, 128, 128))
            if progress:
                progress(k + 1, len(cells))
    return page


def save(image: Image.Image, path: str) -> None:
    tmp = path + ".tmp.jpg"
    image.save(tmp, "JPEG", quality=95, subsampling=0, optimize=True, dpi=(DPI, DPI))
    os.replace(tmp, path)


# ------------------------------------------------------------------ planning a set

MODES = [
    ("calendar", "Calendar: a cover plus one page per month (13 images)"),
    ("months", "One montage per month (12 images)"),
    ("year", "One montage for the whole year"),
    ("shown", "One montage from the photos chosen in the browser"),
]


def plan(pool: Sequence[PhotoMeta], mode: str, year: int) -> List[Montage]:
    """The montages to make, each with the photos it may choose from."""
    dated = [m for m in pool if m.taken is not None and m.kind == "image"]
    if mode == "shown":
        return [Montage("", "Montage", list(dated))]
    in_year = [m for m in dated if m.taken.year == year]
    out: List[Montage] = []
    if mode in ("calendar", "year"):
        out.append(Montage(str(year), f"{year}-00 Cover" if mode == "calendar" else f"{year}",
                           in_year))
    if mode in ("calendar", "months"):
        for month in range(1, 13):
            name = calendar.month_name[month]
            out.append(Montage(f"{name} {year}", f"{year}-{month:02d} {name}",
                               [m for m in in_year if m.taken.month == month]))
    return out
