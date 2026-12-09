from datetime import datetime, timedelta

import pytest
from PIL import Image

from hearth.apps.photos import montage as M
from hearth.apps.photos.filters import FilterSpec, apply
from hearth.apps.photos.meta import PhotoMeta


def meta(name, when, w=4032, h=3024, flag=0, sharp=50.0, dhash=None, kind="image", origin="camera"):
    return PhotoMeta(f"/lib/{name}", size=1000, taken=when, date_source="exif", width=w, height=h,
                     flag=flag, sharp=sharp, dhash=dhash, kind=kind, origin=origin)


def hexhash(i):
    return f"{(i * 0x9E3779B97F4A7C15) & 0xFFFFFFFFFFFFFFFF:016x}"     # well-spread, all different


@pytest.mark.parametrize("name,base", [
    ("PXL_20260101_110652763.MP~2.jpg", "pxl_20260101_110652763.mp"),
    ("PXL_20260101_110652763.MP.jpg", "pxl_20260101_110652763.mp"),
    ("IMG_0012 - Copy.jpg", "img_0012"), ("IMG_0012 (2).jpg", "img_0012"),
    ("IMG_0012 - Copy (2).jpg", "img_0012"),
    ("PXL_20260213_181832892_exported_658_1771227054913.jpg", "pxl_20260213_181832892"),
    ("holiday.jpeg", "holiday"),
])
def test_base_name(name, base):
    assert M.base_name(name) == base


def test_collapse_copies_keeps_the_best():
    t = datetime(2026, 5, 1, 12)
    orig = meta("PXL_1.jpg", t, sharp=40)
    edit = meta("PXL_1~2.jpg", t, w=2000, h=1500, sharp=90)
    other = meta("PXL_2.jpg", t, dhash=hexhash(1))
    resave = meta("IMG-WA0001.jpg", t, w=1600, h=1200, dhash=hexhash(1))   # same picture
    kept = M.collapse_copies([orig, edit, other, resave])
    assert [m.name for m in kept] == ["PXL_1.jpg", "PXL_2.jpg"]           # bigger wins
    edit.flag = 1
    assert [m.name for m in M.collapse_copies([orig, edit])] == ["PXL_1~2.jpg"]   # Keep wins


def test_choose_spreads_days_skips_lookalikes_and_prefers_keep():
    pool = []
    start = datetime(2026, 7, 1, 10)
    for d in range(10):
        for k in range(5):                                  # 5 photos a day, 10 days
            pool.append(meta(f"d{d}_{k}.jpg", start + timedelta(days=d, minutes=k),
                             dhash=hexhash(d * 10 + k), sharp=10 + k))
    busy = [meta(f"busy_{k}.jpg", start + timedelta(days=3, hours=2, seconds=k), dhash="ffff0000ffff0000",
                 sharp=100) for k in range(30)]              # a burst of identical shots
    favourite = meta("fav.jpg", start + timedelta(days=9, hours=5), flag=1, sharp=1, dhash=hexhash(999))
    rejected = meta("bad.jpg", start + timedelta(days=4), flag=-1, sharp=500, dhash=hexhash(998))
    video = meta("clip.mp4", start + timedelta(days=5), kind="video")
    chosen = M.choose(pool + busy + [favourite, rejected, video], 8, seed=1)
    names = [m.name for m in chosen]
    assert len(chosen) == 8 and "fav.jpg" in names
    assert "bad.jpg" not in names and "clip.mp4" not in names
    assert sum(n.startswith("busy_") for n in names) <= 1
    assert len({m.taken.date() for m in chosen}) == 8        # 8 different days
    assert [m.taken for m in chosen] == sorted(m.taken for m in chosen)
    assert M.choose(pool, 8, seed=1) == M.choose(pool, 8, seed=1)
    assert M.choose(pool, 8, seed=1) != M.choose(pool, 8, seed=2)
    assert len(M.choose(pool[:3], 12)) == 3                  # fewer available: use what there is
    assert M.choose([], 5) == []


def _check_cells(cells, width, height):
    for c in cells:
        assert c.x >= 0 and c.y >= 0 and c.x + c.w <= width + 1 and c.y + c.h <= height + 1
    for i, a in enumerate(cells):
        for b in cells[i + 1:]:
            overlap_w = min(a.x + a.w, b.x + b.w) - max(a.x, b.x)
            overlap_h = min(a.y + a.h, b.y + b.h) - max(a.y, b.y)
            assert overlap_w <= 1 or overlap_h <= 1


