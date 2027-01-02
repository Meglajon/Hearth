"""My apps: opens the user's other programs, games and web pages, and keeps them up to date."""
from ...core.subapp import SubApp


class MyApps(SubApp):
    id = "myapps"
    name = "My apps"
    icon = "🚀"
    order = 40
    description = "Open your games, programs and web pages, and keep them all up to date, from one place."

    def create_widget(self, parent=None):
        from .view import MyAppsWidget

        self.widget = MyAppsWidget(self.ctx, parent)
        return self.widget

    def on_activate(self) -> None:
        self.widget.refresh_if_due()

    def on_close(self) -> None:
        widget = getattr(self, "widget", None)
        if widget is not None:
            widget.stop()


APP = MyApps
