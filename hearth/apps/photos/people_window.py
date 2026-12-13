"""The People window: name the piles of look-alike faces Hearth found, check what it
suggested, and say who a face really is when it got it wrong.

A screen: the rules live in face_store.py and people.py.
"""
from __future__ import annotations

import logging
from typing import Callable, List, Optional, Tuple

from PySide6.QtCore import QEvent, QItemSelectionModel, QRect, QSize, Qt, Signal
from PySide6.QtGui import QColor, QIcon, QImage, QKeySequence, QPixmap, QShortcut
from PySide6.QtWidgets import (QAbstractItemView, QButtonGroup, QCompleter, QDialog, QHBoxLayout,
                               QInputDialog, QLabel, QLineEdit, QListView, QListWidget,
                               QListWidgetItem, QMessageBox, QProgressBar, QPushButton, QSplitter,
                               QVBoxLayout, QWidget)

from ...core.layout import ElidedLabel, flow_bar
from .face_store import CONFIRMED, SUGGESTED, Face, FaceStore
from .people_preview import FacePhoto

log = logging.getLogger("hearth.photos")

FACE_ICON = 96          # size the faces are shown at, in pixels
LIST_ICON = 40          # size of the faces in the list of people
SHOW_AT_ONCE = 400      # faces shown before "Show more"
MAX_PILES = 300         # unnamed piles listed (the rest are smaller still)

PERSON, PILE, LONE, IGNORED_VIEW = "person", "pile", "lone", "ignored"
SPLIT_KEY = "people_window_split"       # setting: widths of the three columns
PLACE_KEY = "people_window_place"       # setting: where the window was, [x, y, width, height]
DEFAULT_SPLIT = [260, 640, 280]


def view_key(kind: str, ident: Optional[int]) -> str:
    """How an entry in the list of people is labelled inside the list ("pile:3")."""
    return f"{kind}:{'' if ident is None else ident}"


def parse_view_key(key: str) -> Tuple[str, Optional[int]]:
    kind, _sep, ident = (key or "").partition(":")
    return kind, (int(ident) if ident else None)


def face_pixmap(crop: Optional[bytes], size: int) -> QPixmap:
    """A face picture from its saved JPEG, square, `size` pixels across."""
    pixmap = QPixmap()
    if crop:
        pixmap.loadFromData(crop, "JPEG")
    if pixmap.isNull():
        pixmap = QPixmap(size, size)
        pixmap.fill(QColor("#303338"))
    return pixmap.scaled(size, size, Qt.AspectRatioMode.KeepAspectRatio,
                         Qt.TransformationMode.SmoothTransformation)