@pytest.mark.parametrize("style", ["justified", "grid"])
@pytest.mark.parametrize("n", [1, 2, 3, 5, 8, 12, 20, 30, 31, 60, 150, 400])
def test_layout_fills_page_without_overlap(style, n):
    shapes = [(4032, 3024), (3024, 4032), (4000, 2250), (3000, 3000)]
    ms = [meta(f"p{i}.jpg", datetime(2026, 1, 1) + timedelta(hours=i), *shapes[i % 4]) for i in range(n)]
    W, H = 3390, 2362
    cells = M.layout(ms, W, H, 24 if n <= 100 else 6, style)      # mosaics use fine gaps
    assert len(cells) == n
    _check_cells(cells, W, H)
    covered = sum(c.w * c.h for c in cells) / (W * H)
    if style == "justified" and n >= 3:
        assert covered > 0.8                                  # page well used
        for m, c in zip(ms, cells):                           # photos barely trimmed
            ratio = (c.w / c.h) / (m.width / m.height)
            assert 1 / 1.31 <= ratio <= 1.31


def test_layout_single_portrait_on_landscape_page_is_not_butchered():
    ms = [meta("tall.jpg", datetime(2026, 1, 1), 3024, 4032)]
    (c,) = M.layout(ms, 3390, 2362, 24, "justified")
    assert c.h == 2362 or c.h > 2000
    assert 0.7 < (c.w / c.h) / (3024 / 4032) < 1.32           # kept roughly its shape


def test_render_high_resolution(tmp_path):
    paths = []
    for i, (w, h) in enumerate([(800, 600), (600, 800), (1200, 600), (700, 700)]):
        p = tmp_path / f"p{i}.jpg"
        Image.new("RGB", (w, h), (40 * i, 100, 200 - 40 * i)).save(p)
        paths.append(PhotoMeta(str(p), size=1, taken=datetime(2026, 1, i + 1), width=w, height=h))
    spec = M.MontageSpec(page="A4 landscape", title="January 2027")
    page = M.render(paths, spec)
    assert page.size == (3508, 2480)                          # A4 at 300 dpi
    out = tmp_path / "out.jpg"
    M.save(page, str(out))
    with Image.open(out) as im:
        assert im.size == (3508, 2480) and round(im.info["dpi"][0]) == 300
    small = M.render(paths, M.MontageSpec(page="A4 portrait", scale=0.25, style="grid"))
    assert small.size == (620, 877)
    assert small.getpixel((5, 5)) == (255, 255, 255)          # white border


def test_plan_calendar():
    pool = [meta(f"m{m}_{d}.jpg", datetime(2026, m, d, 12)) for m in range(1, 13) for d in (3, 17)]
    pool.append(meta("old.jpg", datetime(2025, 6, 1)))
    plans = M.plan(pool, "calendar", 2026)
    assert len(plans) == 13 and plans[0].label == "2026-00 Cover" and len(plans[0].pool) == 24
    assert plans[1].title == "January 2026" and len(plans[1].pool) == 2
    assert plans[12].label == "2026-12 December"
    assert len(M.plan(pool, "months", 2026)) == 12
    assert len(M.plan(pool, "year", 2025)) == 1 and len(M.plan(pool, "year", 2025)[0].pool) == 1
    assert len(M.plan(pool, "shown", 2026)[0].pool) == 25


def test_new_filters():
    t = datetime(2026, 1, 1)
    land = meta("l.jpg", t, 4000, 3000, sharp=10)
    port = meta("p.jpg", t, 3000, 4000, sharp=90)
    sq = meta("s.jpg", t, 2000, 2000)
    tiny = meta("t.jpg", t, 800, 600)
    allm = [land, port, sq, tiny]
    assert apply(allm, FilterSpec(shape="landscape")) == [land, tiny]
    assert apply(allm, FilterSpec(shape="portrait")) == [port]
    assert apply(allm, FilterSpec(shape="square")) == [sq]
    assert apply(allm, FilterSpec(min_pixels=5_000_000)) == [land, port]
    assert apply(allm, FilterSpec(min_sharp=20)) == [port, sq, tiny]


def test_big_mosaic_is_fast_and_full():
    import random
    import time
    rnd = random.Random(3)
    shapes = [(4032, 3024), (2268, 4032), (4000, 2250), (3000, 3000)]
    ms = []
    for i in range(500):
        w, h = shapes[rnd.randrange(4)]
        ms.append(meta(f"p{i}.jpg", datetime(2026, 1, 1) + timedelta(hours=i), w, h,
                       dhash=hexhash(i)))
    t = time.perf_counter()
    cells = M.layout(ms, 3390, 2362, 6)
    assert time.perf_counter() - t < 0.5
    assert sum(c.w * c.h for c in cells) / (3390 * 2362) > 0.88
    t = time.perf_counter()
    chosen = M.choose(ms, 300, seed=1)
    assert len(chosen) == 300 and time.perf_counter() - t < 3


