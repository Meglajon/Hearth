"""The details panel of the Photos screen: a preview of the photo being looked at, what's
known about it (date, camera, size, place, mark, photo book), who is in it, and buttons
to open it elsewhere.

A mixin for PhotosWidget (view.py), which owns the widgets used here.
"""
from __future__ import annotations

import os
from typing import List

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (QFrame, QHBoxLayout, QLabel, QPushButton, QScrollArea,
                               QStackedWidget, QVBoxLayout, QWidget)

from ...core.text import escape_html, human_size
from .filters import distance_m
from .meta import PhotoMeta
from .video import VIDEO_OK, VideoPlayer
from .viewer import ImageCanvas

PREVIEW_HEIGHT = 290    # pixels: the photo at the top of the panel
DATE_SOURCES = {"exif": "camera timestamp", "video": "video timestamp",
                "filename": "from the file name", "file": "file date only - less reliable"}


class DetailsMixin:
    """The details panel of the Photos screen."""

    # ================================================================ building
    def _build_details_panel(self) -> QWidget:
        info = QWidget()
        self.info_panel = info
        info.setMinimumWidth(230)
        info.setMaximumWidth(380)
        col = QVBoxLayout(info)
        col.setContentsMargins(8, 8, 8, 8)
        col.addWidget(self._build_side_preview())
        col.addLayout(self._build_side_rotate())
        col.addWidget(self._build_details_scroll(), 1)
        self.ext_btn = QPushButton("Open in default app (O)")
        self.reveal_btn = QPushButton("Show in folder")
        self.map_btn = QPushButton("Show on map")
        for button in (self.ext_btn, self.reveal_btn, self.map_btn):
            col.addWidget(button)
        return info

    def _build_side_preview(self) -> QWidget:
        self.side_canvas = ImageCanvas()
        self.side_stack = QStackedWidget()
        self.side_stack.setFixedHeight(PREVIEW_HEIGHT)
        self.side_stack.addWidget(self.side_canvas)
        self.side_player = None
        if VIDEO_OK:
            self.side_player = VideoPlayer(compact=True)
            self.side_player.failed.connect(self._side_video_failed)
            self.side_stack.addWidget(self.side_player)
        return self.side_stack

    def _build_side_rotate(self) -> QHBoxLayout:
        turn = QHBoxLayout()
        self.side_left = QPushButton("⟲ Rotate left")
        self.side_left.setToolTip("Turn the selected photos a quarter turn anticlockwise (L)")
        self.side_right = QPushButton("Rotate right ⟳")
        self.side_right.setToolTip("Turn the selected photos a quarter turn clockwise (R)")
        turn.addWidget(self.side_left)
        turn.addWidget(self.side_right)
        return turn

    def _build_details_scroll(self) -> QScrollArea:
        """Who is in the photo and the words about it, scrolling when they don't fit."""
        self.info_label = QLabel("Select a photo to see its details.")
        self.info_label.setWordWrap(True)
        self.info_label.setTextFormat(Qt.TextFormat.RichText)
        self.info_label.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        self.info_label.setAlignment(Qt.AlignmentFlag.AlignTop | Qt.AlignmentFlag.AlignLeft)
        body = QWidget()
        inner = QVBoxLayout(body)
        inner.setContentsMargins(0, 4, 4, 4)
        inner.addWidget(self._build_photo_people())     # first: it's where you act
        inner.addWidget(self.info_label)
        inner.addStretch(1)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        scroll.setWidget(body)
        return scroll

    # ================================================================ showing a photo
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
        self._update_photo_people(m, selected)
        if not has:
            self._show_side_picture(None)
            self.info_label.setText("Select a photo to see its details.")
            return
        self._show_side_picture(m)
        self.info_label.setText("<br>".join(self._info_lines(m, selected)))

    def _show_side_picture(self, m: "PhotoMeta | None") -> None:
        """The preview at the top of the panel; a video starts loading after a moment."""
        if m is not None and m.kind == "video" and self.side_player is not None and not self.is_offline:
            if self.side_player.path != m.path:
                self.side_player.release()
                self.side_stack.setCurrentWidget(self.side_canvas)
                self.side_canvas.set_image(self.thumbs.get(m), "Video")
                self._side_video_timer.start()
            return
        self._side_video_timer.stop()
        if self.side_player is not None and self.side_player.path:
            self.side_player.release()
        self.side_stack.setCurrentWidget(self.side_canvas)
        if m is None:
            self.side_canvas.set_image(None, "")
        else:
            self.side_canvas.set_image(self.thumbs.get(m), "Video" if m.kind == "video" else "Loading…")

    def _info_lines(self, m: PhotoMeta, selected: List[PhotoMeta]) -> List[str]:
        """What's known about a photo, as lines of rich text."""
        lines = [f"<b>{escape_html(m.name)}</b>"]
        if m.taken:
            fmt = "%A %d %B %Y, %H:%M:%S" if m.time_known else "%A %d %B %Y (time unknown)"
            lines.append(m.taken.strftime(fmt))
            lines.append(f"<span style='color:#9aa0a8'>{DATE_SOURCES.get(m.date_source, '')}</span>")
        lines.append(escape_html(m.camera))
        dims = f"{m.width} × {m.height} · " if m.width else ""
        lines.append(f"{dims}{human_size(m.size)}")
        if m.lat is not None:
            lines.append(self._where_line(m))
        mark = {1: "<span style='color:#3fb96b'>✓ Keep</span>",
                -1: "<span style='color:#e5534b'>✕ Reject</span>"}.get(m.flag)
        if mark:
            lines.append(mark)
        if m.path in self.book_sources:
            lines.append(f"<span style='color:#4c9aff'>{escape_html(self._book_state(m.path))}</span>")
        who = "" if self.photo_people.isVisibleTo(self.info_panel) else self.people_line(m.path)
        if who:                                 # (the People box says it for photos)
            lines.append(f"👤 {escape_html(who)}")
        folder = escape_html(os.path.dirname(m.path)).replace("\\", "\\​").replace("/", "/​")
        lines.append(f"<span style='color:#9aa0a8'>{folder}</span>")
        if len(selected) > 1:
            lines.append(f"<br><b>{len(selected):,} selected</b> · "
                         f"{human_size(sum(x.size for x in selected))}")
        return lines

    def _where_line(self, m: PhotoMeta) -> str:
        where = f"📍 {m.lat:.5f}, {m.lon:.5f}"
        if self.pattern.place:
            d = distance_m(m.lat, m.lon, *self.pattern.place)
            where += f" &nbsp;({d:,.0f} m from work)" if d < 10000 else f" &nbsp;({d / 1000:,.0f} km from work)"
        return where

    # ================================================================ videos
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
