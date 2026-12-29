"""My apps: buttons that open the user's other programs, web pages and folders."""
from ...core.subapp import SubApp


class MyApps(SubApp):
    id = "myapps"
    name = "My apps"
    icon = "🚀"
    order = 40
    description = "Open your other programs, games and web pages from one place."

    def create_widget(self, parent=None):
        from .view import MyAppsWidget

        self.widget = MyAppsWidget(self.ctx, parent)
        return self.widget

    def on_close(self) -> None:
        widget = getattr(self, "widget", None)
        if widget is not None:
            widget.stop()


APP = MyApps
