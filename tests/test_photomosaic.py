import random

from PIL import Image, ImageDraw

from hearth.apps.photos import montage as M, photomosaic as P
from hearth.apps.photos.meta import PhotoMeta


def _tiles(n=300, seed=1):
    rnd = random.Random(seed)
    imgs = {}
    for i in range(n):
        im = Image.new("RGB", (64, 48), tuple(rnd.randrange(256) for _ in range(3)))
        ImageDraw.Draw(im).rectangle([rnd.randrange(40), rnd.randrange(30), 64, 48],
                                     fill=tuple(rnd.randrange(256) for _ in range(3)))
        imgs[f"/t/{i}.jpg"] = im
    return imgs


def _target():
    im = Image.new("RGB", (600, 420))
    d = ImageDraw.Draw(im)
    for y in range(420):
        d.line([0, y, 600, y], fill=(60 + y // 4, 120 + y // 5, 230 - y // 3))
    d.ellipse([380, 60, 500, 180], fill=(250, 210, 60))
    d.rectangle([100, 200, 200, 330], fill=(180, 40, 40))
    return im


def test_grid_follows_the_page_shape():
    assert P.grid_size(60, 3390, 2362) == (60, 42)
    assert P.grid_size(10, 1000, 1000) == (10, 10)


def test_mosaic_looks_like_the_photo_and_spreads_repeats():
    imgs, target = _tiles(), _target()
    tiles = {p: P.features(im) for p, im in imgs.items()}
    cols, rows = 40, 28
    cells = P.cell_features(target.resize((cols * 8, rows * 8)), cols, rows)
    plan = P.assign(cells, tiles, cols, seed=0)
    assert len(plan) == cols * rows
    # each square is much closer in colour to the photo than a random choice would be
    def err(choice):
        return sum(sum((a - b) ** 2 for a, b in zip(cells[i], tiles[p])) for i, p in enumerate(choice))
    rnd = random.Random(0)
    assert err(plan) < 0.3 * err([rnd.choice(list(tiles)) for _ in plan])
    # never the same photo right next to itself
    for i, p in enumerate(plan):
        r, c = divmod(i, cols)
        for rr, cc in ((r, c + 1), (r + 1, c), (r + 1, c + 1), (r + 1, c - 1)):
            if 0 <= rr < rows and 0 <= cc < cols:
                assert plan[rr * cols + cc] != p
    assert P.assign(cells, tiles, cols, seed=0) == plan            # same until shuffled
    assert P.assign(cells, tiles, cols, seed=1) != plan


def test_mosaic_with_very_few_photos_still_fills_the_page():
    imgs = dict(list(_tiles(3).items()))
    tiles = {p: P.features(im) for p, im in imgs.items()}
    cells = P.cell_features(_target().resize((80, 56)), 10, 7)
    plan = P.assign(cells, tiles, 10)
    assert len(plan) == 70 and set(plan) <= set(tiles)


def test_render_draws_a_mosaic_page_and_reports_tiles():
    imgs, target = _tiles(120), _target()
    metas = [PhotoMeta(p, width=64, height=48) for p in imgs]
    mos = P.Mosaic("/target.jpg", cols=30, tint=0.2,
                   tiles={p: P.features(im) for p, im in imgs.items()})

    def loader(size, path):
        return target if path == "/target.jpg" else imgs[path]
    placed = []
    spec = M.MontageSpec(scale=0.2, gap_mm=0, mosaic=mos)
    page = M.render(metas, spec, loader=loader, workers=1, placed=placed)
    assert page.size == (int(3508 * 0.2), int(2480 * 0.2))
    cols, rows = P.grid_size(30, 3508 - 2 * 5 * M.MM, 2480 - 2 * 5 * M.MM)
    assert len(placed) == cols * rows
    # the same squares at full size, so the saved page matches the preview
    big = []
    M.render(metas, M.MontageSpec(scale=0.4, gap_mm=0, mosaic=mos), loader=loader, workers=1, placed=big)
    assert [m.path for m, _ in big] == [m.path for m, _ in placed]
