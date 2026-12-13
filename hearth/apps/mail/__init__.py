"""Mail: a simple Gmail client - read, write, reply, tidy - that also sorts email into
categories and pulls out insurance documents, subscriptions and bills."""
from ...core.subapp import SubApp


class MailApp(SubApp):
    id = "mail"
    name = "Mail"
    icon = "✉"
    order = 20
    description = ("Your Gmail, kept simple: read, write, reply and tidy up. It also sorts "
                   "email into categories and pulls out your latest insurance documents, "
                   "subscriptions and bills.")

    def __init__(self, ctx):
        super().__init__(ctx)
        self.widget = None

    def create_widget(self, parent=None):
        from .view import MailWidget
        self.widget = MailWidget(self.ctx, parent)
        return self.widget

    def on_close(self):
        if self.widget is not None:
            self.widget.shutdown()


APP = MailApp
