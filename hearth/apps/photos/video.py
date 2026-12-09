"""Video playback and video thumbnails, using Qt's own player (it decodes iPhone/Pixel
HEVC and H.264 without anything extra installed).

If Qt's multimedia add-on is missing, VIDEO_OK is False and the rest of the photo
browser carries on, with videos opening in the default app instead.
"""
from __future__ import annotations

import logging
import os
from collections import deque
from pathlib import Path
from typing import Callable, Deque, Optional, Tuple

from PySide6.QtCore import QObject, Qt, QTimer, QUrl, Signal
from PySide6.QtGui import QImage
from PySide6.QtWidgets import QHBoxLayout, QLabel, QPushButton, QSlider, QVBoxLayout, QWidget

log = logging.getLogger("hearth.photos.video")

try:
    from PySide6.QtMultimedia import QAudioOutput, QMediaPlayer, QVideoSink
    from PySide6.QtMultimediaWidgets import QVideoWidget
    VIDEO_OK = True
except Exception:  # pragma: no cover - depends on the install
    VIDEO_OK = False


def fmt_ms(ms: int) -> str:
    s = max(0, int(ms // 1000))
    h, rem = divmod(s, 3600)
    m, s = divmod(rem, 60)
    return f"{h}:{m:02d}:{s:02d}" if h else f"{m}:{s:02d}"


class VideoPlayer(QWidget):
    """A video with play/pause, a seek bar, the time, and mute.

    Call load(path) to show a video (paused on its first frame, or playing) and
    release() before the file is moved or deleted, so Windows doesn't keep it locked.
    """

    failed = Signal(str, str)          # path, message

    def __init__(self, compact: bool = False, parent=None):
        super().__init__(parent)
        self.path = ""
        self._duration = 0
        self._seeking = False
        col = QVBoxLayout(self)
        col.setContentsMargins(0, 0, 0, 0)
        col.setSpacing(4)

        self.video = QVideoWidget()
        self.video.setAspectRatioMode(Qt.AspectRatioMode.KeepAspectRatio)
        self.video.setStyleSheet("background: #141516;")
        self.video.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        col.addWidget(self.video, 1)

        bar = QHBoxLayout()
        bar.setContentsMargins(6 if not compact else 0, 0, 6 if not compact else 0, 4)
        self.play_btn = QPushButton("▶")
        self.play_btn.setToolTip("Play / pause (Space)")
        self.play_btn.setFixedWidth(40)
        self.seek = QSlider(Qt.Orientation.Horizontal)
        self.seek.setRange(0, 0)
        self.time = QLabel("0:00 / 0:00")
        self.time.setObjectName("muted")
        self.mute_btn = QPushButton("🔊")
        self.mute_btn.setCheckable(True)
        self.mute_btn.setToolTip("Mute")
        self.mute_btn.setFixedWidth(40)
        for b in (self.play_btn, self.mute_btn):
            b.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        bar.addWidget(self.play_btn)
        bar.addWidget(self.seek, 1)
        bar.addWidget(self.time)
        bar.addWidget(self.mute_btn)
        col.addLayout(bar)

        self.player = QMediaPlayer(self)
        self.audio = QAudioOutput(self)
        self.player.setAudioOutput(self.audio)
        self.player.setVideoOutput(self.video)

        self.play_btn.clicked.connect(lambda *_: self.toggle())
        self.mute_btn.toggled.connect(self._mute)
        self.seek.sliderPressed.connect(self._seek_start)
        self.seek.sliderReleased.connect(self._seek_end)
        self.seek.valueChanged.connect(self._seek_moved)
        self.player.durationChanged.connect(self._duration_changed)
        self.player.positionChanged.connect(self._position_changed)
        self.player.playbackStateChanged.connect(self._state_changed)
        self.player.errorOccurred.connect(self._error)
        self.player.mediaStatusChanged.connect(self._status)

    # ---- public
    def load(self, path: str, autoplay: bool = False) -> None:
        if path == self.path:
            if autoplay and not self.is_playing():
                self.player.play()
            return
        self.path = path
        self._duration = 0
        self.seek.setRange(0, 0)
        self.time.setText("0:00 / 0:00")
        self.player.setSource(QUrl.fromLocalFile(path))
        if autoplay:
            self.player.play()
        else:
            self.player.pause()           # shows the first frame without playing

    def toggle(self) -> None:
        if not self.path:
            return
        if self.is_playing():
            self.player.pause()
        else:
            if self.player.mediaStatus() == QMediaPlayer.MediaStatus.EndOfMedia:
                self.player.setPosition(0)
            self.player.play()

    def is_playing(self) -> bool:
        return self.player.playbackState() == QMediaPlayer.PlaybackState.PlayingState

    def release(self) -> None:
        """Stop and let go of the file."""
        if self.path:
            self.player.stop()
            self.player.setSource(QUrl())
            self.path = ""

    def set_muted(self, muted: bool) -> None:
        self.mute_btn.setChecked(muted)

    # ---- internals
    def _mute(self, on: bool) -> None:
        self.audio.setMuted(bool(on))
        self.mute_btn.setText("🔇" if on else "🔊")

    def _duration_changed(self, ms: int) -> None:
        self._duration = int(ms)
        self.seek.setRange(0, max(0, int(ms)))
        self._update_time(self.player.position())

    def _position_changed(self, ms: int) -> None:
        if not self._seeking:
            self.seek.blockSignals(True)
            self.seek.setValue(int(ms))
            self.seek.blockSignals(False)
        self._update_time(ms)

    def _update_time(self, ms: int) -> None:
        self.time.setText(f"{fmt_ms(ms)} / {fmt_ms(self._duration)}")

    def _seek_start(self) -> None:
        self._seeking = True

    def _seek_end(self) -> None:
        self._seeking = False
        self.player.setPosition(self.seek.value())

    def _seek_moved(self, value: int) -> None:
        # clicks on the bar and arrow keys (not dragging): jump straight there
        if not self._seeking:
            self.player.setPosition(value)
        self._update_time(value)

    def _state_changed(self, state) -> None:
        self.play_btn.setText("❚❚" if state == QMediaPlayer.PlaybackState.PlayingState else "▶")

    def _status(self, status) -> None:
        S = QMediaPlayer.MediaStatus
        if status == S.InvalidMedia:
            self._error(None, "This video's format isn't supported here.")
        elif status in (S.LoadingMedia, S.StalledMedia, S.BufferingMedia):
            self.time.setText("Loading…")
        else:
            self._update_time(self.player.position())

    def _error(self, _err, message: str) -> None:
        if self.path:
            log.warning("Video error for %s: %s", self.path, message)
            self.failed.emit(self.path, message or "This video couldn't be played.")


class VideoThumbnailer(QObject):
    """Grabs one frame from each video, one video at a time, for grid thumbnails.

    Runs quietly in the background: the player is muted (no audio output at all)
    and gives up on a video after a few seconds.
    """

    TIMEOUT_MS = 6000

    def __init__(self, on_frame: Callable[[str, Optional[QImage]], None], parent=None):
        super().__init__(parent)
        self.on_frame = on_frame
        self.queue: Deque[Tuple[str, int, int]] = deque()
        self.queued = set()
        self.current = ""
        self._frames = 0
        self.closing = False
        self.player = QMediaPlayer(self)
        self.sink = QVideoSink(self)
        self.player.setVideoSink(self.sink)
        self.sink.videoFrameChanged.connect(self._frame)
        self.player.errorOccurred.connect(lambda *_: self._finish(None))
        self.player.mediaStatusChanged.connect(self._status)
        self.timer = QTimer(self)
        self.timer.setSingleShot(True)
        self.timer.setInterval(self.TIMEOUT_MS)
        self.timer.timeout.connect(lambda: self._finish(None))

    def add(self, path: str, urgent: bool = True) -> None:
        if self.closing or path in self.queued or path == self.current:
            return
        self.queued.add(path)
        if urgent:
            self.queue.appendleft((path, 0, 0))
        else:
            self.queue.append((path, 0, 0))
        if not self.current:
            QTimer.singleShot(0, self._next)

    def cancel(self, path: str) -> None:
        """Drop a video from the queue and let go of it if it's being read now."""
        if path in self.queued:
            self.queued.discard(path)
            self.queue = deque(q for q in self.queue if q[0] != path)
        if path == self.current:
            self._finish(None, notify=False)

    def pending(self) -> int:
        return len(self.queue) + (1 if self.current else 0)

    def shutdown(self) -> None:
        self.closing = True
        self.queue.clear()
        self.timer.stop()
        try:
            self.player.stop()
            self.player.setSource(QUrl())
        except RuntimeError:
            pass

    def _next(self) -> None:
        if self.closing or self.current:
            return
        while self.queue:
            path, _a, _b = self.queue.popleft()
            self.queued.discard(path)
            if os.path.exists(path):
                self.current = path
                self._frames = 0
                self.timer.start()
                self.player.setSource(QUrl.fromLocalFile(path))
                self.player.play()
                return

    def _status(self, status) -> None:
        if status in (QMediaPlayer.MediaStatus.InvalidMedia, QMediaPlayer.MediaStatus.EndOfMedia):
            if self.current and self._frames == 0:
                self._finish(None)

    def _frame(self, frame) -> None:
        if not self.current or not frame.isValid():
            return
        self._frames += 1
        # skip the very first frames, which are often black or blurred
        if frame.startTime() < 250_000 and self._frames < 10:
            return
        image = frame.toImage()                # applies the video's rotation
        if image.isNull():
            return
        self._finish(image)

    def _finish(self, image: Optional[QImage], notify: bool = True) -> None:
        if not self.current:
            return
        path = self.current
        self.current = ""
        self.timer.stop()
        self.player.stop()
        self.player.setSource(QUrl())
        if notify and not self.closing:
            self.on_frame(path, image)
        QTimer.singleShot(0, self._next)


def save_frame(image: QImage, cache_file: Path, max_edge: int) -> Optional[QImage]:
    """Shrink a video frame to thumbnail size and keep it in the cache."""
    if image is None or image.isNull():
        return None
    small = image.scaled(max_edge, max_edge, Qt.AspectRatioMode.KeepAspectRatio,
                         Qt.TransformationMode.SmoothTransformation)
    small = small.convertToFormat(QImage.Format.Format_RGB888)
    try:
        cache_file.parent.mkdir(parents=True, exist_ok=True)
        tmp = cache_file.with_suffix(f".{os.getpid()}.tmp.jpg")
        if small.save(str(tmp), "JPG", 82):
            os.replace(tmp, cache_file)
    except OSError:
        pass
    return small
