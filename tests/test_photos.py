import os
import struct
from datetime import date, datetime, time

import pytest

from hearth.apps.photos import dupes, filters, imaging, ops
from hearth.apps.photos.catalog import Catalog
from hearth.apps.photos.filters import FilterSpec, uk_bank_holidays, work_hours_spec
from hearth.apps.photos.meta import (PhotoMeta, date_from_filename, iter_media, read_meta,
                                        video_creation_time)
from hearth.apps.photos.sample import HOME_PLACE, WORK_PLACE, build_library


@pytest.fixture(scope="module")
def lib(tmp_path_factory):
    root = str(tmp_path_factory.mktemp("lib"))
    labels = build_library(root)
    metas = {label: read_meta(p) for label, p in labels.items()}
    return root, labels, metas


def names(metas, result):
    by_path = {m.path: label for label, m in metas.items()}
    return sorted(by_path[m.path] for m in result)


# ---------------------------------------------------------------- metadata

def test_scan_finds_everything(lib):
    root, labels, _ = lib
    found = {p for p, _, _ in iter_media(root)}
    assert found == set(labels.values())
    assert {p for p, _, _ in iter_media(root, recursive=False)} < found


def test_exif_date_camera_and_gps(lib):
    _, _, metas = lib
    m = metas["work_tue"]
    assert m.taken == datetime(2026, 3, 10, 10, 30)
    assert m.date_source == "exif" and m.trusted
    assert m.camera == "Apple iPhone 14"
    assert m.origin == "camera"
    assert m.lat == pytest.approx(WORK_PLACE[0], abs=1e-3)
    assert m.lon == pytest.approx(WORK_PLACE[1], abs=1e-3)
    assert (m.width, m.height) == (640, 480)


def test_awkward_files(lib):
    _, _, metas = lib
    assert metas["no_exif"].date_source == "file" and not metas["no_exif"].trusted
    s = metas["screenshot"]
    assert s.origin == "screenshot" and s.date_source == "filename"
    assert s.taken == datetime(2026, 3, 10, 10, 15, 0)
    w = metas["whatsapp"]
    assert w.origin == "whatsapp" and w.taken.date() == date(2026, 3, 10)
    assert not w.time_known and not w.trusted


@pytest.mark.parametrize("name,expected,known", [
    ("IMG_20260314_101523.jpg", datetime(2026, 3, 14, 10, 15, 23), True),
    ("20260314_101523.mp4", datetime(2026, 3, 14, 10, 15, 23), True),
    ("Screenshot 2026-03-14 at 10.15.23.png", datetime(2026, 3, 14, 10, 15, 23), True),
    ("2026-03-14 10.15.23.jpg", datetime(2026, 3, 14, 10, 15, 23), True),
    ("IMG-20260314-WA0001.jpg", datetime(2026, 3, 14, 12, 0), False),
    ("IMG_0001.jpg", None, False),
    ("DSC01234.jpg", None, False),
    ("photo 1234567890123.jpg", None, False),
])
def test_filename_dates(name, expected, known):
    dt, time_known = date_from_filename(name)
    assert dt == expected
    assert time_known == known


def test_pixel_filenames_are_utc():
    from datetime import timezone
    dt, known = date_from_filename("PXL_20260511_123038874.MP.jpg")
    expected = datetime(2026, 5, 11, 12, 30, 38, tzinfo=timezone.utc).astimezone().replace(tzinfo=None)
    assert known and dt == expected
    assert date_from_filename("PXL_20260511_123038874~2.jpg")[0] == expected


