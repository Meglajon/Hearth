"""Doing a long job on the window's own thread without freezing it: small chunks with a
progress dialog in between."""
from __future__ import annotations

from typing import Callable

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QApplication, QProgressDialog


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
