"""The Photos tool: browse fast, filter hard, mark, delete safely, build photo books."""
from __future__ import annotations

import logging
import os
import shutil
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from datetime import datetime
from typing import Callable, Dict, List, Optional, Set, Tuple

from PySide6.QtCore import (QItemSelection, QItemSelectionModel, QPoint, Qt, QThread, QTimer, QUrl,
                            Signal)
from PySide6.QtGui import QDesktopServices, QImage, QTransform
from PySide6.QtWidgets import (QAbstractItemView, QApplication, QCheckBox, QComboBox, QFileDialog,
                               QFrame, QHBoxLayout, QInputDialog, QLabel, QLineEdit, QMenu,
                               QMessageBox, QProgressBar, QProgressDialog, QPushButton, QSlider,
                               QSplitter, QStackedWidget, QToolButton, QVBoxLayout, QWidget)

from ...core.layout import ElidedLabel, flow_bar, keep_together
from ...core.paths import pictures_dir
from . import dupes, edit, filters, imaging, montage, ops
from .catalog import Catalog
from .filters import distance_m
from .grid import TILE_DEFAULT, TILE_MAX, TILE_MIN, GridView, PhotoDelegate, PhotoModel
from .meta import PhotoMeta, iter_media, read_meta
from .panels import FilterPanel, WorkPattern, WorkPatternDialog
from .viewer import ImageCanvas, Viewer
from .straighten import StraightenDialog
from .thumbs import ThumbStore, pil_to_qimage
from .video import VIDEO_OK, VideoPlayer

log = logging.getLogger("hearth.photos")

SORTS = ["Oldest first", "Newest first", "File name", "Largest first", "Blurriest first"]

SHORTCUTS_HELP = """<b>In the grid</b><br>
Arrow keys - move &nbsp;·&nbsp; Shift+arrows / Shift+click - select a range &nbsp;·&nbsp; Ctrl+click - add to selection<br>
Ctrl+A - select everything shown<br>
<b>X</b> or Delete - mark Reject &nbsp;·&nbsp; <b>K</b> or P - mark Keep &nbsp;·&nbsp; <b>U</b> - clear the mark<br>
<b>C</b> - copy to the current photo book<br>
<b>R</b> / <b>L</b> - rotate right / left (lossless for phone photos) &nbsp;·&nbsp; <b>S</b> - straighten…<br>
Space, Enter or double-click - open the big viewer &nbsp;·&nbsp; <b>O</b> - open in your default app<br>
Ctrl + mouse wheel, or Ctrl + / Ctrl - &nbsp;- change thumbnail size<br><br>
<b>In the big viewer</b><br>
← → or mouse wheel - previous / next &nbsp;·&nbsp; X, K, U, C - as above, then moves to the next photo<br>
Esc or Enter - back to the grid<br><br>
Nothing is deleted until you press <b>Delete rejected…</b>, and then files go to the Recycle Bin."""


def human_size(n: float) -> str:
    for unit in ("bytes", "KB", "MB", "GB"):
        if n < 1024 or unit == "GB":
            return f"{n:,.0f} {unit}" if unit in ("bytes", "KB") else f"{n:,.1f} {unit}"
        n /= 1024
    return f"{n:,.1f} GB"


def run_chunked(parent, title: str, items: list, step: Callable[[list], None], chunk: int = 8) -> bool:
    """Run step() over items in small chunks with a progress dialog. False if cancelled."""
    if not items:
        return True
    dlg = QProgressDialog(title, "Cancel", 0, len(items), parent)
    dlg.setWindowTitle("Hearth")
    dlg.setWindowModality(Qt.WindowModality.WindowModal)
    dlg.setMinimumDuration(500)
    cancelled = False
    for i in range(0, len(items), chunk):
        if dlg.wasCanceled():
            cancelled = True
            break
        step(items[i:i + chunk])
        dlg.setValue(min(i + chunk, len(items)))
        QApplication.processEvents()
    dlg.setValue(len(items))
    dlg.close()
    return not cancelled


class ScanThread(QThread):
    """Lists the folder, then reads metadata for files the catalog doesn't know yet."""

    # every signal carries the scan's token, so results from a superseded scan are ignored
    listed = Signal(int, object)          # {path: (size, mtime)}
    batch = Signal(int, object)           # [PhotoMeta]
    progress = Signal(int, int, int)
    done = Signal(int)

    def __init__(self, token: int, root: str, known: Dict[str, Tuple[int, float]],
                 recursive: bool, signatures: Optional[Dict[tuple, PhotoMeta]] = None, parent=None):
        super().__init__(parent)
        self.token = token
        self.signatures = signatures or {}
        self.reused = 0
        self.root, self.known, self.recursive = root, known, recursive
        self._stop = False

    def stop(self) -> None:
        self._stop = True

    def _details(self, f: Tuple[str, int, float]) -> PhotoMeta:
        path, size, mtime = f
        known = self.signatures.get((os.path.basename(path).lower(), size))
        if known is not None:           # same photo already read elsewhere: no need to open it
            self.reused += 1
            return replace(known, path=path, size=size, mtime=mtime, flag=0)
        return read_meta(path, size, mtime)

    def run(self) -> None:
        try:
            files: Dict[str, Tuple[int, float]] = {}
            for path, size, mtime in iter_media(self.root, self.recursive):
                if self._stop:
                    return
                files[path] = (size, mtime)
            self.listed.emit(self.token, files)
            todo = [(p, s, t) for p, (s, t) in files.items() if self.known.get(p) != (s, t)]
            total = len(todo)
            self.progress.emit(self.token, 0, total)
            workers = max(2, min(8, os.cpu_count() or 4))
            step = 64
            with ThreadPoolExecutor(max_workers=workers) as pool:
                for i in range(0, total, step):
                    if self._stop:
                        return
                    metas = list(pool.map(self._details, todo[i:i + step]))
                    self.batch.emit(self.token, metas)
                    self.progress.emit(self.token, min(i + step, total), total)
        except Exception:
            log.exception("Scan failed for %s", self.root)
        finally:
            if not self._stop:
                self.done.emit(self.token)