def test_video_creation_time(tmp_path):
    unix = int(datetime(2026, 6, 1, 9, 30).timestamp())
    mvhd_payload = bytes([0, 0, 0, 0]) + struct.pack(">II", unix + 2082844800, 0) + b"\0" * 88
    mvhd = struct.pack(">I4s", 8 + len(mvhd_payload), b"mvhd") + mvhd_payload
    moov = struct.pack(">I4s", 8 + len(mvhd), b"moov") + mvhd
    ftyp = struct.pack(">I4s", 16, b"ftyp") + b"isom\0\0\0\0"
    mdat = struct.pack(">I4s", 8 + 100, b"mdat") + b"\0" * 100
    p = tmp_path / "clip.mp4"
    p.write_bytes(ftyp + mdat + moov)
    assert video_creation_time(str(p)) == datetime(2026, 6, 1, 9, 30)
    m = read_meta(str(p))
    assert m.kind == "video" and m.date_source == "video" and m.trusted
    bad = tmp_path / "junk.mp4"
    bad.write_bytes(b"not a video at all")
    assert video_creation_time(str(bad)) is None
    assert read_meta(str(bad)).date_source == "file"


def test_unreadable_image_does_not_crash(tmp_path):
    p = tmp_path / "broken.jpg"
    p.write_bytes(b"\xff\xd8 definitely not a jpeg")
    m = read_meta(str(p))
    assert m.kind == "image" and m.taken is not None


# ---------------------------------------------------------------- bank holidays

def test_bank_holidays_known_years():
    assert uk_bank_holidays(2026) == frozenset({
        date(2026, 1, 1), date(2026, 4, 3), date(2026, 4, 6), date(2026, 5, 4),
        date(2026, 5, 25), date(2026, 8, 31), date(2026, 12, 25), date(2026, 12, 28)})
    assert uk_bank_holidays(2025) == frozenset({
        date(2025, 1, 1), date(2025, 4, 18), date(2025, 4, 21), date(2025, 5, 5),
        date(2025, 5, 26), date(2025, 8, 25), date(2025, 12, 25), date(2025, 12, 26)})
    assert uk_bank_holidays(2027) == frozenset({
        date(2027, 1, 1), date(2027, 3, 26), date(2027, 3, 29), date(2027, 5, 3),
        date(2027, 5, 31), date(2027, 8, 30), date(2027, 12, 27), date(2027, 12, 28)})
    assert date(2022, 1, 3) in uk_bank_holidays(2022)       # New Year fell on a Saturday
    assert date(2022, 6, 3) in uk_bank_holidays(2022)       # Jubilee
    assert date(2023, 5, 8) in uk_bank_holidays(2023)       # Coronation
    assert date(2024, 4, 1) in uk_bank_holidays(2024)


# ---------------------------------------------------------------- the power filter

def test_work_hours_filter(lib):
    _, _, metas = lib
    all_metas = list(metas.values())
    spec = work_hours_spec(days_off=[(date(2026, 8, 3), date(2026, 8, 14))])
    got = names(metas, filters.apply(all_metas, spec))
    # wife's weekday photo matches too until her camera is excluded
    assert got == ["screenshot", "wife_weekday", "work_blurry", "work_fri", "work_tue", "work_wed"]
    spec.cameras = {"Apple iPhone 14"}
    got = names(metas, filters.apply(all_metas, spec))
    assert got == ["work_blurry", "work_fri", "work_tue", "work_wed"]


def test_work_hours_without_days_off_includes_leave(lib):
    _, _, metas = lib
    spec = work_hours_spec()
    spec.cameras = {"Apple iPhone 14"}
    got = names(metas, filters.apply(list(metas.values()), spec))
    assert "holiday_week" in got and "good_friday" not in got
    spec.exclude_bank_holidays = False
    assert "good_friday" in names(metas, filters.apply(list(metas.values()), spec))


def test_margin_widens_window(lib):
    _, _, metas = lib
    assert "early" not in names(metas, filters.apply(list(metas.values()), work_hours_spec()))
    wide = work_hours_spec(margin_min=45)
    assert wide.time_from == time(7, 15) and wide.time_to == time(17, 45)
    assert "early" in names(metas, filters.apply(list(metas.values()), wide))


