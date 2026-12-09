"""Photo mosaics: one photo rebuilt out of hundreds of small copies of the others.

The photo to recreate is cut into a grid of squares. Each of your other photos is boiled
down to the colours of its four quarters, and every square gets the photo whose quarters
match it best. A photo isn't used next to itself, and heavily used photos are held back
a little so the whole collection gets a look in. Optionally a little of the original is
blended over each square ("show the original through"), which makes the picture pop out
from further away.

Only Pillow is needed (no numpy): candidates are found through a coarse colour index, so
even 10,000 squares take a second or two.
"""
from __future__ import annotations

import random
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from typing import Callable, Dict, List, Optional, Sequence, Tuple

from PIL import Image, ImageOps

Features = Tuple[float, ...]       # 2x2 quarters x (Y, Cb, Cr) = 12 numbers
WEIGHTS = (2.0, 1.0, 1.0) * 4      # brightness matters most to the eye
BUCKET = 32                        # colour index: 8 steps per channel


def features(im: Image.Image) -> Features:
    """The colours of a photo's four quarters (from the middle square, as it's shown)."""
    im = im.convert("RGB")
    side = min(im.size)
    if im.size[0] != im.size[1]:
        im = ImageOps.fit(im, (side, side), Image.Resampling.BILINEAR, centering=(0.5, 0.42))
    small = im.resize((2, 2), Image.Resampling.BOX).convert("YCbCr")
    out: List[float] = []
    for y in range(2):
        for x in range(2):
            out.extend(small.getpixel((x, y)))
    return tuple(float(v) for v in out)


def grid_size(cols: int, area_w: float, area_h: float) -> Tuple[int, int]:
    cols = max(1, int(cols))
    return cols, max(1, int(round(cols * area_h / max(1.0, area_w))))


def cell_features(target: Image.Image, cols: int, rows: int) -> List[Features]:
    """The 2x2 colours of every square of the photo being recreated, row by row."""
    small = target.convert("RGB").resize((cols * 2, rows * 2), Image.Resampling.BOX).convert("YCbCr")
    px = small.load()
    out: List[Features] = []
    for r in range(rows):
        for c in range(cols):
            f: List[float] = []
            for dy in range(2):
                for dx in range(2):
                    f.extend(px[c * 2 + dx, r * 2 + dy])
            out.append(tuple(float(v) for v in f))
    return out


def _key(f: Features) -> Tuple[int, int, int]:
    y = (f[0] + f[3] + f[6] + f[9]) / 4
    cb = (f[1] + f[4] + f[7] + f[10]) / 4
    cr = (f[2] + f[5] + f[8] + f[11]) / 4
    return int(y) // BUCKET, int(cb) // BUCKET, int(cr) // BUCKET


def assign(cells: Sequence[Features], tiles: Dict[str, Features], cols: int, seed: int = 0,
           spread: int = 2, candidates: int = 40, variety: float = 1.0) -> List[str]:
    """Pick a photo for every square. Returns photo paths, row by row.

    `spread`: the same photo is never used within this many squares of itself (when
    there are enough photos). `variety`: how hard heavily-used photos are held back.
    """
    if not tiles or not cells:
        return []
    paths = list(tiles)
    feats = [tiles[p] for p in paths]
    index: Dict[Tuple[int, int, int], List[int]] = defaultdict(list)
    for i, f in enumerate(feats):
        index[_key(f)].append(i)
    keys = list(index)
    n = len(cells)
    rows = (n + cols - 1) // cols
    expected = max(1.0, n / len(paths))
    # with few photos, keep repeats apart less strictly (there's no other way)
    spread = max(0, min(spread, int(((len(paths) - 1) ** 0.5 - 1) / 2)))
    penalty = 260.0 * variety / expected          # per use, in squared colour units
    uses = [0] * len(paths)
    grid: List[int] = [-1] * n
    order = list(range(n))
    random.Random(seed).shuffle(order)
    w = WEIGHTS

    for cell in order:
        f = cells[cell]
        ky, kb, kr = _key(f)
        found: List[int] = []
        radius = 0
        while len(found) < candidates and radius <= 8:
            found = []
            for k in keys:
                if abs(k[0] - ky) <= radius and abs(k[1] - kb) <= radius and abs(k[2] - kr) <= radius:
                    found.extend(index[k])
            radius += 1
        r0, c0 = divmod(cell, cols)
        near = set()
        for rr in range(max(0, r0 - spread), min(rows, r0 + spread + 1)):
            base = rr * cols
            for cc in range(max(0, c0 - spread), min(cols, c0 + spread + 1)):
                j = base + cc
                if j < n and grid[j] >= 0:
                    near.add(grid[j])
        best, best_cost = -1, 0.0
        for i in found:
            if i in near:
                continue
            g = feats[i]
            d = 0.0
            for k in range(12):
                diff = f[k] - g[k]
                d += w[k] * diff * diff
            d += penalty * uses[i]
            if best < 0 or d < best_cost:
                best, best_cost = i, d
        if best < 0:                                 # everything close by is a neighbour
            pool = [i for i in range(len(paths)) if i not in near] or list(range(len(paths)))
            best = min(pool, key=lambda i: sum(w[k] * (f[k] - feats[i][k]) ** 2 for k in range(12))
                       + penalty * uses[i])
        grid[cell] = best
        uses[best] += 1
    return [paths[i] for i in grid]


