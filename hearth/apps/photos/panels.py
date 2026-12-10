"""Side panels and dialogs for the photo browser: the power filter, the work pattern
dialog and the single-photo viewer."""
from __future__ import annotations

from datetime import date, time
from typing import Dict, List, Optional, Set, Tuple

from PySide6.QtCore import QDate, QSize, Qt, QTime, Signal
from PySide6.QtGui import QColor, QImage, QPainter, QPixmap
from PySide6.QtWidgets import (QAbstractItemView, QCheckBox, QComboBox, QDateEdit, QDialog,
                               QDialogButtonBox, QFormLayout, QGroupBox, QHBoxLayout, QLabel,
                               QListWidget, QListWidgetItem, QPushButton, QScrollArea, QSpinBox, QStackedWidget,
                               QTimeEdit, QVBoxLayout, QWidget)

from ...core.layout import ElidedLabel, flow_bar
from .filters import FilterSpec
from .meta import PhotoMeta
from .video import VIDEO_OK, VideoPlayer

DAY_NAMES = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"]
ALL_YEARS = "All years"


def key_code(key) -> int:
    """Qt key enum -> int, whichever enum style this PySide6 version uses."""
    try:
        return int(key)
    except TypeError:
        return int(key.value)


def qdate(d: date) -> QDate:
    return QDate(d.year, d.month, d.day)


def pydate(q: QDate) -> date:
    return date(q.year(), q.month(), q.day())


def pytime(q: QTime) -> time:
    return time(q.hour(), q.minute())


def parse_hhmm(text: str, default: time) -> time:
    try:
        h, m = text.split(":")
        return time(int(h), int(m))
    except Exception:
        return default


def _year_text(year: int, count: int) -> str:
    """How a year shows in the Year list: '2024   (1,234)'."""
    return f"{year}   ({count:,})"


# ---------------------------------------------------------------- work pattern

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


# ---------------------------------------------------------------- the power filter