def test_untrusted_and_unknown_times_never_match_time_filter(lib):
    _, _, metas = lib
    spec = FilterSpec(time_from=time(0, 0), time_to=time(23, 59))
    got = names(metas, filters.apply(list(metas.values()), spec))
    assert "whatsapp" not in got            # date only, time unknown
    assert "no_exif" in got                 # file date counts unless trusted_only
    spec.trusted_only = True
    assert "no_exif" not in names(metas, filters.apply(list(metas.values()), spec))


def test_invert_and_misc_filters(lib):
    _, _, metas = lib
    allm = list(metas.values())
    spec = work_hours_spec()
    inv = work_hours_spec()
    inv.invert = True
    assert len(filters.apply(allm, spec)) + len(filters.apply(allm, inv)) == len(allm)
    assert names(metas, filters.apply(allm, FilterSpec(origins={"screenshot"}))) == ["screenshot"]
    assert names(metas, filters.apply(allm, FilterSpec(text="wa0003"))) == ["whatsapp"]
    assert names(metas, filters.apply(allm, FilterSpec(weekdays={5, 6}))) == [
        "burst_a", "burst_b", "saturday", "saturday_copy", "sunday"]
    rng = FilterSpec(date_from=date(2026, 3, 14), date_to=date(2026, 3, 15))
    assert names(metas, filters.apply(allm, rng)) == ["saturday", "saturday_copy", "sunday"]


def test_time_range_over_midnight():
    assert filters.time_in_range(time(23, 0), time(22, 0), time(6, 0))
    assert filters.time_in_range(time(5, 59), time(22, 0), time(6, 0))
    assert not filters.time_in_range(time(12, 0), time(22, 0), time(6, 0))
    assert filters.time_in_range(time(17, 0), time(8, 0), time(17, 0))
    assert not filters.time_in_range(time(17, 0, 1), time(8, 0), time(17, 0))


def test_location_filter(lib):
    _, _, metas = lib
    allm = list(metas.values())
    near = FilterSpec(near=(WORK_PLACE[0], WORK_PLACE[1], 300.0))
    assert names(metas, filters.apply(allm, near)) == ["work_tue", "work_wed"]
    away = FilterSpec(near=(WORK_PLACE[0], WORK_PLACE[1], 300.0), near_mode="outside")
    assert names(metas, filters.apply(allm, away)) == ["evening", "saturday", "saturday_copy"]
    d = filters.distance_m(*WORK_PLACE, *HOME_PLACE)
    assert 4000 < d < 5000


def test_percentile():
    assert filters.percentile([5, 1, 3, 2, 4, 10, 9, 8, 7, 6], 10) == 1
    assert filters.percentile([5, 1, 3, 2, 4, 10, 9, 8, 7, 6], 50) == 5
    assert filters.percentile([], 10) is None


@pytest.mark.parametrize("text, year", [
    ("2019", 2019), ("  2019 ", 2019), ("2024   (1,234)", 2024), ("2019   (no photos)", 2019),
    ("19", 2019), ("'98", 1998), ("all", None), ("All years", None),
])
def test_parse_year_reads_what_people_type(text, year):
    assert filters.parse_year(text, today=date(2026, 12, 10)) == year


@pytest.mark.parametrize("text", ["banana", "201", "20190", "1066", "2200", "(2019)", ""])
def test_parse_year_refuses_what_isnt_a_year(text):
    with pytest.raises(ValueError):
        filters.parse_year(text, today=date(2026, 12, 10))


def test_parse_year_two_digits_never_land_in_the_future():
    assert filters.parse_year("27", today=date(2026, 12, 10)) == 1927
    assert filters.parse_year("26", today=date(2026, 12, 10)) == 2026


# ---------------------------------------------------------------- thumbnails, blur, look-alikes

