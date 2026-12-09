"""Notice when the window stops responding, and write down why.

A timer on the main thread ticks four times a second. A small background thread checks
the ticks; if they stop for more than a few seconds, it writes what the main thread is
busy with into hearth.log (once per freeze), so a "it hung" can be tracked down later.
"""
from __future__ import annotations

import logging
import sys
import threading
import time
import traceback

from PySide6.QtCore import QObject, QTimer

log = logging.getLogger("hearth.stall")

_watch = None


class StallWatch(QObject):
    def __init__(self, app, limit: float = 3.0):
        super().__init__(app)
        self.limit = limit
        self.last = time.monotonic()
        self.main_id = threading.get_ident()
        self.stalls = 0
        self._timer = QTimer(self)
        self._timer.setInterval(250)
        self._timer.timeout.connect(self._tick)
        self._timer.start()
        self._stop = False
        threading.Thread(target=self._watch, name="stallwatch", daemon=True).start()

    def _tick(self) -> None:
        self.last = time.monotonic()

    def _watch(self) -> None:
        reported = False
        while not self._stop:
            time.sleep(0.5)
            gap = time.monotonic() - self.last
            if gap > self.limit and not reported:
                reported = True
                self.stalls += 1
                frame = sys._current_frames().get(self.main_id)
                stack = "".join(traceback.format_stack(frame)) if frame is not None else "(no stack)"
                log.warning("The window stopped responding for over %.0f s. Main thread was in:\n%s",
                            gap, stack)
            elif gap < 1.0 and reported:
                log.warning("The window is responding again.")
                reported = False

    def stop(self) -> None:
        self._stop = True


def install(app) -> StallWatch:
    global _watch
    if _watch is None:
        _watch = StallWatch(app)
    return _watch
