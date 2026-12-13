"""The Photos screen's own logic that needs Qt: the Year control and thumbnail refreshes.

Runs without a display (Qt's "offscreen" platform). Skipped where Qt can't load.
"""
import os
import time
from datetime import date

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
QtWidgets = pytest.importorskip("PySide6.QtWidgets")

from PIL import Image  # noqa: E402
from PySide6.QtCore import Qt  # noqa: E402
from PySide6.QtGui import QColor, QImage  # noqa: E402
from PySide6.QtTest import QTest  # noqa: E402

from hearth.apps.photos.meta import read_meta  # noqa: E402
from hearth.apps.photos.panels import ALL_YEARS, FilterPanel  # noqa: E402
from hearth.apps.photos.qt_values import pydate  # noqa: E402
from hearth.apps.photos.work_pattern import WorkPattern  # noqa: E402
from hearth.apps.photos.thumbs import ThumbStore  # noqa: E402


class _Settings(dict):
    def get(self, key, default=None):
        return super().get(key, default)

    def set(self, key, value):
        self[key] = value


@pytest.fixture(scope="module")
def app():
    return QtWidgets.QApplication.instance() or QtWidgets.QApplication([])


@pytest.fixture
def panel(app):
    p = FilterPanel(WorkPattern(_Settings()))
    p.set_years({2023: 5, 2024: 3, 2026: 2})
    p.set_date_span(date(2023, 2, 1), date(2026, 8, 30))
    return p


def _dates(p):
    return pydate(p.date_from.date()), pydate(p.date_to.date())


# ---------------------------------------------------------------- year control

def test_year_steps_through_years_that_have_photos(panel):
    assert panel.year.currentText() == ALL_YEARS
    panel.step_year(-1)                     # from "All years": the latest year
    assert panel.chosen_year() == 2026
    panel.step_year(-1)                     # 2025 has no photos, so it's skipped
    assert panel.chosen_year() == 2024
    assert _dates(panel) == (date(2024, 1, 1), date(2024, 12, 31))
    spec = panel.spec()
    assert (spec.date_from, spec.date_to) == (date(2024, 1, 1), date(2024, 12, 31))
    assert panel.describe() == "2024"
    panel.step_year(-1)
    assert panel.chosen_year() == 2023
    assert not panel.year_prev.isEnabled()  # nothing earlier
    panel.step_year(1)
    assert panel.chosen_year() == 2024


def test_choosing_a_year_from_the_list(panel):
    panel._year_chosen(panel.year.findData(2023))
    assert panel.chosen_year() == 2023
    panel._year_chosen(0)                   # "All years"
    assert not panel.use_dates.isChecked()
    assert panel.spec().date_from is None


def test_turning_dates_off_resets_them_fully(panel):
    panel.show_year(2024)
    panel.use_dates.setChecked(False)
    assert _dates(panel) == (date(2023, 2, 1), date(2026, 8, 30))   # back to the whole library
    assert panel.year.currentText() == ALL_YEARS
    assert panel.spec().is_empty()
    assert panel.describe() == ""


def test_clear_resets_the_year(panel):
    panel.show_year(2026)
    panel.clear()
    assert panel.year.currentText() == ALL_YEARS
    assert not panel.use_dates.isChecked()
    assert _dates(panel) == (date(2023, 2, 1), date(2026, 8, 30))


def test_a_custom_range_is_not_shown_as_a_year(panel):
    panel.date_from.setDate(panel.date_from.date().addDays(3))
    assert panel.use_dates.isChecked()      # changing a date switches dates on
    assert panel.chosen_year() is None
    assert panel.year.currentIndex() == -1  # "Custom dates"


def _type_year(panel, text):
    """Type into the Year box the way a person would, then press Enter."""
    edit = panel.year.lineEdit()
    edit.selectAll()
    QTest.keyClicks(edit, text)
    QTest.keyClick(edit, Qt.Key.Key_Return)


def test_typing_a_year_shows_it(panel):
    _type_year(panel, "2024")
    assert panel.chosen_year() == 2024
    assert panel.year.currentText().startswith("2024")


def test_typing_a_year_with_no_photos_still_shows_it(panel):
    _type_year(panel, "2019")
    assert panel.chosen_year() == 2019
    assert _dates(panel) == (date(2019, 1, 1), date(2019, 12, 31))
    assert panel.year.currentText() == "2019   (no photos)"
    panel.step_year(1)                      # + 1 goes on to the next year that has photos
    assert panel.chosen_year() == 2023


def test_typing_all_shows_every_year(panel):
    panel.show_year(2023)
    _type_year(panel, "all")
    assert not panel.use_dates.isChecked()
    assert panel.year.currentText() == ALL_YEARS


def test_typing_nonsense_changes_nothing(panel):
    panel.show_year(2023)
    seen = []
    panel.changed.connect(lambda: seen.append(1))
    _type_year(panel, "banana")
    assert panel.chosen_year() == 2023
    assert panel.year.currentText().startswith("2023")      # the box is put back
    assert seen == []


def test_new_years_wait_until_typing_is_finished(panel, monkeypatch):
    monkeypatch.setattr(panel, "_is_typing_year", lambda: True)
    panel.set_years({2020: 1, 2023: 5, 2024: 3, 2026: 2})
    assert panel.year.findData(2020) == -1  # held back while someone types
    monkeypatch.setattr(panel, "_is_typing_year", lambda: False)
    panel._year_typed()
    assert panel.year.findData(2020) > 0


# ---------------------------------------------------------------- thumbnails after an edit

def _wait(app, until, seconds=10.0):
    end = time.time() + seconds
    while time.time() < end and not until():
        app.processEvents()
        time.sleep(0.01)
    return until()


def test_old_thumbnail_arriving_after_a_rotation_is_ignored(app, tmp_path):
    """On a slow external drive a thumbnail made before the rotation can arrive after it.
    It must not put the unrotated picture back."""
    path = str(tmp_path / "wide.jpg")
    Image.new("RGB", (800, 400), (200, 40, 40)).save(path)
    meta = read_meta(path)
    store = ThumbStore(tmp_path / "cache")
    try:
        old = QImage(400, 200, QImage.Format.Format_RGB888)
        old.fill(QColor("red"))
        Image.new("RGB", (400, 800), (200, 40, 40)).save(path)   # the file, now turned
        meta = read_meta(path)
        stand_in = QImage(200, 400, QImage.Format.Format_RGB888)
        store.refresh(meta, stand_in)
        assert store.peek(path).width() == 200          # shown turned at once
        store._on_thumb(path, old, None, 0)             # the stale one turns up late
        assert store.peek(path).width() == 200
        # and the thumbnail is remade from the file itself
        assert _wait(app, lambda: not store.pending_count())
        img = store.peek(path)
        assert img is not None and img.height() > img.width()
    finally:
        store.shutdown()


def test_year_counts_update_without_rebuilding_the_list(panel):
    panel.show_year(2024)
    panel.set_years({2023: 9, 2024: 4, 2026: 2})       # more photos read, same years
    assert panel.year.itemText(panel.year.findData(2024)).startswith("2024")
    assert "(4)" in panel.year.itemText(panel.year.findData(2024))
    assert panel.chosen_year() == 2024                 # still showing the same year
    panel.set_years({2022: 1, 2023: 9, 2024: 4, 2026: 2})   # a new year turned up
    assert panel.year.findData(2022) > 0
    assert panel.chosen_year() == 2024
