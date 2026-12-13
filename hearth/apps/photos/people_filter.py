"""The "People" box in the Photos filter panel: tick the people you want to see.

A screen: who is in which photo comes from face_store.py.
"""
from __future__ import annotations

from typing import List, Set, Tuple

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (QCheckBox, QComboBox, QGroupBox, QHBoxLayout, QLabel, QLineEdit,
                               QListWidget, QListWidgetItem, QVBoxLayout)

from .face_store import Person
from .people_names import SORT_CHOICES, SORT_MOST, name_matches, sort_people

LIST_HEIGHT = 220       # pixels; long lists scroll rather than push the other filters down


def join_names(names: List[str], word: str) -> str:
    """"Mum", "Mum and Dad", "Mum, Dad and Sam" (word is "and" or "or")."""
    if len(names) <= 1:
        return "".join(names)
    return f"{', '.join(names[:-1])} {word} {names[-1]}"


class PeopleFilter(QGroupBox):
    """Checkable list of named people plus "only photos with all of them together"."""

    changed = Signal()
    sort_changed = Signal(str)          # the order chosen (people.SORT_*), to remember it

    def __init__(self, parent=None):
        super().__init__("People", parent)
        self._people: List[Person] = []
        self._build_ui()
        self._wire()

    def _build_ui(self) -> None:
        col = QVBoxLayout(self)
        self.hint = QLabel("Name people with the <b>People</b> button above the photos, "
                           "then tick them here to see only their photos.")
        self.hint.setWordWrap(True)
        self.find = QLineEdit()
        self.find.setPlaceholderText("Type a name…")
        self.find.setClearButtonEnabled(True)
        self.find.setToolTip("Narrow the list to names that match. Press Enter to tick the\n"
                             "first one shown.")
        self.sort = QComboBox()
        for key, label in SORT_CHOICES:
            self.sort.addItem(label, key)
        self.sort.setToolTip("The order people are listed in")
        top = QHBoxLayout()
        top.addWidget(self.find, 1)
        top.addWidget(self.sort)
        self.names = QListWidget()
        self.names.setToolTip("Tick people to show only photos they're in. "
                              "Tick nobody to show everyone.")
        self.together = QCheckBox("Only photos with all of them together")
        self.together.setToolTip("Ticked: every ticked person must be in the photo.\n"
                                 "Unticked: any one of them will do.")
        col.addWidget(self.hint)
        col.addLayout(top)
        col.addWidget(self.names)
        col.addWidget(self.together)
        self._show_hint(True)

    def _wire(self) -> None:
        self.names.itemChanged.connect(lambda *_: self.changed.emit())
        self.together.toggled.connect(lambda *_: self.changed.emit() if self.chosen()[0] else None)
        self.find.textChanged.connect(lambda *_: self._apply_find())
        self.find.returnPressed.connect(self._tick_first_found)
        self.sort.currentIndexChanged.connect(lambda *_: self._sort_chosen())

    def _show_hint(self, is_empty: bool) -> None:
        self.hint.setVisible(is_empty)
        for widget in (self.find, self.sort, self.names, self.together):
            widget.setVisible(not is_empty)

    # ===== contents
    def set_people(self, people: List[Person]) -> None:
        """Fill the list with these people, keeping anyone already ticked ticked."""
        self._people = list(people)
        ticked = self.chosen()[0]
        self.names.blockSignals(True)
        self.names.clear()
        for person in sort_people(people, self.sort_order()):
            item = QListWidgetItem(f"{person.name} ({person.faces})")
            item.setData(Qt.ItemDataRole.UserRole, person.id)
            item.setData(Qt.ItemDataRole.UserRole + 1, person.name)
            item.setFlags(item.flags() | Qt.ItemFlag.ItemIsUserCheckable)
            item.setCheckState(Qt.CheckState.Checked if person.id in ticked
                               else Qt.CheckState.Unchecked)
            self.names.addItem(item)
        self.names.blockSignals(False)
        self._apply_find()
        self._fit_height()
        self._show_hint(not people)
        if ticked - {p.id for p in people}:        # someone ticked was forgotten
            self.changed.emit()

    def _fit_height(self) -> None:
        """Just tall enough for the names, up to LIST_HEIGHT (then it scrolls)."""
        rows = max(1, self.names.count())
        row_height = self.names.sizeHintForRow(0) if self.names.count() else 20
        frame = 2 * self.names.frameWidth() + 4
        self.names.setFixedHeight(min(LIST_HEIGHT, rows * row_height + frame))

    # ===== order and finding
    def sort_order(self) -> str:
        """The order chosen, as people.SORT_*."""
        return self.sort.currentData() or SORT_MOST

    def set_sort_order(self, order: str) -> None:
        """Choose the order (e.g. the one remembered from last time) without announcing it."""
        index = self.sort.findData(order)
        if index >= 0 and index != self.sort.currentIndex():
            self.sort.blockSignals(True)
            self.sort.setCurrentIndex(index)
            self.sort.blockSignals(False)
            self.set_people(self._people)

    def _sort_chosen(self) -> None:
        self.set_people(self._people)
        self.sort_changed.emit(self.sort_order())

    def _apply_find(self) -> None:
        """Hide the names that don't match what's typed. Ticked people always show, so
        it's clear who the photos are being filtered by."""
        typed = self.find.text()
        for i in range(self.names.count()):
            item = self.names.item(i)
            is_shown = (item.checkState() == Qt.CheckState.Checked
                        or name_matches(item.data(Qt.ItemDataRole.UserRole + 1), typed))
            item.setHidden(not is_shown)

    def _tick_first_found(self) -> None:
        """Enter in the name box: tick the first person shown who isn't ticked yet."""
        for i in range(self.names.count()):
            item = self.names.item(i)
            if not item.isHidden() and item.checkState() != Qt.CheckState.Checked:
                item.setCheckState(Qt.CheckState.Checked)
                break
        self.find.clear()

    def _ticked_items(self) -> List[QListWidgetItem]:
        return [self.names.item(i) for i in range(self.names.count())
                if self.names.item(i).checkState() == Qt.CheckState.Checked]

    def chosen(self) -> Tuple[Set[int], bool]:
        """The ticked people's ids, and whether they must all be in the photo together."""
        ids = {item.data(Qt.ItemDataRole.UserRole) for item in self._ticked_items()}
        return ids, self.together.isChecked()

    def tick(self, person_id: int) -> None:
        """Tick one person (used by the self-test and "show their photos")."""
        for i in range(self.names.count()):
            item = self.names.item(i)
            if item.data(Qt.ItemDataRole.UserRole) == person_id:
                item.setCheckState(Qt.CheckState.Checked)

    def clear(self) -> None:
        """Untick everyone, without announcing each change."""
        self.names.blockSignals(True)
        for item in self._ticked_items():
            item.setCheckState(Qt.CheckState.Unchecked)
        self.names.blockSignals(False)
        self.together.blockSignals(True)
        self.together.setChecked(False)
        self.together.blockSignals(False)

    def describe(self) -> str:
        """"with Mum or Dad" / "with Mum and Dad together", or "" when nobody is ticked."""
        names = [item.data(Qt.ItemDataRole.UserRole + 1) for item in self._ticked_items()]
        if not names:
            return ""
        if self.together.isChecked() and len(names) > 1:
            return f"with {join_names(names, 'and')} together"
        return f"with {join_names(names, 'or')}"
