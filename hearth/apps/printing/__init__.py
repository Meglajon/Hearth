"""3D printing: opens Workbench (the 3D printer program) and shows the library of parts.

Workbench is a complete program of its own, in the `workbench` folder here; it runs beside
Hearth and has its own window. Hearth only reads the library's folders.
"""
from ...core.subapp import SubApp


class PrintingApp(SubApp):
    id = "printing"
    name = "3D printing"
    icon = "🧊"
    order = 30
    description = ("Prepare designs for the 3D printer and fill its SD card, and keep every part you've "
                   "printed so that it can be made again.")

    def __init__(self, ctx):
        super().__init__(ctx)
        self.widget = None

    def create_widget(self, parent=None):
        from .view import PrintingWidget

        self.widget = PrintingWidget(self.ctx, parent)
        return self.widget

    def on_activate(self) -> None:
        if self.widget is not None:
            self.widget.refresh()

    def on_close(self) -> None:
        if self.widget is not None:
            self.widget.stop()


APP = PrintingApp