def test_thumbnail_cache_and_analysis(lib, tmp_path):
    _, labels, metas = lib
    cache = tmp_path / "thumbs"
    m = metas["work_tue"]
    im, cached = imaging.get_thumb(cache, m.path, m.size, m.mtime)
    assert not cached and max(im.size) == imaging.THUMB_SIZE and im.mode == "RGB"
    im2, cached2 = imaging.get_thumb(cache, m.path, m.size, m.mtime)
    assert cached2 and im2.size == im.size
    sharp_ok = imaging.sharpness(im)
    b = metas["work_blurry"]
    blurry, _ = imaging.get_thumb(cache, b.path, b.size, b.mtime)
    assert imaging.sharpness(blurry) < sharp_ok / 3
    png = metas["screenshot"]
    assert imaging.get_thumb(cache, png.path, png.size, png.mtime)[0].mode == "RGB"


def test_duplicates_and_bursts(lib, tmp_path):
    _, labels, metas = lib
    allm = list(metas.values())
    groups = dupes.exact_groups(allm)
    assert len(groups) == 1
    assert [m.path for m in groups[0]] == [labels["saturday"], labels["saturday_copy"]]
    assert [m.path for m in dupes.extras(groups)] == [labels["saturday_copy"]]

    cache = tmp_path / "t"
    for m in allm:
        if m.kind == "image":
            im, _ = imaging.get_thumb(cache, m.path, m.size, m.mtime)
            m.sharp, m.dhash = imaging.analyse(im)
    sim = dupes.similar_groups(allm)
    as_sets = [{m.path for m in g} for g in sim]
    assert {labels["burst_a"], labels["burst_b"]} in as_sets
    assert all(len(g) == 2 for g in sim)
    idx = dupes.group_index(sim)
    assert idx[sim[0][0].path] == (0, 0)


# ---------------------------------------------------------------- catalog & file operations

def test_catalog_roundtrip(lib, tmp_path):
    root, labels, metas = lib
    cat = Catalog(tmp_path / "c.sqlite")
    cat.upsert_many(metas.values())
    loaded = cat.load_under(root)
    assert set(loaded) == set(labels.values())
    a = loaded[labels["work_tue"]]
    assert a.taken == metas["work_tue"].taken and a.lat == metas["work_tue"].lat
    assert a.time_known is True and loaded[labels["whatsapp"]].time_known is False
    cat.set_flag([labels["work_tue"]], -1)
    cat.set_analysis(labels["work_tue"], 12.5, "00ff00ff00ff00ff")
    again = cat.load_under(root)[labels["work_tue"]]
    assert again.flag == -1 and again.sharp == 12.5 and again.dhash == "00ff00ff00ff00ff"
    cat.collection_add("book", [(labels["work_tue"], "/x/a.jpg")])
    assert cat.collection_sources("book") == {labels["work_tue"]}
    cat.rename(labels["work_tue"], labels["work_tue"] + ".moved")
    assert cat.collection_sources("book") == {labels["work_tue"] + ".moved"}
    cat.remove([labels["work_tue"] + ".moved"])
    assert labels["work_tue"] not in cat.load_under(root)
    assert cat.collection_sources("book") == set()
    assert cat.load_under(str(tmp_path / "elsewhere")) == {}
    cat.close()


def test_copy_move_trash(tmp_path):
    src = tmp_path / "src"
    src.mkdir()
    files = []
    for i in range(3):
        p = src / f"p{i}.jpg"
        p.write_bytes(b"x" * (i + 1))
        os.utime(p, (1_700_000_000, 1_700_000_000))
        files.append(str(p))
    book = str(tmp_path / "book")
    done, failed = ops.copy_to(files[:2], book)
    assert not failed and len(done) == 2
    assert os.path.getmtime(done[0][1]) == 1_700_000_000          # dates preserved
    done2, _ = ops.copy_to(files[:1], book)                       # same name again -> (2)
    assert os.path.basename(done2[0][1]) == "p0 (2).jpg"
    dated, _ = ops.copy_to(files[:1], book, date_prefix={files[0]: datetime(2026, 3, 14, 10, 15, 23)})
    assert os.path.basename(dated[0][1]) == "2026-03-14_101523_p0.jpg"
    assert all(os.path.exists(f) for f in files)                  # originals untouched

    moved, failed = ops.move_to(files[2:], str(tmp_path / "moved"))
    assert not failed and not os.path.exists(files[2]) and os.path.exists(moved[0][1])
    assert ops.move_to([moved[0][1]], str(tmp_path / "moved")) == ([], [])

    removed, failed, where = ops.trash(files[:2], fallback_root=str(src), use_recycle_bin=False)
    assert removed == files[:2] and not failed
    assert ops.TRASH_DIR_NAME in where
    assert sorted(os.listdir(where)) == ["p0.jpg", "p1.jpg"]      # moved, never destroyed
    assert not os.path.exists(files[0])
    assert list(iter_media(str(src))) == []                       # trash folder is not scanned
    removed, failed, _ = ops.trash([files[0]], use_recycle_bin=False)
    assert removed == [files[0]] and not failed                   # already gone is fine


