"""The Montage window: pick options, preview every page, shuffle, save at print resolution."""
from __future__ import annotations

import logging
import os
from concurrent.futures import ThreadPoolExecutor
from collections import OrderedDict
from typing import List, Optional, Sequence, Tuple

from PIL import Image
from PySide6.QtCore import QPoint, QRectF, QSize, Qt, QThread, QTimer, QUrl, Signal
from PySide6.QtGui import QColor, QDesktopServices, QIcon, QPainter, QPen, QPixmap
from PySide6.QtWidgets import (QAbstractItemView, QApplication, QCheckBox, QComboBox, QDialog,
                               QDoubleSpinBox, QFileDialog, QFormLayout, QGroupBox, QHBoxLayout,
                               QLabel, QListWidget, QListWidgetItem, QMessageBox, QProgressBar,
                               QPushButton, QSpinBox, QSplitter, QToolTip, QVBoxLayout, QWidget)

from . import imaging, montage as M, photomosaic
from .meta import PhotoMeta, read_meta
from .viewer import ImageCanvas
from .thumbs import pil_to_qimage

log = logging.getLogger("hearth.photos.montage")

PREVIEW_SCALE = 0.26          # big preview: about 900 px wide for A4
ICON_SCALE = 0.07


class PreviewCanvas(ImageCanvas):
    """The big page preview. Point at a photo to see which one it is; click to take it off."""

    removed = Signal(object)                # the PhotoMeta clicked

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setMouseTracking(True)
        self.boxes: list = []               # (meta, (x, y, w, h)) in preview-image pixels
        self.hover = -1

    def set_page(self, image, boxes) -> None:
        self.boxes = list(boxes)
        self.hover = -1
        self.set_image(image)
        self.setCursor(Qt.CursorShape.PointingHandCursor if self.boxes else Qt.CursorShape.ArrowCursor)

    def set_image(self, image, message: str = "") -> None:
        if image is None:
            self.boxes, self.hover = [], -1
        super().set_image(image, message)

    def _frame(self):
        """Where the image sits in the widget, and how much it's scaled."""
        if self._image is None:
            return None
        iw, ih = self._image.width(), self._image.height()
        f = min(self.width() / iw, self.height() / ih)
        return (self.width() - iw * f) / 2, (self.height() - ih * f) / 2, f

    def box_at(self, pos: QPoint) -> int:
        fr = self._frame()
        if fr is None:
            return -1
        ox, oy, f = fr
        x, y = (pos.x() - ox) / f, (pos.y() - oy) / f
        for i, (_m, (bx, by, bw, bh)) in enumerate(self.boxes):
            if bx <= x < bx + bw and by <= y < by + bh:
                return i
        return -1

    def mouseMoveEvent(self, event) -> None:
        i = self.box_at(event.position().toPoint())
        if i != self.hover:
            self.hover = i
            self.update()
            if i >= 0:
                m = self.boxes[i][0]
                when = m.taken.strftime("%d %b %Y %H:%M") if m.taken else ""
                QToolTip.showText(event.globalPosition().toPoint(),
                                  f"{m.name}  {when}\nClick to take this photo off the page")
            else:
                QToolTip.hideText()
        super().mouseMoveEvent(event)

    def leaveEvent(self, event) -> None:
        if self.hover != -1:
            self.hover = -1
            self.update()
        super().leaveEvent(event)

    def mouseReleaseEvent(self, event) -> None:
        if event.button() == Qt.MouseButton.LeftButton:
            i = self.box_at(event.position().toPoint())
            if i >= 0:
                self.removed.emit(self.boxes[i][0])
                return
        super().mouseReleaseEvent(event)

    def paintEvent(self, event) -> None:
        super().paintEvent(event)
        fr = self._frame()
        if fr is None or not (0 <= self.hover < len(self.boxes)):
            return
        ox, oy, f = fr
        _m, (bx, by, bw, bh) = self.boxes[self.hover]
        r = QRectF(ox + bx * f, oy + by * f, bw * f, bh * f)
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.fillRect(r, QColor(0, 0, 0, 90))
        p.setPen(QPen(QColor("#ff5a4f"), 2))
        p.drawRect(r.adjusted(1, 1, -1, -1))
        size = max(12.0, min(28.0, min(r.width(), r.height()) * 0.35))
        c = r.center()
        p.drawLine(int(c.x() - size / 2), int(c.y() - size / 2), int(c.x() + size / 2), int(c.y() + size / 2))
        p.drawLine(int(c.x() + size / 2), int(c.y() - size / 2), int(c.x() - size / 2), int(c.y() + size / 2))
        p.end()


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


