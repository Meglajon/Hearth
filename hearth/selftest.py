"""Self-test:  python -m hearth --selftest [--out FOLDER]

Builds a small fake photo library and a fake mailbox in a temporary folder,
drives the real windows through their main jobs, and writes a report plus
screenshots.  Your own photos, settings and email are never touched.
"""
from __future__ import annotations

import os
import platform
import shutil
import sys
import tempfile
import time
import traceback
from datetime import datetime, timedelta

RESULTS = []


def check(name: str, ok: bool, detail: str = "") -> bool:
    RESULTS.append((bool(ok), name, detail))
    print(("PASS  " if ok else "FAIL  ") + name + (f"   [{detail}]" if detail else ""), flush=True)
    return bool(ok)


def run_selftest() -> int:
    out = None
    if "--out" in sys.argv:
        out = sys.argv[sys.argv.index("--out") + 1]
    if not out:
        out = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                           "selftest_output")
    os.makedirs(out, exist_ok=True)
    request = os.path.join(out, "bench_request.txt")
    if os.path.exists(request):
        # one-off speed check against a real folder (read-only; timings only, no pictures)
        with open(request, encoding="utf-8") as f:
            folder = f.read().strip()
        os.remove(request)
        lines = []
        try:
            _bench(folder, lines)
        except Exception:
            lines.append("BENCH FAILED\n" + traceback.format_exc())
        with open(os.path.join(out, "bench_report.txt"), "w", encoding="utf-8") as f:
            f.write("\n".join(lines) + "\n")
        print("\n".join(lines))
        return 0
    work = tempfile.mkdtemp(prefix="hearth_selftest_")
    os.environ["HEARTH_HOME"] = os.path.join(work, "data")
    started = time.time()
    code = 1
    try:
        code = _run(work, out)
    except Exception:
        check("self-test ran to the end", False, traceback.format_exc())
    finally:
        _write_report(out, started)
        shutil.rmtree(work, ignore_errors=True)
    return code


def _write_report(out: str, started: float) -> None:
    failed = [r for r in RESULTS if not r[0]]
    lines = [f"Hearth self-test  {datetime.now():%Y-%m-%d %H:%M:%S}",
             f"Result: {'ALL PASSED' if not failed else str(len(failed)) + ' FAILED'}  "
             f"({len(RESULTS)} checks, {time.time() - started:.1f}s)", ""]
    for ok, name, detail in RESULTS:
        lines.append(("PASS  " if ok else "FAIL  ") + name)
        if detail:
            lines.extend("        " + x for x in str(detail).splitlines())
    with open(os.path.join(out, "selftest_report.txt"), "w", encoding="utf-8") as f:
        f.write("\n".join(lines) + "\n")


