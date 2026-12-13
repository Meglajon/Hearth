"""The "People" box in the Photos filter panel: tick the people you want to see.

A screen: who is in which photo comes from face_store.py.
"""
from __future__ import annotations

from typing import List, Set, Tuple

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import QCheckBox, QGroupBox, QLabel, QListWidget, QListWidgetItem, QVBoxLayout

from .face_store import Person

LIST_HEIGHT = 150       # pixels; long lists scroll rather than push the other filters down


def join_names(names: List[str], word: str) -> str:
    """"Mum", "Mum and Dad", "Mum, Dad and Sam" (word is "and" or "or")."""
    if len(names) <= 1:
        return "".join(names)
    return f"{', '.join(names[:-1])} {word} {names[-1]}"


class PeopleFilter(QGroupBox):
    """Checkable list of named people plus "only photos with all of them together"."""

    changed = Signal()

    def __init__(self, parent=None):
        super().__init__("People", parent)
        self._build_ui()
        self._wire()

    def _build_ui(self) -> None:
        col = QVBoxLayout(self)
        self.hint = QLabel("Name people with the <b>People</b> button above the photos, "
                           "then tick them here to see only their photos.")
        self.hint.setWordWrap(True)
        self.names = QListWidget()
        self.names.setToolTip("Tick people to show only photos they're in. "
                              "Tick nobody to show everyone.")
        self.together = QCheckBox("Only photos with all of them together")
        self.together.setToolTip("Ticked: every ticked person must be in the photo.\n"
                                 "Unticked: any one of them will do.")
        for widget in (self.hint, self.names, self.together):
            col.addWidget(widget)
        self._show_hint(True)

    def _wire(self) -> None:
        self.names.itemChanged.connect(lambda *_: self.changed.emit())
        self.together.toggled.connect(lambda *_: self.changed.emit() if self.chosen()[0] else None)

    def _show_hint(self, is_empty: bool) -> None:
        self.hint.setVisible(is_empty)
        self.names.setVisible(not is_empty)
        self.together.setVisible(not is_empty)

    # ===== contents
    def set_people(self, people: List[Person]) -> None:
        """Fill the list with these people, keeping anyone already ticked ticked."""
        ticked = self.chosen()[0]
        self.names.blockSignals(True)
        self.names.clear()
        for person in people:
            item = QListWidgetItem(f"{person.name} ({person.faces})")
            item.setData(Qt.ItemDataRole.UserRole, person.id)
            item.setData(Qt.ItemDataRole.UserRole + 1, person.name)
            item.setFlags(item.flags() | Qt.ItemFlag.ItemIsUserCheckable)
            item.setCheckState(Qt.CheckState.Checked if person.id in ticked
                               else Qt.CheckState.Unchecked)
            self.names.addItem(item)
        self.names.blockSignals(False)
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
