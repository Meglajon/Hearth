"""Template for a new Hearth sub-app.

To make a new tool:
  1. Copy this folder and rename it (no leading underscore), e.g. ``hearth/apps/budget``.
  2. Change the id, name, icon and description below. For a proper picture, put a
     128 x 128 icon.png in the folder (hearth/make_icons.py draws the others); until then
     the emoji is shown.
  3. Build your screen in create_widget().  Restart Hearth - it appears in the sidebar.

What you are given (self.ctx):
  ctx.settings      get(key, default) / set(key, value) - saved automatically, private to this tool
  ctx.data_dir      a folder for this tool's own files (databases, caches)
  ctx.set_status()  show a message in the status bar at the bottom of the window
  ctx.main_window   the shell window; ctx.main_window.open_app("photos") switches tool
"""
from ...core.subapp import SubApp


class TemplateApp(SubApp):
    id = "template"
    name = "My new tool"
    icon = "🧩"
    order = 50                      # position in the sidebar (lower = higher up)
    description = "One line saying what this tool is for."

    def create_widget(self, parent=None):
        # Import Qt inside this method so the tool list loads instantly.
        from PySide6.QtWidgets import QLabel, QPushButton, QVBoxLayout, QWidget

        page = QWidget(parent)
        col = QVBoxLayout(page)
        col.setContentsMargins(30, 30, 30, 30)
        count = self.ctx.settings.get("clicks", 0)
        label = QLabel(f"Hello from {self.name}. Button clicked {count} times.")
        button = QPushButton("Click me")

        def clicked():
            n = self.ctx.settings.get("clicks", 0) + 1
            self.ctx.settings.set("clicks", n)
            label.setText(f"Hello from {self.name}. Button clicked {n} times.")
            self.ctx.set_status("Saved.")

        button.clicked.connect(clicked)
        col.addWidget(label)
        col.addWidget(button)
        col.addStretch(1)
        return page

    def on_activate(self):
        pass                        # called each time the user switches to this tool

    def on_close(self):
        pass                        # called when Hearth closes: stop threads, save state


APP = TemplateApp
