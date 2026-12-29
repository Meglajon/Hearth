"""Running one slow function off the window's own thread, for any tool."""
from __future__ import annotations

import logging
from typing import Callable, Optional, Tuple, Type

from PySide6.QtCore import QObject, QThread, Signal

log = logging.getLogger("hearth")


class Job(QThread):
    """Runs one function off the GUI thread. The function gets this job to report through.

    Exceptions listed in `worded_for_user` are shown as they are; anything else is logged
    and shown as a short message."""

    progress = Signal(str, int, int)
    partial = Signal(str, object)
    finished_ok = Signal(object)
    failed = Signal(str)

    def __init__(self, fn: Callable[["Job"], object], parent: Optional[QObject] = None,
                 worded_for_user: Tuple[Type[Exception], ...] = ()):
        super().__init__(parent)
        self.fn = fn
        self.worded_for_user = worded_for_user
        self.stop_requested = False

    def run(self) -> None:
        try:
            self.finished_ok.emit(self.fn(self))
        except self.worded_for_user as error:
            self.failed.emit(str(error))
        except Exception as error:
            log.exception("A background job failed")
            self.failed.emit(f"Something went wrong: {error}")