class PeopleWindow(QDialog):
    """Naming and checking faces. Tells the Photos screen when names change."""

    names_changed = Signal()             # names or faces changed: re-match and refresh
    scan_wanted = Signal(bool)           # True: look for people; False: pause
    forget_wanted = Signal()             # delete all face data
    save_names_wanted = Signal()         # save the names into the photo files (or stop)
    show_in_library = Signal(str)        # a photo path

    def __init__(self, store: FaceStore, preview: Callable[[str], Optional[QImage]], parent=None,
                 settings=None):
        super().__init__(parent)
        self.store, self.preview, self.settings = store, preview, settings
        self.view: Tuple[str, Optional[int]] = ("", None)
        self.only_to_check = True
        self.limit = SHOW_AT_ONCE
        self.preview_path = ""
        self.is_scanning = False
        self._has_shown = False
        self.setWindowTitle("People")
        self.setWindowFlag(Qt.WindowType.WindowMaximizeButtonHint, True)
        self.resize(1180, 760)
        self._build_ui()
        self._wire()
        self._restore_place()
        self.refresh()

    # ================================================================ building
    def _build_ui(self) -> None:
        col = QVBoxLayout(self)
        col.addWidget(self._build_top_bar())
        split = QSplitter(Qt.Orientation.Horizontal)
        split.addWidget(self._build_who_list())
        split.addWidget(self._build_faces())
        split.addWidget(self._build_preview())
        split.setStretchFactor(1, 1)
        split.setChildrenCollapsible(False)
        split.setSizes(DEFAULT_SPLIT)
        self.split = split
        col.addWidget(split, 1)
        col.addWidget(self._build_actions())

    def _build_top_bar(self) -> QWidget:
        bar, row = flow_bar("toolbar")
        self.scan_btn = QPushButton("Look for people")
        self.scan_btn.setToolTip("Hearth looks through every photo for faces, in the background.\n"
                                 "It reads the photos, so the drive needs to be plugged in.")
        self.scan_label = QLabel("")
        self.scan_bar = QProgressBar()
        self.scan_bar.setFixedWidth(180)
        self.scan_bar.setVisible(False)
        self.save_names_btn = QPushButton("Save names into the photos…")
        self.save_names_btn.setToolTip(
            "Write who's in each photo into the photo itself, so Windows and other photo\n"
            "programs can see the names too. The pictures aren't changed. Needs the drive.")
        self.save_label = QLabel("")
        self.forget_btn = QPushButton("Delete all face data…")
        self.forget_btn.setToolTip("Forget every face and name Hearth has saved. Your photos aren't touched.")
        for widget in (self.scan_btn, self.scan_bar, self.scan_label, self.save_names_btn,
                       self.save_label, self.forget_btn):
            row.addWidget(widget)
        return bar

    def _build_who_list(self) -> QWidget:
        self.who = QListWidget()
        self.who.setIconSize(QSize(LIST_ICON, LIST_ICON))
        self.who.setToolTip("Named people first, then piles of faces that look alike.")
        return self.who

    def _build_faces(self) -> QWidget:
        box = QWidget()
        col = QVBoxLayout(box)
        col.setContentsMargins(0, 0, 0, 0)
        self.title = QLabel("")
        self.title.setObjectName("h2")
        self.hint = QLabel("")
        self.hint.setWordWrap(True)
        self.hint.setStyleSheet("color: #9aa0a8;")
        tabs = QHBoxLayout()
        self.check_tab = QPushButton("To check")
        self.checked_tab = QPushButton("Checked")
        self.tab_group = QButtonGroup(self)
        for i, b in enumerate((self.check_tab, self.checked_tab)):
            b.setCheckable(True)
            self.tab_group.addButton(b, i)
            tabs.addWidget(b)
        tabs.addStretch(1)
        self.faces = QListWidget()
        self.faces.setViewMode(QListView.ViewMode.IconMode)
        self.faces.setIconSize(QSize(FACE_ICON, FACE_ICON))
        self.faces.setGridSize(QSize(FACE_ICON + 14, FACE_ICON + 14))
        self.faces.setResizeMode(QListView.ResizeMode.Adjust)
        self.faces.setMovement(QListView.Movement.Static)
        self.faces.setUniformItemSizes(True)
        self.faces.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)
        self.more_btn = QPushButton("Show more")
        col.addWidget(self.title)
        col.addWidget(self.hint)
        col.addLayout(tabs)
        col.addWidget(self.faces, 1)
        col.addWidget(self.more_btn)
        return box

    def _build_preview(self) -> QWidget:
        box = QWidget()
        col = QVBoxLayout(box)
        col.setContentsMargins(0, 0, 0, 0)
        # one-line labels, so a long folder name or many names can't change the layout
        self.photo = FacePhoto()
        self.photo.show_text("Click a face to see the photo it's from.")
        self.photo_name = ElidedLabel("", max_width=4000, min_width=60)
        self.photo_name.setStyleSheet("color: #9aa0a8;")
        self.in_photo = ElidedLabel("", max_width=4000, min_width=60)
        self.library_btn = QPushButton("Show in the library")
        self.library_btn.setEnabled(False)
        col.addWidget(self.photo, 1)
        col.addWidget(self.photo_name)
        col.addWidget(self.in_photo)
        col.addWidget(self.library_btn)
        return box

    def _build_actions(self) -> QWidget:
        bar, row = flow_bar("actionbar")
        self.who_label = QLabel("Who is this?")
        self.name_edit = QLineEdit()
        self.name_edit.setPlaceholderText("Type a name, e.g. Mum")
        self.name_edit.setMinimumWidth(220)
        self.completer = QCompleter([], self)
        self.completer.setCaseSensitivity(Qt.CaseSensitivity.CaseInsensitive)
        self.completer.setFilterMode(Qt.MatchFlag.MatchContains)
        self.name_edit.setCompleter(self.completer)
        self.name_btn = QPushButton("Name (Enter)")
        self.name_btn.setObjectName("primary")
        self.target_label = QLabel("")
        self.target_label.setStyleSheet("color: #9aa0a8;")
        self.right_btn = QPushButton("✓ That's right (Y)")
        self.right_btn.setToolTip("Hearth's guess is right: mark these faces as checked")
        self.not_btn = QPushButton("Not them (N)")
        self.not_btn.setToolTip("Not this person, and you don't know who: back to the unnamed faces")
        self.ignore_btn = QPushButton("Ignore (Del)")
        self.ignore_btn.setToolTip("Not a face, or nobody you want to name (a stranger in the background)")
        self.unignore_btn = QPushButton("Bring back")
        self.rename_btn = QPushButton("Rename…")
        self.rename_btn.setToolTip("Change this person's name. Use a name someone else already has\n"
                                   "to join the two into one person.")
        self.remove_btn = QPushButton("Forget this name…")
        for widget in (self.who_label, self.name_edit, self.name_btn, self.target_label, self.right_btn,
                       self.not_btn, self.ignore_btn, self.unignore_btn, self.rename_btn, self.remove_btn):
            row.addWidget(widget)
        return bar

    def _wire(self) -> None:
        self.who.currentItemChanged.connect(lambda *_: self._who_chosen())
        self.tab_group.idClicked.connect(self._tab_chosen)
        self.faces.itemSelectionChanged.connect(self._selection_changed)
        self.faces.currentItemChanged.connect(lambda *_: self._show_preview())
        self.more_btn.clicked.connect(lambda *_: self._show_more())
        self.name_edit.returnPressed.connect(self.name_chosen)
        self.name_btn.clicked.connect(lambda *_: self.name_chosen())
        self.right_btn.clicked.connect(lambda *_: self.confirm_chosen())
        self.not_btn.clicked.connect(lambda *_: self.not_them())
        self.ignore_btn.clicked.connect(lambda *_: self.ignore_chosen())
        self.unignore_btn.clicked.connect(lambda *_: self.bring_back())
        self.rename_btn.clicked.connect(lambda *_: self.rename_person())
        self.remove_btn.clicked.connect(lambda *_: self.forget_person())
        self.scan_btn.clicked.connect(lambda *_: self.scan_wanted.emit(not self.is_scanning))
        self.forget_btn.clicked.connect(lambda *_: self._confirm_forget())
        self.save_names_btn.clicked.connect(lambda *_: self.save_names_wanted.emit())
        self.library_btn.clicked.connect(lambda *_: self.show_in_library.emit(self.preview_path))
        self.faces.installEventFilter(self)
        self.split.splitterMoved.connect(lambda *_: self._save_split())
        QShortcut(QKeySequence("Ctrl+A"), self.faces, activated=self.faces.selectAll)

    # ================================================================ filling the lists
    def refresh(self) -> None:
        """Re-read people and piles, staying on what was being looked at."""
        try:
            keep = self._view_anchor()
            self._fill_who()
            self.completer.model().setStringList([p.name for p in self.store.people()])
            self._select_view(keep)
            photos, faces = self.store.scanned_count()
            if not self.is_scanning:
                self.scan_label.setText(f"Looked at {photos:,} photos · {faces:,} faces found"
                                        if photos else "Hearth hasn't looked for faces yet.")
        except Exception:
            log.exception("Refreshing the People window failed")

    def _fill_who(self) -> None:
        self.who.blockSignals(True)
        self.who.clear()
        everyone = self.store.people()
        self._header(f"People ({len(everyone)})")
        for person in everyone:
            extra = f" · {person.to_check:,} to check" if person.to_check else ""
            self._entry(f"{person.name}\n{person.faces:,} photos{extra}", (PERSON, person.id),
                        self.store.cover_face(person.id))
        piles = [p for p in self.store.piles(min_faces=2)][:MAX_PILES]
        self._header(f"Unnamed - who are they? ({len(piles)})")
        for pile in piles:
            self._entry(f"Unnamed\n{pile.faces:,} faces", (PILE, pile.id), pile.first_face)
        lone, ignored = self.store.lone_count(), self.store.ignored_count()
        if lone:
            self._entry(f"Seen once\n{lone:,} faces", (LONE, None), None)
        if ignored:
            self._entry(f"Ignored\n{ignored:,} faces", (IGNORED_VIEW, None), None)
        self.who.blockSignals(False)

    def _header(self, text: str) -> None:
        item = QListWidgetItem(text)
        item.setFlags(Qt.ItemFlag.NoItemFlags)
        item.setForeground(QColor("#9aa0a8"))
        self.who.addItem(item)

    def _entry(self, text: str, key: Tuple[str, Optional[int]], face_id: Optional[int]) -> None:
        item = QListWidgetItem(text)
        item.setData(Qt.ItemDataRole.UserRole, view_key(*key))
        if face_id is not None:
            item.setIcon(QIcon(face_pixmap(self.store.crop(face_id), LIST_ICON)))
        self.who.addItem(item)

    def _view_anchor(self) -> Tuple[str, Optional[int]]:
        """What's being looked at, in a form that survives piles being renumbered: a pile
        is found again by the pile its first face is in now."""
        kind, ident = self.view
        if kind == PILE and self.faces.count():
            first: Face = self.faces.item(0).data(Qt.ItemDataRole.UserRole)
            return (PILE, self.store.pile_of(first.id))
        return self.view

    def _select_view(self, anchor: Tuple[str, Optional[int]]) -> None:
        """Select the anchor again; failing that the first entry of the same kind (after
        naming a pile, the next pile), failing that the first entry."""
        keys = [parse_view_key(self.who.item(r).data(Qt.ItemDataRole.UserRole) or "")
                for r in range(self.who.count())]
        if not anchor[0]:
            anchor = self._starting_view()
        rows = [r for r, key in enumerate(keys) if key[0] and key == anchor]
        rows = rows or [r for r, key in enumerate(keys) if key[0] and key[0] == anchor[0]]
        rows = rows or [r for r, key in enumerate(keys) if key[0]]
        if not rows:
            self._show_nothing()
            return
        self.who.blockSignals(True)
        self.who.setCurrentRow(rows[0])
        self.who.blockSignals(False)
        self._who_chosen(keep_limit=True)

    def _starting_view(self) -> Tuple[str, Optional[int]]:
        """Where to start: someone with faces to check, else the first pile to name."""
        waiting = next((p for p in self.store.people() if p.to_check), None)
        return (PERSON, waiting.id) if waiting is not None else (PILE, None)

    # ================================================================ showing faces
    def _who_chosen(self, keep_limit: bool = False) -> None:
        item = self.who.currentItem()
        key = parse_view_key(item.data(Qt.ItemDataRole.UserRole) or "") if item is not None else ("", None)
        if not key[0]:
            self._show_nothing()
            return
        if not keep_limit or key != self.view:
            self.limit = SHOW_AT_ONCE
            self.only_to_check = True
        self.view = key
        self._fill_faces()

    def _tab_chosen(self, index: int) -> None:
        self.only_to_check = index == 0
        self.limit = SHOW_AT_ONCE
        self._fill_faces()

    def _faces_for_view(self) -> List[Face]:
        kind, ident = self.view
        if kind == PERSON:
            return self.store.faces_of(ident, SUGGESTED if self.only_to_check else CONFIRMED)
        if kind == PILE:
            return self.store.pile_faces(ident)
        if kind == LONE:
            return self.store.lone_faces(self.limit)
        if kind == IGNORED_VIEW:
            return self.store.ignored_faces()
        return []

    def _fill_faces(self) -> None:
        kind, ident = self.view
        if kind == PERSON and not self.store.faces_of(ident, SUGGESTED):
            self.only_to_check = False                  # nothing to check: show the rest
        faces = self._faces_for_view()
        self.faces.clear()
        for face in faces[:self.limit]:
            item = QListWidgetItem(QIcon(face_pixmap(face.crop, FACE_ICON)), "")
            item.setData(Qt.ItemDataRole.UserRole, face)
            if face.status == SUGGESTED:
                item.setToolTip("Hearth's guess. Press Y if it's right, N if not, "
                                "or type who it really is.")
            self.faces.addItem(item)
        self.more_btn.setVisible(len(faces) > self.limit)
        self.more_btn.setText(f"Show more ({len(faces) - self.limit:,} not shown)")
        self._describe_view(len(faces))
        self._selection_changed()
        if self.faces.count():                          # show the first photo, unselected
            self.faces.setCurrentRow(0, QItemSelectionModel.SelectionFlag.NoUpdate)
            self._show_preview()
        else:
            self._clear_preview()

    def _describe_view(self, count: int) -> None:
        kind, ident = self.view
        is_person = kind == PERSON
        for widget in (self.check_tab, self.checked_tab, self.rename_btn, self.remove_btn):
            widget.setVisible(is_person)
        self.right_btn.setVisible(is_person and self.only_to_check)
        self.not_btn.setVisible(is_person)
        self.unignore_btn.setVisible(kind == IGNORED_VIEW)
        self.ignore_btn.setVisible(kind != IGNORED_VIEW)
        if is_person:
            person = next((p for p in self.store.people() if p.id == ident), None)
            name = person.name if person else ""
            self.title.setText(name)
            self.check_tab.setText(f"To check ({person.to_check:,})" if person else "To check")
            self.checked_tab.setText(f"Checked ({person.faces - person.to_check:,})" if person else "Checked")
            (self.check_tab if self.only_to_check else self.checked_tab).setChecked(True)
            self.hint.setText(
                f"Hearth thinks these are {name}. Select any that aren't and type who they "
                "really are below, or press N if you don't know. Press Y when the rest are right."
                if self.only_to_check else
                f"Faces you've said are {name}. The least typical are first, so mistakes show up "
                "at the top.")
        else:
            self.title.setText({PILE: "Who is this?", LONE: "Faces seen only once",
                                IGNORED_VIEW: "Ignored faces"}.get(kind, ""))
            self.hint.setText({
                PILE: f"{count:,} faces that look like the same person. Type who it is and press "
                      "Enter to name them all, or select the ones that are someone else first.",
                LONE: "Faces Hearth found once (often people in the background). Select any you "
                      "know and type their name, or press Delete to ignore them.",
                IGNORED_VIEW: "Faces you said to ignore. Select some and click Bring back to name them.",
            }.get(kind, ""))

    def _show_more(self) -> None:
        self.limit += SHOW_AT_ONCE
        self._fill_faces()

    def _clear_preview(self) -> None:
        self.preview_path = ""
        self.photo.show_text("")
        self.photo_name.setText("")
        self.in_photo.setText("")
        self.library_btn.setEnabled(False)

    def _show_nothing(self) -> None:
        self.view = ("", None)
        self.faces.clear()
        self._clear_preview()
        self.title.setText("No faces yet")
        self.hint.setText("Click 'Look for people'. Hearth looks through your photos in the "
                          "background (it can take a few hours for a big library) and puts faces "
                          "that look alike into piles for you to name.")
        for widget in (self.check_tab, self.checked_tab, self.rename_btn, self.remove_btn,
                       self.right_btn, self.not_btn, self.unignore_btn, self.more_btn):
            widget.setVisible(False)

    # ================================================================ choosing faces
    def chosen_faces(self) -> List[Face]:
        """The selected faces, or every face shown when none are selected."""
        items = self.faces.selectedItems() or [self.faces.item(i) for i in range(self.faces.count())]
        return [item.data(Qt.ItemDataRole.UserRole) for item in items]

    def _selection_changed(self) -> None:
        picked = len(self.faces.selectedItems())
        shown = self.faces.count()
        self.target_label.setText(f"{picked:,} selected" if picked else
                                  (f"all {shown:,} shown" if shown else ""))
        for widget in (self.name_btn, self.right_btn, self.not_btn, self.ignore_btn, self.unignore_btn):
            widget.setEnabled(shown > 0)

    def _show_preview(self) -> None:
        item = self.faces.currentItem()
        face: Optional[Face] = item.data(Qt.ItemDataRole.UserRole) if item is not None else None
        if face is None:
            return
        self.preview_path = face.path
        self.library_btn.setEnabled(True)
        self.photo_name.setText(face.path)
        names = self.store.names_in(face.path)
        self.in_photo.setText("In this photo: " + ", ".join(names) if names else "")
        self._draw_preview(face)

    def _draw_preview(self, face: Face) -> None:
        image = self.preview(face.path)
        if image is None or image.isNull():
            self.photo.show_text("Loading the photo…")
            return
        self.photo.show_photo(image, face.box)

    def photo_ready(self, path: str) -> None:
        """A photo's thumbnail has arrived: draw it if it's the one waited for."""
        if path == self.preview_path:
            self._show_preview()

    # ================================================================ saying who it is
    def name_chosen(self) -> None:
        """Name the chosen faces with what's typed (a new or existing person)."""
        name = " ".join(self.name_edit.text().split())
        faces = self.chosen_faces()
        if not name or not faces:
            self.name_edit.setFocus()
            return
        self._act(lambda: self.store.name_faces([f.id for f in faces], name))
        self.name_edit.clear()

    def confirm_chosen(self) -> None:
        self._act(lambda: self.store.confirm([f.id for f in self.chosen_faces()]))

    def not_them(self) -> None:
        self._act(lambda: self.store.not_this_person([f.id for f in self.chosen_faces()]))

    def ignore_chosen(self) -> None:
        self._act(lambda: self.store.ignore([f.id for f in self.chosen_faces()]))

    def bring_back(self) -> None:
        self._act(lambda: self.store.unignore([f.id for f in self.chosen_faces()]))

    def rename_person(self) -> None:
        kind, person = self.view
        if kind != PERSON:
            return
        old = next((p.name for p in self.store.people() if p.id == person), "")
        name, ok = QInputDialog.getText(self, "Rename", "New name:", text=old)
        name = " ".join((name or "").split())
        if not ok or not name or name == old:
            return
        other = self.store.person_named(name)
        if other is not None and other != person and QMessageBox.question(
                self, "People", f"There's already someone called {name}. Join {old} and {name} "
                "into one person?") != QMessageBox.StandardButton.Yes:
            return
        self._act(lambda: self._renamed(person, name))

    def _renamed(self, person: int, name: str) -> None:
        self.view = (PERSON, self.store.rename_person(person, name))

    def forget_person(self) -> None:
        kind, person = self.view
        if kind != PERSON:
            return
        name = next((p.name for p in self.store.people() if p.id == person), "")
        if QMessageBox.question(self, "People", f"Forget the name {name}? Their faces go back to "
                                "the unnamed piles. No photos are deleted.") != QMessageBox.StandardButton.Yes:
            return
        self._act(lambda: self.store.remove_person(person))

    def _act(self, change: Callable[[], object]) -> None:
        """Make a change, then refresh and let the Photos screen re-match in the background."""
        try:
            change()
        except Exception:
            log.exception("Changing names failed")
            QMessageBox.warning(self, "People", "That couldn't be saved. The details are in hearth.log.")
            return
        self.refresh()
        self.names_changed.emit()
        self.faces.setFocus()

    def _confirm_forget(self) -> None:
        if QMessageBox.question(self, "People", "Delete every face and name Hearth has saved?\n\n"
                                "Your photos aren't touched, but you'd have to name everyone "
                                "again.") == QMessageBox.StandardButton.Yes:
            self.forget_wanted.emit()

    # ================================================================ staying where it's put
    def _save_split(self) -> None:
        if self.settings is not None:
            self.settings.set(SPLIT_KEY, self.split.sizes())

    def _restore_place(self) -> None:
        """Put the window and its columns back where they were last time."""
        if self.settings is None:
            return
        place = self.settings.get(PLACE_KEY, None)
        if isinstance(place, list) and len(place) == 4:
            rect = QRect(*[int(n) for n in place])
            screen = self.screen().availableGeometry() if self.screen() is not None else None
            if screen is None or screen.intersects(rect):     # not on a screen that's gone
                self.setGeometry(rect)

    def showEvent(self, event) -> None:             # noqa: N802 (Qt's name)
        super().showEvent(event)
        if self.settings is not None and not self._has_shown:
            # the columns, once the window has its size (before, Qt would rescale them)
            sizes = self.settings.get(SPLIT_KEY, None)
            if (isinstance(sizes, list) and len(sizes) == 3
                    and all(isinstance(n, int) and n > 0 for n in sizes)):
                self.split.setSizes(sizes)
        self._has_shown = True

    def hideEvent(self, event) -> None:             # noqa: N802 (Qt's name)
        if self.settings is not None:
            rect = self.geometry()
            self.settings.set(PLACE_KEY, [rect.x(), rect.y(), rect.width(), rect.height()])
            self._save_split()
        super().hideEvent(event)

    # ================================================================ progress
    def set_scan_state(self, is_scanning: bool, text: str, done: int = 0, total: int = 0) -> None:
        """Show how looking for people is going."""
        self.is_scanning = is_scanning
        self.scan_btn.setText("Pause" if is_scanning else "Look for people")
        self.scan_bar.setVisible(is_scanning and total > 0)
        if total:
            self.scan_bar.setRange(0, total)
            self.scan_bar.setValue(done)
        self.scan_label.setText(text)

    def set_save_state(self, is_saving: bool, text: str) -> None:
        """Show how saving the names into the photos is going."""
        self.save_names_btn.setText("Stop saving names" if is_saving else "Save names into the photos…")
        self.save_label.setText(text)

    # ================================================================ keys
    def eventFilter(self, watched, event) -> bool:   # noqa: N802 (Qt's name)
        if watched is self.faces and event.type() == QEvent.Type.KeyPress:
            return self._face_key(event)
        return super().eventFilter(watched, event)

    def _face_key(self, event) -> bool:
        key, text = event.key(), event.text()
        modifiers = event.modifiers() & ~Qt.KeyboardModifier.KeypadModifier
        if key == Qt.Key.Key_Delete:
            self.ignore_chosen()
            return True
        if modifiers in (Qt.KeyboardModifier.NoModifier, Qt.KeyboardModifier.ShiftModifier):
            if key == Qt.Key.Key_Y and not self.right_btn.isHidden():
                self.confirm_chosen()
                return True
            if key == Qt.Key.Key_N and not self.not_btn.isHidden():
                self.not_them()
                return True
            if text and text.isprintable() and not text.isspace():
                self.name_edit.setFocus()                 # start typing a name straight away
                self.name_edit.setText(self.name_edit.text() + text)
                return True
        if key in (Qt.Key.Key_Return, Qt.Key.Key_Enter) and self.name_edit.text().strip():
            self.name_chosen()
            return True
        return False