class FeatureThread(QThread):
    """Works out the colours of each photo (from its thumbnail) for photo mosaics."""

    progress = Signal(int, int)
    done = Signal()

    def __init__(self, metas: List[PhotoMeta], cache_dir, parent=None):
        super().__init__(parent)
        self.metas, self.cache_dir = metas, cache_dir
        self.result: dict = {}
        self.stop = False

    def run(self) -> None:
        def one(m: PhotoMeta):
            if self.stop:
                return m.path, None
            try:
                cached = imaging.find_cached(self.cache_dir, m.path, m.size, m.mtime)
                if cached is not None:
                    im = Image.open(cached)
                    im.draft("RGB", (64, 64))
                else:
                    im, _ = imaging.get_thumb(self.cache_dir, m.path, m.size, m.mtime)
                return m.path, photomosaic.features(im)
            except Exception:
                return m.path, None
        total = len(self.metas)
        with ThreadPoolExecutor(max_workers=max(2, min(8, os.cpu_count() or 4))) as pool:
            for i, (path, f) in enumerate(pool.map(one, self.metas), 1):
                if f is not None:
                    self.result[path] = f
                if i % 20 == 0 or i == total:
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
                 parent=None, current: Optional[PhotoMeta] = None):
        super().__init__(parent)
        self.setWindowTitle("Photo montage")
        self.resize(1400, 900)
        self.pool = [m for m in pool if m.kind == "image" and m.taken is not None]
        self.cache_dir = cache_dir
        self.settings = settings
        self.montages: List[M.Montage] = []
        self.removed: dict = {}            # page label -> photos clicked off it
        self._undo: List[Tuple[str, str]] = []
        self._thumb_cache: "OrderedDict[tuple, Image.Image]" = OrderedDict()
        self._thumb_bytes = 0
        self._icon_queue: List[int] = []
        self._icon_timer = QTimer(self)
        self._icon_timer.setInterval(0)
        self._icon_timer.timeout.connect(self._next_icon)
        self.analyser: Optional[AnalyseThread] = None
        self.saver: Optional[SaveThread] = None
        self.featurer: Optional[FeatureThread] = None
        self._features: dict = {}                  # photo -> its colours, for mosaics
        self._mosaic: Optional[photomosaic.Mosaic] = None
        self.target: Optional[PhotoMeta] = current if current is not None and current.kind == "image" \
            else None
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
        if len(years) > 1:
            self.year.addItem(f"All years {years[-1]}-{years[0]}  ({len(self.pool):,} photos)", 0)
            self.year.setItemData(0, "Each month's page uses that month's photos from every "
                                     "year, shared out evenly between the years.",
                                  Qt.ItemDataRole.ToolTipRole)
        for y in years:
            n = sum(1 for m in self.pool if m.taken.year == y)
            self.year.addItem(f"{y}  ({n:,} photos)", y)
        if len(years) > 1:
            self.year.setCurrentIndex(1)            # the latest year, until you choose otherwise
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

        self.mosaic_box = QGroupBox("Photo mosaic")
        fm = QFormLayout(self.mosaic_box)
        trow = QHBoxLayout()
        self.target_label = QLabel("")
        self.target_label.setWordWrap(True)
        self.target_btn = QPushButton("Choose…")
        self.target_btn.setToolTip("Pick the photo to recreate")
        self.target_btn.clicked.connect(lambda *_: self.choose_target())
        trow.addWidget(self.target_label, 1)
        trow.addWidget(self.target_btn)
        self.cols = QSpinBox()
        self.cols.setRange(10, 250)
        self.cols.setValue(int(opts.get("mosaic_cols", 70)))
        self.cols.setToolTip("How many little photos across the page. More = finer detail\n"
                             "and tinier photos (70 across on A4 is about 4 mm each).")
        self.tint = QSpinBox()
        self.tint.setRange(0, 70)
        self.tint.setSuffix(" %")
        self.tint.setValue(int(opts.get("mosaic_tint", 20)))
        self.tint.setToolTip("Blend a little of the original over the little photos, so the\n"
                             "picture shows more clearly. 0 = only your photos.")
        fm.addRow("Photo to recreate", trow)
        fm.addRow("Photos across", self.cols)
        fm.addRow("Original showing through", self.tint)
        mtip = QLabel("Every other photo shown in the browser becomes a tiny tile, placed where "
                      "its colours match. Click a tile in the preview to stop using that photo.")
        mtip.setWordWrap(True)
        mtip.setObjectName("muted")
        fm.addRow(mtip)
        lcol.addWidget(self.mosaic_box)

        look = QGroupBox("Look")
        f2 = QFormLayout(look)
        self.page = QComboBox()
        self.page.addItems(list(M.PAGES))
        self.page.setCurrentText(opts.get("page", "A4 landscape"))
        self.style = QComboBox()
        self.style.addItem("Collage - mixed sizes", "collage")
        self.style.addItem("Rows - whole photos, similar sizes", "justified")
        self.style.addItem("Even grid - equal boxes", "grid")
        self.style.setCurrentIndex(max(0, self.style.findData(opts.get("layout", "collage"))))
        self.style.setToolTip("Collage: some photos big, some small, each keeping its own shape. "
                              "Photos marked Keep tend to get the big spaces. Shuffle to rearrange.")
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
        self.avoid_similar = QCheckBox("One photo per moment - no bursts or retakes")
        self.avoid_similar.setToolTip("Shots taken within a few seconds of each other count as one "
                                      "moment, and so do similar shots of the same scene within "
                                      "two minutes. Only the best of each is used.")
        self.avoid_similar.setChecked(bool(opts.get("avoid_similar", True)))
        self.no_repeat = QCheckBox("Cover doesn't repeat the month pages' photos")
        self.no_repeat.setChecked(bool(opts.get("no_repeat", True)))
        tip = QLabel("Copies are always left out, and photos are spread across different days. "
                     "Mark favourites with K in the browser to make sure they're used (and big). "
                     "Click a photo in the preview to take it off the page; another takes its "
                     "place. Shuffle for a different selection.")
        tip.setWordWrap(True)
        tip.setObjectName("muted")
        f3.addWidget(self.prefer_keep)
        f3.addWidget(self.avoid_similar)
        f3.addWidget(self.no_repeat)
        f3.addWidget(tip)
        lcol.addWidget(pick)
        self.pick_box = pick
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
        self.preview = PreviewCanvas()
        self.preview.removed.connect(self.remove_photo)
        rcol.addWidget(self.preview, 1)
        prow = QHBoxLayout()
        self.page_info = QLabel("")
        self.page_info.setObjectName("muted")
        self.shuffle_one = QPushButton("Shuffle this page")
        self.shuffle_all = QPushButton("Shuffle all")
        self.undo_btn = QPushButton("Put back")
        self.undo_btn.setToolTip("Put back the last photo you clicked off")
        self.undo_btn.setEnabled(False)
        self.undo_btn.clicked.connect(lambda *_: self.undo_remove())
        prow.addWidget(self.page_info, 1)
        prow.addWidget(self.undo_btn)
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
        for w in (self.per_page, self.per_cover, self.gap, self.margin, self.cols, self.tint):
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
        self.year.setEnabled(mode not in ("shown", "mosaic"))
        self.per_page.setEnabled(mode in ("calendar", "months"))
        self.per_cover.setEnabled(mode in ("calendar", "year", "shown"))
        self.no_repeat.setEnabled(mode == "calendar")
        self.style.setEnabled(mode != "mosaic")
        self.mosaic_box.setVisible(mode == "mosaic")
        self.pick_box.setVisible(mode != "mosaic")
        self.titles.setEnabled(mode != "mosaic")
        for w in (self.year, self.per_page, self.per_cover, self.style, self.titles):  # not for mosaics
            w.setVisible(mode != "mosaic")
            label = self._form_label(w)
            if label is not None:
                label.setVisible(mode != "mosaic")
        self._show_target()

    def _form_label(self, w):
        form = w.parentWidget().layout() if w.parentWidget() else None
        return form.labelForField(w) if isinstance(form, QFormLayout) else None

    def _show_target(self) -> None:
        t = self.target
        if t is None:
            self.target_label.setText("None yet - click Choose…, or close this, click a photo "
                                      "in the browser and open Montage again")
        else:
            when = t.taken.strftime("%d %b %Y") if t.taken else ""
            self.target_label.setText(f"{t.name}  {when}")

    def choose_target(self) -> None:
        start = os.path.dirname(self.target.path) if self.target else (
            os.path.dirname(self.pool[0].path) if self.pool else "")
        path, _ = QFileDialog.getOpenFileName(
            self, "Photo to recreate", start,
            "Photos (*.jpg *.jpeg *.png *.heic *.heif *.webp *.tif *.tiff *.bmp)")
        if path:
            self.set_target(path)

    def set_target(self, path: str) -> None:
        known = {os.path.normcase(m.path): m for m in self.pool}
        meta = known.get(os.path.normcase(path))
        if meta is None:
            try:
                meta = read_meta(path)
            except Exception:
                meta = None
        if meta is None:
            return
        self.target = meta
        self._show_target()
        self.rebuild()

    def _remember(self) -> None:
        self.settings.set("montage", {
            "mode": self.mode.currentData(), "per_page": self.per_page.value(),
            "per_cover": self.per_cover.value(), "page": self.page.currentText(),
            "layout": self.style.currentData(), "gap": self.gap.value(),
            "margin": self.margin.value(), "background": self.background.currentText(),
            "titles": self.titles.isChecked(), "prefer_keep": self.prefer_keep.isChecked(),
            "avoid_similar": self.avoid_similar.isChecked(), "no_repeat": self.no_repeat.isChecked(),
            "mosaic_cols": self.cols.value(), "mosaic_tint": self.tint.value(),
        })

    def spec(self, mont: M.Montage, scale: float = 1.0) -> M.MontageSpec:
        return M.MontageSpec(page=self.page.currentText(), margin_mm=self.margin.value(),
                             gap_mm=self.gap.value(), background=self.background.currentText(),
                             style=self.style.currentData(), seed=mont.seed, mosaic=mont.mosaic,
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
        removed = self.removed
        mode = self.mode.currentData()
        year = self.year.currentData() or 0
        plans = M.plan(self.pool, mode, int(year))
        if mode == "mosaic":
            self._rebuild_mosaic(plans[0], seeds, removed)
            return
        used: set = set()
        # month pages first, so the cover can avoid repeating them
        order = sorted(range(len(plans)), key=lambda i: plans[i].label.endswith("Cover"))
        for i in order:
            p = plans[i]
            p.seed = seeds.get(p.label, 0)
            p.excluded = removed.setdefault(p.label, set())
            is_month = mode in ("calendar", "months") and not p.label.endswith("Cover")
            count = self.per_page.value() if is_month else self.per_cover.value()
            pool = [m for m in p.pool if m.path not in p.excluded]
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

    def _rebuild_mosaic(self, p: M.Montage, seeds: dict, removed: dict) -> None:
        if self.target is None:
            self.target = max(p.pool, key=lambda m: ((m.flag == 1), not m.name.lower().startswith(
                ("screenshot", "screen shot")), (m.width or 0) * (m.height or 0) > 2_000_000,
                m.sharp or 0.0), default=None)
            self._show_target()
        if self.target is None:
            self.montages = []
            self._fill_pages()
            return
        stem = os.path.splitext(self.target.name)[0]
        p.title, p.label = "", f"Mosaic - {stem}"
        p.seed = seeds.get(p.label, 0)
        p.excluded = removed.setdefault(p.label, set())
        tiles = [m for m in p.pool if m.path != self.target.path and m.path not in p.excluded]
        missing = [m for m in tiles if m.path not in self._features]   # None = couldn't be read
        if missing:
            self._measure_colours(missing)
            return
        if self._mosaic is None or self._mosaic.target != self.target.path:
            self._mosaic = photomosaic.Mosaic(self.target.path)
        mos = self._mosaic
        mos.cols, mos.tint = self.cols.value(), self.tint.value() / 100.0
        mos.tiles = {m.path: self._features[m.path] for m in tiles if self._features.get(m.path)}
        p.chosen = [m for m in tiles if m.path in mos.tiles]
        p.mosaic = mos
        self.montages = [p]
        self._fill_pages()

    def _measure_colours(self, missing: List[PhotoMeta]) -> None:
        if self.featurer is not None and self.featurer.isRunning():
            return
        self.status.setText(f"Measuring the colours of {len(missing):,} photos for the mosaic "
                            "(only needed once while this window is open)…")
        self.bar.setVisible(True)
        self.bar.setRange(0, len(missing))
        self.save_btn.setEnabled(False)
        self.featurer = FeatureThread(missing, self.cache_dir, self)
        self.featurer.progress.connect(lambda d, t: self.bar.setValue(d))
        self.featurer.done.connect(self._measured)
        self.featurer.start()

    def _measured(self) -> None:
        self.bar.setVisible(False)
        self.save_btn.setEnabled(True)
        if self.featurer is not None:
            self._features.update(self.featurer.result)
            for m in self.featurer.metas:            # unreadable ones: don't ask again
                self._features.setdefault(m.path, None)
        self.status.setText("")
        self.rebuild()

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

    def _render_preview(self, mont: M.Montage, scale: float, placed: Optional[list] = None) -> Image.Image:
        metas = {m.path: m for m in mont.chosen}
        if mont.mosaic is not None and self.target is not None:
            metas[self.target.path] = self.target

        def loader(target, path):
            return self._preview_image(metas[path], target)
        return M.render(mont.chosen, self.spec(mont, scale), loader=loader, workers=1, placed=placed)

    def remove_photo(self, meta: PhotoMeta) -> None:
        """Take a photo off the page you're looking at; another fills its place if there is one."""
        row = self.pages.currentRow()
        if not (0 <= row < len(self.montages)):
            return
        mont = self.montages[row]
        self.removed.setdefault(mont.label, set()).add(meta.path)
        self._undo.append((mont.label, meta.path))
        self.undo_btn.setEnabled(True)
        self.rebuild(keep_seeds=True)
        self.status.setText(f"Took {meta.name} off {mont.title or 'the page'}. "
                            "Put back brings it back.")

    def undo_remove(self) -> None:
        if not self._undo:
            return
        label, path = self._undo.pop()
        self.removed.get(label, set()).discard(path)
        self.undo_btn.setEnabled(bool(self._undo))
        for i, m in enumerate(self.montages):          # show the page it came from
            if m.label == label and i != self.pages.currentRow():
                self.pages.blockSignals(True)
                self.pages.setCurrentRow(i)
                self.pages.blockSignals(False)
        self.rebuild(keep_seeds=True)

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
                label = mont.title or ("Mosaic" if mont.mosaic is not None else "Montage")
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
            boxes: list = []
            self.preview.set_page(pil_to_qimage(self._render_preview(mont, PREVIEW_SCALE, boxes)), boxes)
        finally:
            QApplication.restoreOverrideCursor()
        if mont.mosaic is not None:
            mos = mont.mosaic
            used = len(set(mos._memo[next(iter(mos._memo))])) if mos._memo else 0
            self.page_info.setText(f"{self.target.name if self.target else ''} recreated from "
                                   f"{used:,} of {len(mont.chosen):,} photos, {mos.cols} across")
            return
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
        for t in (self.analyser, self.featurer, self.saver):
            if t is not None and t.isRunning():
                if isinstance(t, (AnalyseThread, FeatureThread)):
                    t.stop = True
                t.wait(60000)
        super().done(result)