def test_suggest_work_place():
    from datetime import timedelta
    metas = []
    start = datetime(2026, 3, 2, 10, 0)                      # a Monday
    for day in range(10):                                    # 10 working days at the factory
        when = start + timedelta(days=day + 2 * (day // 5))
        for k in range(3):
            metas.append(PhotoMeta(f"/w{day}_{k}.jpg", taken=when + timedelta(minutes=k),
                                   date_source="exif", lat=WORK_PLACE[0] + 0.0002 * k,
                                   lon=WORK_PLACE[1] - 0.0001 * k))
    for k in range(40):                                      # a one-day burst at a customer site
        metas.append(PhotoMeta(f"/site_{k}.jpg", taken=datetime(2026, 3, 4, 11, k),
                               date_source="exif", lat=52.5, lon=0.9))
    for k in range(30):                                      # weekends at home don't count
        metas.append(PhotoMeta(f"/home_{k}.jpg", taken=datetime(2026, 3, 7, 11, k),
                               date_source="exif", lat=HOME_PLACE[0], lon=HOME_PLACE[1]))
    got = filters.suggest_work_place(metas, {0, 1, 2, 3, 4}, time(8, 0), time(17, 0))
    assert got is not None
    lat, lon, count, days = got
    assert filters.distance_m(lat, lon, *WORK_PLACE) < 60
    assert count == 30 and days == 10
    assert filters.suggest_work_place(metas[:6], {0, 1, 2, 3, 4}, time(8, 0), time(17, 0)) is None
    assert filters.suggest_work_place([], {0}, time(8, 0), time(17, 0)) is None


def test_copies_share_details_and_thumbnails(lib, tmp_path):
    import shutil
    root, labels, metas = lib
    cat = Catalog(tmp_path / "c.sqlite")
    cat.upsert_many(metas.values())
    sigs = cat.by_signature()
    src = labels["work_tue"]
    key = (os.path.basename(src).lower(), os.path.getsize(src))
    assert sigs[key].taken == metas["work_tue"].taken
    assert ("holiday scan.jpg", metas["no_exif"].size) not in sigs     # file-date-only: re-read
    cache = tmp_path / "thumbs"
    m = metas["work_tue"]
    imaging.get_thumb(cache, m.path, m.size, m.mtime)
    backup = tmp_path / "backup"
    backup.mkdir()
    copy = str(backup / os.path.basename(src))
    shutil.copy(src, copy)
    os.utime(copy, (1_600_000_000, 1_600_000_000))              # different date, as on a backup drive
    _im, cached = imaging.get_thumb(cache, copy, os.path.getsize(copy), os.path.getmtime(copy))
    assert cached                                                # no need to read the copy at all
    cat.close()


# ---------------------------------------------------------------- rotate and straighten

def _pixels(im):
    return im.tobytes()


def test_rotation_table_matches_pillow():
    from PIL import Image
    from hearth.apps.photos.edit import ANTICLOCKWISE, CLOCKWISE
    t = {2: Image.Transpose.FLIP_LEFT_RIGHT, 3: Image.Transpose.ROTATE_180,
         4: Image.Transpose.FLIP_TOP_BOTTOM, 5: Image.Transpose.TRANSPOSE,
         6: Image.Transpose.ROTATE_270, 7: Image.Transpose.TRANSVERSE, 8: Image.Transpose.ROTATE_90}
    s = Image.frombytes("L", (3, 2), bytes([1, 2, 3, 4, 5, 6]))
    show = lambda o: s if o == 1 else s.transpose(t[o])     # noqa: E731
    for o in range(1, 9):
        assert _pixels(show(CLOCKWISE[o])) == _pixels(show(o).transpose(Image.Transpose.ROTATE_270))
        assert ANTICLOCKWISE[CLOCKWISE[o]] == o


def test_quarter_turns_are_lossless_and_reversible(lib, tmp_path):
    from PIL import Image, ImageOps
    from hearth.apps.photos import edit
    _, labels, _ = lib
    p = str(tmp_path / "turn.jpg")
    with Image.open(labels["work_tue"]) as src:              # phone photos carry an Orientation tag
        exif = src.getexif()
        exif[0x0112] = 1
        src.save(p, "JPEG", quality=90, exif=exif.tobytes())
    original_bytes = open(p, "rb").read()
    with Image.open(p) as im:
        upright = ImageOps.exif_transpose(im).copy()
    assert edit.rotate(p, clockwise=True) == "lossless"
    assert os.path.getsize(p) == len(original_bytes)
    with Image.open(p) as im:
        shown = ImageOps.exif_transpose(im)
        assert shown.size == (upright.height, upright.width)
        assert _pixels(shown) == _pixels(upright.transpose(Image.Transpose.ROTATE_270))
    m = read_meta(p)
    assert (m.width, m.height) == (480, 640) and m.taken == datetime(2026, 3, 10, 10, 30)
    assert edit.rotate(p, clockwise=False) == "lossless"
    assert open(p, "rb").read() == original_bytes                 # exactly as it was


def test_rotate_without_orientation_tag_and_png(lib, tmp_path):
    import shutil
    from PIL import Image
    from hearth.apps.photos import edit
    _, labels, _ = lib
    png = str(tmp_path / "shot.png")
    shutil.copy(labels["screenshot"], png)
    assert edit.rotate(png, clockwise=True) == "redrawn"
    with Image.open(png) as im:
        assert im.size == (480, 640)
    plain = str(tmp_path / "plain.jpg")
    Image.new("RGB", (60, 40), (200, 10, 10)).save(plain, quality=90)
    assert edit.rotate(plain, clockwise=False) == "redrawn"
    with Image.open(plain) as im:
        assert im.size == (40, 60)
    try:
        edit.rotate(str(tmp_path / "clip.mp4"))
        raise AssertionError("videos must be refused")
    except edit.EditError:
        pass


def test_straighten_keeps_details_and_original(lib, tmp_path, monkeypatch):
    import shutil
    from PIL import Image
    from hearth.apps.photos import edit, ops as ops_mod
    _, labels, _ = lib
    p = str(tmp_path / "tilt.jpg")
    shutil.copy(labels["work_tue"], p)
    monkeypatch.setattr(ops_mod, "_send2trash", None)             # use the visible fallback folder
    where = edit.straighten(p, 4.0)
    k = edit.crop_scale(640, 480, 4.0)
    with Image.open(p) as im:
        assert abs(im.width - 640 * k) <= 2 and abs(im.height - 480 * k) <= 2
    m = read_meta(p)
    assert m.taken == datetime(2026, 3, 10, 10, 30) and m.lat == pytest.approx(WORK_PLACE[0], abs=1e-3)
    assert m.camera == "Apple iPhone 14"
    kept = os.listdir(where)
    assert kept == ["tilt (before edit).jpg"]
    assert open(os.path.join(where, kept[0]), "rb").read() == open(labels["work_tue"], "rb").read()
    assert not any("before edit" in n for n in os.listdir(tmp_path))  # no stray copy left behind
    assert edit.crop_scale(640, 480, 0) == 1.0 and 0.85 < edit.crop_scale(640, 480, 5) < 1