class PhotosWidget(QWidget):
    def __init__(self, ctx, parent=None):
        super().__init__(parent)
        self.ctx = ctx
        self.settings = ctx.settings
        self.catalog = Catalog(ctx.data_dir / "catalog.sqlite")
        self.thumbs = ThumbStore(ctx.data_dir / "thumbs", self)
        self.pattern = WorkPattern(self.settings)

        self.root = ""
        self.items: Dict[str, PhotoMeta] = {}
        self.scan: Optional[ScanThread] = None
        self.book = ""
        self.book_sources: Set[str] = set()
        self.groups: Optional[Dict[str, Tuple[int, int]]] = None
        self.group_list: List[List[PhotoMeta]] = []
        self.viewer_row = -1
        self._viewer_dirty = False
        self._analysis_dirty = False
        self._scan_total = 0
        self._scan_token = 0
        self._cached: Dict[str, PhotoMeta] = {}
        self._was_preparing = False
        self.last_delete_report = ([], [], "")

        self._build_ui()
        self._wire()

        self._refresh_timer = QTimer(self)
        self._refresh_timer.setSingleShot(True)
        self._refresh_timer.setInterval(120)
        self._refresh_timer.timeout.connect(self._refresh)
        self._zoom_target = self.delegate.tile
        self._zoom_timer = QTimer(self)
        self._zoom_timer.setSingleShot(True)
        self._zoom_timer.setInterval(30)
        self._zoom_timer.timeout.connect(self._apply_zoom)
        self._smooth_timer = QTimer(self)
        self._smooth_timer.setSingleShot(True)
        self._smooth_timer.setInterval(170)
        self._smooth_timer.timeout.connect(self._zoom_settled)
        self._preview_timer = QTimer(self)
        self._preview_timer.setSingleShot(True)
        self._preview_timer.setInterval(90)
        self._preview_timer.timeout.connect(self._request_viewer_preview)
        self._bg_timer = QTimer(self)            # refreshes while a folder is still loading
        self._bg_timer.setSingleShot(True)
        self._bg_timer.setInterval(900)
        self._bg_timer.timeout.connect(self._background_refresh)
        self._side_video_timer = QTimer(self)
        self._side_video_timer.setSingleShot(True)
        self._side_video_timer.setInterval(200)
        self._side_video_timer.timeout.connect(self._load_side_video)
        self._house_timer = QTimer(self)
        self._house_timer.setInterval(1500)
        self._house_timer.timeout.connect(self._housekeeping)
        self._house_timer.start()

        self._load_books()
        last = self.settings.get("last_root", "")
        if last and os.path.isdir(last):
            QTimer.singleShot(0, lambda: self.open_folder(last))

    # ================================================================ UI
    def _build_ui(self) -> None:
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)
        self.pages = QStackedWidget()
        outer.addWidget(self.pages)

        browser = QWidget()
        col = QVBoxLayout(browser)
        col.setContentsMargins(0, 0, 0, 0)
        col.setSpacing(0)

        # ---- toolbar
        # buttons wrap onto a second row on a small screen instead of pushing the
        # window wider than the screen
        bar, row = flow_bar("toolbar")
        self.open_btn = QPushButton("Open folder…")
        self.open_btn.setObjectName("primary")
        self.recent_btn = QToolButton()
        self.recent_btn.setText("Recent ▾")
        self.recent_btn.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
        self.recent_menu = QMenu(self.recent_btn)
        self.recent_btn.setMenu(self.recent_menu)
        self.subfolders = QCheckBox("Include subfolders")
        self.subfolders.setChecked(bool(self.settings.get("recursive", True)))
        self.rescan_btn = QPushButton("Rescan")
        self.folder_label = ElidedLabel("No folder open", max_width=340)
        self.folder_label.setObjectName("muted")
        self.progress = QProgressBar()
        self.progress.setFixedWidth(150)
        self.progress.setVisible(False)
        self.search = QLineEdit()
        self.search.setPlaceholderText("Search file names…")
        self.search.setClearButtonEnabled(True)
        self.search.setFixedWidth(190)
        self.sort = QComboBox()
        self.sort.addItems(SORTS)
        self.sort.setCurrentIndex(int(self.settings.get("sort", 0)))
        self.zoom = QSlider(Qt.Orientation.Horizontal)
        self.zoom.setRange(TILE_MIN, TILE_MAX)
        self.zoom.setFixedWidth(170)
        self.zoom.setToolTip("Thumbnail size (Ctrl + mouse wheel)")
        row.addWidget(self.open_btn)
        row.addWidget(self.recent_btn)
        row.addWidget(self.subfolders)
        row.addWidget(self.rescan_btn)
        row.addWidget(self.folder_label)
        row.addWidget(self.progress)
        self.show_filters = QPushButton("Filters")
        self.show_details = QPushButton("Details")
        for b, key, tip in ((self.show_filters, "show_filters", "Show or hide the filter panel"),
                            (self.show_details, "show_details", "Show or hide the details panel")):
            b.setCheckable(True)
            b.setChecked(bool(self.settings.get(key, True)))
            b.setToolTip(tip + " to give the photos more room")
            row.addWidget(b)
        row.addWidget(self.search)
        row.addWidget(self.sort)
        row.addWidget(keep_together(QLabel("Size"), self.zoom))
        col.addWidget(bar)

        # ---- results banner (duplicates / similar)
        self.banner = QFrame()
        self.banner.setObjectName("banner")
        brow = QHBoxLayout(self.banner)
        brow.setContentsMargins(10, 6, 10, 6)
        self.banner_label = QLabel()
        self.banner_reject = QPushButton("Reject all but the best in each group")
        self.banner_close = QPushButton("Close results")
        brow.addWidget(self.banner_label, 1)
        brow.addWidget(self.banner_reject)
        brow.addWidget(self.banner_close)
        self.banner.setVisible(False)
        col.addWidget(self.banner)

        # ---- main area
        split = QSplitter(Qt.Orientation.Horizontal)
        self.filter = FilterPanel(self.pattern)
        split.addWidget(self.filter)

        self.model = PhotoModel(self)
        self.delegate = PhotoDelegate(self.thumbs, self)
        self.delegate.tile = int(self.settings.get("tile", TILE_DEFAULT))
        self.delegate.show_captions = bool(self.settings.get("captions", True))
        self.grid = GridView()
        self.grid.setModel(self.model)
        self.grid.setItemDelegate(self.delegate)
        self.grid.setGridSize(self.delegate.cell_size())
        self.grid.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.zoom.setValue(self.delegate.tile)

        self.empty = QWidget()
        ecol = QVBoxLayout(self.empty)
        ecol.addStretch(1)
        hint = QLabel("Open a folder of photos to get started")
        hint.setObjectName("h2")
        hint.setAlignment(Qt.AlignmentFlag.AlignCenter)
        sub = QLabel("Nothing is changed or deleted until you say so.\n"
                     "Deleted photos go to the Recycle Bin.")
        sub.setObjectName("muted")
        sub.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.empty_open = QPushButton("Open folder…")
        self.empty_open.setObjectName("primary")
        self.empty_open.setFixedWidth(160)
        ecol.addWidget(hint)
        ecol.addWidget(sub)
        erow = QHBoxLayout()
        erow.addStretch(1)
        erow.addWidget(self.empty_open)
        erow.addStretch(1)
        ecol.addLayout(erow)
        ecol.addStretch(2)
        self.centre = QStackedWidget()
        self.centre.addWidget(self.empty)
        self.centre.addWidget(self.grid)
        split.addWidget(self.centre)

        info = QWidget()
        self.info_panel = info
        info.setMinimumWidth(230)
        info.setMaximumWidth(380)
        icol = QVBoxLayout(info)
        icol.setContentsMargins(8, 8, 8, 8)
        self.side_canvas = ImageCanvas()
        self.side_stack = QStackedWidget()
        self.side_stack.setFixedHeight(290)
        self.side_stack.addWidget(self.side_canvas)
        self.side_player = None
        if VIDEO_OK:
            self.side_player = VideoPlayer(compact=True)
            self.side_player.failed.connect(self._side_video_failed)
            self.side_stack.addWidget(self.side_player)
        self.info_label = QLabel("Select a photo to see its details.")
        self.info_label.setWordWrap(True)
        self.info_label.setTextFormat(Qt.TextFormat.RichText)
        self.info_label.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        self.info_label.setAlignment(Qt.AlignmentFlag.AlignTop | Qt.AlignmentFlag.AlignLeft)
        self.ext_btn = QPushButton("Open in default app (O)")
        self.reveal_btn = QPushButton("Show in folder")
        self.map_btn = QPushButton("Show on map")
        turn = QHBoxLayout()
        self.side_left = QPushButton("⟲ Rotate left")
        self.side_left.setToolTip("Turn the selected photos a quarter turn anticlockwise (L)")
        self.side_right = QPushButton("Rotate right ⟳")
        self.side_right.setToolTip("Turn the selected photos a quarter turn clockwise (R)")
        turn.addWidget(self.side_left)
        turn.addWidget(self.side_right)
        icol.addWidget(self.side_stack)
        icol.addLayout(turn)
        icol.addWidget(self.info_label, 1)
        icol.addWidget(self.ext_btn)
        icol.addWidget(self.reveal_btn)
        icol.addWidget(self.map_btn)
        split.addWidget(info)
        split.setStretchFactor(0, 0)
        split.setStretchFactor(1, 1)
        split.setStretchFactor(2, 0)
        split.setSizes([335, 965, 250])
        self.filter.setVisible(self.show_filters.isChecked())
        info.setVisible(self.show_details.isChecked())
        # a bar that only shows while a filter is on, so it's always obvious - and quick
        # to undo - why photos are missing
        self.filter_bar = QWidget()
        self.filter_bar.setObjectName("filterBar")
        self.filter_bar.setStyleSheet("#filterBar { background: #3a3220; border-radius: 4px; }")
        fb = QHBoxLayout(self.filter_bar)
        fb.setContentsMargins(10, 3, 4, 3)
        self.filter_bar_label = QLabel("")
        self.filter_bar_label.setStyleSheet("color: #f0d9a0;")
        self.filter_bar_clear = QPushButton("Clear all filters")
        self.filter_bar_clear.clicked.connect(lambda *_: self.filter.clear())
        fb.addWidget(self.filter_bar_label, 1)
        fb.addWidget(self.filter_bar_clear)
        self.filter_bar.setVisible(False)
        col.addWidget(self.filter_bar)
        col.addWidget(split, 1)

        # ---- status line + action bar
        self.count_label = QLabel("")
        self.count_label.setContentsMargins(10, 4, 10, 4)
        self.count_label.setObjectName("muted")
        col.addWidget(self.count_label)

        act, arow = flow_bar("actionbar", (8, 6, 8, 8))
        self.keep_btn = QPushButton("✓ Keep (K)")
        self.keep_btn.setObjectName("keep")
        self.reject_btn = QPushButton("✕ Reject (X)")
        self.reject_btn.setObjectName("reject")
        self.clear_btn = QPushButton("Clear mark (U)")
        self.rotate_left_btn = QPushButton("⟲")
        self.rotate_left_btn.setToolTip("Rotate the selected photos left (L)")
        self.rotate_right_btn = QPushButton("⟳")
        self.rotate_right_btn.setToolTip("Rotate the selected photos right (R)")
        self.select_all_btn = QPushButton("Select all shown")
        self.book_combo = QComboBox()
        self.book_combo.setMinimumWidth(170)
        self.book_new = QToolButton()
        self.book_new.setText("New ▾")
        self.book_new.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
        book_menu = QMenu(self.book_new)
        self.act_new_book = book_menu.addAction("New photo book…")
        self.act_existing_book = book_menu.addAction("Use an existing folder…")
        self.act_open_book = book_menu.addAction("Open this book's folder")
        self.book_new.setMenu(book_menu)
        self.book_btn = QPushButton("Copy selected → book (C)")
        self.move_btn = QPushButton("Move to…")
        self.montage_btn = QPushButton("Montage…")
        self.montage_btn.setToolTip("Make photo montages for printing - e.g. a calendar: a cover\n"
                                    "plus one page per month - from the photos shown (or selected).")
        self.tools_btn = QToolButton()
        self.tools_btn.setText("Tools ▾")
        self.tools_btn.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
        tools = QMenu(self.tools_btn)
        self.act_same_day = tools.addAction("Select everything from the same day")
        self.act_reject_shown = tools.addAction("Mark everything shown as Reject")
        self.act_clear_shown = tools.addAction("Clear marks on everything shown")
        tools.addSeparator()
        self.act_dupes = tools.addAction("Find identical copies")
        self.act_similar = tools.addAction("Find similar shots (bursts, retakes)")
        tools.addSeparator()
        self.act_montage = tools.addAction("Photo montage / calendar pages…")
        tools.addSeparator()
        self.act_date_names = tools.addAction("Name photo-book copies by date taken")
        self.act_date_names.setCheckable(True)
        self.act_date_names.setChecked(bool(self.settings.get("book_date_names", True)))
        self.act_captions = tools.addAction("Show date under each thumbnail")
        self.act_captions.setCheckable(True)
        self.act_captions.setChecked(self.delegate.show_captions)
        self.act_clear_cache = tools.addAction("Clear the thumbnail cache")
        tools.addSeparator()
        self.act_help = tools.addAction("Keyboard shortcuts…")
        self.tools_btn.setMenu(tools)
        self.delete_btn = QPushButton("Delete rejected…")
        self.delete_btn.setObjectName("danger")

        arow.addWidget(self.keep_btn)
        arow.addWidget(self.reject_btn)
        arow.addWidget(self.clear_btn)
        arow.addSpacing(10)
        arow.addWidget(keep_together(self.rotate_left_btn, self.rotate_right_btn))
        arow.addSpacing(10)
        arow.addWidget(self.select_all_btn)
        arow.addSpacing(18)
        arow.addWidget(keep_together(QLabel("Photo book:"), self.book_combo))
        arow.addWidget(self.book_new)
        arow.addWidget(self.book_btn)
        arow.addSpacing(10)
        arow.addWidget(self.move_btn)
        arow.addWidget(self.montage_btn)
        arow.addWidget(self.tools_btn)
        arow.addSpacing(18)
        arow.addWidget(self.delete_btn)
        col.addWidget(act)

        self.pages.addWidget(browser)
        self.viewer = Viewer()
        self.pages.addWidget(self.viewer)
        self._rebuild_recent()

    def _wire(self) -> None:
        self.open_btn.clicked.connect(self.choose_folder)
        self.empty_open.clicked.connect(self.choose_folder)
        self.rescan_btn.clicked.connect(self.rescan)
        self.subfolders.toggled.connect(self._subfolders_toggled)
        self.search.textChanged.connect(self._schedule_refresh)
        self.sort.currentIndexChanged.connect(self._sort_changed)
        self.zoom.valueChanged.connect(self.set_zoom)
        self.show_filters.toggled.connect(lambda on: self._panel_toggled("show_filters", self.filter, on))
        self.show_details.toggled.connect(lambda on: self._panel_toggled("show_details", self.info_panel, on))

        self.filter.changed.connect(self._filter_changed)
        self.filter.edit_pattern.connect(self.edit_pattern)
        self.filter.set_place.connect(self.set_place_from_selected)
        self.filter.detect_place.connect(lambda *_: self.detect_work_place())
        self.filter.cleared.connect(lambda *_: self.search.clear())
        self.filter.show_place.connect(lambda *_: self.show_work_place())

        self.grid.key_action.connect(self._grid_action)
        self.grid.zoom_step.connect(self._zoom_step)
        self.grid.customContextMenuRequested.connect(self._context_menu)
        self.grid.selectionModel().selectionChanged.connect(self._selection_changed)

        self.thumbs.ready.connect(self._thumb_ready)
        self.thumbs.analysed.connect(self._analysed)
        self.thumbs.preview_ready.connect(self.viewer.set_full_image)

        self.keep_btn.clicked.connect(lambda *_: self.mark(1))
        self.reject_btn.clicked.connect(lambda *_: self.mark(-1))
        self.clear_btn.clicked.connect(lambda *_: self.mark(0))
        for btn, clockwise in ((self.rotate_left_btn, False), (self.rotate_right_btn, True),
                               (self.side_left, False), (self.side_right, True)):
            btn.clicked.connect(lambda *_, cw=clockwise: self.rotate_selected(cw))
        self.select_all_btn.clicked.connect(self.grid.selectAll)
        self.book_combo.activated.connect(self._book_chosen)
        self.act_new_book.triggered.connect(lambda *_: self.new_book())
        self.act_existing_book.triggered.connect(lambda *_: self.use_existing_book())
        self.act_open_book.triggered.connect(lambda *_: self.open_book_folder())
        self.book_btn.clicked.connect(lambda *_: self.copy_to_book())
        self.move_btn.clicked.connect(lambda *_: self.move_selected())
        self.montage_btn.clicked.connect(lambda *_: self.open_montage())
        self.delete_btn.clicked.connect(lambda *_: self.delete_rejected())

        self.act_same_day.triggered.connect(lambda *_: self.select_same_day())
        self.act_reject_shown.triggered.connect(lambda *_: self.mark_all_shown(-1))
        self.act_clear_shown.triggered.connect(lambda *_: self.mark_all_shown(0))
        self.act_dupes.triggered.connect(lambda *_: self.find_exact_duplicates())
        self.act_similar.triggered.connect(lambda *_: self.find_similar())
        self.act_montage.triggered.connect(lambda *_: self.open_montage())
        self.act_date_names.toggled.connect(lambda on: self.settings.set("book_date_names", bool(on)))
        self.act_captions.toggled.connect(self._captions_toggled)
        self.act_clear_cache.triggered.connect(lambda *_: self.clear_thumb_cache())
        self.act_help.triggered.connect(lambda *_: self.show_shortcuts())

        self.banner_close.clicked.connect(lambda *_: self.close_results())
        self.banner_reject.clicked.connect(lambda *_: self.reject_extras())

        self.ext_btn.clicked.connect(lambda *_: self.open_external())
        self.reveal_btn.clicked.connect(lambda *_: self.reveal())
        self.map_btn.clicked.connect(lambda *_: self.open_map())

        self.viewer.closed.connect(self.close_viewer)
        self.viewer.step.connect(self.viewer_step)
        self.viewer.action.connect(self.viewer_action)

    # ================================================================ folders
    def _rebuild_recent(self) -> None:
        self.recent_menu.clear()
        recent = [p for p in self.settings.get("recent", []) if os.path.isdir(p)]
        if not recent:
            a = self.recent_menu.addAction("(nothing yet)")
            a.setEnabled(False)
        for p in recent:
            _menu_item(self.recent_menu, p, lambda *_, p=p: self.open_folder(p))

    def choose_folder(self) -> None:
        start = self.root or str(pictures_dir())
        folder = QFileDialog.getExistingDirectory(self, "Choose a photo folder", start)
        if folder:
            self.open_folder(folder)

    def _subfolders_toggled(self, on: bool) -> None:
        self.settings.set("recursive", bool(on))
        if self.root:
            self.rescan()

    def rescan(self) -> None:
        if self.root:
            self.open_folder(self.root)

    def open_folder(self, folder: str) -> None:
        folder = os.path.normpath(folder)
        if not os.path.isdir(folder):
            QMessageBox.warning(self, "Photos", f"That folder can't be found:\n{folder}")
            return
        self._stop_scan()
        self.close_results(refresh=False)
        self.root = folder
        self.items = {}
        self.folder_label.setText(folder)
        self.settings.set("last_root", folder)
        recent = [folder] + [p for p in self.settings.get("recent", []) if p != folder]
        self.settings.set("recent", recent[:8])
        self._rebuild_recent()
        self.centre.setCurrentWidget(self.grid)

        prefix = folder if folder.endswith(os.sep) else folder + os.sep
        cached = self.catalog.load_under(prefix)
        self._cached = cached
        known = {p: (m.size, m.mtime) for p, m in cached.items()}
        self.progress.setRange(0, 0)
        self.progress.setVisible(True)
        self.ctx.set_status(f"Scanning {folder}…")
        self._scan_token += 1
        self.scan = ScanThread(self._scan_token, folder, known, self.subfolders.isChecked(),
                               self.catalog.by_signature(), self)
        self.scan.listed.connect(self._scan_listed)
        self.scan.batch.connect(self._scan_batch)
        self.scan.progress.connect(self._scan_progress)
        self.scan.done.connect(self._scan_finished)
        self.scan.start()

    def _stop_scan(self) -> None:
        if self.scan is not None:
            self.scan.stop()
            self.scan.wait(8000)
            self.scan = None

    def _scan_listed(self, token: int, files: Dict[str, Tuple[int, float]]) -> None:
        if token != self._scan_token:
            return
        cached = self._cached
        gone = [p for p in cached if p not in files]
        if gone and self.subfolders.isChecked():
            self.catalog.remove(gone)           # deleted outside Hearth
        self.items = {p: m for p, m in cached.items()
                      if p in files and (m.size, m.mtime) == files[p]}
        self._library_changed(keep_view=True)

    def _scan_batch(self, token: int, metas: List[PhotoMeta]) -> None:
        if token != self._scan_token:
            return
        for m in metas:
            old = self._cached.get(m.path)
            if old is not None:
                m.flag = old.flag               # file was edited: keep the user's mark
            self.items[m.path] = m
        self.catalog.upsert_many(metas)
        if not self._bg_timer.isActive():
            self._bg_timer.start()                  # at most about once a second

    def _scan_progress(self, token: int, done: int, total: int) -> None:
        if token != self._scan_token:
            return
        self._scan_total = total
        if total:
            self.progress.setRange(0, total)
            self.progress.setValue(done)
            self.ctx.set_status(f"Reading photo details… {done:,} of {total:,}")

    def _scan_finished(self, token: int) -> None:
        if token != self._scan_token:
            return
        self.progress.setVisible(False)
        self._bg_timer.stop()
        self._library_changed(keep_view=True)
        n = len(self.items)
        reused = self.scan.reused if self.scan is not None else 0
        extra = f" ({reused:,} recognised from photos already scanned elsewhere)" if reused else ""
        self.ctx.set_status(f"{n:,} photos and videos in {self.root}{extra}")
        for m in self.items.values():           # warm the cache in the background
            if self.thumbs.peek(m.path) is None:
                self.thumbs.request(m, urgent=False)

    def _library_changed(self, keep_view: bool = False) -> None:
        cams: Dict[str, int] = {}
        for m in self.items.values():
            cams[m.camera] = cams.get(m.camera, 0) + 1
        self.filter.set_cameras(cams)
        self._update_dates()
        self._refresh(keep_view=keep_view)

    def _update_dates(self) -> None:
        """Fill the Year list and the date boxes' range from the photos read so far."""
        years: Dict[int, int] = {}
        first = last = None
        for m in self.items.values():
            if m.taken:                             # every dated photo, so "all" really is all
                d = m.taken.date()
                years[d.year] = years.get(d.year, 0) + 1
                first = d if first is None or d < first else first
                last = d if last is None or d > last else last
        self.filter.set_years(years)
        self.filter.set_date_span(first, last)

    # ================================================================ filtering
    def _schedule_refresh(self, *_args) -> None:
        self._refresh_timer.start()

    def _filter_changed(self) -> None:
        if self.filter.needs_place():
            self.ctx.set_status("Set your work location first: select a photo taken at work, "
                                "then 'Set work location from selected photo'.")
        self._schedule_refresh()

    def _sort_changed(self, index: int) -> None:
        self.settings.set("sort", int(index))
        self._refresh()

    def _sort_key(self):
        mode = self.sort.currentIndex()
        if mode == 1:
            return lambda m: (-(m.taken.timestamp() if m.taken else 0), m.path)
        if mode == 2:
            return lambda m: (m.name.lower(), m.path)
        if mode == 3:
            return lambda m: (-m.size, m.path)
        if mode == 4:
            return lambda m: (m.sharp if m.sharp is not None else float("inf"), m.path)
        return lambda m: (m.taken or datetime.min, m.path)

    def _background_refresh(self) -> None:
        """Refresh while new photos are arriving, without moving what you're looking at."""
        if self.grid.verticalScrollBar().isSliderDown() or self.pages.currentIndex() == 1:
            self._bg_timer.start()                  # you're dragging the scrollbar: try again shortly
            return
        self._update_dates()                        # years can be stepped through while loading
        self._refresh(keep_view=True)

    def _visible_anchor(self):
        """The photo at the top-left of the grid, and how far down the view it sits."""
        vp = self.grid.viewport()
        step = max(10, self.grid.gridSize().width() // 2)
        for y in (4, self.grid.gridSize().height() // 2):
            for x in range(4, max(5, vp.width()), step):
                idx = self.grid.indexAt(QPoint(x, y))
                if idx.isValid():
                    m = self.model.meta_at(idx.row())
                    if m is not None:
                        return m.path, self.grid.visualRect(idx).top()
        return None, 0

    def _refresh(self, keep_view: bool = False) -> None:
        """Rebuild the grid from the current filter.

        keep_view=True (used while a folder is loading, and after marking or deleting)
        keeps the same photos on screen and keeps the selection, instead of jumping.
        """
        self._refresh_timer.stop()
        current = self.grid.currentIndex()
        old_row = current.row() if current.isValid() else -1
        old_meta = self.model.meta_at(old_row)
        old_path = old_meta.path if old_meta else ""
        bar = self.grid.verticalScrollBar()
        old_value = bar.value()
        anchor, anchor_top = self._visible_anchor() if keep_view else (None, 0)
        selected = {m.path for m in self._selected()} if keep_view else set()

        if self.groups is not None:
            groups = self.groups
            shown = [m for p, m in self.items.items() if p in groups]
            shown.sort(key=lambda m: groups[m.path])
        else:
            if self.filter.blurry.isChecked() or self.filter.hide_blurry.isChecked():
                self.filter.blur_threshold = filters.percentile(
                    [m.sharp for m in self.items.values() if m.sharp is not None], 10)
            spec = self.filter.spec()
            spec.text = self.search.text().strip()
            shown = filters.apply(self.items.values(), spec)
            mode = self.filter.book_mode()
            if mode == 1:
                shown = [m for m in shown if m.path in self.book_sources]
            elif mode == 2:
                shown = [m for m in shown if m.path not in self.book_sources]
            if self.filter.hide_copies.isChecked():
                shown = montage.collapse_copies(shown)
            if self.filter.hide_similar.isChecked():
                shown = montage.collapse_lookalikes(shown)
            shown.sort(key=self._sort_key())

        same = len(shown) == len(self.model.items) and all(
            a is b for a, b in zip(shown, self.model.items))
        if same and keep_view:
            self.grid.viewport().update()           # nothing moved: just repaint
            self._update_counts()
            self._update_info()
            return

        self.model.set_items(shown)
        sel_model = self.grid.selectionModel()
        if shown and old_row >= 0:
            row = self.model.row_of(old_path)
            if row < 0:
                row = min(old_row, len(shown) - 1)
            idx = self.model.index(row, 0)
            if keep_view:
                sel_model.setCurrentIndex(idx, QItemSelectionModel.SelectionFlag.NoUpdate)
            else:
                self.grid.setCurrentIndex(idx)
                self.grid.scrollTo(idx, QAbstractItemView.ScrollHint.EnsureVisible)
        if keep_view:
            if selected:
                rows = sorted(r for r in (self.model.row_of(p) for p in selected) if r >= 0)
                sel = QItemSelection()
                start = prev = None
                for r in rows + [None]:
                    if start is None:
                        start = prev = r
                    elif r is not None and r == prev + 1:
                        prev = r
                    else:
                        sel.select(self.model.index(start, 0), self.model.index(prev, 0))
                        start = prev = r
                sel_model.select(sel, QItemSelectionModel.SelectionFlag.Select)
            row = self.model.row_of(anchor) if anchor else -1
            if row >= 0:
                top = self.grid.visualRect(self.model.index(row, 0)).top()
                bar.setValue(bar.value() + top - anchor_top)
            else:
                bar.setValue(min(old_value, bar.maximum()))
        self._update_counts()
        self._update_info()

    def _update_counts(self) -> None:
        total = len(self.items)
        shown = len(self.model.items)
        selected = self._selected()
        rejected = [m for m in self.items.values() if m.flag == -1]
        kept = sum(1 for m in self.items.values() if m.flag == 1)
        parts = [f"{shown:,} shown of {total:,}"]
        if self.groups is None:
            desc = self.filter.describe()
            if desc:
                parts.append(f"filter: {desc}")
        if selected:
            parts.append(f"{len(selected):,} selected ({human_size(sum(m.size for m in selected))})")
        if kept:
            parts.append(f"{kept:,} marked Keep")
        if rejected:
            parts.append(f"{len(rejected):,} marked Reject ({human_size(sum(m.size for m in rejected))})")
        self.count_label.setText("     ·     ".join(parts))
        desc = self.filter.describe() if self.groups is None else ""
        text = self.search.text().strip()
        if text:
            desc = f"{desc}, matching '{text}'" if desc else f"matching '{text}'"
        self.filter_bar.setVisible(bool(desc))
        if desc:
            self.filter_bar_label.setText(f"Filtered - {shown:,} of {total:,} shown: {desc}")
        self.delete_btn.setText(f"Delete rejected ({len(rejected):,})…" if rejected
                                else "Delete rejected…")
        self.delete_btn.setEnabled(bool(rejected))

    # ================================================================ selection & info
    def _selected(self) -> List[PhotoMeta]:
        items = self.model.items
        return [items[r] for r in self.grid.selected_rows() if 0 <= r < len(items)]

    def _current(self) -> Optional[PhotoMeta]:
        idx = self.grid.currentIndex()
        if idx.isValid():
            m = self.model.meta_at(idx.row())
            if m is not None:
                return m
        sel = self._selected()
        return sel[0] if sel else None

    def _selection_changed(self, *_args) -> None:
        self._update_counts()
        self._update_info()

    def _update_info(self) -> None:
        m = self._current()
        selected = self._selected()
        has = m is not None
        self.ext_btn.setEnabled(has)
        self.reveal_btn.setEnabled(has)
        photos = any(x.kind == "image" for x in (selected or ([m] if m else [])))
        for btn in (self.side_left, self.side_right, self.rotate_left_btn, self.rotate_right_btn):
            btn.setEnabled(photos)
        self.map_btn.setEnabled(has and m.lat is not None)
        if not has:
            self._side_video_timer.stop()
            if self.side_player is not None and self.side_player.path:
                self.side_player.release()
            self.side_stack.setCurrentWidget(self.side_canvas)
            self.side_canvas.set_image(None, "")
            self.info_label.setText("Select a photo to see its details.")
            return
        if m.kind == "video" and self.side_player is not None:
            if self.side_player.path != m.path:
                self.side_player.release()
                self.side_stack.setCurrentWidget(self.side_canvas)
                self.side_canvas.set_image(self.thumbs.get(m), "Video")
                self._side_video_timer.start()
        else:
            self._side_video_timer.stop()
            if self.side_player is not None and self.side_player.path:
                self.side_player.release()
            self.side_stack.setCurrentWidget(self.side_canvas)
            self.side_canvas.set_image(self.thumbs.get(m), "Video" if m.kind == "video" else "Loading…")
        source = {"exif": "camera timestamp", "video": "video timestamp",
                  "filename": "from the file name", "file": "file date only - less reliable"}
        lines = [f"<b>{_esc(m.name)}</b>"]
        if m.taken:
            fmt = "%A %d %B %Y, %H:%M:%S" if m.time_known else "%A %d %B %Y (time unknown)"
            lines.append(m.taken.strftime(fmt))
            lines.append(f"<span style='color:#9aa0a8'>{source.get(m.date_source, '')}</span>")
        lines.append(_esc(m.camera))
        dims = f"{m.width} × {m.height} · " if m.width else ""
        lines.append(f"{dims}{human_size(m.size)}")
        if m.lat is not None:
            where = f"📍 {m.lat:.5f}, {m.lon:.5f}"
            if self.pattern.place:
                d = distance_m(m.lat, m.lon, *self.pattern.place)
                where += f" &nbsp;({d:,.0f} m from work)" if d < 10000 else f" &nbsp;({d / 1000:,.0f} km from work)"
            lines.append(where)
        mark = {1: "<span style='color:#3fb96b'>✓ Keep</span>",
                -1: "<span style='color:#e5534b'>✕ Reject</span>"}.get(m.flag)
        if mark:
            lines.append(mark)
        if m.path in self.book_sources:
            lines.append("<span style='color:#4c9aff'>In the current photo book</span>")
        folder = _esc(os.path.dirname(m.path)).replace("\\", "\\\u200b").replace("/", "/\u200b")
        lines.append(f"<span style='color:#9aa0a8'>{folder}</span>")
        if len(selected) > 1:
            lines.append(f"<br><b>{len(selected):,} selected</b> · "
                         f"{human_size(sum(x.size for x in selected))}")
        self.info_label.setText("<br>".join(lines))

    def _load_side_video(self) -> None:
        m = self._current()
        if (m is None or m.kind != "video" or self.side_player is None
                or self.pages.currentIndex() != 0):
            return
        self.side_stack.setCurrentWidget(self.side_player)
        self.side_player.load(m.path, autoplay=False)

    def _side_video_failed(self, path: str, message: str) -> None:
        if self.side_player is not None and path == self.side_player.path:
            self.side_player.release()
            self.side_stack.setCurrentWidget(self.side_canvas)
            self.side_canvas.set_image(self.thumbs.peek(path), message)

    def _repaint(self, path: str) -> None:
        row = self.model.row_of(path)
        if row >= 0:
            self.grid.viewport().update(self.grid.visualRect(self.model.index(row, 0)))

    def _thumb_ready(self, path: str) -> None:
        self._repaint(path)
        m = self._current()
        if m is not None and m.path == path and self.pages.currentIndex() == 0:
            img = self.thumbs.peek(path)
            if img is not None:
                self.side_canvas.set_image(img)

    def _analysed(self, path: str, sharp, dhash) -> None:
        m = self.items.get(path)
        if m is not None:
            m.sharp, m.dhash = sharp, dhash
            self.catalog.set_analysis(path, sharp, dhash, commit=False)
            self._analysis_dirty = True

    def _housekeeping(self) -> None:
        if self._analysis_dirty:
            self._analysis_dirty = False
            self.catalog.commit()
        pending = self.thumbs.pending_count()
        if pending > 20 and self.scan is not None and not self.scan.isRunning():
            self.ctx.set_status(f"Preparing thumbnails in the background… {pending:,} to go "
                                "(you can carry on working)")
            self._was_preparing = True
        elif pending == 0 and self._was_preparing:
            self._was_preparing = False
            self.ctx.set_status(f"{len(self.items):,} photos and videos · thumbnails ready")

    # ================================================================ zoom
    def set_zoom(self, tile: int) -> None:
        """Zoom requests are gathered up, so dragging the slider over a huge library
        relays the grid out only as often as it can keep up."""
        self._zoom_target = max(TILE_MIN, min(TILE_MAX, int(tile)))
        if not self._zoom_timer.isActive():
            self._zoom_timer.start()

    def _apply_zoom(self) -> None:
        tile = self._zoom_target
        if tile == self.delegate.tile:
            return
        anchor = self.grid.indexAt(QPoint(self.delegate.tile // 2, self.delegate.tile // 2))
        self.delegate.tile = tile
        self.delegate.fast = True
        self.grid.setGridSize(self.delegate.cell_size())
        if anchor.isValid():
            QTimer.singleShot(0, lambda: self.grid.scrollTo(
                anchor, QAbstractItemView.ScrollHint.PositionAtTop))
        self._smooth_timer.start()

    def _zoom_settled(self) -> None:
        self.delegate.fast = False
        self.delegate.clear_scaled()
        self.grid.viewport().update()
        self.settings.set("tile", int(self.delegate.tile))

    def _zoom_step(self, direction: int) -> None:
        factor = 1.18 if direction > 0 else 1 / 1.18
        self.zoom.setValue(int(round(self._zoom_target * factor)))

    def _panel_toggled(self, key: str, panel: QWidget, on: bool) -> None:
        panel.setVisible(bool(on))
        self.settings.set(key, bool(on))

    def _captions_toggled(self, on: bool) -> None:
        self.delegate.show_captions = bool(on)
        self.settings.set("captions", bool(on))
        self.grid.setGridSize(self.delegate.cell_size())
        self.delegate.clear_scaled()
        self.grid.viewport().update()

    # ================================================================ marking
    def _grid_action(self, action: str) -> None:
        if action == "keep":
            self.mark(1)
        elif action == "reject":
            self.mark(-1)
        elif action == "clear":
            self.mark(0)
        elif action == "book":
            self.copy_to_book()
        elif action == "open":
            self.open_viewer()
        elif action == "external":
            self.open_external()
        elif action in ("rotate_cw", "rotate_ccw"):
            self.rotate_selected(action == "rotate_cw")
        elif action == "straighten":
            self.straighten_current()

    def _set_flags(self, metas: List[PhotoMeta], flag: int) -> None:
        for m in metas:
            m.flag = flag
        self.catalog.set_flag([m.path for m in metas], flag)

    def mark(self, flag: int) -> None:
        metas = self._selected()
        if not metas:
            self.ctx.set_status("Select one or more photos first.")
            return
        single_row = self.grid.currentIndex().row() if len(metas) == 1 else -1
        self._set_flags(metas, flag)
        if self.filter.uses_marks() and self.groups is None:
            self._refresh(keep_view=True)                      # marked photos may leave the current view
        else:
            if len(metas) > 200:
                self.grid.viewport().update()
            else:
                for m in metas:
                    self._repaint(m.path)
            if single_row >= 0 and single_row + 1 < len(self.model.items):
                self.grid.setCurrentIndex(self.model.index(single_row + 1, 0))   # move on
            self._update_counts()
            self._update_info()
        word = {1: "Keep", -1: "Reject", 0: "unmarked"}[flag]
        self.ctx.set_status(f"{len(metas):,} marked {word}." if flag else f"{len(metas):,} marks cleared.")

    def mark_all_shown(self, flag: int) -> None:
        metas = list(self.model.items)
        if not metas:
            return
        if flag == -1:
            answer = QMessageBox.question(
                self, "Mark as Reject",
                f"Mark all {len(metas):,} photos currently shown as Reject?\n\n"
                "Nothing is deleted yet - you can still review them and clear marks.",
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                QMessageBox.StandardButton.No)
            if answer != QMessageBox.StandardButton.Yes:
                return
        self._set_flags(metas, flag)
        if self.filter.uses_marks() and self.groups is None:
            self._refresh(keep_view=True)
        else:
            self.grid.viewport().update()
            self._update_counts()
            self._update_info()

    def select_same_day(self) -> None:
        m = self._current()
        if m is None or m.taken is None:
            return
        day = m.taken.date()
        sel = self.grid.selectionModel()
        from PySide6.QtCore import QItemSelection, QItemSelectionModel
        selection = QItemSelection()
        for row, other in enumerate(self.model.items):
            if other.taken and other.taken.date() == day:
                idx = self.model.index(row, 0)
                selection.select(idx, idx)
        sel.select(selection, QItemSelectionModel.SelectionFlag.ClearAndSelect)
        self.ctx.set_status(f"Selected everything shown from {day.strftime('%A %d %B %Y')}.")

    # ================================================================ montage
    def montage_pool(self) -> Tuple[List[PhotoMeta], str]:
        selected = self._selected()
        if len(selected) > 1:
            pool = selected
            text = (f"Using the {len(pool):,} selected photos. To use everything shown instead, "
                    "close this and click a single photo first.")
        else:
            pool = list(self.model.items)
            desc = self.filter.describe() if self.groups is None else ""
            text = (f"Using the {len(pool):,} photos shown in the browser"
                    + (f" (filter: {desc})" if desc else "") + ". Tip: filter first - e.g. "
                    "'Evenings & weekends', 'Hide copies', 'At least 2 MP' - or select photos.")
        return pool, text

    def open_montage(self):
        from .montage_dialog import MontageDialog
        pool, text = self.montage_pool()
        if not [m for m in pool if m.kind == "image"]:
            QMessageBox.information(self, "Photo montage", "There are no photos to use - open a "
                                    "folder and show (or select) some photos first.")
            return None
        dlg = MontageDialog(pool, text, self.thumbs.cache_dir, self.settings, self,
                            current=self._current())
        self._montage_dialog = dlg
        dlg.finished.connect(lambda *_: self._montage_closed(dlg))
        dlg.open()
        return dlg

    def _montage_closed(self, dlg) -> None:
        analysed = [m for m in getattr(dlg, "analysed_metas", []) if m.dhash]
        if analysed:
            self.catalog.upsert_many(analysed)
        self._montage_dialog = None

    # ================================================================ rotate & straighten
    def _after_edit(self, m: PhotoMeta, stand_in: Optional[QImage] = None) -> None:
        """A photo's file has changed: re-read it and redraw its thumbnail.

        stand_in is shown until the new thumbnail is made (for a rotation: the old
        one turned round, so the change shows at once even on a slow external drive).
        """
        for cp in (imaging.thumb_cache_path(self.thumbs.cache_dir, m.path, m.size, m.mtime),
                   imaging.legacy_cache_path(self.thumbs.cache_dir, m.path, m.size, m.mtime)):
            try:
                cp.unlink()                         # kept under the old size: no longer true
            except OSError:
                pass
        self.delegate.drop(m.path)
        fresh = read_meta(m.path)
        flag = m.flag
        for field in ("size", "mtime", "taken", "date_source", "time_known", "width", "height",
                      "make", "model", "lat", "lon", "kind", "origin"):
            setattr(m, field, getattr(fresh, field))
        m.flag, m.sharp, m.dhash = flag, None, None
        self.thumbs.refresh(m, stand_in)
        self.catalog.upsert_many([m])
        self._repaint(m.path)

    def _rotate(self, metas: List[PhotoMeta], clockwise: bool) -> bool:
        photos = [m for m in metas if m.kind == "image"]
        if not photos:
            self.ctx.set_status("Videos can't be rotated here - only photos.")
            return False
        failed: List[Tuple[str, str]] = []
        redrawn = 0
        turn = QTransform().rotate(90 if clockwise else -90)

        def step(chunk: List[PhotoMeta]) -> None:
            nonlocal redrawn
            for m in chunk:
                old = self.thumbs.peek(m.path)
                try:
                    if edit.rotate(m.path, clockwise) == "redrawn":
                        redrawn += 1
                except (edit.EditError, OSError) as e:
                    log.warning("Rotate failed for %s: %s", m.path, e)
                    failed.append((m.name, str(e)))
                    continue
                except Exception as e:              # never fail silently
                    log.exception("Rotate failed for %s", m.path)
                    failed.append((m.name, f"unexpected problem: {e}"))
                    continue
                try:
                    self._after_edit(m, old.transformed(turn) if old is not None else None)
                except Exception:
                    log.exception("Redrawing %s after rotating it failed", m.path)

        run_chunked(self, f"Rotating {len(photos):,} photos…", photos, step, chunk=4)
        done = len(photos) - len(failed)
        way = "right" if clockwise else "left"
        msg = f"{done:,} photo{'s' if done != 1 else ''} rotated {way}."
        if redrawn:
            msg += f" {redrawn} had to be saved again (the originals are in the Recycle Bin)."
        self.ctx.set_status(msg)
        if failed:
            QMessageBox.warning(self, "Rotate", "Some photos couldn't be rotated:\n" +
                                "\n".join(f"{n}: {e}" for n, e in failed[:8]))
        self._update_info()
        return done > 0

    def rotate_selected(self, clockwise: bool = True) -> None:
        metas = self._selected()
        if not metas:
            self.ctx.set_status("Select one or more photos first.")
            return
        self._rotate(metas, clockwise)

    def straighten_current(self, m: Optional[PhotoMeta] = None, angle: Optional[float] = None) -> bool:
        """Open the Straighten window for one photo (or apply `angle` directly)."""
        m = m or self._current()
        if m is None:
            self.ctx.set_status("Select a photo first.")
            return False
        if m.kind != "image":
            self.ctx.set_status("Only photos can be straightened, not videos.")
            return False
        if angle is None:
            try:
                preview = pil_to_qimage(imaging.load_scaled(m.path, 1600))
            except Exception as e:
                QMessageBox.warning(self, "Straighten", f"Couldn't open {m.name}: {e}")
                return False
            dlg = StraightenDialog(preview, m.name, self)
            if not dlg.exec():
                return False
            angle = dlg.angle()
        QApplication.setOverrideCursor(Qt.CursorShape.WaitCursor)
        try:
            where = edit.straighten(m.path, angle)
            self._after_edit(m)
        except (edit.EditError, OSError) as e:
            QMessageBox.warning(self, "Straighten", f"Couldn't straighten {m.name}:\n{e}")
            return False
        except Exception as e:
            log.exception("Straighten failed for %s", m.path)
            QMessageBox.warning(self, "Straighten", f"Couldn't straighten {m.name}:\n{e}")
            return False
        finally:
            QApplication.restoreOverrideCursor()
        self.ctx.set_status(f"{m.name} straightened by {angle:+.1f}°. The original is in {where}.")
        self._update_info()
        return True

    # ================================================================ deleting
    def release_videos(self) -> None:
        """Let go of any video file being shown, so it can be moved or deleted."""
        self._side_video_timer.stop()
        for player in (self.side_player, self.viewer.player):
            if player is not None:
                player.release()

    def _forget(self, paths: List[str]) -> None:
        for p in paths:
            self.items.pop(p, None)
            self.thumbs.forget(p)
            self.delegate.drop(p)
            self.book_sources.discard(p)
        self.catalog.remove(paths)

    def delete_rejected(self, confirm: bool = True) -> int:
        """Move everything marked Reject to the Recycle Bin. Returns how many were removed."""
        rejected = [m for m in self.items.values() if m.flag == -1]
        if not rejected:
            if confirm:
                QMessageBox.information(self, "Photos", "Nothing is marked Reject.")
            return 0
        self.release_videos()
        size = human_size(sum(m.size for m in rejected))
        use_bin = ops.recycle_bin_available()
        where = ("the Recycle Bin, where you can restore them if you change your mind" if use_bin
                 else f"a '{ops.TRASH_DIR_NAME}' folder inside this library (the Recycle Bin "
                      "helper isn't installed), where you can check them before deleting for good")
        if confirm:
            answer = QMessageBox.question(
                self, "Delete rejected photos",
                f"Move {len(rejected):,} rejected files ({size}) to {where}?",
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                QMessageBox.StandardButton.No)
            if answer != QMessageBox.StandardButton.Yes:
                return 0
        removed: List[str] = []
        failed: List[Tuple[str, str]] = []
        went = {"where": ""}
        fallback_dir = ops.new_trash_dir(self.root)

        def step(chunk: List[PhotoMeta]) -> None:
            r, f, w = ops.trash([m.path for m in chunk], use_recycle_bin=use_bin,
                                fallback_dir=fallback_dir)
            removed.extend(r)
            failed.extend(f)
            went["where"] = w

        run_chunked(self, f"Removing {len(rejected):,} files…", rejected, step)
        self._forget(removed)
        self._refresh(keep_view=True)
        self._library_changed(keep_view=True)
        msg = f"{len(removed):,} files moved to {went['where'] or 'the Recycle Bin'}."
        if failed:
            msg += f"\n\n{len(failed)} could not be removed (they are still marked Reject):\n"
            msg += "\n".join(f"{os.path.basename(p)}: {e}" for p, e in failed[:8])
        if confirm:
            QMessageBox.information(self, "Photos", msg)
        self.ctx.set_status(msg.splitlines()[0])
        self.last_delete_report = (removed, failed, went["where"])
        return len(removed)

    # ================================================================ photo books
    def _load_books(self) -> None:
        books = [b for b in self.settings.get("books", []) if os.path.isdir(b)]
        self.settings.set("books", books)
        self.book_combo.clear()
        for b in books:
            self.book_combo.addItem(os.path.basename(b) or b, b)
            self.book_combo.setItemData(self.book_combo.count() - 1, b, Qt.ItemDataRole.ToolTipRole)
        if not books:
            self.book_combo.addItem("(none yet - click New)", "")
        current = self.settings.get("book", "")
        idx = self.book_combo.findData(current) if current in books else (0 if books else -1)
        if idx >= 0:
            self.book_combo.setCurrentIndex(idx)
        self._set_book(self.book_combo.currentData() or "")

    def _book_chosen(self, index: int) -> None:
        self._set_book(self.book_combo.itemData(index) or "")
        if self.filter.uses_book():
            self._refresh()

    def _set_book(self, folder: str) -> None:
        self.book = folder
        self.settings.set("book", folder)
        if folder and os.path.isdir(folder):
            existing = {os.path.join(folder, n) for n in os.listdir(folder)}
            self.catalog.collection_remove_missing(folder, existing)
            self.book_sources = self.catalog.collection_sources(folder)
        else:
            self.book_sources = set()
        self.delegate.in_book = self.book_sources
        self.grid.viewport().update()
        self.book_btn.setToolTip(f"Copies go to: {folder}" if folder else "Create a photo book first")

    def _add_book(self, folder: str) -> None:
        books = [b for b in self.settings.get("books", []) if b != folder]
        self.settings.set("books", [folder] + books)
        self.settings.set("book", folder)
        self._load_books()

    def new_book(self) -> bool:
        name, ok = QInputDialog.getText(self, "New photo book", "Name for the photo book "
                                        "(a folder with this name is created):")
        name = (name or "").strip().strip(". ")
        if not ok or not name:
            return False
        for ch in '\\/:*?"<>|':
            name = name.replace(ch, "-")
        base = self.settings.get("books_base", "")
        if not base or not os.path.isdir(base):
            suggested = os.path.join(str(pictures_dir()), "Photo Books")
            try:
                os.makedirs(suggested, exist_ok=True)
            except OSError:
                suggested = str(pictures_dir())
            base = QFileDialog.getExistingDirectory(
                self, "Where should photo-book folders be kept? (asked once)", suggested)
            if not base:
                return False
            base = os.path.normpath(base)
            self.settings.set("books_base", base)
        folder = os.path.join(base, name)
        try:
            os.makedirs(folder, exist_ok=True)
        except OSError as e:
            QMessageBox.warning(self, "Photos", f"Couldn't create the folder:\n{e}")
            return False
        self._add_book(folder)
        self.ctx.set_status(f"Photo book '{name}' ready: {folder}")
        return True

    def use_existing_book(self) -> None:
        folder = QFileDialog.getExistingDirectory(self, "Choose the photo book's folder",
                                                  self.book or str(pictures_dir()))
        if folder:
            self._add_book(os.path.normpath(folder))

    def open_book_folder(self) -> None:
        if self.book and os.path.isdir(self.book):
            QDesktopServices.openUrl(QUrl.fromLocalFile(self.book))

    def copy_to_book(self, metas: Optional[List[PhotoMeta]] = None) -> int:
        metas = self._selected() if metas is None else metas
        if not metas:
            self.ctx.set_status("Select one or more photos first.")
            return 0
        if not self.book or not os.path.isdir(self.book):
            if not self.new_book():
                return 0
        todo = [m for m in metas if m.path not in self.book_sources]
        skipped = len(metas) - len(todo)
        prefix = ({m.path: m.taken for m in todo if m.taken}
                  if self.act_date_names.isChecked() else None)
        done: List[Tuple[str, str]] = []
        failed: List[Tuple[str, str]] = []

        def step(chunk: List[PhotoMeta]) -> None:
            d, f = ops.copy_to([m.path for m in chunk], self.book, date_prefix=prefix)
            done.extend(d)
            failed.extend(f)

        run_chunked(self, f"Copying {len(todo):,} photos to the photo book…", todo, step)
        if done:
            self.catalog.collection_add(self.book, done)
            self.book_sources.update(s for s, _ in done)
            for s, _ in done:
                self._repaint(s)
        name = os.path.basename(self.book)
        msg = f"{len(done):,} copied to '{name}' ({len(self.book_sources):,} in the book)."
        if skipped:
            msg += f" {skipped:,} were already in it."
        if failed:
            msg += f" {len(failed)} failed."
            QMessageBox.warning(self, "Photos", "Some photos couldn't be copied:\n" +
                                "\n".join(f"{os.path.basename(p)}: {e}" for p, e in failed[:8]))
        self.ctx.set_status(msg)
        self._update_info()
        if self.filter.uses_book():
            self._schedule_refresh()
        return len(done)

    # ================================================================ moving
    def move_selected(self, dest: str = "") -> None:
        metas = self._selected()
        if not metas:
            self.ctx.set_status("Select one or more photos first.")
            return
        if not dest:
            dest = QFileDialog.getExistingDirectory(self, f"Move {len(metas):,} files to…",
                                                    self.settings.get("last_move", self.root))
        if not dest:
            return
        dest = os.path.normpath(dest)
        self.settings.set("last_move", dest)
        self.release_videos()
        moved: List[Tuple[str, str]] = []
        failed: List[Tuple[str, str]] = []

        def step(chunk: List[PhotoMeta]) -> None:
            d, f = ops.move_to([m.path for m in chunk], dest)
            moved.extend(d)
            failed.extend(f)

        run_chunked(self, f"Moving {len(metas):,} files…", metas, step)
        root_prefix = self.root.rstrip(os.sep) + os.sep
        for old, new in moved:
            m = self.items.pop(old, None)
            self.thumbs.forget(old)
            self.delegate.drop(old)
            self.catalog.rename(old, new)
            if old in self.book_sources:
                self.book_sources.discard(old)
                self.book_sources.add(new)
            inside = new.startswith(root_prefix) and (
                self.subfolders.isChecked() or os.path.dirname(new) == self.root)
            if m is not None and inside:
                m.path = new
                try:
                    m.mtime = os.path.getmtime(new)
                except OSError:
                    pass
                self.items[new] = m
        if moved:
            new_paths = {n for _, n in moved}
            self.catalog.upsert_many([m for m in self.items.values() if m.path in new_paths])
        self._refresh(keep_view=True)
        msg = f"{len(moved):,} files moved to {dest}."
        if failed:
            msg += f" {len(failed)} failed."
            QMessageBox.warning(self, "Photos", "Some files couldn't be moved:\n" +
                                "\n".join(f"{os.path.basename(p)}: {e}" for p, e in failed[:8]))
        self.ctx.set_status(msg)

    # ================================================================ duplicates
    def find_exact_duplicates(self) -> None:
        metas = list(self.items.values())
        if not metas:
            return
        dlg = QProgressDialog("Comparing files…", "", 0, 0, self)
        dlg.setCancelButton(None)
        dlg.setWindowModality(Qt.WindowModality.WindowModal)
        dlg.setMinimumDuration(300)

        def progress(done: int, total: int) -> None:
            if done % 5 == 0 or done == total:
                dlg.setMaximum(total)
                dlg.setValue(done)
                QApplication.processEvents()

        groups = dupes.exact_groups(metas, progress)
        dlg.close()
        if not groups:
            QMessageBox.information(self, "Photos", "No identical copies found in this folder.")
            return
        extra = dupes.extras(groups)
        self._show_groups(groups, f"{len(groups):,} sets of identical copies "
                          f"({len(extra):,} spare files, {human_size(sum(m.size for m in extra))}). "
                          "The first in each set is the one to keep.")

    def find_similar(self) -> None:
        images = [m for m in self.items.values() if m.kind == "image"]
        if not images:
            return
        ready = sum(1 for m in images if m.dhash)
        if ready < len(images):
            answer = QMessageBox.question(
                self, "Find similar shots",
                f"{ready:,} of {len(images):,} photos have been analysed so far (it happens in "
                "the background while thumbnails are prepared).\n\nSearch the ones analysed so far?",
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No)
            if answer != QMessageBox.StandardButton.Yes:
                return
        groups = dupes.similar_groups(images)
        if not groups:
            QMessageBox.information(self, "Photos", "No look-alike shots found.")
            return
        extra = dupes.extras(groups)
        self._show_groups(groups, f"{len(groups):,} sets of look-alike shots taken moments apart "
                          f"({len(extra):,} spares). The sharpest in each set comes first - "
                          "check before rejecting, the sharpest isn't always the best.")

    def _show_groups(self, groups: List[List[PhotoMeta]], text: str) -> None:
        self.group_list = groups
        self.groups = dupes.group_index(groups)
        self.banner_label.setText(text)
        self.banner.setVisible(True)
        self.filter.setEnabled(False)
        self._refresh()

    def close_results(self, refresh: bool = True) -> None:
        if self.groups is None:
            return
        self.groups = None
        self.group_list = []
        self.banner.setVisible(False)
        self.filter.setEnabled(True)
        if refresh:
            self._refresh()

    def reject_extras(self) -> None:
        extra = [m for m in dupes.extras(self.group_list) if m.path in self.items]
        if extra:
            self._set_flags(extra, -1)
            self.grid.viewport().update()
            self._update_counts()
            self.ctx.set_status(f"{len(extra):,} spares marked Reject. Review, then 'Delete rejected…'.")

    # ================================================================ viewer
    def open_viewer(self) -> None:
        if not self.model.items:
            return
        idx = self.grid.currentIndex()
        self.viewer_row = idx.row() if idx.isValid() else 0
        self._viewer_dirty = False
        if self.side_player is not None:
            self.side_player.release()
        self.side_stack.setCurrentWidget(self.side_canvas)
        self.pages.setCurrentIndex(1)
        self.viewer.setFocus()
        self._show_in_viewer()

    def _show_in_viewer(self) -> None:
        m = self.model.meta_at(self.viewer_row)
        if m is None:
            self.close_viewer()
            return
        self.viewer.show_photo(m, self.thumbs.peek(m.path),
                               f"{self.viewer_row + 1:,} / {len(self.model.items):,}",
                               m.path in self.book_sources)
        if m.kind == "image":
            self._preview_timer.start()

    def _request_viewer_preview(self) -> None:
        m = self.model.meta_at(self.viewer_row)
        if m is not None and m.kind == "image" and self.pages.currentIndex() == 1:
            self.thumbs.request_preview(m.path, 2000)

    def viewer_step(self, delta: int) -> None:
        row = max(0, min(len(self.model.items) - 1, self.viewer_row + delta))
        if row != self.viewer_row:
            self.viewer_row = row
            self._show_in_viewer()

    def viewer_action(self, action: str) -> None:
        m = self.model.meta_at(self.viewer_row)
        if m is None:
            return
        if action in ("keep", "reject", "clear"):
            self._set_flags([m], {"keep": 1, "reject": -1, "clear": 0}[action])
            self._viewer_dirty = True
            if self.viewer_row + 1 < len(self.model.items):
                self.viewer_step(1)
            else:
                self._show_in_viewer()
        elif action == "book":
            self.copy_to_book([m])
            self._show_in_viewer()
            self.viewer.setFocus()
        elif action in ("rotate_cw", "rotate_ccw"):
            if m.kind != "image":
                self.ctx.set_status("Videos can't be rotated here - only photos.")
                return
            big = self.viewer.canvas.image()
            if self._rotate([m], action == "rotate_cw"):
                self._show_in_viewer()
                if big is not None:                 # turn what's on screen straight away
                    turn = QTransform().rotate(90 if action == "rotate_cw" else -90)
                    self.viewer.canvas.set_image(big.transformed(turn))
            self.viewer.setFocus()
        elif action == "straighten":
            if self.straighten_current(m):
                self._show_in_viewer()
            self.viewer.setFocus()
        elif action == "external":
            if self.viewer.player is not None and self.viewer.player.is_playing():
                self.viewer.player.toggle()
            QDesktopServices.openUrl(QUrl.fromLocalFile(m.path))

    def close_viewer(self) -> None:
        self.viewer.stop_video()
        self.pages.setCurrentIndex(0)
        row = self.viewer_row
        if self._viewer_dirty and self.filter.uses_marks() and self.groups is None:
            self._refresh(keep_view=True)
        else:
            self.grid.viewport().update()
            self._update_counts()
        if 0 <= row < len(self.model.items):
            idx = self.model.index(row, 0)
            self.grid.setCurrentIndex(idx)
            self.grid.scrollTo(idx, QAbstractItemView.ScrollHint.EnsureVisible)
        self.grid.setFocus()

    # ================================================================ misc actions
    def _context_menu(self, pos) -> None:
        idx = self.grid.indexAt(pos)
        if not idx.isValid():
            return
        if not self.grid.selectionModel().isSelected(idx):
            self.grid.setCurrentIndex(idx)
        n = len(self._selected())
        menu = QMenu(self)
        _menu_item(menu, f"✓ Keep ({n})", lambda *_: self.mark(1))
        _menu_item(menu, f"✕ Reject ({n})", lambda *_: self.mark(-1))
        _menu_item(menu, "Clear mark", lambda *_: self.mark(0))
        menu.addSeparator()
        _menu_item(menu, "Copy to photo book", lambda *_: self.copy_to_book())
        menu.addSeparator()
        _menu_item(menu, "Rotate right (R)", lambda *_: self.rotate_selected(True))
        _menu_item(menu, "Rotate left (L)", lambda *_: self.rotate_selected(False))
        _menu_item(menu, "Straighten… (S)", lambda *_: self.straighten_current())
        _menu_item(menu, "Move to…", lambda *_: self.move_selected())
        menu.addSeparator()
        _menu_item(menu, "Select everything from the same day", lambda *_: self.select_same_day())
        _menu_item(menu, "Open big viewer", lambda *_: self.open_viewer())
        _menu_item(menu, "Open in default app", lambda *_: self.open_external())
        _menu_item(menu, "Show in folder", lambda *_: self.reveal())
        menu.exec(self.grid.viewport().mapToGlobal(pos))

    def open_external(self) -> None:
        m = self._current()
        if m is not None:
            QDesktopServices.openUrl(QUrl.fromLocalFile(m.path))

    def reveal(self) -> None:
        m = self._current()
        if m is None:
            return
        try:
            if sys.platform.startswith("win"):
                subprocess.Popen(["explorer", "/select,", os.path.normpath(m.path)])
            elif sys.platform == "darwin":
                subprocess.Popen(["open", "-R", m.path])
            else:
                QDesktopServices.openUrl(QUrl.fromLocalFile(os.path.dirname(m.path)))
        except OSError:
            QDesktopServices.openUrl(QUrl.fromLocalFile(os.path.dirname(m.path)))

    def open_map(self) -> None:
        m = self._current()
        if m is not None and m.lat is not None:
            QDesktopServices.openUrl(QUrl(f"https://www.google.com/maps?q={m.lat:.6f},{m.lon:.6f}"))

    def edit_pattern(self) -> None:
        dlg = WorkPatternDialog(self.pattern, self)
        if dlg.exec():
            self.filter.refresh_pattern()
            self._schedule_refresh()

    def set_place_from_selected(self) -> None:
        m = self._current()
        if m is None or m.lat is None:
            QMessageBox.information(
                self, "Work location",
                "Select a photo that has a location recorded (most phone photos do), "
                "taken at your workplace, then click this again.")
            return
        self.pattern.place = (m.lat, m.lon)
        self.pattern.save()
        self.filter.refresh_pattern()
        near = sum(1 for x in self.items.values() if x.lat is not None
                   and distance_m(x.lat, x.lon, m.lat, m.lon) <= self.pattern.radius)
        self.ctx.set_status(f"Work location set from {m.name}. {near:,} photos in this folder "
                            f"were taken within {self.pattern.radius} m of it.")
        self._update_info()
        self._schedule_refresh()

    def detect_work_place(self, ask: bool = True):
        """Suggest the work location from where working-hours photos cluster."""
        p = self.pattern
        found = filters.suggest_work_place(self.items.values(), p.days, p.start, p.end, p.days_off)
        if not ask:
            return found
        if found is None:
            QMessageBox.information(
                self, "Work location",
                "Couldn't work it out from this folder - there aren't enough working-hours "
                "photos with a location in one place.\n\nSelect a photo you took at work and "
                "click 'Use selected photo' instead.")
            return None
        lat, lon, count, days = found
        box = QMessageBox(self)
        box.setWindowTitle("Work location")
        box.setIcon(QMessageBox.Icon.Question)
        box.setText(f"{count:,} of your working-hours photos, on {days} different days, were "
                    f"taken around one spot ({lat:.4f}, {lon:.4f}).\n\nUse that as your work location?")
        yes = box.addButton("Yes, that's work", QMessageBox.ButtonRole.AcceptRole)
        see = box.addButton("Show on map first", QMessageBox.ButtonRole.ActionRole)
        box.addButton("No", QMessageBox.ButtonRole.RejectRole)
        box.exec()
        clicked = box.clickedButton()
        if clicked is see:
            QDesktopServices.openUrl(QUrl(f"https://www.google.com/maps?q={lat:.6f},{lon:.6f}"))
            again = QMessageBox.question(
                self, "Work location", "Is the place on the map your workplace?",
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No)
            if again != QMessageBox.StandardButton.Yes:
                return None
        elif clicked is not yes:
            return None
        self.pattern.place = (lat, lon)
        self.pattern.save()
        self.filter.refresh_pattern()
        self.ctx.set_status("Work location set. Choose 'Taken at work' under Where to use it.")
        self._update_info()
        self._schedule_refresh()
        return found

    def show_work_place(self) -> None:
        if self.pattern.place:
            lat, lon = self.pattern.place
            QDesktopServices.openUrl(QUrl(f"https://www.google.com/maps?q={lat:.6f},{lon:.6f}"))

    def clear_thumb_cache(self) -> None:
        answer = QMessageBox.question(
            self, "Clear thumbnail cache",
            "Remove all saved thumbnails? They are rebuilt automatically when needed. "
            "Your photos are not touched.",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No)
        if answer == QMessageBox.StandardButton.Yes:
            shutil.rmtree(self.thumbs.cache_dir, ignore_errors=True)
            self.ctx.set_status("Thumbnail cache cleared.")

    def show_shortcuts(self) -> None:
        box = QMessageBox(self)
        box.setWindowTitle("Keyboard shortcuts")
        box.setTextFormat(Qt.TextFormat.RichText)
        box.setText(SHORTCUTS_HELP)
        box.exec()

    def shutdown(self) -> None:
        self._house_timer.stop()
        self._bg_timer.stop()
        self.release_videos()
        self._stop_scan()
        self.thumbs.shutdown()
        self.catalog.close()


def _menu_item(menu: QMenu, text: str, fn) -> None:
    action = menu.addAction(text)
    action.triggered.connect(fn)


def _esc(text: str) -> str:
    return (text or "").replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
