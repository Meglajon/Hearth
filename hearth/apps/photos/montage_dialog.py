"""The Montage window: pick options, preview every page, shuffle, save at print resolution."""
from __future__ import annotations

import logging
import os
from concurrent.futures import ThreadPoolExecutor
from collections import OrderedDict
from typing import List, Optional, Sequence, Tuple

from PIL import Image
from PySide6.QtCore import QSize, Qt, QThread, QTimer, QUrl, Signal
from PySide6.QtGui import QDesktopServices, QIcon, QPixmap
from PySide6.QtWidgets import (QAbstractItemView, QApplication, QCheckBox, QComboBox, QDialog,
                               QDoubleSpinBox, QFileDialog, QFormLayout, QGroupBox, QHBoxLayout,
                               QLabel, QListWidget, QListWidgetItem, QMessageBox, QProgressBar,
                               QPushButton, QSpinBox, QSplitter, QVBoxLayout, QWidget)

from . import imaging, montage as M
from .meta import PhotoMeta
from .panels import ImageCanvas
from .thumbs import pil_to_qimage

log = logging.getLogger("hearth.photos.montage")

PREVIEW_SCALE = 0.26          # big preview: about 900 px wide for A4
ICON_SCALE = 0.07


class AnalyseThread(QThread):
    """Works out sharpness and look-alike fingerprints for photos that don't have them yet."""

    progress = Signal(int, int)
    done = Signal()

    def __init__(self, metas: List[PhotoMeta], cache_dir, parent=None):
        super().__init__(parent)
        self.metas, self.cache_dir = metas, cache_dir
        self.stop = False

    def run(self) -> None:
        def one(m: PhotoMeta) -> None:
            if self.stop:
                return
            try:
                im, _ = imaging.get_thumb(self.cache_dir, m.path, m.size, m.mtime)
                m.sharp, m.dhash = imaging.analyse(im)
            except Exception:
                pass
        total = len(self.metas)
        with ThreadPoolExecutor(max_workers=max(2, min(8, os.cpu_count() or 4))) as pool:
            for i, _ in enumerate(pool.map(one, self.metas), 1):
                if i % 10 == 0 or i == total:
                    self.progress.emit(i, total)
                if self.stop:
                    break
        self.done.emit()


class SaveThread(QThread):
    """Draws each page at full print resolution and saves it."""

    progress = Signal(int, int, str)
    detail = Signal(str)
    finished_ok = Signal(list)
    failed = Signal(str)

    def __init__(self, jobs: List[Tuple[M.Montage, M.MontageSpec]], folder: str, parent=None):
        super().__init__(parent)
        self.jobs, self.folder = jobs, folder

    def run(self) -> None:
        saved = []
        try:
            for i, (mont, spec) in enumerate(self.jobs, 1):
                self.progress.emit(i - 1, len(self.jobs), mont.title or mont.label)
                name = mont.title or mont.label
                page = M.render(mont.chosen, spec, progress=lambda d, t, n=name, k=i: (
                    self.detail.emit(f"Making {n} at full print resolution: photo {d} of {t} "
                                     f"(page {k} of {len(self.jobs)})") if d % 10 == 0 or d == t else None))
                path = os.path.join(self.folder, f"{mont.label}.jpg")
                M.save(page, path)
                saved.append(path)
                self.progress.emit(i, len(self.jobs), mont.title or mont.label)
            self.finished_ok.emit(saved)
        except Exception as e:
            log.exception("Montage save failed")
            self.failed.emit(str(e))


