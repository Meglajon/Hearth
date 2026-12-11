"""Thumbnail pipeline for the grid: background decoding, disk cache, memory cache.

How it stays fast:
  * thumbnails are decoded on worker threads (Pillow releases the GIL while decoding)
  * JPEGs are decoded straight to a small size rather than full size then shrunk
  * each thumbnail is saved once to a disk cache and re-used on later runs
  * the most recently requested picture is decoded first, so whatever is on
    screen right now always wins over the background pre-load
"""
from __future__ import annotations

import os
from collections import OrderedDict
from typing import Dict, Optional

from PySide6.QtCore import QObject, QRunnable, QThreadPool, Signal
from PySide6.QtGui import QImage

from . import imaging
from .meta import PhotoMeta
from .video import VIDEO_OK, VideoThumbnailer, save_frame

MEMORY_LIMIT = 700 * 1024 * 1024       # bytes of decoded thumbnails kept in RAM
PRIORITY_BACKGROUND = 0
BACKGROUND_THREADS = 3
PRIORITY_PREVIEW = 2_000_000_000


def pil_to_qimage(im) -> QImage:
    if im.mode != "RGB":
        im = im.convert("RGB")
    data = im.tobytes("raw", "RGB")
    # .copy() so the QImage owns its pixels and no longer depends on `data`
    return QImage(data, im.width, im.height, im.width * 3, QImage.Format.Format_RGB888).copy()


class _Signals(QObject):
    # path, image (null if failed), (sharp, dhash) | None, generation it was made for
    thumb = Signal(str, QImage, object, int)
    preview = Signal(str, QImage, int)


class _ThumbJob(QRunnable):
    def __init__(self, store: "ThumbStore", path: str, size: int, mtime: float, analyse: bool,
                 gen: int = 0, fresh: bool = False):
        super().__init__()
        self.store, self.path, self.size, self.mtime, self.analyse = store, path, size, mtime, analyse
        self.gen, self.fresh = gen, fresh
        self.setAutoDelete(True)

    def run(self) -> None:
        store = self.store
        if store.closing:
            return
        try:
            im, _cached = imaging.get_thumb(store.cache_dir, self.path, self.size, self.mtime,
                                            fresh=self.fresh)
            analysis = imaging.analyse(im) if self.analyse else None
            image = pil_to_qimage(im)
        except Exception:
            image, analysis = QImage(), None
        if not store.closing:
            try:
                store.signals.thumb.emit(self.path, image, analysis, self.gen)
            except RuntimeError:
                pass          # the app is closing and the receiver has gone


class _PreviewJob(QRunnable):
    def __init__(self, store: "ThumbStore", path: str, max_edge: int, gen: int = 0):
        super().__init__()
        self.store, self.path, self.max_edge, self.gen = store, path, max_edge, gen
        self.setAutoDelete(True)

    def run(self) -> None:
        if self.store.closing:
            return
        try:
            image = pil_to_qimage(imaging.load_scaled(self.path, self.max_edge))
        except Exception:
            image = QImage()
        if not self.store.closing:
            try:
                self.store.signals.preview.emit(self.path, image, self.gen)
            except RuntimeError:
                pass