def _run(work: str, out: str) -> int:
    import PIL
    import PySide6
    from PySide6.QtCore import QTimer
    from PySide6.QtWidgets import QApplication, QProgressDialog

    from . import __version__
    from .app import MainWindow, create_app, setup_logging
    from .apps.photos import filters, ops
    from .apps.photos import meta as meta_mod
    from .apps.photos.sample import build_library, make_photo
    from .core.paths import data_dir
    from .core.settings import Settings
    from .selftest_people import people_checks

    setup_logging()
    app = create_app(sys.argv[:1])
    screen = app.primaryScreen()
    check("environment", True,
          f"Hearth {__version__} | Python {platform.python_version()} | PySide6 {PySide6.__version__} | "
          f"Pillow {PIL.__version__} | {platform.platform()} | "
          f"screen {screen.size().width()}x{screen.size().height()} @ {screen.devicePixelRatio()}x | "
          f"HEIC {'yes' if meta_mod.HEIF_OK else 'no'} | Recycle Bin {'yes' if ops.recycle_bin_available() else 'no'}")

    surprises = []
    expected = []                      # titles of pop-ups a check deliberately provokes
    keep_open = set()                  # windows a check is working in: leave them alone

    def pump(seconds: float = 0.05) -> None:
        end = time.time() + seconds
        while True:
            app.processEvents()
            if time.time() >= end:
                break
            time.sleep(0.005)

    def wait_for(cond, timeout: float = 40.0) -> bool:
        end = time.time() + timeout
        while time.time() < end:
            pump(0.05)
            if cond():
                return True
        return False

    def close_surprise_dialogs() -> None:
        modal = QApplication.activeModalWidget()
        if modal is not None and not isinstance(modal, QProgressDialog):
            title = modal.windowTitle()
            if title in keep_open:
                return
            text = getattr(modal, "text", lambda: "")()
            if title in expected:
                expected.remove(title)
            else:
                surprises.append(f"{title}: {text}"[:300])
            modal.close()

    watchdog = QTimer()
    watchdog.setInterval(400)
    watchdog.timeout.connect(close_surprise_dialogs)
    watchdog.start()

    def shot(widget, name: str) -> None:
        pump(0.3)
        try:
            ok = widget.grab().save(os.path.join(out, name))
            check(f"screenshot {name}", ok)
        except Exception as e:
            check(f"screenshot {name}", False, str(e))

    # ------------------------------------------------------------ sample library
    lib = os.path.join(work, "Photos 2026")
    labels = build_library(lib)
    base = datetime(2026, 6, 1, 7, 0)
    for i in range(60):                       # a fuller grid: one photo every 5 hours
        when = base + timedelta(hours=5 * i)
        make_photo(os.path.join(lib, f"PXL_extra_{i:03d}.jpg"), when, seed=500 + i,
                   make="Google", model="Pixel 7", size=(800, 600) if i % 3 else (600, 800))
    clip_src = os.path.join(os.path.dirname(os.path.abspath(__file__)), "selftest_clip.mp4")
    clip = os.path.join(lib, "VID_20260311_130500.mp4")
    shutil.copy2(clip_src, clip)
    total_files = len(labels) + 61
    tagged = os.path.join(lib, "PXL_extra_010.jpg")      # like a phone photo: has an Orientation tag
    from PIL import Image as _Image
    with _Image.open(tagged) as _src:
        _exif = _src.getexif()
        _exif[0x0112] = 1
        _src.load()
        _src.save(tagged, "JPEG", quality=90, exif=_exif.tobytes())

    settings = Settings(data_dir() / "settings.json")
    settings.set("shell.maximized", False)
    settings.set("shell.geometry", [60, 60, 1500, 900])
    window = MainWindow(settings)
    window.show()
    pump(0.5)

    check("window is called Hearth and has its icon", window.windowTitle() == "Hearth"
          and not app.windowIcon().isNull(), window.windowTitle())
    ids = [a.id for a in window.apps]
    check("tools discovered", ids == ["home", "photos", "mail"], str(ids))
    check("no tool failed to load", not window.load_errors,
          "\n".join(t for _, t in window.load_errors))
    shot(window, "1_home.png")

    # ------------------------------------------------------------ photos
    window.open_app("photos")
    pump(0.3)
    photos = window.widget_for("photos")
    is_real = photos is not None and hasattr(photos, "open_folder")
    if not check("Photos tool opens", is_real,
                 "" if is_real else _error_text(photos)):
        return 1

    photos.open_folder(lib)
    ok = wait_for(lambda: len(photos.items) == total_files
                  and photos.scan is not None and photos.scan.isFinished(), 60)
    check("folder scanned", ok, f"{len(photos.items)} of {total_files} files")
    ok = wait_for(lambda: photos.thumbs.pending_count() == 0, 90)
    images = [m for m in photos.items.values() if m.kind == "image"]
    from .apps.photos import imaging as _imaging
    # made in the background and saved on disk (only what's on screen is kept in memory)
    have = sum(1 for m in images if photos.thumbs.peek(m.path) is not None
               or _imaging.find_cached(photos.thumbs.cache_dir, m.path, m.size, m.mtime) is not None)
    check("thumbnails generated", ok and have == len(images), f"{have} of {len(images)}")
    from .apps.photos.video import VIDEO_OK
    check("video playback available", VIDEO_OK,
          "" if VIDEO_OK else "Qt multimedia add-on missing - run the installer again")
    if VIDEO_OK:
        clip_meta = photos.items.get(clip)
        if clip_meta is not None:
            photos.thumbs.get(clip_meta)              # as if scrolled into view
        wait_for(lambda: photos.thumbs.peek(clip) is not None or photos.thumbs.failed(clip), 30)
        img = photos.thumbs.peek(clip)
        check("video thumbnail made from the video itself", img is not None and img.width() > 50,
              f"{img.width()}x{img.height()}" if img is not None else "none")
    analysed = sum(1 for m in images if m.sharp is not None and m.dhash)
    check("sharpness/look-alike analysis", analysed == len(images), f"{analysed} of {len(images)}")
    check("grid shows everything", len(photos.model.items) == total_files, str(len(photos.model.items)))
    shot(window, "2_photos_grid.png")

    # power filter: the panel must agree with the filter engine
    photos.filter.apply_work_preset()
    pump(0.4)
    expect = filters.apply(photos.items.values(), filters.work_hours_spec())
    got = {m.path for m in photos.model.items}
    check("work-hours filter", got == {m.path for m in expect} and len(got) > 5,
          f"{len(got)} shown, engine says {len(expect)}")
    names = {os.path.basename(p) for p in got}
    check("work-hours filter picks the right photos",
          {"IMG_0001.jpg", "IMG_0002.jpg"} <= names
          and not ({"IMG_0010.jpg", "IMG_0012.jpg", "IMG_0014.jpg"} & names), str(sorted(names))[:300])
    shot(window, "3_photos_work_filter.png")

    # mark everything shown as reject, then delete (one sample file really goes to the bin)
    photos.grid.selectAll()
    pump(0.1)
    n_sel = len(photos._selected())
    photos.mark(-1)
    pump(0.2)
    rejected = [m for m in photos.items.values() if m.flag == -1]
    check("select all + reject", n_sel == len(expect) and len(rejected) == len(expect),
          f"selected {n_sel}, rejected {len(rejected)}")
    photos.filter.mark.setCurrentIndex(3)          # show "Reject" only
    pump(0.4)
    check("filter by mark", len(photos.model.items) == len(rejected), str(len(photos.model.items)))
    keep_one = next(m for m in rejected if m.name == "IMG_0004.jpg")
    photos._set_flags([m for m in rejected if m is not keep_one], 0)   # delete exactly one file
    removed = photos.delete_rejected(confirm=False)
    pump(0.3)
    where = photos.last_delete_report[2]
    check("delete rejected", removed == 1 and not os.path.exists(keep_one.path)
          and keep_one.path not in photos.items, f"removed {removed} -> {where}; "
          f"failed: {photos.last_delete_report[1]}")
    photos.filter.clear()
    pump(0.4)
    check("clear filters", len(photos.model.items) == total_files - 1, str(len(photos.model.items)))

    # the real buttons, as clicked by hand
    f = photos.filter
    all_count = len(photos.model.items)
    photos.search.setText("img")
    f.work_btn.click()
    pump(0.4)
    lit = f.work_btn.isChecked() and not f.weekend_btn.isChecked()
    filtered = len(photos.model.items) < all_count
    f.clear_btn.click()
    pump(0.4)
    check("Clear all filters button turns Work hours off and shows everything",
          lit and filtered and not f.work_btn.isChecked() and photos.search.text() == ""
          and len(photos.model.items) == all_count and f.describe() == "",
          f"lit {lit}, after clear {len(photos.model.items)} of {all_count}, '{f.describe()}'")
    f.work_btn.click()
    pump(0.3)
    f.work_btn.click()                          # clicking it again turns it off
    pump(0.4)
    f.weekend_btn.click()
    pump(0.4)
    evenings = len(photos.model.items)
    check("Work hours button toggles off; Evenings button lights on its own",
          not f.work_btn.isChecked() and f.weekend_btn.isChecked() and 0 < evenings < all_count,
          f"{evenings} shown")
    f.time_to.setTime(f.time_to.time().addSecs(3600))    # any change by hand: no longer the preset
    pump(0.3)
    check("quick-filter button goes dark when its settings are changed by hand",
          not f.weekend_btn.isChecked())
    # dates: changing one switches the date filter on; Clear puts everything back
    from PySide6.QtCore import QDate as _QDate
    f.clear()
    pump(0.4)
    span = (f.date_from.date(), f.date_to.date())
    bar_hidden = not photos.filter_bar.isVisible()
    f.date_from.setDate(_QDate(2026, 6, 1))
    f.date_to.setDate(_QDate(2026, 6, 30))
    pump(0.4)
    june = [m for m in photos.model.items]
    check("changing a date switches the date filter on and filters",
          f.use_dates.isChecked() and june and all(m.taken and m.taken.month == 6 for m in june)
          and len(june) < all_count and photos.filter_bar.isVisible() and bar_hidden,
          f"{len(june)} shown, bar {photos.filter_bar.isVisible()}")
    photos.filter_bar_clear.click()
    pump(0.4)
    check("Clear all filters (bar above the grid) resets the dates too",
          not f.use_dates.isChecked() and (f.date_from.date(), f.date_to.date()) == span
          and len(photos.model.items) == all_count and not photos.filter_bar.isVisible(),
          f"{f.date_from.date().toString()}–{f.date_to.date().toString()}, {len(photos.model.items)}")
    from .core import stallwatch as _sw
    sw = _sw.install(QApplication.instance())
    before = sw.stalls
    time.sleep(3.8)                              # pretend the window froze
    pump(1.2)
    check("a frozen window is noticed and written to the log", sw.stalls == before + 1,
          f"{sw.stalls - before}")
    f.clear_btn.click()
    pump(0.4)

    # location filter
    work_photo = photos.items.get(labels["work_tue"]) or photos.items.get(labels["work_wed"])
    if work_photo is not None:
        row = photos.model.row_of(work_photo.path)
        photos.grid.setCurrentIndex(photos.model.index(row, 0))
        pump(0.1)
        photos.set_place_from_selected()
        photos.filter.place.setCurrentIndex(1)
        pump(0.4)
        at_work = {os.path.basename(m.path) for m in photos.model.items}
        check("location filter", at_work and at_work <= {"IMG_0001.jpg", "IMG_0002.jpg"}, str(at_work))
        photos.filter.clear()
        pump(0.3)

    # the mouse wheel must not change a drop-down you are only scrolling past
    from PySide6.QtCore import QPoint, QPointF, Qt
    from PySide6.QtGui import QWheelEvent

    def wheel_on(widget):
        ev = QWheelEvent(QPointF(5, 5), QPointF(widget.mapToGlobal(QPoint(5, 5))), QPoint(),
                         QPoint(0, -120), Qt.MouseButton.NoButton, Qt.KeyboardModifier.NoModifier,
                         Qt.ScrollPhase.NoScrollPhase, False)
        QApplication.sendEvent(widget, ev)
        pump(0.1)

    combo, timebox, slider = photos.filter.kind, photos.filter.time_from, photos.zoom
    photos.grid.setFocus()
    pump(0.1)
    before = (combo.currentIndex(), timebox.time(), slider.value())
    for w in (combo, timebox, slider):
        wheel_on(w)
    after = (combo.currentIndex(), timebox.time(), slider.value())
    check("scrolling past drop-downs, time boxes and sliders leaves them alone", before == after
          and all(w.focusPolicy() == Qt.FocusPolicy.StrongFocus for w in (combo, timebox, slider)),
          f"{before} -> {after}")
    combo.setFocus()
    pump(0.1)
    wheel_on(combo)
    check("a clicked-into drop-down still responds to the wheel", combo.currentIndex() != before[0],
          f"index {combo.currentIndex()}")
    combo.setCurrentIndex(0)
    photos.grid.setFocus()
    pump(0.3)

    # zoom
    photos.zoom.setValue(320)
    pump(0.5)
    check("zoom", photos.delegate.tile == 320 and photos.grid.gridSize().width() > 320,
          f"tile {photos.delegate.tile}, cell {photos.grid.gridSize().width()}")
    shot(window, "4_photos_zoomed.png")
    photos.zoom.setValue(150)
    pump(0.4)

    # photo book
    book = os.path.join(work, "Photo Books", "Summer book")
    os.makedirs(book)
    photos._add_book(book)
    photos.grid.setCurrentIndex(photos.model.index(0, 0))
    photos.grid.selectAll()
    pump(0.1)
    photos.grid.clearSelection()
    from PySide6.QtCore import QItemSelection, QItemSelectionModel
    sel = QItemSelection()
    sel.select(photos.model.index(2, 0), photos.model.index(6, 0))
    photos.grid.selectionModel().select(sel, QItemSelectionModel.SelectionFlag.ClearAndSelect)
    pump(0.1)
    copied = photos.copy_to_book()
    in_book = [f for f in os.listdir(book)]
    check("copy to photo book", copied == 5 and len(in_book) == 5 and len(photos.book_sources) == 5,
          f"copied {copied}, files {len(in_book)}: {in_book[:2]}")
    again = photos.copy_to_book()
    check("no double copies", again == 0 and len(os.listdir(book)) == 5)

    # duplicates and look-alikes
    photos.find_exact_duplicates()
    pump(0.4)
    check("identical copies found", photos.groups is not None and len(photos.group_list) == 1
          and len(photos.model.items) == 2, f"{len(photos.group_list)} groups")
    photos.close_results()
    photos.find_similar()
    pump(0.4)
    check("look-alike shots found", photos.groups is not None and len(photos.group_list) >= 1,
          f"{len(photos.group_list)} groups")
    photos.reject_extras()
    spare = sum(1 for m in photos.items.values() if m.flag == -1)
    check("reject spares", spare >= 1, str(spare))
    photos._set_flags(list(photos.items.values()), 0)
    photos.close_results()
    pump(0.3)

    # big viewer
    photos.grid.setCurrentIndex(photos.model.index(3, 0))
    photos.open_viewer()
    wait_for(lambda: photos.viewer.canvas._image is not None
             and photos.viewer.canvas._image.width() > 500, 15)
    img = photos.viewer.canvas._image
    check("viewer shows full-size image", img is not None and img.width() > 500,
          f"{img.width()}x{img.height()}" if img is not None else "no image")
    shot(window, "5_photos_viewer.png")
    before = photos.viewer_row
    photos.viewer_action("reject")
    pump(0.2)
    check("viewer reject + advance", photos.viewer_row == before + 1
          and photos.model.meta_at(before).flag == -1)
    photos.viewer_step(-1)
    photos.viewer_action("clear")
    photos.close_viewer()
    pump(0.2)
    check("back to grid", photos.pages.currentIndex() == 0)

    # search + sort + rescan uses the catalog
    photos.search.setText("pxl_extra_00")
    pump(0.5)
    check("file-name search", len(photos.model.items) == 10, str(len(photos.model.items)))
    photos.search.setText("")
    photos.sort.setCurrentIndex(1)
    pump(0.4)
    dates = [m.taken for m in photos.model.items]
    check("sort newest first", dates == sorted(dates, reverse=True))
    photos.sort.setCurrentIndex(0)
    photos.rescan()
    ok = wait_for(lambda: photos.scan is not None and photos.scan.isFinished()
                  and len(photos.items) == total_files - 1, 30)
    check("rescan (from catalog)", ok and photos._scan_total == 0,
          f"{len(photos.items)} files, {photos._scan_total} re-read")

    # select a whole day, clear marks in bulk
    photos.filter.clear()
    pump(0.3)
    wed = photos.items[labels["work_wed"]]
    photos.grid.setCurrentIndex(photos.model.index(photos.model.row_of(wed.path), 0))
    photos.select_same_day()
    pump(0.1)
    same = [m for m in photos.items.values() if m.taken.date() == wed.taken.date()]
    check("select everything from the same day", len(photos._selected()) == len(same) >= 2,
          f"{len(photos._selected())} selected, {len(same)} expected")
    photos.mark(1)
    photos.mark_all_shown(0)
    check("bulk clear marks", not any(m.flag for m in photos.items.values()))

    # move files: into a subfolder (stay in the library) and out of the library
    def select_names(names):
        sel2 = QItemSelection()
        for n in names:
            row = next(i for i, m in enumerate(photos.model.items) if m.name == n)
            sel2.select(photos.model.index(row, 0), photos.model.index(row, 0))
        photos.grid.selectionModel().select(sel2, QItemSelectionModel.SelectionFlag.ClearAndSelect)
        pump(0.1)

    select_names(["PXL_extra_050.jpg", "PXL_extra_051.jpg"])
    sub = os.path.join(lib, "sorted")
    photos.move_selected(sub)
    pump(0.3)
    moved_ok = (sorted(os.listdir(sub)) == ["PXL_extra_050.jpg", "PXL_extra_051.jpg"]
                and os.path.join(sub, "PXL_extra_050.jpg") in photos.items
                and os.path.join(lib, "PXL_extra_050.jpg") not in photos.items
                and len(photos.items) == total_files - 1)
    check("move into a subfolder", moved_ok, f"{len(photos.items)} items, {os.listdir(sub)}")
    select_names(["PXL_extra_052.jpg"])
    outside = os.path.join(work, "elsewhere")
    photos.move_selected(outside)
    pump(0.3)
    check("move out of the library", os.path.exists(os.path.join(outside, "PXL_extra_052.jpg"))
          and len(photos.items) == total_files - 2 and len(photos.model.items) == total_files - 2,
          f"{len(photos.items)} items")

    # working pattern dialog -> days off change what the work filter shows
    from datetime import date as _date

    from PySide6.QtCore import QDate

    from .apps.photos.work_pattern import WorkPatternDialog
    dlg = WorkPatternDialog(photos.pattern, photos)
    dlg.off_from.setDate(QDate(2026, 8, 3))
    dlg.off_to.setDate(QDate(2026, 8, 14))
    dlg._add()
    dlg._accept()
    photos.filter.refresh_pattern()
    photos.filter.apply_work_preset()
    pump(0.4)
    shown = {m.name for m in photos.model.items}
    check("days off are left out of the work filter",
          photos.pattern.days_off == [(_date(2026, 8, 3), _date(2026, 8, 14))]
          and "IMG_0015.jpg" not in shown and "IMG_0001.jpg" in shown
          and "1 period" in photos.filter.skip_off.text(), photos.filter.skip_off.text())
    guess = photos.detect_work_place(ask=False)
    check("workplace detection declines when unsure", guess is None, str(guess))
    photos.filter.clear()
    pump(0.3)

    # ------------------------------------------------------------ rotate and straighten
    _edit_checks(photos, tagged, work, check, pump, wait_for, shot, window)

    # ------------------------------------------------------------ montage / calendar pages
    keep_open.add("Photo montage")
    _montage_checks(photos, labels, work, check, pump, wait_for, shot)
    keep_open.discard("Photo montage")

    # ------------------------------------------------------------ video playback
    if VIDEO_OK and clip in photos.items:
        _video_checks(photos, clip, check, pump, wait_for, shot, window)

    # ------------------------------------------------------------ no jumping while a folder loads
    from .apps.photos.sample import make_photo as _make_photo
    photos.filter.clear()
    photos.sort.setCurrentIndex(0)                  # oldest first: new old photos land above
    photos.zoom.setValue(90)
    pump(0.6)
    bar = photos.grid.verticalScrollBar()
    check("grid long enough to scroll", bar.maximum() > 0, f"max {bar.maximum()}")
    bar.setValue(bar.maximum() // 2)
    pump(0.3)
    anchor, anchor_top = photos._visible_anchor()
    row = photos.model.row_of(anchor)
    sel3 = QItemSelection()
    sel3.select(photos.model.index(row + 1, 0), photos.model.index(row + 3, 0))
    photos.grid.selectionModel().select(sel3, QItemSelectionModel.SelectionFlag.ClearAndSelect)
    pump(0.1)
    chosen = sorted(m.path for m in photos._selected())
    for i in range(40):
        _make_photo(os.path.join(lib, f"OLDER_{i:02d}.jpg"), datetime(2025, 1, 1, 12) + timedelta(days=i),
                    seed=900 + i, make="Google", model="Pixel 7")
    before = len(photos.items)
    photos.rescan()
    ok = wait_for(lambda: photos.scan is not None and photos.scan.isFinished()
                  and len(photos.items) == before + 40, 60)
    pump(1.2)
    # the photo that was at the top of the view must still be there, at the same height
    row2 = photos.model.row_of(anchor)
    top2 = photos.grid.visualRect(photos.model.index(row2, 0)).top() if row2 >= 0 else None
    check("grid keeps its place while new photos load", ok and top2 is not None
          and abs(top2 - anchor_top) <= 2 and row2 != row,
          f"{os.path.basename(anchor or '')}: row {row} -> {row2}, top {anchor_top} -> {top2}")
    check("selection kept while new photos load",
          sorted(m.path for m in photos._selected()) == chosen, f"{len(photos._selected())} selected")
    photos.zoom.setValue(150)
    pump(0.3)

    # ------------------------------------------------------------ browsing with the drive unplugged
    _offline_checks(photos, lib, check, pump, wait_for, shot, window)

    # ------------------------------------------------------------ people
    people_checks(photos, work, check, pump, wait_for, shot, window)

    # ------------------------------------------------------------ mail
    window.open_app("mail")
    pump(0.3)
    mail = window.widget_for("mail")
    is_real = mail is not None and hasattr(mail, "sync")
    if check("Mail tool opens", is_real, "" if is_real else _error_text(mail)):
        _mail_checks(mail, window, check, pump, shot)
        _mail_sync_checks(mail, work, check, pump, wait_for, expected)

    window.open_app("home")
    pump(0.2)
    window.close()
    pump(0.3)
    watchdog.stop()
    check("no unexpected pop-ups", not surprises, "\n".join(surprises))
    return 0 if all(r[0] for r in RESULTS) else 1


def _bench(folder: str, lines: list) -> None:
    """Open a real photo folder in the real app and time the things that should feel instant."""
    from PySide6.QtWidgets import QApplication

    from .app import MainWindow, create_app, setup_logging
    from .apps.photos import filters
    from .core.paths import data_dir
    from .core.settings import Settings

    setup_logging()
    app = create_app(sys.argv[:1])
    settings = Settings(data_dir() / "settings.json")
    # don't reopen the user's own last folder, and put their folder history back afterwards
    saved = {k: settings.get(k) for k in ("photos.last_root", "photos.recent", "shell.last_app")}
    settings.set("photos.last_root", "")
    window = MainWindow(settings)
    window.show()
    window.open_app("photos")
    app.processEvents()
    photos = window.widget_for("photos")

    def wait_for(cond, timeout):
        end = time.time() + timeout
        while time.time() < end:
            app.processEvents()
            if cond():
                return True
            time.sleep(0.01)
        return False

    def timed(fn):
        t = time.perf_counter()
        fn()
        app.processEvents()
        photos.grid.viewport().repaint()
        return (time.perf_counter() - t) * 1000

    t0 = time.time()
    photos.open_folder(folder)
    token = photos._scan_token
    ok = wait_for(lambda: photos.scan is not None and photos.scan.isFinished()
                  and photos._scan_token == token and len(photos.items) > 0, 600)
    app.processEvents()
    images = [m for m in photos.items.values() if m.kind == "image"]
    lines.append(f"folder: {folder}")
    lines.append(f"scan: {'ok' if ok else 'TIMEOUT'}  {len(photos.items)} files "
                 f"({len(images)} photos) in {time.time() - t0:.1f}s; {photos._scan_total} needed reading")
    t1 = time.time()
    wait_for(lambda: sum(1 for m in images[:400] if photos.thumbs.peek(m.path) is not None) >= min(40, len(images)), 120)
    lines.append(f"first 40 thumbnails after {time.time() - t1:.2f}s")
    done = wait_for(lambda: photos.thumbs.pending_count() == 0, 1200)
    have = sum(1 for m in images if photos.thumbs.peek(m.path) is not None)
    failed = [m.name for m in images if photos.thumbs.failed(m.path)]
    lines.append(f"all thumbnails: {'ok' if done else 'TIMEOUT'} {have} of {len(images)} in "
                 f"{time.time() - t1:.1f}s; {len(failed)} unreadable {failed[:5]}")
    analysed = sum(1 for m in images if m.dhash)
    lines.append(f"analysed for blur/look-alikes: {analysed}")

    sample = [m for m in images if m.path.lower().endswith((".jpg", ".jpeg"))][:40]
    if sample:
        from .apps.photos.imaging import embedded_preview, load_scaled
        t4 = time.perf_counter()
        quick = sum(1 for m in sample if embedded_preview(m.path) is not None)
        t5 = time.perf_counter()
        for m in sample:
            load_scaled(m.path, 400)
        t6 = time.perf_counter()
        lines.append(f"built-in previews: {quick} of {len(sample)} photos have a usable one; "
                     f"{(t5 - t4) / len(sample) * 1000:.0f} ms each vs {(t6 - t5) / len(sample) * 1000:.0f} ms "
                     "reading the whole photo")
    lines.append(f"repaint grid: {timed(lambda: None):.0f} ms")
    for size in (90, 260, 170):
        fast = timed(lambda: photos.zoom.setValue(size))
        smooth = timed(photos._zoom_settled)
        lines.append(f"zoom to {size}px: {fast:.0f} ms while dragging, {smooth:.0f} ms final sharp redraw")
    bar = photos.grid.verticalScrollBar()
    lines.append(f"jump to end of library: {timed(lambda: bar.setValue(bar.maximum())):.0f} ms")
    lines.append(f"jump to middle: {timed(lambda: bar.setValue(bar.maximum() // 2)):.0f} ms")
    bar.setValue(0)
    ms = timed(photos.filter.apply_work_preset)
    ms += timed(photos._refresh)
    engine = len(filters.apply(photos.items.values(), filters.work_hours_spec()))
    lines.append(f"work-hours filter: {len(photos.model.items)} shown (engine {engine}) in {ms:.0f} ms")
    ms = timed(photos.filter.clear) + timed(photos._refresh)
    lines.append(f"clear filters: {len(photos.model.items)} shown in {ms:.0f} ms")
    if photos.model.items:
        photos.grid.setCurrentIndex(photos.model.index(0, 0))
        t = time.perf_counter()
        photos.open_viewer()
        got = wait_for(lambda: photos.viewer.canvas._image is not None
                       and photos.viewer.canvas._image.width() > 900, 20)
        img = photos.viewer.canvas._image
        lines.append(f"big viewer full image: {'ok' if got else 'not loaded'} "
                     f"{img.width() if img is not None else 0}px wide in {(time.perf_counter() - t) * 1000:.0f} ms")
        photos.close_viewer()
    videos = [m for m in photos.items.values() if m.kind == "video"]
    if videos:
        t2 = time.time()
        wait_for(lambda: all(photos.thumbs.peek(m.path) is not None or photos.thumbs.failed(m.path)
                             for m in videos), 900)
        made = sum(1 for m in videos if photos.thumbs.peek(m.path) is not None)
        bad = [m.name for m in videos if photos.thumbs.failed(m.path)]
        lines.append(f"video thumbnails: {made} of {len(videos)} in {time.time() - t2:.1f}s; "
                     f"{len(bad)} failed {bad[:5]}")
        player = photos.viewer.player
        if player is not None:
            sample = sorted(videos, key=lambda m: m.size)[len(videos) // 2]
            row = photos.model.row_of(sample.path)
            photos.grid.setCurrentIndex(photos.model.index(row, 0))
            t3 = time.perf_counter()
            photos.open_viewer()
            ok = wait_for(lambda: player.player.position() > 1000, 20)
            lines.append(f"play {sample.name} ({sample.size / 1e6:.0f} MB): "
                         f"{'playing' if ok else 'NOT PLAYING'} after {(time.perf_counter() - t3):.1f}s, "
                         f"position {player.player.position()} ms, error: {player.player.errorString() or 'none'}")
            photos.close_viewer()
    guess = photos.detect_work_place(ask=False)
    if guess is None:
        lines.append("workplace detection: no clear answer")
    else:
        at_work = filters.work_hours_spec()
        at_work.near = (guess[0], guess[1], 300.0)
        lines.append(f"workplace detection: one spot has {guess[2]} working-hours photos on {guess[3]} days; "
                     f"work-hours AND within 300 m of it: {len(filters.apply(photos.items.values(), at_work))} files")
    cameras = {}
    for m in photos.items.values():
        cameras[m.camera] = cameras.get(m.camera, 0) + 1
    lines.append(f"cameras: {sorted(cameras.items(), key=lambda kv: -kv[1])[:6]}")
    window.close()
    app.processEvents()
    for k, v in saved.items():
        if v is None:
            settings._data.pop(k, None)      # it wasn't set before: leave it unset
            settings.save()
        else:
            settings.set(k, v)
    modal = QApplication.activeModalWidget()
    lines.append(f"pop-ups left open: {'none' if modal is None else modal.windowTitle()}")


def _mail_checks(mail, window, check, pump, shot) -> None:
    from PySide6.QtCore import Qt

    from .apps.mail.classify import Msg

    mail.address = "selftest@example.com"
    mail._open_store()
    now = datetime.now().replace(microsecond=0)
    msgs, uid = [], 0

    def add(days_ago, name, addr, subject, **kw):
        nonlocal uid
        uid += 1
        m = Msg(uid, now - timedelta(days=days_ago), name, addr, subject, **kw)
        m.category = mail.classifier.classify(name, addr, subject)
        msgs.append(m)

    for i in range(8):
        add(5 + 30 * i, "Netflix", "info@account.netflix.com", "Your Netflix payment receipt",
            snippet="We charged £10.99 to your card", amount=10.99)
    for i in range(3):
        add(40 + 365 * i, "Ancestry", "billing@ancestry.co.uk", "Your Ancestry subscription renewal",
            snippet="Total £119.99", amount=119.99)
    for i in range(6):
        add(10 + 30 * i, "Octopus Energy", "hello@octopus.energy", "Your statement is ready",
            snippet="Your Direct Debit of £142.00 will be taken", amount=142.0, has_att=True)
    add(20, "Aviva", "docs@aviva.co.uk", "Your car insurance renewal documents", has_att=True,
        snippet="Your cover renews on 1 March 2027. Your premium will be £455.10", amount=455.10)
    add(200, "Aviva", "docs@aviva.co.uk", "Your home insurance policy schedule", has_att=True)
    add(3, "Aviva", "offers@aviva.co.uk", "Save on car insurance - get a quote", promo=True)
    add(2, "St Mary's Church", "office@stmarys.example.org", "Sunday service rota")
    add(1, "Amazon.co.uk", "auto-confirm@amazon.co.uk", "Your Amazon.co.uk order has been dispatched")
    add(1, "A Friend", "friend@gmail.com", "Lunch on Friday?")
    mail.store.upsert(msgs)
    mail._reload()
    pump(0.3)

    def choose(view_id: str) -> int:
        for i in range(mail.views.count()):
            if mail.views.item(i).data(Qt.ItemDataRole.UserRole) == view_id:
                mail.views.setCurrentRow(i)
                pump(0.25)
                return mail.proxy.rowCount()
        return -1

    visible = len([m for m in msgs if not m.promo])
    check("mail: all mail (marketing hidden)", choose("all") == visible, f"{mail.proxy.rowCount()} rows")
    rows = choose("v:ins")
    check("mail: insurance overview", rows == 2, f"{rows} rows: {mail.summary.text()[:80]}")
    shot(window, "6_mail_insurance.png")
    rows = choose("v:subs")
    check("mail: subscriptions overview", rows == 2, f"{rows} rows")
    check("mail: yearly estimate shown", "£251.87" in mail.summary.text(), mail.summary.text()[:160])
    shot(window, "7_mail_subscriptions.png")
    check("mail: regular bills", choose("v:bills") == 1)
    check("mail: church category", choose("c:church") == 1)
    check("mail: attachments view", choose("v:att") == 8, str(mail.proxy.rowCount()))

    choose("all")
    mail.table.selectRow(0)
    pump(0.2)
    check("mail: selecting an email shows it", mail.current is not None
          and mail.gmail_btn.isEnabled(), str(mail.current.subject if mail.current else None))
    mail.search.setText("ancestry renewal")
    pump(0.5)
    check("mail: search", mail.proxy.rowCount() == 3, str(mail.proxy.rowCount()))
    mail.search.setText("")
    pump(0.4)

    # a user rule re-files existing email
    mail.user_rules.setdefault("sender_overrides", {})["friend@gmail.com"] = "church"
    mail._save_rules()
    pump(0.2)
    check("mail: sender rule re-files email", choose("c:church") == 2, str(mail.proxy.rowCount()))
    mail.hide_promos.setChecked(False)
    pump(0.3)
    check("mail: show marketing", choose("all") == len(msgs), str(mail.proxy.rowCount()))
    shot(window, "8_mail_all.png")


def _montage_checks(photos, labels, work, check, pump, wait_for, shot) -> None:
    from PIL import Image as _Image

    from .apps.photos import montage as M

    photos.filter.clear()
    photos.grid.clearSelection()
    photos.grid.setCurrentIndex(photos.model.index(0, 0))
    pump(0.3)
    dlg = photos.open_montage()
    if not check("montage window opens", dlg is not None):
        return
    dlg.quiet = True
    wait_for(lambda: dlg.montages, 30)
    dlg.mode.setCurrentIndex(dlg.mode.findData("calendar"))
    dlg.year.setCurrentIndex(dlg.year.findData(2026))
    dlg.per_page.setValue(6)
    dlg.titles.setChecked(True)
    dlg.rebuild()
    pump(0.5)
    months = {m.title: m for m in dlg.montages}
    june = months.get("June 2026")
    chosen_all = [x.name for mont in dlg.montages for x in mont.chosen]
    check("calendar: cover plus 12 months", len(dlg.montages) == 13 and dlg.montages[0].label == "2026-00 Cover",
          str([m.label for m in dlg.montages][:3]))
    check("months with photos get them, up to the limit", june is not None
          and 0 < len(june.chosen) <= 6 and all(x.taken.month == 6 for x in june.chosen),
          f"June: {len(june.chosen) if june else 0} photos")
    cover = dlg.montages[0]
    names = [x.name for x in cover.chosen]
    check("no copies or videos in the montage",
          not ("IMG_0012.jpg" in names and "IMG_0012 - Copy.jpg" in names)
          and not any(n.endswith(".mp4") for n in chosen_all), str(names[:6]))
    before = [x.path for x in june.chosen]
    dlg.pages.setCurrentRow(dlg.montages.index(june))
    pump(0.2)
    dlg.shuffle(all_pages=False)
    pump(0.3)
    june2 = {m.title: m for m in dlg.montages}["June 2026"]
    check("shuffle gives a different choice", [x.path for x in june2.chosen] != before
          or len(june2.pool) <= len(before), f"{len(june2.pool)} available")
    check("collage (mixed sizes) is the default layout", dlg.style.currentData() == "collage",
          str(dlg.style.currentData()))
    # point at a photo in the big preview, click it off, put it back
    from PySide6.QtCore import QEvent, QPointF, Qt
    from PySide6.QtGui import QMouseEvent
    from PySide6.QtWidgets import QApplication
    victim = None
    june2 = {m.title: m for m in dlg.montages}["June 2026"]
    dlg.pages.setCurrentRow(dlg.montages.index(june2))
    pump(0.3)
    cv = dlg.preview
    sizes = sorted(b[2] * b[3] for _m, b in cv.boxes)
    check("preview knows where each photo is", len(cv.boxes) == len(june2.chosen) and len(cv.boxes) > 0,
          f"{len(cv.boxes)} boxes")
    if len(sizes) >= 4:
        check("collage photos come in different sizes", sizes[-1] > sizes[0] * 1.4,
              f"smallest {sizes[0]}, largest {sizes[-1]}")
    if cv.boxes:
        victim, (bx, by, bw, bh) = cv.boxes[0]
        ox, oy, f = cv._frame()
        pos = QPointF(ox + (bx + bw / 2) * f, oy + (by + bh / 2) * f)
        glob = QPointF(cv.mapToGlobal(pos.toPoint()))
        for kind in (QEvent.Type.MouseMove, QEvent.Type.MouseButtonPress, QEvent.Type.MouseButtonRelease):
            btn = Qt.MouseButton.NoButton if kind == QEvent.Type.MouseMove else Qt.MouseButton.LeftButton
            QApplication.sendEvent(cv, QMouseEvent(kind, pos, glob, btn, btn if kind == QEvent.Type.MouseButtonPress
                                                   else Qt.MouseButton.NoButton, Qt.KeyboardModifier.NoModifier))
            pump(0.05)
        pump(0.3)
        june3 = {m.title: m for m in dlg.montages}["June 2026"]
        gone = victim.path not in [x.path for x in june3.chosen]
        refilled = len(june3.chosen) == min(len(june2.chosen), len(june3.pool) - 1)
        check("clicking a photo in the preview takes it off", gone and dlg.undo_btn.isEnabled(),
              f"{victim.name}: gone={gone}, {len(june3.chosen)} left")
        check("another photo fills its place when there is one", refilled,
              f"{len(june2.chosen)} -> {len(june3.chosen)} of {len(june3.pool)}")
        dlg.undo_remove()
        pump(0.3)
        june4 = {m.title: m for m in dlg.montages}["June 2026"]
        check("Put back undoes it", victim.path not in june4.excluded and not dlg.undo_btn.isEnabled())
        dlg.remove_photo(victim)                  # leave it removed: it mustn't appear in the save
        pump(0.3)
    shot(dlg, "9_montage.png")
    out = os.path.join(work, "calendar")
    os.makedirs(out)
    dlg.save_to(out)
    ok = wait_for(lambda: dlg.saver is not None and dlg.saver.isFinished(), 120)
    files = sorted(os.listdir(out))
    expect = sum(1 for m in dlg.montages if m.chosen)
    size = dpi = None
    if files:
        with _Image.open(os.path.join(out, files[0])) as im:
            size, dpi = im.size, im.info.get("dpi")
    check("montages saved at print resolution", ok and len(files) == expect
          and size == M.page_pixels("A4 landscape") and dpi and round(dpi[0]) == 300,
          f"{len(files)} files, {size}, {dpi}")
    if victim is not None:
        june5 = {m.title: m for m in dlg.montages}["June 2026"]
        check("a photo you took off stays off when saving", victim.path not in [x.path for x in june5.chosen])
    # the saved page is laid out the same as the preview
    jm = {m.title: m for m in dlg.montages}["June 2026"]
    small, big = [], []
    M.render(jm.chosen, dlg.spec(jm, 0.26), loader=lambda t, p: _Image.new("RGB", t), placed=small)
    M.render(jm.chosen, dlg.spec(jm, 1.0), loader=lambda t, p: _Image.new("RGB", t), placed=big)
    same = all(abs(a[1][0] / 0.26 - b[1][0]) < 40 and abs(a[1][2] / 0.26 - b[1][2]) < 40
               for a, b in zip(small, big)) and [a[0].path for a in small] == [b[0].path for b in big]
    check("saved page matches the preview", same and len(small) == len(jm.chosen))
    # a mosaic of tiny photos: quick preview from thumbnails, full quality only on saving
    dlg.mode.setCurrentIndex(dlg.mode.findData("shown"))
    dlg.per_cover.setValue(200)
    dlg.gap.setValue(0.5)
    t0 = time.perf_counter()
    dlg.rebuild()
    wait_for(dlg.icons_done, 30)
    took = time.perf_counter() - t0
    mosaic = dlg.montages[0]
    check("mosaic of every photo previews quickly", len(mosaic.chosen) >= 50 and took < 10,
          f"{len(mosaic.chosen)} photos in {took:.1f}s")
    shot(dlg, "9b_mosaic.png")
    # a photo mosaic: one photo recreated out of all the others
    dlg.mode.setCurrentIndex(dlg.mode.findData("mosaic"))
    dlg.cols.setValue(40)
    dlg.tint.setValue(20)
    dlg.gap.setValue(0)
    t0 = time.perf_counter()
    dlg.rebuild()
    wait_for(lambda: dlg.montages and dlg.montages[0].mosaic is not None
             and not (dlg.featurer and dlg.featurer.isRunning()), 60)
    pump(0.5)
    took = time.perf_counter() - t0
    pm = dlg.montages[0] if dlg.montages else None
    cv = dlg.preview
    check("photo mosaic: a photo rebuilt from the others",
          pm is not None and pm.mosaic is not None and dlg.target is not None
          and dlg.target.path not in [x.path for x in pm.chosen] and len(cv.boxes) >= 40 * 20,
          f"{len(cv.boxes)} tiles from {len(pm.chosen) if pm else 0} photos in {took:.1f}s")
    shot(dlg, "9c_photo_mosaic.png")
    if pm is not None and cv.boxes:
        drop = cv.boxes[len(cv.boxes) // 2][0]
        dlg.remove_photo(drop)
        pump(0.5)
        pm2 = dlg.montages[0]
        check("clicking a tile stops using that photo in the mosaic",
              drop.path not in {b[0].path for b in dlg.preview.boxes} and drop.path in pm2.excluded)
        dlg.undo_remove()
        pump(0.3)
        out2 = os.path.join(work, "mosaic")
        os.makedirs(out2)
        dlg.save_to(out2)
        ok = wait_for(lambda: dlg.saver is not None and dlg.saver.isFinished(), 120)
        files = sorted(os.listdir(out2))
        size = None
        if files:
            with _Image.open(os.path.join(out2, files[0])) as im:
                size = im.size
        check("photo mosaic saved at print resolution", ok and len(files) == 1
              and size == M.page_pixels("A4 landscape") and files[0].startswith("Mosaic - "),
              f"{files}, {size}")
    dlg.mode.setCurrentIndex(dlg.mode.findData("calendar"))
    dlg.reject()
    pump(0.3)


def _offline_checks(photos, lib, check, pump, wait_for, shot, window) -> None:
    """Unplug the 'drive' (rename the library), browse and pick photos for the photo book
    from the saved previews, then plug it back in and collect them at full size."""
    wait_for(lambda: photos.thumbs.pending_count() == 0, 60)
    photos.release_videos()
    count = len(photos.items)
    unplugged = lib + " (unplugged)"
    try:
        os.rename(lib, unplugged)
    except OSError as e:
        check("unplug the photo drive", False, str(e))
        return
    try:
        photos._check_drive()
        pump(0.3)
        check("drive unplugged: photos still listed", photos.is_offline and len(photos.items) == count
              and photos.drive_bar.isVisible(), f"{len(photos.items)} of {count}")
        photos.grid.setCurrentIndex(photos.model.index(0, 0))
        photos.open_viewer()
        ok = wait_for(lambda: photos.viewer.canvas.image() is not None, 10)
        check("drive unplugged: viewer shows the saved preview", ok)
        shot(window, "5d_photos_offline_viewer.png")
        photos.close_viewer()
        before = len(os.listdir(photos.book))
        picks = [m for m in photos.model.items if m.path not in photos.book_sources
                 and m.kind == "image"][:2]
        added = photos.copy_to_book(picks)
        check("drive unplugged: photos wait for the photo book",
              added == 2 and len(os.listdir(photos.book)) == before and photos.waiting_count() == 2,
              f"added {added}, waiting {photos.waiting_count()}")
        shot(window, "2b_photos_offline.png")
    finally:
        os.rename(unplugged, lib)
    photos._check_drive()
    wait_for(lambda: not photos.is_offline and photos.scan is not None and photos.scan.isFinished(), 60)
    pump(0.5)
    check("drive back: Collect is offered", photos.collect_btn.isVisible(),
          photos.drive_bar_label.text())
    collected = photos.collect_waiting()
    check("drive back: waiting photos collected at full size",
          collected == 2 and len(os.listdir(photos.book)) == before + 2 and photos.waiting_count() == 0,
          f"collected {collected}")


def _edit_checks(photos, tagged, work, check, pump, wait_for, shot, window) -> None:
    from .apps.photos import ops as ops_mod
    from .apps.photos.straighten import StraightenDialog
    from .apps.photos.thumbs import pil_to_qimage
    from .apps.photos.imaging import load_scaled

    photos.filter.clear()
    pump(0.3)
    m = photos.items[tagged]
    before = open(tagged, "rb").read()
    w0, h0 = m.width, m.height
    photos.grid.setCurrentIndex(photos.model.index(photos.model.row_of(tagged), 0))
    pump(0.1)
    photos._grid_action("rotate_cw")
    wait_for(lambda: photos.thumbs.peek(tagged) is not None, 15)
    thumb = photos.thumbs.peek(tagged)
    check("R rotates a photo right, losslessly", (m.width, m.height) == (h0, w0)
          and os.path.getsize(tagged) == len(before) and thumb is not None
          and thumb.width() < thumb.height(),
          f"{w0}x{h0} -> {m.width}x{m.height}, thumb {thumb.width() if thumb else 0}x{thumb.height() if thumb else 0}")
    photos._grid_action("rotate_ccw")
    pump(0.2)
    check("L turns it back exactly", open(tagged, "rb").read() == before and (m.width, m.height) == (w0, h0))

    dlg = StraightenDialog(pil_to_qimage(load_scaled(tagged, 1600)), m.name, photos)
    dlg.show()
    dlg.spin.setValue(4.5)
    pump(0.3)
    shot(dlg, "5c_straighten.png")
    ok = dlg.angle() == 4.5 and dlg.save_btn.isEnabled() and dlg.slider.value() == 45
    dlg.close()
    check("straighten window", ok, f"angle {dlg.angle()}")

    keep_bin = ops_mod._send2trash
    ops_mod._send2trash = None                  # self-test: keep the original in the test folder
    try:
        done = photos.straighten_current(m, angle=4.5)
    finally:
        ops_mod._send2trash = keep_bin
    pump(0.3)
    kept = [os.path.join(d, f) for d, _, fs in os.walk(os.path.dirname(tagged)) for f in fs
            if "before edit" in f]
    check("straighten saves the photo and keeps the original", done and m.width < w0
          and m.taken is not None and m.date_source == "exif" and len(kept) == 1
          and open(kept[0], "rb").read() == before,
          f"{w0} -> {m.width} px wide, original kept: {len(kept)}")


def _video_checks(photos, clip, check, pump, wait_for, shot, window) -> None:
    from PySide6.QtMultimedia import QMediaPlayer

    photos.filter.clear()
    pump(0.3)
    row = photos.model.row_of(clip)
    photos.grid.setCurrentIndex(photos.model.index(row, 0))
    pump(0.1)
    side = photos.side_player
    ok = wait_for(lambda: side.path == clip and side.player.duration() > 0, 15)
    check("video ready to play in the details panel", ok and photos.side_stack.currentWidget() is side,
          f"duration {side.player.duration()} ms, status {side.player.mediaStatus()}")
    side.toggle()
    ok = wait_for(lambda: side.player.position() > 300, 10)
    check("video plays in the details panel", ok, f"position {side.player.position()} ms")
    photos.open_viewer()
    pump(0.2)
    big = photos.viewer.player
    check("opening the big viewer stops the small player", side.path == "")
    ok = wait_for(lambda: big.path == clip and big.player.position() > 300, 15)
    check("video plays in the big viewer", ok and photos.viewer.stack.currentWidget() is big,
          f"position {big.player.position()} ms")
    shot(window, "5b_video_viewer.png")
    photos.viewer._space()
    pump(0.3)
    check("Space pauses the video",
          big.player.playbackState() != QMediaPlayer.PlaybackState.PlayingState)
    photos.close_viewer()
    pump(0.3)
    check("leaving the viewer lets go of the video", big.path == "")
    photos.release_videos()
    pump(0.3)
    moved = clip + ".moved"
    try:
        os.rename(clip, moved)
        os.rename(moved, clip)
        free = True
    except OSError as e:
        free = str(e)
    check("video file not left locked", free is True, str(free))


class _FakeImap:
    """Stands in for Gmail: answers in exactly the shapes Python's imaplib returns."""

    def __init__(self, messages):
        self.messages = messages

    def uid(self, cmd, *args):
        if cmd == "SEARCH":
            if args[0] == "SINCE":
                return "OK", [" ".join(str(u) for u in sorted(self.messages)).encode()]
            return "OK", [b"901" if "has:attachment" in args[1] else b""]
        out = []
        for n, u in enumerate((int(x) for x in args[0].split(",")), 1):
            if u not in self.messages:
                continue                       # like Gmail: unknown ids are simply skipped
            hdr, raw = self.messages[u]
            if "HEADER.FIELDS" in args[1]:
                out.append((f'{n} (X-GM-THRID {7000 + u} UID {u} RFC822.SIZE {len(raw)} INTERNALDATE '
                            f'"13-Nov-2026 10:00:00 +0000" BODY[HEADER.FIELDS (X)] {{{len(hdr)}}}'.encode(), hdr))
            else:
                out.append((f"{n} (UID {u} BODY[] {{{len(raw)}}}".encode(), raw))
            out.append(b")")
        return "OK", out

    def close(self):
        pass

    def logout(self):
        pass


def _fake_messages():
    from email.message import EmailMessage
    from email.utils import format_datetime
    out = {}
    specs = [(901, "Admiral <documents@admiral.com>", "Your home insurance policy documents",
              "Hello,\n\nYour premium is £312.40 and your policy renews on 5 January 2027.\n", True),
             (902, "Spotify <no-reply@spotify.com>", "Your Spotify payment receipt",
              "Thanks. We charged £11.99 to your card.\n", False)]
    for uid, sender, subject, text, attach in specs:
        msg = EmailMessage()
        msg["From"] = sender
        msg["To"] = "selftest@example.com"
        msg["Subject"] = subject
        msg["Date"] = format_datetime(datetime.now().astimezone() - timedelta(days=2))
        msg["Message-ID"] = f"<selftest-{uid}@example.com>"
        msg.set_content(text)
        if attach:
            msg.add_attachment(b"%PDF-1.4 self-test", maintype="application", subtype="pdf",
                               filename="Policy schedule.pdf")
        raw = msg.as_bytes()
        out[uid] = (raw.split(b"\n\n", 1)[0] + b"\n\n", raw)
    return out


def _mail_sync_checks(mail, work, check, pump, wait_for, expected) -> None:
    """Run the real sync machinery (background thread and all) against a stand-in Gmail."""
    from PySide6.QtCore import Qt

    from .apps.mail import view as view_mod
    from .apps.mail.imap_client import GmailClient

    messages = _fake_messages()

    class FakeClient(GmailClient):
        def connect(self):
            self.imap = _FakeImap(messages)
            self.folder, self.uidvalidity = '"[Google Mail]/All Mail"', "1"

    real = view_mod.GmailClient
    try:
        # dialogs open without errors
        d1 = view_mod.ConnectDialog("someone@gmail.com", 24, True, mail)
        d2 = view_mod.RulesDialog("Church", {"keywords": ["flower rota"], "senders": []}, mail)
        check("mail: dialogs build", d1.months.currentData() == 24
              and d2.result_rules() == {"keywords": ["flower rota"], "senders": []})
        d1.deleteLater()
        d2.deleteLater()

        # overview row -> the emails behind it -> back
        for i in range(mail.views.count()):
            if mail.views.item(i).data(Qt.ItemDataRole.UserRole) == "v:subs":
                mail.views.setCurrentRow(i)
        pump(0.3)
        mail.table.selectRow(0)
        pump(0.1)
        mail._row_activated()
        pump(0.3)
        drilled = mail.proxy.rowCount()
        mail._back()
        pump(0.2)
        check("mail: drill into a subscription and back", drilled == 8 and mail.proxy.rowCount() == 2,
              f"{drilled} emails, then {mail.proxy.rowCount()} rows")

        view_mod.GmailClient = FakeClient
        mail.password = "not-a-real-password"
        mail.sync()
        ok = wait_for(lambda: not mail._busy() and 901 in mail.by_uid, 30)
        m = mail.by_uid.get(901)
        check("mail: sync downloads and files new email", ok and m is not None
              and m.category == "insurance" and m.has_att and m.amount == 312.40
              and "renews on 5 January 2027" in m.snippet and mail.by_uid[902].category == "subscriptions",
              f"{m.category if m else None}, amount {m.amount if m else None}")
        check("mail: email deleted in Gmail disappears here", 1 not in mail.by_uid,
              f"{len(mail.by_uid)} left")
        check("mail: sync leaves the screen ready", not mail.progress.isVisible()
              and mail.sync_btn.isEnabled() and "last synced" in mail.account_label.text(),
              mail.account_label.text())

        mail._set_current(m)
        mail.load_full_text()
        ok = wait_for(lambda: 901 in mail.body_cache and not mail._busy(), 20)
        check("mail: load full text", ok and "£312.40" in mail.body.toPlainText(),
              mail.body.toPlainText()[:80])
        dest = os.path.join(work, "attachments")
        os.makedirs(dest)
        mail.save_attachments(dest, open_after=False)
        ok = wait_for(lambda: bool(os.listdir(dest)) and not mail._busy(), 20)
        files = os.listdir(dest)
        check("mail: save attachments", ok and len(files) == 1 and files[0].endswith("Policy schedule.pdf"),
              str(files))

        # Gmail unreachable: a clear message, and the screen recovers
        view_mod.GmailClient = lambda a, p: real(a, p, host="127.0.0.1", port=9)
        expected.append("Gmail")
        mail.sync()
        wait_for(lambda: not mail._busy(), 90)
        wait_for(lambda: "Gmail" not in expected, 10)
        check("mail: connection failure is reported and recovered from",
              "Gmail" not in expected and mail.sync_btn.isEnabled() and not mail.progress.isVisible())
    finally:
        view_mod.GmailClient = real


def _error_text(widget) -> str:
    """If a tool failed to start, the shell shows an error page; pull its text out."""
    try:
        from PySide6.QtWidgets import QPlainTextEdit
        box = widget.findChild(QPlainTextEdit) if widget is not None else None
        return box.toPlainText() if box is not None else "tool widget missing"
    except Exception as e:
        return str(e)
