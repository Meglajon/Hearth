from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (QFrame, QHBoxLayout, QLabel, QPushButton, QScrollArea,
                               QVBoxLayout, QWidget)


class HomeWidget(QWidget):
    def __init__(self, ctx, parent=None):
        super().__init__(parent)
        self.ctx = ctx
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        outer.addWidget(scroll)
        body = QWidget()
        scroll.setWidget(body)
        col = QVBoxLayout(body)
        col.setContentsMargins(36, 30, 36, 30)
        col.setSpacing(14)

        title = QLabel("Hearth")
        title.setObjectName("h1")
        intro = QLabel("Home life, kept in one place. Pick a tool on the left, or open one from here.")
        intro.setObjectName("muted")
        col.addWidget(title)
        col.addWidget(intro)

        window = ctx.main_window
        for app in getattr(window, "apps", []):
            if app.id == ctx.app_id:
                continue
            col.addWidget(self._card(app))

        tip = QLabel(
            "Adding a tool: copy the folder <b>hearth/apps/_template</b>, rename it, and "
            "restart. It appears here and in the sidebar automatically. Each tool gets its own "
            "settings and its own data folder, and a fault in one never stops the others.")
        tip.setWordWrap(True)
        tip.setObjectName("muted")
        tip.setTextFormat(Qt.TextFormat.RichText)
        col.addSpacing(10)
        col.addWidget(tip)
        col.addStretch(1)

    def _card(self, app) -> QFrame:
        card = QFrame()
        card.setObjectName("card")
        row = QHBoxLayout(card)
        row.setContentsMargins(18, 14, 18, 14)
        icon = QLabel(app.icon)
        icon.setStyleSheet("font-size: 28px;")
        icon.setFixedWidth(48)
        text = QVBoxLayout()
        name = QLabel(app.name)
        name.setObjectName("h2")
        desc = QLabel(app.description)
        desc.setWordWrap(True)
        desc.setObjectName("muted")
        text.addWidget(name)
        text.addWidget(desc)
        button = QPushButton("Open")
        button.setObjectName("primary")
        button.setFixedWidth(90)
        button.clicked.connect(lambda *_, app_id=app.id: self.ctx.main_window.open_app(app_id))
        row.addWidget(icon)
        row.addLayout(text, 1)
        row.addWidget(button)
        return card