class ThumbStore(QObject):
    """Ask for a thumbnail with get(); listen to `ready` to know when to repaint."""

    ready = Signal(str)                       # a thumbnail arrived (or failed) for this path
    analysed = Signal(str, object, object)    # path, sharpness, dhash
    preview_ready = Signal(str, QImage)

    def __init__(self, cache_dir, parent=None):
        super().__init__(parent)
        self.cache_dir = cache_dir
        self.closing = False
        self.signals = _Signals()
        self.signals.thumb.connect(self._on_thumb)
        self.signals.preview.connect(self._on_preview)
        self.pool = QThreadPool(self)              # what's on screen: always has threads free
        self.pool.setMaxThreadCount(max(2, min(6, (os.cpu_count() or 4) - 1)))
        # Making thumbnails for a whole drive in the background: a few threads of its own,
        # so it never holds up what you're looking at (and a hard drive isn't made to seek
        # between a dozen files at once).
        self.bg_pool = QThreadPool(self)
        self.bg_pool.setMaxThreadCount(BACKGROUND_THREADS)
        self._cache: "OrderedDict[str, QImage]" = OrderedDict()
        self._bytes = 0
        self._pending: Dict[str, int] = {}     # path -> highest priority queued
        self._failed: set = set()
        self._tick = 1
        self.videos = VideoThumbnailer(self._video_frame, self) if VIDEO_OK else None
        self._video_keys: Dict[str, object] = {}
        # Bumped each time a photo's file is edited. A thumbnail or preview that was being
        # made from the file as it was before (slow on an external drive) is thrown away
        # when it arrives, instead of putting the unrotated picture back on screen.
        self._gen: Dict[str, int] = {}
        self._fresh: set = set()                # remake from the file, ignoring the disk cache
        self._metas: Dict[str, PhotoMeta] = {}  # photos edited this session, for remaking

    # ---- public
    def get(self, meta: PhotoMeta, urgent: bool = True) -> Optional[QImage]:
        """Cached thumbnail, or None (and it is queued for loading)."""
        img = self._cache.get(meta.path)
        if img is not None:
            self._cache.move_to_end(meta.path)
            return img
        self.request(meta, urgent)
        return None

    def peek(self, path: str) -> Optional[QImage]:
        return self._cache.get(path)

    def failed(self, path: str) -> bool:
        return path in self._failed

    def request(self, meta: PhotoMeta, urgent: bool = True) -> None:
        if self.closing or meta.path in self._failed:
            return
        if meta.kind == "video":
            self._request_video(meta, urgent)
            return
        if urgent:
            self._tick += 1
            priority = self._tick             # newest request runs first
        else:
            priority = PRIORITY_BACKGROUND
        queued = self._pending.get(meta.path)
        if queued is not None and (queued > PRIORITY_BACKGROUND or not urgent):
            return                            # already queued at least as urgently
        self._pending[meta.path] = priority
        job = _ThumbJob(self, meta.path, meta.size, meta.mtime, analyse=meta.sharp is None,
                        gen=self._gen.get(meta.path, 0), fresh=meta.path in self._fresh)
        if urgent:
            self.pool.start(job, priority)
        else:
            self.bg_pool.start(job)

    def _request_video(self, meta: PhotoMeta, urgent: bool) -> None:
        if self.videos is None or meta.path in self._pending:
            if urgent and self.videos is not None and meta.path in self._pending:
                self._tick += 1
                self._pending[meta.path] = self._tick      # wanted on screen: keep it in memory
                if meta.path in self.videos.queued:
                    self.videos.add(meta.path, urgent=True)
            return
        cached = imaging.find_cached(self.cache_dir, meta.path, meta.size, meta.mtime)
        if urgent:
            self._tick += 1
        self._pending[meta.path] = self._tick if urgent else PRIORITY_BACKGROUND
        if cached is not None:
            self._tick += 1
            self.pool.start(_ThumbJob(self, meta.path, meta.size, meta.mtime, analyse=False,
                                      gen=self._gen.get(meta.path, 0)),
                            self._tick if urgent else PRIORITY_BACKGROUND)
        else:
            self._video_keys[meta.path] = imaging.thumb_cache_path(
                self.cache_dir, meta.path, meta.size, meta.mtime)
            self.videos.add(meta.path, urgent)

    def _video_frame(self, path: str, image) -> None:
        cached = self._video_keys.pop(path, None)
        small = save_frame(image, cached, imaging.THUMB_SIZE) if (image is not None and cached) else None
        self._on_thumb(path, small if small is not None else QImage(), None,
                       self._gen.get(path, 0))

    def request_preview(self, path: str, max_edge: int) -> None:
        if not self.closing:
            self.pool.start(_PreviewJob(self, path, max_edge, self._gen.get(path, 0)),
                            PRIORITY_PREVIEW)

    def refresh(self, meta: PhotoMeta, stand_in: Optional[QImage] = None) -> None:
        """The photo's file has just been changed (rotated, straightened): remake its
        thumbnail from the file. `stand_in` (e.g. the old thumbnail turned round) is
        shown meanwhile, so the change is visible at once even on a slow drive."""
        path = meta.path
        self.forget(path)
        self._gen[path] = self._gen.get(path, 0) + 1
        for cp in (imaging.thumb_cache_path(self.cache_dir, path, meta.size, meta.mtime),
                   imaging.legacy_cache_path(self.cache_dir, path, meta.size, meta.mtime)):
            try:
                cp.unlink()
            except OSError:
                pass
        if stand_in is not None and not stand_in.isNull():
            self._keep(path, stand_in)
        self._fresh.add(path)
        self.request(meta, urgent=True)
        self._metas[path] = meta

    def forget(self, path: str) -> None:
        img = self._cache.pop(path, None)
        if img is not None:
            self._bytes -= img.sizeInBytes()
        self._failed.discard(path)
        self._pending.pop(path, None)
        self._video_keys.pop(path, None)
        if self.videos is not None:
            self.videos.cancel(path)

    def retry_failed(self) -> None:
        """Try again the thumbnails that couldn't be made, e.g. because their drive was
        unplugged and has just come back."""
        self._failed.clear()

    def pending_count(self) -> int:
        return len(self._pending)

    def video_pending(self) -> int:
        return self.videos.pending() if self.videos is not None else 0

    def shutdown(self) -> None:
        self.closing = True
        if self.videos is not None:
            self.videos.shutdown()
        self.bg_pool.clear()
        self.pool.clear()
        self.bg_pool.waitForDone(4000)
        self.pool.waitForDone(4000)

    # ---- internals
    def _on_preview(self, path: str, image: QImage, gen: int) -> None:
        if gen == self._gen.get(path, 0):
            self.preview_ready.emit(path, image)

    def _keep(self, path: str, image: QImage) -> None:
        old = self._cache.get(path)
        if old is not None:
            self._bytes -= old.sizeInBytes()
        self._bytes += image.sizeInBytes()
        self._cache[path] = image
        self._cache.move_to_end(path)
        while self._bytes > MEMORY_LIMIT and len(self._cache) > 1:
            _old, old_img = self._cache.popitem(last=False)
            self._bytes -= old_img.sizeInBytes()

    def _on_thumb(self, path: str, image: QImage, analysis, gen: int = 0) -> None:
        if gen != self._gen.get(path, 0):
            # made from the file as it was before it was edited. It may also have been
            # saved to the disk cache after the edit, so make the thumbnail once more,
            # from the file, which writes over that.
            meta = self._metas.get(path)
            if meta is not None and not self.closing:
                self._fresh.add(path)
                self._pending.pop(path, None)
                self.request(meta, urgent=True)
            return
        queued = self._pending.pop(path, None)
        self._fresh.discard(path)
        if image.isNull():
            self._failed.add(path)
        elif queued == PRIORITY_BACKGROUND and path not in self._cache:
            pass        # made in the background for later: it's saved on disk, and keeping it
                        # in memory would push out the thumbnails you're looking at
        else:
            self._keep(path, image)
        if analysis is not None and analysis[0] is not None:
            self.analysed.emit(path, analysis[0], analysis[1])
        self.ready.emit(path)
