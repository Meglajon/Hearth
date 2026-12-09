"""Home: the front page listing every installed tool."""
from ...core.subapp import SubApp


class HomeApp(SubApp):
    id = "home"
    name = "Home"
    icon = "🏠"
    order = 0
    description = "Everything installed in Hearth, in one place."

    def create_widget(self, parent=None):
        from .view import HomeWidget
        return HomeWidget(self.ctx, parent)


APP = HomeApp