def test_moments_bursts_count_as_one_whatever_they_look_like():
    from hearth.apps.photos.dupes import similar_groups
    t = datetime(2026, 8, 2, 14, 0, 0)
    burst = [meta(f"b{i}.jpg", t + timedelta(milliseconds=400 * i), dhash=hexhash(100 + i), sharp=10 + i)
             for i in range(3)]                                    # 3 in about a second, all different
    later = meta("later.jpg", t + timedelta(seconds=10), dhash=hexhash(200))      # different shot
    retake = meta("retake.jpg", t + timedelta(seconds=70),
                  dhash=f"{int(hexhash(200), 16) ^ 0x3FFF:016x}")            # 14 bits off: same scene
    far = meta("far.jpg", t + timedelta(minutes=30), dhash=hexhash(300))
    groups = similar_groups(burst + [later, retake, far])
    as_names = sorted(sorted(m.name for m in g) for g in groups)
    assert as_names == [["b0.jpg", "b1.jpg", "b2.jpg"], ["later.jpg", "retake.jpg"]]
    kept = sorted(m.name for m in M.collapse_lookalikes(burst + [later, retake, far]))
    assert len(kept) == 3 and "far.jpg" in kept and sum(n.startswith("b") for n in kept) == 1
    chosen = M.choose(burst + [later, retake, far], 10)
    assert sum(m.name.startswith("b") for m in chosen) == 1        # never two from one burst
    assert len(chosen) == 3


@pytest.mark.parametrize("n", [3, 5, 9, 12, 20, 60, 150])
def test_collage_mixes_sizes_and_keeps_shapes(n):
    import random
    rnd = random.Random(n)
    shapes = [(4032, 3024), (2268, 4032), (4000, 2250), (3000, 3000)]
    ms = [meta(f"c{i}.jpg", datetime(2026, 1, 1) + timedelta(hours=i), *shapes[rnd.randrange(4)])
          for i in range(n)]
    W, H = 3390, 2362
    cells = M.layout(ms, W, H, 12, "collage", seed=1)
    _check_cells(cells, W, H)
    trims = sorted(max((c.w / c.h) / (m.width / m.height), (m.width / m.height) / (c.w / c.h))
                   for m, c in zip(ms, cells))
    allowed = 1.16 if n > 6 else 1.26                               # a few photos may trim a bit more
    assert trims[len(trims) // 2] < allowed and trims[-1] < 1.35      # photos keep their shape
    areas = sorted(c.w * c.h for c in cells)
    if n >= 9:
        assert areas[-1] / areas[len(areas) // 2] > 1.4             # some clearly bigger
    assert sum(areas) / (W * H) > 0.85
    assert M.layout(ms, W, H, 12, "collage", seed=1) == cells       # same until shuffled


def test_keep_marked_photos_come_out_bigger():
    ms = [meta(f"k{i}.jpg", datetime(2026, 1, 1) + timedelta(hours=i)) for i in range(12)]
    ms[5].flag = 1
    sizes = []
    for seed in range(8):
        cells = M.layout(ms, 3390, 2362, 12, "collage", seed=seed)
        areas = [c.w * c.h for c in cells]
        sizes.append(areas[5] / (sum(areas) / len(areas)))
    assert sum(sizes) / len(sizes) > 1.3


def test_all_years_calendar_uses_each_month_from_every_year_evenly():
    import random
    rnd = random.Random(3)
    pool = []
    for year in range(2014, 2026):
        busy = 40 if year == 2024 else 6            # one year with far more photos
        for i in range(busy):
            day = 1 + rnd.randrange(28)
            pool.append(meta(f"{year}_{i}.jpg", datetime(year, 1, day, 9 + i % 10, i % 60)))
            pool.append(meta(f"{year}_j{i}.jpg", datetime(year, 7, day, 9 + i % 10, i % 60)))
    plans = M.plan(pool, "calendar", 0)
    assert len(plans) == 13 and plans[0].title == "2014-2025"
    jan = plans[1]
    assert jan.title == "January" and jan.label == "All years 2014-2025-01 January"
    assert all(m.taken.month == 1 for m in jan.pool) and len({m.taken.year for m in jan.pool}) == 12
    chosen = M.choose(jan.pool, 12, avoid_similar=False)
    assert sorted(m.taken.year for m in chosen) == list(range(2014, 2026))   # one from each year
    chosen = M.choose(jan.pool, 24, avoid_similar=False)
    per_year = {y: sum(1 for m in chosen if m.taken.year == y) for y in range(2014, 2026)}
    assert max(per_year.values()) - min(per_year.values()) <= 1, per_year     # the busy year doesn't win
    assert M.plan(pool, "calendar", 2020)[1].title == "January 2020"        # a single year still works
