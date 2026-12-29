"""The shared layout helpers keep Hearth usable on small and scaled laptop screens."""
import os
import tempfile

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
QtWidgets = pytest.importorskip("PySide6.QtWidgets")

from hearth.core.layout import ElidedLabel, flow_bar, keep_together  # noqa: E402


@pytest.fixture(scope="module")
def app():
    return QtWidgets.QApplication.instance() or QtWidgets.QApplication([])


def _bar(n=12):
    bar, flow = flow_bar("toolbar")
    for i in range(n):
        b = QtWidgets.QPushButton(f"Button number {i}")
        b.setFixedWidth(120)
        flow.addWidget(b)
    return bar, flow


def test_flow_bar_wraps_instead_of_widening(app):
    bar, flow = _bar()
    assert flow.minimumSize().width() < 200            # only as wide as one button
    one_row = flow.heightForWidth(5000)
    assert flow.heightForWidth(400) > 2 * one_row      # several rows when narrow


def test_flow_bar_places_everything_inside(app):
    bar, flow = _bar()
    bar.resize(400, flow.heightForWidth(400))
    bar.show()
    app.processEvents()
    for i in range(flow.count()):
        g = flow.itemAt(i).geometry()
        assert g.right() <= 400 and g.left() >= 0


def test_kept_together_widgets_stay_on_one_row(app):
    bar, flow = flow_bar("toolbar")
    label, combo = QtWidgets.QLabel("Photo book:"), QtWidgets.QComboBox()
    flow.addWidget(QtWidgets.QPushButton("A long button before it"))
    flow.addWidget(keep_together(label, combo))
    bar.resize(260, flow.heightForWidth(260))
    bar.show()
    app.processEvents()
    assert label.mapTo(bar, label.rect().center()).y() == pytest.approx(
        combo.mapTo(bar, combo.rect().center()).y(), abs=4)


def test_elided_label_keeps_full_text_in_tooltip(app):
    text = "F:\\PHOTOS\\Personal\\" + "a very long folder name " * 10
    label = ElidedLabel(text, max_width=200)
    assert label.sizeHint().width() <= 200
    assert label.minimumSizeHint().width() <= 80
    assert label.toolTip() == text and label.full_text() == text
    label.resize(150, 20)
    label.show()
    app.processEvents()
    assert "…" in label.text()


def test_main_window_fits_a_laptop_screen(app, monkeypatch):
    """Every page together must fit a 1366-wide screen at 125% scaling (about 1090)."""
    monkeypatch.setenv("HEARTH_HOME", tempfile.mkdtemp())
    from hearth.app import MainWindow
    from hearth.core.settings import Settings
    win = MainWindow(Settings(os.path.join(tempfile.mkdtemp(), "s.json")))
    try:
        for app_id in ("photos", "mail"):
            win.open_app(app_id)
            app.processEvents()
        assert win.minimumSizeHint().width() <= 1090
    finally:
        for app_id in ("photos", "mail"):
            w = win.widget_for(app_id)
            if w is not None and hasattr(w, "shutdown"):
                w.shutdown()
        win.close()


def test_a_long_label_is_shortened_when_first_shown_in_a_narrow_space(app):
    box = QtWidgets.QWidget()
    row = QtWidgets.QHBoxLayout(box)
    label = ElidedLabel("A program with a really long name indeed")
    row.addWidget(label)
    box.setFixedWidth(150)
    box.show()
    app.processEvents()
    assert "…" in label.text()
    assert label.fontMetrics().horizontalAdvance(label.text()) <= label.width()
    box.close()