class FilterPanel(QScrollArea):
    changed = Signal()
    edit_pattern = Signal()
    set_place = Signal()
    detect_place = Signal()
    show_place = Signal()
    cleared = Signal()                 # "Clear all filters": the search box is cleared too

    TYPE_CHOICES = [
        ("Everything", None, None),
        ("Photos only", {"image"}, None),
        ("Videos only", {"video"}, None),
        ("Camera photos & videos", None, {"camera"}),
        ("Screenshots", None, {"screenshot"}),
        ("WhatsApp", None, {"whatsapp"}),
        ("Other (downloads, edits, scans)", None, {"other"}),
    ]
    MARK_CHOICES = [
        ("Any", None), ("Unmarked", {0}), ("Keep ✓", {1}), ("Reject ✕", {-1}),
        ("Not rejected", {0, 1}),
    ]
    BOOK_CHOICES = ["Any", "In this photo book", "Not in this photo book"]
    PLACE_CHOICES = ["Anywhere", "Taken at work", "Not taken at work", "Has a location",
                     "No location recorded"]

    def __init__(self, pattern: WorkPattern, parent=None):
        super().__init__(parent)
        self.pattern = pattern
        self._quiet = False
        self.blur_threshold: Optional[float] = None
        self.setWidgetResizable(True)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.setMinimumWidth(292)
        self.setMaximumWidth(340)
        body = QWidget()
        body.setObjectName("filterPanel")
        self.setWidget(body)
        col = QVBoxLayout(body)
        col.setContentsMargins(10, 8, 10, 10)
        col.setSpacing(6)

        # ---- year: the quickest way to narrow things down, so it comes first
        yrow = QHBoxLayout()
        yrow.setSpacing(4)
        ylabel = QLabel("Year")
        ylabel.setObjectName("h3")
        self.year_prev = QPushButton("− 1")
        self.year_prev.setToolTip("The year before (only years with photos)")
        self.year = QComboBox()
        self.year.setToolTip("Show one year. Use − 1 / + 1 to step through the years.")
        self.year.setPlaceholderText("Custom dates")
        self.year.addItem(ALL_YEARS, None)
        self.year.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        self.year.setMinimumContentsLength(9)
        self.year_next = QPushButton("+ 1")
        self.year_next.setToolTip("The year after (only years with photos)")
        for b in (self.year_prev, self.year_next):
            b.setFixedWidth(44)
        yrow.addWidget(ylabel)
        yrow.addWidget(self.year_prev)
        yrow.addWidget(self.year, 1)
        yrow.addWidget(self.year_next)
        col.addLayout(yrow)

        # ---- quick presets
        quick = QGroupBox("Quick filters")
        q = QVBoxLayout(quick)
        row = QHBoxLayout()
        self.work_btn = QPushButton("Work hours")
        self.work_btn.setToolTip("Show photos taken during your working hours on working days,\n"
                                 "skipping bank holidays and your days off. Click again to turn off.")
        self.weekend_btn = QPushButton("Evenings && weekends")
        self.weekend_btn.setToolTip("The opposite: everything taken outside working hours.\n"
                                    "Click again to turn off.")
        for b in (self.work_btn, self.weekend_btn):
            b.setCheckable(True)                    # lit up only while that filter is applied
        self.work_btn.clicked.connect(
            lambda *_: self.apply_work_preset() if self.work_btn.isChecked() else self.clear())
        self.weekend_btn.clicked.connect(
            lambda *_: self.apply_personal_preset() if self.weekend_btn.isChecked() else self.clear())
        row.addWidget(self.work_btn)
        row.addWidget(self.weekend_btn)
        q.addLayout(row)
        row2 = QHBoxLayout()
        clear = QPushButton("Clear all filters")
        clear.clicked.connect(lambda *_: self.clear())
        self.clear_btn = clear
        pattern_btn = QPushButton("My working pattern…")
        pattern_btn.clicked.connect(lambda *_: self.edit_pattern.emit())
        row2.addWidget(clear)
        row2.addWidget(pattern_btn)
        q.addLayout(row2)
        col.addWidget(quick)

        # ---- when
        when = QGroupBox("When")
        w = QVBoxLayout(when)
        self.use_dates = QCheckBox("Between dates")
        w.addWidget(self.use_dates)
        drow = QHBoxLayout()
        self.date_from = QDateEdit(QDate.currentDate().addYears(-1))
        self.date_to = QDateEdit(QDate.currentDate())
        for d in (self.date_from, self.date_to):
            d.setCalendarPopup(True)
            d.setDisplayFormat("dd MMM yyyy")
            d.setKeyboardTracking(False)    # typing a year: filter once it's finished, not per digit
            d.setToolTip("Changing a date switches 'Between dates' on")
        drow.addWidget(self.date_from)
        drow.addWidget(QLabel("to"))
        drow.addWidget(self.date_to)
        w.addLayout(drow)

        w.addWidget(QLabel("Days of the week"))
        days = QHBoxLayout()
        days.setSpacing(2)
        self.day_btns: List[QPushButton] = []
        for name in DAY_NAMES:
            b = QPushButton(name[:2])
            b.setCheckable(True)
            b.setChecked(True)
            b.setToolTip(name)
            b.setMinimumWidth(30)
            b.setStyleSheet("padding: 5px 2px;")
            self.day_btns.append(b)
            days.addWidget(b)
        w.addLayout(days)

        self.use_time = QCheckBox("Between times of day")
        w.addWidget(self.use_time)
        trow = QHBoxLayout()
        self.time_from = QTimeEdit(QTime(8, 0))
        self.time_to = QTimeEdit(QTime(17, 0))
        for t in (self.time_from, self.time_to):
            t.setDisplayFormat("HH:mm")
            t.setKeyboardTracking(False)
            t.setToolTip("Changing a time switches 'Between times of day' on")
        trow.addWidget(self.time_from)
        trow.addWidget(QLabel("to"))
        trow.addWidget(self.time_to)
        w.addLayout(trow)

        self.skip_bank = QCheckBox("Leave out UK bank holidays")
        self.skip_off = QCheckBox("Leave out my days off")
        self.trusted = QCheckBox("Only trust camera timestamps")
        self.trusted.setToolTip("Ignore files whose only date is the file's modified date,\n"
                                "which can change when photos are copied or edited.")
        w.addWidget(self.skip_bank)
        w.addWidget(self.skip_off)
        w.addWidget(self.trusted)
        col.addWidget(when)

        # ---- where
        where = QGroupBox("Where")
        wh = QVBoxLayout(where)
        self.place = QComboBox()
        self.place.addItems(self.PLACE_CHOICES)
        wh.addWidget(self.place)
        rrow = QHBoxLayout()
        rrow.addWidget(QLabel("within"))
        self.radius = QSpinBox()
        self.radius.setRange(50, 50000)
        self.radius.setSingleStep(50)
        self.radius.setSuffix(" m")
        self.radius.setValue(pattern.radius)
        rrow.addWidget(self.radius)
        rrow.addWidget(QLabel("of work"))
        rrow.addStretch(1)
        wh.addLayout(rrow)
        self.place_label = QLabel()
        self.place_label.setObjectName("muted")
        self.place_label.setWordWrap(True)
        wh.addWidget(self.place_label)
        detect_btn = QPushButton("Find my workplace from my photos")
        detect_btn.setToolTip("Looks for the spot where your working-hours photos\n"
                              "were taken on the most different days.")
        detect_btn.clicked.connect(lambda *_: self.detect_place.emit())
        wh.addWidget(detect_btn)
        prow = QHBoxLayout()
        place_btn = QPushButton("Use selected photo")
        place_btn.setToolTip("Set the work location to where the selected photo was taken.")
        place_btn.clicked.connect(lambda *_: self.set_place.emit())
        self.map_btn = QPushButton("Check on map")
        self.map_btn.clicked.connect(lambda *_: self.show_place.emit())
        prow.addWidget(place_btn)
        prow.addWidget(self.map_btn)
        wh.addLayout(prow)
        col.addWidget(where)

        # ---- what
        what = QGroupBox("What")
        wt = QFormLayout(what)
        wt.setContentsMargins(6, 6, 6, 6)
        self.kind = QComboBox()
        self.kind.addItems([c[0] for c in self.TYPE_CHOICES])
        self.mark = QComboBox()
        self.mark.addItems([c[0] for c in self.MARK_CHOICES])
        self.book = QComboBox()
        self.book.addItems(self.BOOK_CHOICES)
        wt.addRow("Type", self.kind)
        wt.addRow("Marked", self.mark)
        wt.addRow("Book", self.book)
        self.shape = QComboBox()
        self.shape.addItems(["Any", "Landscape", "Portrait", "Square-ish"])
        wt.addRow("Shape", self.shape)
        self.min_mp = QComboBox()
        self.min_mp.addItems(["Any size", "At least 2 MP", "At least 5 MP", "At least 8 MP"])
        self.min_mp.setToolTip("Leave out small pictures (screenshots, WhatsApp, web images)\n"
                               "that won't print well. 2 MP is fine for a 6x4 print.")
        wt.addRow("Quality", self.min_mp)
        self.blurry = QCheckBox("Possibly blurry (softest 10%)")
        self.blurry.setToolTip("The least sharp tenth of the photos analysed so far.\n"
                               "A rough guide: night shots and plain subjects also score low.")
        wt.addRow(self.blurry)
        self.hide_blurry = QCheckBox("Hide possibly blurry (softest 10%)")
        wt.addRow(self.hide_blurry)
        self.hide_copies = QCheckBox("Hide copies - show one of each")
        self.hide_copies.setToolTip("Edited versions (~2), '(1)' and '- Copy' files, and identical\n"
                                    "pictures saved under other names: only the best one is shown.")
        wt.addRow(self.hide_copies)
        self.hide_similar = QCheckBox("Hide repeats - best shot of each moment")
        self.hide_similar.setToolTip("Shots taken within a few seconds of each other, or similar\n"
                                     "shots of the same scene within two minutes, count as one\n"
                                     "moment: only the best (Keep-marked, then sharpest) is shown.")
        wt.addRow(self.hide_similar)
        col.addWidget(what)

        cam = QGroupBox("Camera / phone")
        c = QVBoxLayout(cam)
        self.cameras = QListWidget()
        self.cameras.setMaximumHeight(110)
        self.cameras.setSelectionMode(QAbstractItemView.SelectionMode.NoSelection)
        c.addWidget(self.cameras)
        col.addWidget(cam)

        self.invert = QCheckBox("Invert: show everything that does NOT match")
        col.addWidget(self.invert)
        col.addStretch(1)

        # ---- wiring
        # changing a date or time turns its filter on (the boxes were greyed out before,
        # which made it look as if dates couldn't be changed)
        for d in (self.date_from, self.date_to):
            d.dateChanged.connect(lambda *_: self._switch_on(self.use_dates))
            d.dateChanged.connect(lambda *_: self._sync_year())
        self.use_dates.toggled.connect(self._dates_toggled)
        self.year.activated.connect(self._year_chosen)
        self.year_prev.clicked.connect(lambda *_: self.step_year(-1))
        self.year_next.clicked.connect(lambda *_: self.step_year(1))
        for t in (self.time_from, self.time_to):
            t.timeChanged.connect(lambda *_: self._switch_on(self.use_time))
        for sig in (self.use_dates.toggled, self.use_time.toggled, self.skip_bank.toggled,
                    self.skip_off.toggled, self.trusted.toggled, self.blurry.toggled,
                    self.hide_blurry.toggled, self.hide_copies.toggled, self.hide_similar.toggled,
                    self.shape.currentIndexChanged, self.min_mp.currentIndexChanged,
                    self.invert.toggled, self.date_from.dateChanged, self.date_to.dateChanged,
                    self.time_from.timeChanged, self.time_to.timeChanged,
                    self.place.currentIndexChanged, self.kind.currentIndexChanged,
                    self.mark.currentIndexChanged, self.book.currentIndexChanged,
                    self.radius.valueChanged, self.cameras.itemChanged):
            sig.connect(self._emit)
        for b in self.day_btns:
            b.toggled.connect(self._emit)
        self.radius.valueChanged.connect(self._radius_changed)
        self.refresh_pattern()
        self._sync_year()

    # ---- state
    def _emit(self, *_args) -> None:
        if not self._quiet:
            self._sync_presets()
            self.changed.emit()

    def _preset_state(self) -> tuple:
        return (tuple(b.isChecked() for b in self.day_btns), self.use_time.isChecked(),
                self.time_from.time().toString("HH:mm"), self.time_to.time().toString("HH:mm"),
                self.skip_bank.isChecked(), self.skip_off.isChecked(), self.trusted.isChecked(),
                self.invert.isChecked())

    def _sync_presets(self) -> None:
        """Light up a quick-filter button only while its settings are exactly what's applied."""
        p = self.pattern
        days = tuple(i in p.days for i in range(7))
        hours = (p.start.strftime("%H:%M"), p.end.strftime("%H:%M"))
        now = self._preset_state()
        self.work_btn.setChecked(now == (days, True) + hours + (True, True, True, False))
        self.weekend_btn.setChecked(now == (days, True) + hours + (True, True, False, True))

    def is_filtered(self) -> bool:
        return bool(self.describe())

    def _switch_on(self, box) -> None:
        if not self._quiet and not box.isChecked():
            self._quiet = True                  # one refresh, from the date change itself
            box.setChecked(True)
            self._quiet = False

    def _enable_inputs(self, *_args) -> None:
        pass                                    # the boxes stay usable; see _switch_on

    def _radius_changed(self, value: int) -> None:
        self.pattern.radius = int(value)
        self.pattern.save()

    def refresh_pattern(self) -> None:
        p = self.pattern
        n = len(p.days_off)
        self.skip_off.setText(f"Leave out my days off ({n} period{'s' if n != 1 else ''} set)")
        self._sync_presets()
        self.map_btn.setEnabled(bool(p.place))
        if p.place:
            self.place_label.setText(f"Work location set: {p.place[0]:.4f}, {p.place[1]:.4f}")
        else:
            self.place_label.setText("Work location not set yet.")
        hours = f"{p.start.strftime('%H:%M')}–{p.end.strftime('%H:%M')}"
        days = ", ".join(DAY_NAMES[d] for d in sorted(p.days))
        self.work_btn.setToolTip(f"Show photos taken {hours} on {days},\n"
                                 "skipping bank holidays and your days off.")

    def set_date_span(self, first: Optional[date], last: Optional[date]) -> None:
        """Default the date boxes to the span of the library (only while unused)."""
        if first and last:
            self._span = (first, last)
        if self.use_dates.isChecked() or not first or not last:
            return
        self._reset_dates()

    def _reset_dates(self) -> None:
        """Date boxes back to the whole library, without filtering by them."""
        span = getattr(self, "_span", None)
        was = self._quiet
        self._quiet = True
        try:
            if span:
                self.date_from.setDate(qdate(span[0]))
                self.date_to.setDate(qdate(span[1]))
        finally:
            self._quiet = was
        self._sync_year()

    def _dates_toggled(self, on: bool) -> None:
        """Turning 'Between dates' off puts the dates back to everything, so nothing is
        left over from an earlier year or range."""
        if not on and not self._quiet:
            self._reset_dates()
        self._sync_year()

    # ---- year stepping
    def set_years(self, counts: Dict[int, int]) -> None:
        """The years that have photos, with how many in each, for the Year list.

        Called about once a second while a folder loads: when the years are the same as
        before only the counts are updated, so an open list isn't rebuilt under the mouse.
        """
        years = sorted(counts, reverse=True)
        self._quiet = True
        try:
            if years == [self.year.itemData(i) for i in range(1, self.year.count())]:
                for i, y in enumerate(years, start=1):
                    self.year.setItemText(i, _year_text(y, counts[y]))
            else:
                self.year.clear()
                self.year.addItem(ALL_YEARS, None)
                for y in years:
                    self.year.addItem(_year_text(y, counts[y]), y)
        finally:
            self._quiet = False
        self._sync_year()

    def years(self) -> List[int]:
        return sorted(self.year.itemData(i) for i in range(1, self.year.count()))

    def chosen_year(self) -> Optional[int]:
        """The year being shown, when the dates are exactly one whole calendar year."""
        if not self.use_dates.isChecked():
            return None
        a, b = pydate(self.date_from.date()), pydate(self.date_to.date())
        if a.year == b.year and (a.month, a.day) == (1, 1) and (b.month, b.day) == (12, 31):
            return a.year
        return None

    def show_year(self, year: Optional[int]) -> None:
        """Filter to one calendar year (None: all years)."""
        if year is None:
            self._set(lambda: (self.use_dates.setChecked(False), self._reset_dates()))
            return

        def go():
            self.date_from.setDate(QDate(year, 1, 1))
            self.date_to.setDate(QDate(year, 12, 31))
            self.use_dates.setChecked(True)
        self._set(go)

    def step_year(self, delta: int) -> None:
        """− 1 / + 1: the previous or next year that has photos. From 'All years' (or a
        custom range) it starts at the year the dates are in, else the latest year."""
        years = self.years()
        if not years:
            return
        current = self.chosen_year()
        if current is None:
            if self.use_dates.isChecked():
                start = pydate(self.date_from.date()).year
                target = start if start in years else years[-1]
            else:
                target = years[-1]
        else:
            later = [y for y in years if y > current]
            earlier = [y for y in years if y < current]
            if delta > 0:
                target = later[0] if later else current
            else:
                target = earlier[-1] if earlier else current
        self.show_year(target)

    def _year_chosen(self, index: int) -> None:
        self.show_year(self.year.itemData(index))

    def _sync_year(self, *_args) -> None:
        """Keep the Year list and its − / + buttons in step with the date boxes."""
        year = self.chosen_year()
        if year is not None:
            index = self.year.findData(year)
        elif self.use_dates.isChecked():
            index = -1                              # shows "Custom dates"
        else:
            index = 0
        self.year.setCurrentIndex(index)
        years = self.years()
        current = year if year is not None else None
        self.year_prev.setEnabled(bool(years) and (current is None or current > years[0]))
        self.year_next.setEnabled(bool(years) and (current is None or current < years[-1]))

    def set_cameras(self, counts: Dict[str, int]) -> None:
        unchecked = {self.cameras.item(i).data(Qt.ItemDataRole.UserRole)
                     for i in range(self.cameras.count())
                     if self.cameras.item(i).checkState() != Qt.CheckState.Checked}
        self._quiet = True
        self.cameras.clear()
        for name, n in sorted(counts.items(), key=lambda kv: -kv[1]):
            item = QListWidgetItem(f"{name}  ({n:,})")
            item.setData(Qt.ItemDataRole.UserRole, name)
            item.setFlags(Qt.ItemFlag.ItemIsEnabled | Qt.ItemFlag.ItemIsUserCheckable)
            item.setCheckState(Qt.CheckState.Unchecked if name in unchecked
                               else Qt.CheckState.Checked)
            self.cameras.addItem(item)
        self._quiet = False

    def _set(self, fn) -> None:
        self._quiet = True
        try:
            fn()
        finally:
            self._quiet = False
        self._enable_inputs()
        self._sync_presets()
        self._sync_year()
        self.changed.emit()

    def clear(self) -> None:
        def go():
            self.use_dates.setChecked(False)
            self.use_time.setChecked(False)
            for b in self.day_btns:
                b.setChecked(True)
            for box in (self.skip_bank, self.skip_off, self.trusted, self.blurry, self.invert,
                        self.hide_blurry, self.hide_copies, self.hide_similar):
                box.setChecked(False)
            for combo in (self.place, self.kind, self.mark, self.book, self.shape, self.min_mp):
                combo.setCurrentIndex(0)
            for i in range(self.cameras.count()):
                self.cameras.item(i).setCheckState(Qt.CheckState.Checked)
            self._reset_dates()                     # dates back to the whole library
            p = self.pattern
            self.time_from.setTime(QTime(p.start.hour, p.start.minute))
            self.time_to.setTime(QTime(p.end.hour, p.end.minute))
        self._set(go)
        self.cleared.emit()

    def _apply_pattern(self, invert: bool) -> None:
        p = self.pattern

        def go():
            for i, b in enumerate(self.day_btns):
                b.setChecked(i in p.days)
            self.use_time.setChecked(True)
            self.time_from.setTime(QTime(p.start.hour, p.start.minute))
            self.time_to.setTime(QTime(p.end.hour, p.end.minute))
            self.skip_bank.setChecked(True)
            self.skip_off.setChecked(True)
            self.trusted.setChecked(not invert)
            self.invert.setChecked(invert)
        self._set(go)

    def apply_work_preset(self) -> None:
        self._apply_pattern(False)

    def apply_personal_preset(self) -> None:
        self._apply_pattern(True)

    def book_mode(self) -> int:
        return self.book.currentIndex()

    def spec(self) -> FilterSpec:
        s = FilterSpec()
        if self.use_dates.isChecked():
            a, b = pydate(self.date_from.date()), pydate(self.date_to.date())
            s.date_from, s.date_to = min(a, b), max(a, b)
        days = {i for i, b in enumerate(self.day_btns) if b.isChecked()}
        if len(days) < 7:
            s.weekdays = days
        if self.use_time.isChecked():
            s.time_from = pytime(self.time_from.time())
            s.time_to = pytime(self.time_to.time()).replace(second=59)
        s.exclude_bank_holidays = self.skip_bank.isChecked()
        if self.skip_off.isChecked():
            s.exclude_ranges = list(self.pattern.days_off)
        s.trusted_only = self.trusted.isChecked()

        place = self.place.currentIndex()
        if place in (1, 2) and self.pattern.place:
            s.near = (self.pattern.place[0], self.pattern.place[1], float(self.radius.value()))
            s.near_mode = "inside" if place == 1 else "outside"
        elif place == 3:
            s.gps = "with"
        elif place == 4:
            s.gps = "without"

        _label, kinds, origins = self.TYPE_CHOICES[self.kind.currentIndex()]
        s.kinds, s.origins = kinds, origins
        s.flags = self.MARK_CHOICES[self.mark.currentIndex()][1]
        if self.blurry.isChecked() and self.blur_threshold is not None:
            s.max_sharp = self.blur_threshold
        if self.hide_blurry.isChecked() and self.blur_threshold is not None:
            s.min_sharp = self.blur_threshold
        s.shape = ["any", "landscape", "portrait", "square"][self.shape.currentIndex()]
        s.min_pixels = [0, 2_000_000, 5_000_000, 8_000_000][self.min_mp.currentIndex()]

        total = self.cameras.count()
        checked = {self.cameras.item(i).data(Qt.ItemDataRole.UserRole) for i in range(total)
                   if self.cameras.item(i).checkState() == Qt.CheckState.Checked}
        if total and len(checked) < total:
            s.cameras = checked
        s.invert = self.invert.isChecked()
        return s

    def needs_place(self) -> bool:
        return self.place.currentIndex() in (1, 2) and not self.pattern.place

    def uses_marks(self) -> bool:
        return self.mark.currentIndex() != 0

    def uses_book(self) -> bool:
        return self.book.currentIndex() != 0

    def describe(self) -> str:
        """Short plain-English summary of the active filter, for the status line."""
        parts = []
        days = [i for i, b in enumerate(self.day_btns) if b.isChecked()]
        if len(days) < 7:
            parts.append("/".join(DAY_NAMES[d] for d in days) or "no days")
        if self.use_time.isChecked():
            parts.append(f"{self.time_from.time().toString('HH:mm')}–{self.time_to.time().toString('HH:mm')}")
        if self.chosen_year() is not None:
            parts.append(str(self.chosen_year()))
        elif self.use_dates.isChecked():
            parts.append(f"{self.date_from.date().toString('d MMM yy')}–{self.date_to.date().toString('d MMM yy')}")
        if self.skip_bank.isChecked():
            parts.append("no bank holidays")
        if self.skip_off.isChecked():
            parts.append("no days off")
        if self.trusted.isChecked():
            parts.append("camera dates only")
        if self.place.currentIndex():
            parts.append(self.place.currentText().lower())
        if self.kind.currentIndex():
            parts.append(self.kind.currentText().lower())
        if self.mark.currentIndex():
            parts.append(self.mark.currentText().lower())
        if self.blurry.isChecked():
            parts.append("possibly blurry")
        if self.hide_blurry.isChecked():
            parts.append("not blurry")
        if self.shape.currentIndex():
            parts.append(self.shape.currentText().lower())
        if self.min_mp.currentIndex():
            parts.append(self.min_mp.currentText().lower())
        if self.hide_copies.isChecked():
            parts.append("no copies")
        if self.hide_similar.isChecked():
            parts.append("no repeats")
        if self.book.currentIndex():
            parts.append(self.book.currentText().lower())
        off = sum(1 for i in range(self.cameras.count())
                  if self.cameras.item(i).checkState() != Qt.CheckState.Checked)
        if off:
            parts.append(f"{off} camera{'s' if off != 1 else ''} hidden")
        text = ", ".join(parts)
        if self.invert.isChecked():
            text = f"NOT ({text})" if text else "inverted"
        return text


