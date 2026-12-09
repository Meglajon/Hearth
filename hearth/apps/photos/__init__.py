"""Photos: a fast image browser with a timestamp power filter."""
from ...core.subapp import SubApp


class PhotosApp(SubApp):
    id = "photos"
    name = "Photos"
    icon = "🖼"
    order = 10
    description = ("Browse a photo library fast, filter by day and time to clear out work "
                   "photos, find duplicates, and copy picks into photo-book folders.")

    def __init__(self, ctx):
        super().__init__(ctx)
        self.widget = None

    def create_widget(self, parent=None):
        from .view import PhotosWidget
        self.widget = PhotosWidget(self.ctx, parent)
        return self.widget

    def on_close(self):
        if self.widget is not None:
            self.widget.shutdown()


APP = PhotosApp
