"""The "People in this photo" box in the Photos details panel: say who each face Hearth
found is, check its guesses, and add people it didn't find - without opening the
People window.

A screen: it shows what it's given and sends what you typed as signals; the Photos
screen saves it (view_people.py) and the rules live in face_store.py.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import List, Optional, Tuple

from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QPixmap
from PySide6.QtWidgets import (QCompleter, QGroupBox, QHBoxLayout, QLabel, QLineEdit,
                               QPushButton, QVBoxLayout, QWidget)

FACE_SIZE = 44      # pixels: the face pictures beside the names


@dataclass
class FaceRow:
    """One face found in the photo, as the box shows it."""

    face_id: int
    crop: Optional[bytes]
    name: str           # who it is, or "" when nobody has said
    is_guess: bool      # Hearth's suggestion, not yet checked


def _face_picture(crop: Optional[bytes]) -> QPixmap:
    pixmap = QPixmap()
    if crop:
        pixmap.loadFromData(crop, "JPEG")
    if pixmap.isNull():
        pixmap = QPixmap(FACE_SIZE, FACE_SIZE)
        pixmap.fill(Qt.GlobalColor.darkGray)
    return pixmap.scaled(FACE_SIZE, FACE_SIZE, Qt.AspectRatioMode.KeepAspectRatio,
                         Qt.TransformationMode.SmoothTransformation)


class PhotoPeopleBox(QGroupBox):
    """Who is in the photo being looked at, and boxes to say so."""

    name_face = Signal(int, str)        # face id, who it is
    confirm_face = Signal(int)          # Hearth's guess for this face is right
    not_face = Signal(int)              # this face isn't who it's marked as
    tag_photos = Signal(str)            # add this person to the photos selected
    untag_photo = Signal(int)           # take back a person added by hand (person id)

    def __init__(self, parent=None):
        super().__init__("People in this photo", parent)
        self._names: List[str] = []
        self._face_edits: List[QLineEdit] = []
        self._build_ui()
        self._wire()

    # ===== building
    def _build_ui(self) -> None:
        self.col = QVBoxLayout(self)
        self.col.setContentsMargins(6, 6, 6, 6)
        self.col.setSpacing(4)
        self.rows = QVBoxLayout()
        self.rows.setSpacing(4)
        self.note = QLabel("")
        self.note.setWordWrap(True)
        self.note.setObjectName("muted")
        self.add_edit = QLineEdit()
        self.add_edit.setClearButtonEnabled(True)
        self.add_edit.setToolTip("For someone Hearth didn't find a face for (turned away, far off,\n"
                                 "in a hat): type their name and press Enter.")
        self.col.addLayout(self.rows)
        self.col.addWidget(self.note)
        self.col.addWidget(self.add_edit)

    def _wire(self) -> None:
        self.add_edit.returnPressed.connect(self._add_typed)

    def _completer(self) -> QCompleter:
        completer = QCompleter(self._names, self)
        completer.setCaseSensitivity(Qt.CaseSensitivity.CaseInsensitive)
        completer.setFilterMode(Qt.MatchFlag.MatchContains)
        return completer

    # ===== contents
    def show_people(self, faces: List[FaceRow], tagged: List[Tuple[int, str]],
                    names: List[str], selected_count: int, has_looked: bool) -> None:
        """Show a photo's faces and the people added to it by hand. `names` are everyone
        named (offered while typing); `selected_count` is how many photos a name typed
        in the bottom box goes to; `has_looked` says whether Hearth has looked for
        faces in this photo yet."""
        self._names = names
        self._clear_rows()
        self._face_edits = []
        for face in faces:
            self.rows.addWidget(self._face_row(face))
        for person, name in tagged:
            self.rows.addWidget(self._tag_row(person, name))
        if not has_looked:
            self.note.setText("Hearth hasn't looked for faces in this photo yet.")
        elif not faces and not tagged:
            self.note.setText("No faces found in this photo.")
        else:
            self.note.setText("")
        self.note.setVisible(bool(self.note.text()))
        self.add_edit.setCompleter(self._completer())
        self.add_edit.setPlaceholderText(
            f"Add someone to the {selected_count:,} selected photos…" if selected_count > 1
            else "Add someone Hearth didn't find…")

    def _clear_rows(self) -> None:
        while self.rows.count():
            widget = self.rows.takeAt(0).widget()
            if widget is not None:
                widget.deleteLater()

    def _face_row(self, face: FaceRow) -> QWidget:
        row = QWidget()
        line = QHBoxLayout(row)
        line.setContentsMargins(0, 0, 0, 0)
        picture = QLabel()
        picture.setPixmap(_face_picture(face.crop))
        picture.setFixedSize(FACE_SIZE, FACE_SIZE)
        edit = QLineEdit(face.name)
        edit.setPlaceholderText("Who is this?")
        edit.setCompleter(self._completer())
        edit.setToolTip("Type who this is and press Enter")
        self._face_edits.append(edit)
        edit.returnPressed.connect(lambda f=face, e=edit: self._face_typed(f, e.text()))
        line.addWidget(picture)
        line.addWidget(edit, 1)
        if face.is_guess:
            edit.setStyleSheet("font-style: italic; color: #9fc3ff;")
            edit.setToolTip("Hearth's guess. ✓ if it's right, or type who it really is.")
            right = QPushButton("✓")
            right.setToolTip(f"Yes, this is {face.name}")
            right.setFixedWidth(30)
            right.clicked.connect(lambda *_, f=face.face_id: self.confirm_face.emit(f))
            line.addWidget(right)
        if face.name:
            wrong = QPushButton("✕")
            wrong.setToolTip(f"This isn't {face.name}")
            wrong.setFixedWidth(30)
            wrong.clicked.connect(lambda *_, f=face.face_id: self.not_face.emit(f))
            line.addWidget(wrong)
        return row

    def _tag_row(self, person: int, name: str) -> QWidget:
        row = QWidget()
        line = QHBoxLayout(row)
        line.setContentsMargins(0, 0, 0, 0)
        label = QLabel(f"👤 {name}")
        label.setToolTip("Added by hand (Hearth didn't find their face)")
        remove = QPushButton("✕")
        remove.setToolTip(f"{name} isn't in this photo")
        remove.setFixedWidth(30)
        remove.clicked.connect(lambda *_, p=person: self.untag_photo.emit(p))
        line.addWidget(label, 1)
        line.addWidget(remove)
        return row

    # ===== typing
    def _face_typed(self, face: FaceRow, text: str) -> None:
        name = " ".join(text.split())
        if not name:
            return
        if face.is_guess and name == face.name:
            self.confirm_face.emit(face.face_id)        # Enter on a guess: it's right
        elif name != face.name or face.is_guess:
            self.name_face.emit(face.face_id, name)

    def _add_typed(self) -> None:
        name = " ".join(self.add_edit.text().split())
        if name:
            self.tag_photos.emit(name)
        self.add_edit.clear()

    def face_edits(self) -> List[QLineEdit]:
        """The name boxes of the faces shown (for tests and the self-test)."""
        return list(self._face_edits)