# ---------------------------------------------------------------- single photo viewer

class ImageCanvas(QWidget):
    """Paints one image, fitted to the widget."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self._image: Optional[QImage] = None
        self._pix: Optional[QPixmap] = None
        self._pix_key = None
        self.message = ""
        self.setMinimumSize(200, 150)

    def image(self) -> Optional[QImage]:
        return self._image

    def set_image(self, image: Optional[QImage], message: str = "") -> None:
        self._image = image if image is not None and not image.isNull() else None
        self._pix = None
        self.message = message
        self.update()

    def paintEvent(self, _event) -> None:
        p = QPainter(self)
        p.fillRect(self.rect(), QColor("#141516"))
        if self._image is None:
            if self.message:
                p.setPen(QColor("#9aa0a8"))
                p.drawText(self.rect(), Qt.AlignmentFlag.AlignCenter, self.message)
            p.end()
            return
        dpr = float(self.devicePixelRatioF())
        key = (self.width(), self.height(), dpr)
        if self._pix is None or self._pix_key != key:
            target = QSize(max(1, int(self.width() * dpr)), max(1, int(self.height() * dpr)))
            scaled = self._image.scaled(target, Qt.AspectRatioMode.KeepAspectRatio,
                                        Qt.TransformationMode.SmoothTransformation)
            self._pix = QPixmap.fromImage(scaled)
            self._pix.setDevicePixelRatio(dpr)
            self._pix_key = key
        w = int(round(self._pix.width() / dpr))
        h = int(round(self._pix.height() / dpr))
        p.drawPixmap((self.width() - w) // 2, (self.height() - h) // 2, self._pix)
        p.end()


class Viewer(QWidget):
    """Full-window view of one photo with culling keys. Emits what the user asks for."""

    closed = Signal()
    step = Signal(int)               # -1 previous, +1 next
    action = Signal(str)             # keep | reject | clear | book

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        col = QVBoxLayout(self)
        col.setContentsMargins(0, 0, 0, 0)
        col.setSpacing(0)
        bar, row = flow_bar("toolbar")          # wraps on a small screen
        back = QPushButton("←  Back to grid (Esc)")
        back.clicked.connect(lambda *_: self.closed.emit())
        prev_btn = QPushButton("◀")
        next_btn = QPushButton("▶")
        prev_btn.clicked.connect(lambda *_: self.step.emit(-1))
        next_btn.clicked.connect(lambda *_: self.step.emit(1))
        self.title = ElidedLabel("", max_width=520, min_width=120)
        self.title.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        keep = QPushButton("✓ Keep (K)")
        keep.setObjectName("keep")
        reject = QPushButton("✕ Reject (X)")
        reject.setObjectName("reject")
        clear = QPushButton("Clear (U)")
        book = QPushButton("Add to photo book (C)")
        turn_left = QPushButton("⟲ Rotate left")
        turn_left.setToolTip("Turn a quarter turn anticlockwise (L)")
        turn_right = QPushButton("Rotate right ⟳")
        turn_right.setToolTip("Turn a quarter turn clockwise (R)")
        level = QPushButton("Straighten… (S)")
        turn_left.clicked.connect(lambda *_: self.action.emit("rotate_ccw"))
        turn_right.clicked.connect(lambda *_: self.action.emit("rotate_cw"))
        level.clicked.connect(lambda *_: self.action.emit("straighten"))
        keep.clicked.connect(lambda *_: self.action.emit("keep"))
        reject.clicked.connect(lambda *_: self.action.emit("reject"))
        clear.clicked.connect(lambda *_: self.action.emit("clear"))
        book.clicked.connect(lambda *_: self.action.emit("book"))
        for b in (back, prev_btn, next_btn, keep, reject, clear, book, turn_left, turn_right, level):
            b.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        row.addWidget(back)
        row.addWidget(prev_btn)
        row.addWidget(next_btn)
        row.addWidget(self.title)
        row.addWidget(keep)
        row.addWidget(reject)
        row.addWidget(clear)
        row.addWidget(book)
        row.addSpacing(10)
        row.addWidget(turn_left)
        row.addWidget(turn_right)
        row.addWidget(level)
        self.canvas = ImageCanvas()
        self.stack = QStackedWidget()
        self.stack.addWidget(self.canvas)
        self.player = None
        if VIDEO_OK:
            self.player = VideoPlayer()
            self.player.failed.connect(self._video_failed)
            self.stack.addWidget(self.player)
        col.addWidget(bar)
        col.addWidget(self.stack, 1)
        self.path = ""
        self.is_video = False

    def show_photo(self, meta: PhotoMeta, quick: Optional[QImage], position: str,
                   in_book: bool) -> None:
        self.path = meta.path
        mark = {1: "   ✓ KEEP", -1: "   ✕ REJECT"}.get(meta.flag, "")
        when = meta.taken.strftime("%A %d %B %Y, %H:%M") if meta.taken else ""
        book = "   [in photo book]" if in_book else ""
        self.title.setText(f"  {position}     {meta.name}     {when}{mark}{book}")
        self.is_video = meta.kind == "video"
        if self.is_video and self.player is not None:
            self.stack.setCurrentWidget(self.player)
            self.player.load(meta.path, autoplay=True)
            return
        self.stop_video()
        self.stack.setCurrentWidget(self.canvas)
        if self.is_video:
            self.canvas.set_image(quick, "Video - press O to play it in your default player")
        else:
            self.canvas.set_image(quick, "Loading…")

    def stop_video(self) -> None:
        if self.player is not None:
            self.player.release()

    def _video_failed(self, path: str, message: str) -> None:
        if path == self.path:
            self.player.release()
            self.stack.setCurrentWidget(self.canvas)
            self.canvas.set_image(None, f"{message}\nPress O to open it in your default player.")

    def set_full_image(self, path: str, image: QImage) -> None:
        if path == self.path and not image.isNull():
            self.canvas.set_image(image)

    def keyPressEvent(self, event) -> None:
        key = event.key()
        table = {
            key_code(Qt.Key.Key_Escape): lambda: self.closed.emit(),
            key_code(Qt.Key.Key_Return): lambda: self.closed.emit(),
            key_code(Qt.Key.Key_Enter): lambda: self.closed.emit(),
            key_code(Qt.Key.Key_Space): self._space,
            key_code(Qt.Key.Key_Right): lambda: self.step.emit(1),
            key_code(Qt.Key.Key_Down): lambda: self.step.emit(1),
            key_code(Qt.Key.Key_Left): lambda: self.step.emit(-1),
            key_code(Qt.Key.Key_Up): lambda: self.step.emit(-1),
            key_code(Qt.Key.Key_Backspace): lambda: self.step.emit(-1),
            key_code(Qt.Key.Key_K): lambda: self.action.emit("keep"),
            key_code(Qt.Key.Key_P): lambda: self.action.emit("keep"),
            key_code(Qt.Key.Key_X): lambda: self.action.emit("reject"),
            key_code(Qt.Key.Key_Delete): lambda: self.action.emit("reject"),
            key_code(Qt.Key.Key_U): lambda: self.action.emit("clear"),
            key_code(Qt.Key.Key_C): lambda: self.action.emit("book"),
            key_code(Qt.Key.Key_O): lambda: self.action.emit("external"),
            key_code(Qt.Key.Key_R): lambda: self.action.emit("rotate_cw"),
            key_code(Qt.Key.Key_L): lambda: self.action.emit("rotate_ccw"),
            key_code(Qt.Key.Key_S): lambda: self.action.emit("straighten"),
        }
        fn = table.get(key_code(key))
        if fn:
            fn()
            event.accept()
        else:
            super().keyPressEvent(event)

    def _space(self) -> None:
        if self.is_video and self.player is not None and self.player.path:
            self.player.toggle()            # Space plays/pauses a video
        else:
            self.step.emit(1)

    def wheelEvent(self, event) -> None:
        delta = event.angleDelta().y()
        if delta:
            self.step.emit(-1 if delta > 0 else 1)
        event.accept()
