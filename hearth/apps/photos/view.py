"""The Photos tool: browse fast, filter hard, mark, delete safely, build photo books."""
from __future__ import annotations

import logging
import os
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from datetime import datetime
from typing import Dict, List, Optional, Set, Tuple

from PySide6.QtCore import QItemSelection, QItemSelectionModel, QPoint, Qt, QThread, QTimer, Signal
from PySide6.QtWidgets import (QAbstractItemView, QCheckBox, QComboBox, QFileDialog, QFrame,
                               QHBoxLayout, QLabel, QLineEdit, QMenu, QMessageBox, QProgressBar,
                               QPushButton, QSlider, QSplitter, QStackedWidget, QToolButton,
                               QVBoxLayout, QWidget)

from ...core.layout import ElidedLabel, flow_bar, keep_together
from ...core.paths import pictures_dir
from ...core.text import human_size
from . import filters, montage, offline
from .catalog import Catalog
from .filters import distance_m
from .grid import TILE_DEFAULT, TILE_MAX, TILE_MIN, GridView, PhotoDelegate, PhotoModel
from .meta import PhotoMeta, iter_media, read_meta
from .panels import FilterPanel
from .work_pattern import WorkPattern
from .viewer import ImageCanvas, Viewer
from .thumbs import ThumbStore
from .video import VIDEO_OK, VideoPlayer
from .view_actions import ActionsMixin, add_menu_item
from .view_books import BooksMixin
from .view_files import FilesMixin
from .view_marks import MarksMixin
from .view_offline import OfflineMixin
from .view_people import PeopleMixin
from .view_tools import ToolsMixin
from .view_viewer import ViewerMixin

log = logging.getLogger("hearth.photos")

SORTS = ["Oldest first", "Newest first", "File name", "Largest first", "Blurriest first"]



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


class PhotosWidget(MarksMixin, FilesMixin, ToolsMixin, ViewerMixin, ActionsMixin,
                   BooksMixin, OfflineMixin, PeopleMixin, QWidget):
    """The Photos screen. Its parts live in the view_*.py mixins: photo books, browsing
    without the drive, people, the big viewer, file changes and so on."""

    def __init__(self, ctx, parent=None):
        super().__init__(parent)
        self.ctx = ctx
        self.settings = ctx.settings
        self.catalog = Catalog(ctx.data_dir / "catalog.sqlite")
        self.thumbs = ThumbStore(ctx.data_dir / "thumbs", self)
        self.pattern = WorkPattern(self.settings)

        self.root = ""
        self.is_offline = False                  # the library's drive is unplugged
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
        self._init_people()

        self._build_ui()
        self._wire()
        self._wire_people()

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
        if last and (os.path.isdir(last) or self.catalog.has_photos_under(last)):
            QTimer.singleShot(0, lambda: self.open_folder(last))
        QTimer.singleShot(0, self._update_drive_bar)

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
        row.addWidget(self._build_people_button())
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
        col.addWidget(self._build_drive_bar())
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
        recent = offline.recent_folders(self.settings.get("recent", []),
                                        self.catalog.has_photos_under)
        if not recent:
            a = self.recent_menu.addAction("(nothing yet)")
            a.setEnabled(False)
        for p, is_reachable in recent:
            label = p if is_reachable else f"{p}   (drive not plugged in - saved previews)"
            add_menu_item(self.recent_menu, label, lambda *_, p=p: self.open_folder(p))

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
        is_reachable = os.path.isdir(folder)
        if not is_reachable and not self.catalog.has_photos_under(folder):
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
        if not is_reachable:
            self._open_offline(folder)
            return
        if self.is_offline:
            self._set_offline(False)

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
        self.stop_face_scan()                   # it reads the same drive; resumes after
        if self.scan is not None:
            self.scan.stop()
            self.scan.wait(8000)
            self.scan = None

    def _scan_listed(self, token: int, files: Dict[str, Tuple[int, float]]) -> None:
        if token != self._scan_token:
            return
        cached = self._cached
        if not offline.is_reachable(self.root):
            self._drive_gone()  # unplugged while listing: an empty list doesn't mean deleted
            return
        gone = [p for p in cached if p not in files]
        if gone and self.subfolders.isChecked():
            self.catalog.remove(gone)           # deleted outside Hearth
            self.faces_gone(gone)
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
        self._update_drive_bar()                # photos waiting to be collected?
        self.resume_face_scan()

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
            spec.people_paths = self.people_paths()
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
        if m.kind == "video" and self.side_player is not None and not self.is_offline:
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
        who = self.people_line(m.path)
        if who:
            lines.append(f"👤 {_esc(who)}")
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
        elif self.is_offline and self.pages.currentIndex() == 1 and self.viewer.path == path:
            self._show_in_viewer()              # its saved preview has just been read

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
            self.ctx.set_status(f"Saving previews in the background… {pending:,} to go (you "
                                "can carry on working; when it's done you can browse without "
                                "the drive)")
            self._was_preparing = True
        elif pending == 0 and self._was_preparing:
            self._was_preparing = False
            self.ctx.set_status(f"{len(self.items):,} photos and videos · previews saved, so "
                                "you can look through them even with the drive unplugged")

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

    def shutdown(self) -> None:
        self._house_timer.stop()
        self._bg_timer.stop()
        self.release_videos()
        self._stop_scan()
        self.shutdown_people()
        self.thumbs.shutdown()
        self.catalog.close()


def _esc(text: str) -> str:
    return (text or "").replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