class MontageDialog(QDialog):
    def __init__(self, pool: Sequence[PhotoMeta], source_text: str, cache_dir, settings,
                 parent=None):
        super().__init__(parent)
        self.setWindowTitle("Photo montage")
        self.resize(1400, 900)
        self.pool = [m for m in pool if m.kind == "image" and m.taken is not None]
        self.cache_dir = cache_dir
        self.settings = settings
        self.montages: List[M.Montage] = []
        self._thumb_cache: "OrderedDict[tuple, Image.Image]" = OrderedDict()
        self._thumb_bytes = 0
        self._icon_queue: List[int] = []
        self._icon_timer = QTimer(self)
        self._icon_timer.setInterval(0)
        self._icon_timer.timeout.connect(self._next_icon)
        self.analyser: Optional[AnalyseThread] = None
        self.saver: Optional[SaveThread] = None
        opts = settings.get("montage", {}) or {}

        outer = QHBoxLayout(self)
        split = QSplitter(Qt.Orientation.Horizontal)
        outer.addWidget(split)

        # ---- options
        left = QWidget()
        lcol = QVBoxLayout(left)
        lcol.setContentsMargins(4, 4, 8, 4)
        src = QLabel(source_text)
        src.setWordWrap(True)
        src.setObjectName("muted")
        lcol.addWidget(src)

        what = QGroupBox("What to make")
        f1 = QFormLayout(what)
        self.mode = QComboBox()
        for key, label in M.MODES:
            self.mode.addItem(label, key)
        self.mode.setCurrentIndex(max(0, self.mode.findData(opts.get("mode", "calendar"))))
        self.year = QComboBox()
        years = sorted({m.taken.year for m in self.pool}, reverse=True)
        for y in years:
            n = sum(1 for m in self.pool if m.taken.year == y)
            self.year.addItem(f"{y}  ({n:,} photos)", y)
        self.per_page = QSpinBox()
        self.per_page.setRange(1, 500)
        self.per_page.setValue(int(opts.get("per_page", 9)))
        self.per_page.setToolTip("The most photos on each month's page. A month with fewer\n"
                                 "good photos uses fewer, so they come out bigger.\n"
                                 "100 or more makes a mosaic of tiny photos.")
        self.per_cover = QSpinBox()
        self.per_cover.setRange(1, 1000)
        self.per_cover.setToolTip("The most photos on the cover (or the single page).\n"
                                  "Hundreds make a mosaic of the whole year.")
        self.per_cover.setValue(int(opts.get("per_cover", 20)))
        f1.addRow("Make", self.mode)
        f1.addRow("Year", self.year)
        f1.addRow("Most photos per month page", self.per_page)
        f1.addRow("Most photos on the cover / year page", self.per_cover)
        lcol.addWidget(what)

        look = QGroupBox("Look")
        f2 = QFormLayout(look)
        self.page = QComboBox()
        self.page.addItems(list(M.PAGES))
        self.page.setCurrentText(opts.get("page", "A4 landscape"))
        self.style = QComboBox()
        self.style.addItem("Rows - whole photos, barely trimmed", "justified")
        self.style.addItem("Even grid - equal boxes", "grid")
        self.style.setCurrentIndex(max(0, self.style.findData(opts.get("style", "justified"))))
        self.gap = QDoubleSpinBox()
        self.gap.setRange(0, 15)
        self.gap.setDecimals(1)
        self.gap.setSingleStep(0.5)
        self.gap.setToolTip("Around 0.5 mm suits mosaics of 100+ tiny photos.")
        self.gap.setSuffix(" mm")
        self.gap.setValue(float(opts.get("gap", 2.0)))
        self.margin = QDoubleSpinBox()
        self.margin.setRange(0, 30)
        self.margin.setSingleStep(1)
        self.margin.setSuffix(" mm")
        self.margin.setValue(float(opts.get("margin", 5.0)))
        self.background = QComboBox()
        self.background.addItems(list(M.BACKGROUNDS))
        self.background.setCurrentText(opts.get("background", "White"))
        self.titles = QCheckBox("Print the month / year on each page")
        self.titles.setChecked(bool(opts.get("titles", False)))
        f2.addRow("Page", self.page)
        f2.addRow("Layout", self.style)
        f2.addRow("Space between photos", self.gap)
        f2.addRow("Border", self.margin)
        f2.addRow("Background", self.background)
        f2.addRow(self.titles)
        lcol.addWidget(look)

        pick = QGroupBox("Choosing photos")
        f3 = QVBoxLayout(pick)
        self.prefer_keep = QCheckBox("Use photos marked Keep (✓) first")
        self.prefer_keep.setChecked(bool(opts.get("prefer_keep", True)))
        self.avoid_similar = QCheckBox("Never two look-alike shots")
        self.avoid_similar.setChecked(bool(opts.get("avoid_similar", True)))
        self.no_repeat = QCheckBox("Cover doesn't repeat the month pages' photos")
        self.no_repeat.setChecked(bool(opts.get("no_repeat", True)))
        tip = QLabel("Copies are always left out, and photos are spread across different days. "
                     "Mark favourites with K in the browser to make sure they're used, and "
                     "Shuffle for a different selection.")
        tip.setWordWrap(True)
        tip.setObjectName("muted")
        f3.addWidget(self.prefer_keep)
        f3.addWidget(self.avoid_similar)
        f3.addWidget(self.no_repeat)
        f3.addWidget(tip)
        lcol.addWidget(pick)
        lcol.addStretch(1)
        self.status = QLabel("")
        self.status.setWordWrap(True)
        self.bar = QProgressBar()
        self.bar.setVisible(False)
        lcol.addWidget(self.status)
        lcol.addWidget(self.bar)
        split.addWidget(left)

        # ---- previews
        right = QWidget()
        rcol = QVBoxLayout(right)
        rcol.setContentsMargins(8, 4, 4, 4)
        self.pages = QListWidget()
        self.pages.setViewMode(QListWidget.ViewMode.IconMode)
        self.pages.setFlow(QListWidget.Flow.LeftToRight)
        self.pages.setWrapping(False)
        self.pages.setMovement(QListWidget.Movement.Static)
        self.pages.setIconSize(QSize(170, 130))
        self.pages.setFixedHeight(190)
        self.pages.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.pages.setHorizontalScrollMode(QAbstractItemView.ScrollMode.ScrollPerPixel)
        rcol.addWidget(self.pages)
        self.preview = ImageCanvas()
        rcol.addWidget(self.preview, 1)
        prow = QHBoxLayout()
        self.page_info = QLabel("")
        self.page_info.setObjectName("muted")
        self.shuffle_one = QPushButton("Shuffle this page")
        self.shuffle_all = QPushButton("Shuffle all")
        prow.addWidget(self.page_info, 1)
        prow.addWidget(self.shuffle_one)
        prow.addWidget(self.shuffle_all)
        rcol.addLayout(prow)
        brow = QHBoxLayout()
        brow.addStretch(1)
        close = QPushButton("Close")
        self.save_btn = QPushButton("Save…")
        self.save_btn.setObjectName("primary")
        brow.addWidget(close)
        brow.addWidget(self.save_btn)
        rcol.addLayout(brow)
        split.addWidget(right)
        split.setSizes([420, 980])

        # ---- wiring
        self._timer = QTimer(self)
        self._timer.setSingleShot(True)
        self._timer.setInterval(250)
        self._timer.timeout.connect(self.rebuild)
        for w in (self.mode, self.year, self.page, self.style, self.background):
            w.currentIndexChanged.connect(lambda *_: self._changed())
        for w in (self.per_page, self.per_cover, self.gap, self.margin):
            w.valueChanged.connect(lambda *_: self._changed())
        for w in (self.titles, self.prefer_keep, self.avoid_similar, self.no_repeat):
            w.toggled.connect(lambda *_: self._changed())
        self.pages.currentRowChanged.connect(lambda *_: self._show_selected())
        self.shuffle_one.clicked.connect(lambda *_: self.shuffle(all_pages=False))
        self.shuffle_all.clicked.connect(lambda *_: self.shuffle(all_pages=True))
        self.save_btn.clicked.connect(lambda *_: self.save())
        close.clicked.connect(lambda *_: self.reject())
        self._sync_enabled()

        if not self.pool:
            self.status.setText("There are no photos to use. Close this, show some photos in "
                                "the browser (or select them), then try again.")
            self.save_btn.setEnabled(False)
            return
        missing = [m for m in self.pool if not m.dhash]
        if missing:
            self._analyse(missing)
        else:
            QTimer.singleShot(0, self.rebuild)

    # ================================================================ options
    def _changed(self) -> None:
        self._sync_enabled()
        self._remember()
        self._timer.start()

    def _sync_enabled(self) -> None:
        mode = self.mode.currentData()
        self.year.setEnabled(mode != "shown")
        self.per_page.setEnabled(mode in ("calendar", "months"))
        self.per_cover.setEnabled(mode in ("calendar", "year", "shown"))
        self.no_repeat.setEnabled(mode == "calendar")

    def _remember(self) -> None:
        self.settings.set("montage", {
            "mode": self.mode.currentData(), "per_page": self.per_page.value(),
            "per_cover": self.per_cover.value(), "page": self.page.currentText(),
            "style": self.style.currentData(), "gap": self.gap.value(),
            "margin": self.margin.value(), "background": self.background.currentText(),
            "titles": self.titles.isChecked(), "prefer_keep": self.prefer_keep.isChecked(),
            "avoid_similar": self.avoid_similar.isChecked(), "no_repeat": self.no_repeat.isChecked(),
        })

    def spec(self, mont: M.Montage, scale: float = 1.0) -> M.MontageSpec:
        return M.MontageSpec(page=self.page.currentText(), margin_mm=self.margin.value(),
                             gap_mm=self.gap.value(), background=self.background.currentText(),
                             style=self.style.currentData(),
                             title=mont.title if self.titles.isChecked() else "", scale=scale)

    # ================================================================ analysis
    def _analyse(self, missing: List[PhotoMeta]) -> None:
        self.status.setText(f"Checking {len(missing):,} photos for look-alikes and sharpness "
                            "(only needed once)…")
        self.bar.setVisible(True)
        self.bar.setRange(0, len(missing))
        self.save_btn.setEnabled(False)
        self.analyser = AnalyseThread(missing, self.cache_dir, self)
        self.analyser.progress.connect(lambda d, t: self.bar.setValue(d))
        self.analyser.done.connect(self._analysed)
        self.analyser.start()

    def _analysed(self) -> None:
        self.bar.setVisible(False)
        self.save_btn.setEnabled(True)
        self.status.setText("")
        self.analysed_metas = list(self.analyser.metas) if self.analyser else []
        self.rebuild()

    # ================================================================ choosing & previews
    def rebuild(self, keep_seeds: bool = True) -> None:
        seeds = {m.label: m.seed for m in self.montages} if keep_seeds else {}
        mode = self.mode.currentData()
        year = self.year.currentData() or 0
        plans = M.plan(self.pool, mode, int(year))
        used: set = set()
        # month pages first, so the cover can avoid repeating them
        order = sorted(range(len(plans)), key=lambda i: plans[i].label.endswith("Cover"))
        for i in order:
            p = plans[i]
            p.seed = seeds.get(p.label, 0)
            is_month = mode in ("calendar", "months") and not p.label.endswith("Cover")
            count = self.per_page.value() if is_month else self.per_cover.value()
            pool = p.pool
            if p.label.endswith("Cover") and self.no_repeat.isChecked():
                fresh = [m for m in pool if m.path not in used]
                if len(fresh) >= count:
                    pool = fresh
            p.chosen = M.choose(pool, count, seed=p.seed,
                                prefer_keep=self.prefer_keep.isChecked(),
                                avoid_similar=self.avoid_similar.isChecked())
            used.update(m.path for m in p.chosen)
        self.montages = plans
        self._fill_pages()

    def _preview_image(self, m: PhotoMeta, target: Tuple[int, int]) -> Image.Image:
        """A small copy of a photo for previews: from the thumbnail cache, kept in memory.

        Previews never open the original photos, which is what keeps them quick even
        with hundreds of photos on a page; only Save does that.
        """
        bucket = 120 if max(target) <= 100 else (240 if max(target) <= 200 else 400)
        key = (m.path, bucket)
        im = self._thumb_cache.get(key)
        if im is not None:
            self._thumb_cache.move_to_end(key)
            return im
        cached = imaging.find_cached(self.cache_dir, m.path, m.size, m.mtime)
        if cached is not None:
            im = Image.open(cached)
            im.draft("RGB", (bucket, bucket))              # decode JPEG at reduced size
            im = im.convert("RGB")
        else:
            im, _ = imaging.get_thumb(self.cache_dir, m.path, m.size, m.mtime)
        if max(im.size) > bucket:
            im.thumbnail((bucket, bucket), Image.Resampling.BILINEAR)
        self._thumb_cache[key] = im
        self._thumb_bytes += im.width * im.height * 3
        while self._thumb_bytes > 250_000_000 and len(self._thumb_cache) > 1:
            _k, old = self._thumb_cache.popitem(last=False)
            self._thumb_bytes -= old.width * old.height * 3
        return im

    def _render_preview(self, mont: M.Montage, scale: float) -> Image.Image:
        metas = {m.path: m for m in mont.chosen}

        def loader(target, path):
            return self._preview_image(metas[path], target)
        return M.render(mont.chosen, self.spec(mont, scale), loader=loader, workers=1)

    def _fill_pages(self) -> None:
        QApplication.setOverrideCursor(Qt.CursorShape.WaitCursor)
        try:
            row = max(0, self.pages.currentRow())
            self.pages.blockSignals(True)
            self.pages.clear()
            empty = 0
            for mont in self.montages:
                n = len(mont.chosen)
                empty += n == 0
                label = mont.title or "Montage"
                self.pages.addItem(QListWidgetItem(f"{label}\n{n} photo{'s' if n != 1 else ''}"))
            self.pages.blockSignals(False)
            self.pages.setCurrentRow(min(row, self.pages.count() - 1))
            self._show_selected()                          # the page you're looking at first
            # then the little page pictures, one at a time so the window stays responsive
            self._icon_queue = [i for i, m in enumerate(self.montages) if m.chosen]
            self._icon_timer.start()
            total = sum(len(m.chosen) for m in self.montages)
            what = f"{len(self.montages)} page{'s' if len(self.montages) != 1 else ''}"
            text = f"{what}, {total} photos in all."
            if empty:
                text += f" {empty} page{'s have' if empty != 1 else ' has'} no photos for that " \
                        "month - check the filters in the browser, or the year."
            self.status.setText(text)
            n_save = sum(1 for m in self.montages if m.chosen)
            self.save_btn.setText(f"Save {n_save} image{'s' if n_save != 1 else ''}…")
            self.save_btn.setEnabled(n_save > 0)
        finally:
            QApplication.restoreOverrideCursor()

    def _next_icon(self) -> None:
        if not self._icon_queue:
            self._icon_timer.stop()
            return
        i = self._icon_queue.pop(0)
        if i < len(self.montages) and i < self.pages.count():
            pix = QPixmap.fromImage(pil_to_qimage(self._render_preview(self.montages[i], ICON_SCALE)))
            self.pages.item(i).setIcon(QIcon(pix))

    def icons_done(self) -> bool:
        return not self._icon_queue

    def _show_selected(self) -> None:
        row = self.pages.currentRow()
        if not (0 <= row < len(self.montages)):
            self.preview.set_image(None, "")
            return
        mont = self.montages[row]
        if not mont.chosen:
            self.preview.set_image(None, f"No photos for {mont.title or 'this page'}")
            self.page_info.setText("")
            return
        QApplication.setOverrideCursor(Qt.CursorShape.WaitCursor)
        try:
            self.preview.set_image(pil_to_qimage(self._render_preview(mont, PREVIEW_SCALE)))
        finally:
            QApplication.restoreOverrideCursor()
        days = len({m.taken.date() for m in mont.chosen})
        keeps = sum(1 for m in mont.chosen if m.flag == 1)
        self.page_info.setText(
            f"{mont.title or 'Montage'}: {len(mont.chosen)} of {len(mont.pool):,} photos available, "
            f"from {days} different day{'s' if days != 1 else ''}"
            + (f", {keeps} marked Keep" if keeps else ""))

    def shuffle(self, all_pages: bool) -> None:
        row = self.pages.currentRow()
        for i, mont in enumerate(self.montages):
            if all_pages or i == row:
                mont.seed += 1
        self.rebuild(keep_seeds=True)

    # ================================================================ saving
    def save(self) -> None:
        jobs = [(m, self.spec(m, 1.0)) for m in self.montages if m.chosen]
        if not jobs:
            return
        start = self.settings.get("montage_folder", "") or os.path.join(
            os.path.expanduser("~"), "Pictures")
        folder = QFileDialog.getExistingDirectory(self, "Save the montages in…", start)
        if not folder:
            return
        self.settings.set("montage_folder", folder)
        self.save_to(folder, ask=True)

    def save_to(self, folder: str, ask: bool = False) -> None:
        jobs = [(m, self.spec(m, 1.0)) for m in self.montages if m.chosen]
        clashes = [m.label for m, _ in jobs if os.path.exists(os.path.join(folder, f"{m.label}.jpg"))]
        if clashes and ask:
            answer = QMessageBox.question(
                self, "Photo montage", f"{len(clashes)} of these already exist in that folder "
                f"(e.g. {clashes[0]}.jpg). Replace them?",
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No)
            if answer != QMessageBox.StandardButton.Yes:
                return
        self.save_btn.setEnabled(False)
        self.bar.setVisible(True)
        self.bar.setRange(0, len(jobs))
        self.saver = SaveThread(jobs, folder, self)
        self.saver.progress.connect(self._save_progress)
        self.saver.detail.connect(self.status.setText)
        self.saver.finished_ok.connect(lambda paths, f=folder: self._saved(paths, f))
        self.saver.failed.connect(self._save_failed)
        self.saver.start()

    def _save_progress(self, done: int, total: int, title: str) -> None:
        self.bar.setValue(done)
        if done < total:
            self.status.setText(f"Making {title} at full print resolution… ({done + 1} of {total})")

    def _saved(self, paths: List[str], folder: str) -> None:
        self.bar.setVisible(False)
        self.save_btn.setEnabled(True)
        w, h = M.page_pixels(self.page.currentText())
        self.status.setText(f"Saved {len(paths)} image{'s' if len(paths) != 1 else ''} "
                            f"({w} x {h} pixels, 300 dpi) in {folder}")
        self.last_saved = paths
        if not getattr(self, "quiet", False):
            QDesktopServices.openUrl(QUrl.fromLocalFile(folder))

    def _save_failed(self, message: str) -> None:
        self.bar.setVisible(False)
        self.save_btn.setEnabled(True)
        QMessageBox.warning(self, "Photo montage", f"Saving stopped: {message}")

    def done(self, result: int) -> None:
        for t in (self.analyser, self.saver):
            if t is not None and t.isRunning():
                if isinstance(t, AnalyseThread):
                    t.stop = True
                t.wait(60000)
        super().done(result)
