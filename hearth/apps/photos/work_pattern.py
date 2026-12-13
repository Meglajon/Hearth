"""Your working week, days off and work location (used by the Work hours filter), and
the window for changing them."""
from __future__ import annotations

from datetime import date, time
from typing import List, Optional, Set, Tuple

from PySide6.QtCore import QDate, QTime
from PySide6.QtWidgets import (QAbstractItemView, QCheckBox, QDateEdit, QDialog, QDialogButtonBox,
                               QFormLayout, QGroupBox, QHBoxLayout, QLabel, QListWidget,
                               QListWidgetItem, QPushButton, QTimeEdit, QVBoxLayout)

from .qt_values import pydate, pytime

DAY_NAMES = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"]


def parse_hhmm(text: str, default: time) -> time:
    """'08:30' as a time, or `default` if it can't be read."""
    try:
        h, m = text.split(":")
        return time(int(h), int(m))
    except Exception:
        return default


class WorkPattern:
    """The user's normal working week and days off, stored in settings."""

    def __init__(self, settings):
        self.settings = settings
        data = settings.get("work_pattern", {}) or {}
        self.start = parse_hhmm(data.get("start", "08:00"), time(8, 0))
        self.end = parse_hhmm(data.get("end", "17:00"), time(17, 0))
        self.days: Set[int] = set(data.get("days", [0, 1, 2, 3, 4]))
        self.days_off: List[Tuple[date, date]] = []
        for a, b in data.get("days_off", []):
            try:
                self.days_off.append((date.fromisoformat(a), date.fromisoformat(b)))
            except (ValueError, TypeError):
                pass
        place = data.get("place")
        self.place: Optional[Tuple[float, float]] = tuple(place) if place and len(place) == 2 else None
        self.radius = int(data.get("radius", 300))

    def save(self) -> None:
        self.settings.set("work_pattern", {
            "start": self.start.strftime("%H:%M"), "end": self.end.strftime("%H:%M"),
            "days": sorted(self.days),
            "days_off": [[a.isoformat(), b.isoformat()] for a, b in sorted(self.days_off)],
            "place": list(self.place) if self.place else None,
            "radius": self.radius,
        })


class WorkPatternDialog(QDialog):
    def __init__(self, pattern: WorkPattern, parent=None):
        super().__init__(parent)
        self.pattern = pattern
        self.setWindowTitle("My working pattern")
        self.setMinimumWidth(460)
        col = QVBoxLayout(self)

        intro = QLabel("Used by the <b>Work hours</b> filter. Photos taken on your days off "
                       "(holidays, sick days) are never treated as work photos.")
        intro.setWordWrap(True)
        col.addWidget(intro)

        form = QFormLayout()
        self.start = QTimeEdit(QTime(pattern.start.hour, pattern.start.minute))
        self.end = QTimeEdit(QTime(pattern.end.hour, pattern.end.minute))
        for w in (self.start, self.end):
            w.setDisplayFormat("HH:mm")
        hours = QHBoxLayout()
        hours.addWidget(self.start)
        hours.addWidget(QLabel("to"))
        hours.addWidget(self.end)
        hours.addStretch(1)
        form.addRow("Working hours", hours)
        days_row = QHBoxLayout()
        self.day_boxes: List[QCheckBox] = []
        for i, name in enumerate(DAY_NAMES):
            box = QCheckBox(name)
            box.setChecked(i in pattern.days)
            self.day_boxes.append(box)
            days_row.addWidget(box)
        form.addRow("Working days", days_row)
        col.addLayout(form)

        group = QGroupBox("Days off (holidays, leave)")
        gcol = QVBoxLayout(group)
        self.list = QListWidget()
        self.list.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)
        gcol.addWidget(self.list)
        add_row = QHBoxLayout()
        today = QDate.currentDate()
        self.off_from = QDateEdit(today)
        self.off_to = QDateEdit(today)
        for w in (self.off_from, self.off_to):
            w.setCalendarPopup(True)
            w.setDisplayFormat("dd MMM yyyy")
        self.off_from.dateChanged.connect(self._from_changed)
        add = QPushButton("Add")
        add.clicked.connect(self._add)
        remove = QPushButton("Remove selected")
        remove.clicked.connect(self._remove)
        add_row.addWidget(self.off_from)
        add_row.addWidget(QLabel("to"))
        add_row.addWidget(self.off_to)
        add_row.addWidget(add)
        add_row.addStretch(1)
        add_row.addWidget(remove)
        gcol.addLayout(add_row)
        col.addWidget(group)

        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok
                                   | QDialogButtonBox.StandardButton.Cancel)
        buttons.accepted.connect(self._accept)
        buttons.rejected.connect(self.reject)
        col.addWidget(buttons)

        self._ranges: List[Tuple[date, date]] = sorted(pattern.days_off)
        self._refill()

    def _from_changed(self, d: QDate) -> None:
        if self.off_to.date() < d:
            self.off_to.setDate(d)

    def _refill(self) -> None:
        self.list.clear()
        for a, b in self._ranges:
            if a == b:
                text = a.strftime("%a %d %b %Y")
            else:
                text = f"{a.strftime('%a %d %b %Y')}  –  {b.strftime('%a %d %b %Y')}   ({(b - a).days + 1} days)"
            self.list.addItem(QListWidgetItem(text))

    def _add(self) -> None:
        a, b = pydate(self.off_from.date()), pydate(self.off_to.date())
        if b < a:
            a, b = b, a
        if (a, b) not in self._ranges:
            self._ranges.append((a, b))
            self._ranges.sort()
            self._refill()

    def _remove(self) -> None:
        rows = sorted({i.row() for i in self.list.selectedIndexes()}, reverse=True)
        for r in rows:
            del self._ranges[r]
        self._refill()

    def _accept(self) -> None:
        p = self.pattern
        p.start, p.end = pytime(self.start.time()), pytime(self.end.time())
        p.days = {i for i, box in enumerate(self.day_boxes) if box.isChecked()}
        p.days_off = list(self._ranges)
        p.save()
        self.accept()