@dataclass
class Mosaic:
    """A photo mosaic for one page: the photo recreated, and the photos used as tiles."""
    target: str                                       # path of the photo recreated
    cols: int = 60                                    # squares across
    tint: float = 0.25                                # how much of the original shows through
    tiles: Dict[str, Features] = field(default_factory=dict)
    _target_small: Optional[Image.Image] = None
    _memo: dict = field(default_factory=dict)

    def target_image(self, loader: Callable[[Tuple[int, int], str], Image.Image],
                     size: Tuple[int, int]) -> Image.Image:
        im = loader(size, self.target)
        return ImageOps.fit(im.convert("RGB"), size, Image.Resampling.LANCZOS)

    def plan(self, cols: int, rows: int, seed: int, loader) -> List[str]:
        """Which photo goes in each square (worked out once per grid size and shuffle)."""
        key = (cols, rows, seed, len(self.tiles), hash(frozenset(self.tiles)))
        if key not in self._memo:
            if self._target_small is None:
                self._target_small = loader((400, 400), self.target).convert("RGB")
            shaped = ImageOps.fit(self._target_small, (cols * 8, rows * 8), Image.Resampling.BOX)
            self._memo = {key: assign(cell_features(shaped, cols, rows), self.tiles, cols, seed)}
        return self._memo[key]


def draw(page: Image.Image, box: Tuple[int, int, int, int], mosaic: Mosaic, metas: Dict[str, object],
         grid_cols: int, grid_rows: int, gap: int, seed: int,
         loader: Callable[[Tuple[int, int], str], Image.Image],
         target_loader: Callable[[Tuple[int, int], str], Image.Image],
         workers: int = 6, progress=None, placed: Optional[list] = None) -> None:
    """Draw the mosaic into `box` (x, y, w, h) of the page."""
    x0, y0, w, h = box
    plan = mosaic.plan(grid_cols, grid_rows, seed, target_loader)
    if not plan:
        return
    xs = [x0 + round(c * w / grid_cols) for c in range(grid_cols + 1)]
    ys = [y0 + round(r * h / grid_rows) for r in range(grid_rows + 1)]
    cell = (max(1, (xs[1] - xs[0]) + 1), max(1, (ys[1] - ys[0]) + 1))
    under = mosaic.target_image(target_loader, (w, h)) if mosaic.tint > 0 else None

    unique = list(dict.fromkeys(plan))
    squares: Dict[str, Optional[Image.Image]] = {}

    def load(path: str) -> Tuple[str, Optional[Image.Image]]:
        try:
            im = loader(cell, path)
            return path, ImageOps.fit(im.convert("RGB"), cell, Image.Resampling.LANCZOS,
                                      centering=(0.5, 0.42))
        except Exception:
            return path, None

    with ThreadPoolExecutor(max_workers=max(1, workers)) as pool:
        for k, (path, im) in enumerate(pool.map(load, unique), 1):
            squares[path] = im
            if progress:
                progress(k, len(unique))

    for i, path in enumerate(plan):
        r, c = divmod(i, grid_cols)
        cx, cy = xs[c], ys[r]
        cw, ch = xs[c + 1] - cx - gap, ys[r + 1] - cy - gap
        if cw < 1 or ch < 1:
            continue
        im = squares.get(path)
        if im is None:
            tile = Image.new("RGB", (cw, ch), (128, 128, 128))
        else:
            tile = im if im.size == (cw, ch) else im.resize((cw, ch), Image.Resampling.BILINEAR)
        if under is not None:
            tile = Image.blend(tile, under.crop((cx - x0, cy - y0, cx - x0 + cw, cy - y0 + ch)),
                               mosaic.tint)
        page.paste(tile, (cx, cy))
        if placed is not None and path in metas:
            placed.append((metas[path], (cx, cy, cw, ch)))
