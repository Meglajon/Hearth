"""Hearth's icons: the drawing script, and every tool finding its own picture."""
from __future__ import annotations

import pytest
from PIL import Image

from hearth import make_icons
from hearth.core.settings import Settings
from hearth.core.subapp import SubApp, discover


def test_every_tool_has_its_own_icon(tmp_path, monkeypatch):
    monkeypatch.setenv("HEARTH_HOME", str(tmp_path))
    apps, errors = discover(Settings(tmp_path / "settings.json"))
    assert not errors
    for app in apps:
        path = app.icon_path()
        assert path is not None and path.parent.name == app.id
        assert Image.open(path).size == (make_icons.TOOL_ICON_SIZE, make_icons.TOOL_ICON_SIZE)


def test_a_tool_without_a_picture_keeps_its_emoji():
    class Bare(SubApp):
        icon = "🧩"

    assert Bare(ctx=None).icon_path() is None          # its module has no icon.png beside it


def test_drawings_have_the_right_size_and_shape():
    tile = make_icons.draw_tool_icon("mail", 64)
    assert tile.size == (64, 64) and tile.mode == "RGBA"
    assert tile.getpixel((0, 0))[3] == 0                # rounded corner: see-through
    assert tile.getpixel((32, 32))[3] == 255
    for size in (16, 32):
        small = make_icons.draw_small_logo(size)
        assert small.size == (size, size) and small.getpixel((size // 2, size // 2))[3] == 255


def test_write_all(tmp_path):
    for tool in make_icons.GLYPHS:
        (tmp_path / "apps" / tool).mkdir(parents=True)
    written = make_icons.write_all(tmp_path)
    assert all(path.exists() for path in written)
    ico = Image.open(tmp_path / "icon.ico")
    assert {(16, 16), (32, 32), (48, 48), (256, 256)} <= set(ico.info["sizes"])


def test_highlighted_sidebar_icon_is_not_faded(tmp_path, monkeypatch):
    QtWidgets = pytest.importorskip("PySide6.QtWidgets")
    from PySide6.QtCore import QSize
    from PySide6.QtGui import QIcon

    from hearth.core.icons import tool_icon

    QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
    monkeypatch.setenv("HEARTH_HOME", str(tmp_path))
    app = discover(Settings(tmp_path / "settings.json"))[0][0]
    icon = tool_icon(app)
    normal = icon.pixmap(QSize(22, 22), QIcon.Mode.Normal).toImage()
    selected = icon.pixmap(QSize(22, 22), QIcon.Mode.Selected).toImage()
    assert normal == selected


def test_the_logo_is_round():
    for logo in (make_icons.draw_logo(256), make_icons.draw_small_logo(32)):
        size = logo.size[0]
        assert logo.getpixel((size // 2, size // 2))[3] == 255
        assert logo.getpixel((size // 2, 2))[3] == 255          # the top edge's middle
        corner = int(size * 0.07)                               # inside a rounded square,
        assert logo.getpixel((corner, corner))[3] == 0          # outside a circle
