"""Hearth's shortcuts carry its app ID, so a taskbar pin stays put with its icon."""
from __future__ import annotations

import os
import sys
from pathlib import Path

import pytest

from hearth.core import shortcuts, taskbar

HERE = os.path.join("C:" + os.sep, "Hearth")


def details() -> shortcuts.ShortcutDetails:
    return shortcuts.hearth_details(os.path.join(HERE, ".venv", "Scripts", "python.exe"), HERE)


def test_a_shortcut_starts_hearths_own_launcher_with_its_icon():
    found = details()
    assert found.arguments == f'"{os.path.join(HERE, "Hearth.pyw")}"'
    assert found.folder == HERE
    assert found.icon.endswith("icon.ico")


def test_only_hearths_own_shortcuts_are_recognised():
    python = os.path.join(HERE, ".venv", "Scripts", "pythonw.exe")
    launcher = f'"{os.path.join(HERE, "Hearth.pyw")}"'
    assert shortcuts.belongs_to_hearth(python, "-m hearth", HERE)
    assert shortcuts.belongs_to_hearth(python, launcher, HERE)
    assert shortcuts.belongs_to_hearth(python, "", HERE)            # an old pin: bare Python
    assert shortcuts.belongs_to_hearth(os.path.join("C:" + os.sep, "Py", "pythonw.exe"), launcher, HERE)
    assert not shortcuts.belongs_to_hearth(python, "-m something_else", HERE)
    assert not shortcuts.belongs_to_hearth(python.replace("Hearth", "Hearth2"), "", HERE)
    assert not shortcuts.belongs_to_hearth("C:\\Windows\\explorer.exe", "", HERE)


def test_the_pins_are_found(tmp_path):
    assert shortcuts.taskbar_pins(str(tmp_path)) == []
    folder = tmp_path / "Microsoft/Internet Explorer/Quick Launch/User Pinned/TaskBar"
    folder.mkdir(parents=True)
    (folder / "Hearth.lnk").write_bytes(b"")
    (folder / "desktop.ini").write_bytes(b"")
    assert [path.name for path in shortcuts.taskbar_pins(str(tmp_path))] == ["Hearth.lnk"]


def test_the_refresh_runs_once_until_something_changes(monkeypatch):
    started = []
    monkeypatch.setattr(taskbar, "is_windows", lambda: True)
    monkeypatch.setattr(shortcuts.subprocess, "Popen", lambda command, cwd: started.append(command))
    done = shortcuts.refresh_in_background("")
    assert done and len(started) == 1
    assert shortcuts.refresh_in_background(done) is None and len(started) == 1
    assert shortcuts.refresh_in_background("an older version") == done and len(started) == 2


def test_nothing_happens_off_windows(monkeypatch):
    monkeypatch.setattr(taskbar, "is_windows", lambda: False)
    assert shortcuts.refresh_in_background("") is None


@pytest.mark.skipif(not sys.platform.startswith("win"), reason="needs Windows")
def test_real_shortcuts_are_written_and_corrected(tmp_path, monkeypatch):
    """On Windows itself: the Start menu one is made, a wrong pin is put right, and someone
    else's pin is left alone."""
    here = str(tmp_path / "Hearth")
    (tmp_path / "Hearth" / ".venv" / "Scripts").mkdir(parents=True)
    python = Path(here) / ".venv" / "Scripts" / "pythonw.exe"
    python.write_bytes(b"")
    right = shortcuts.hearth_details(str(python), here)
    pins = tmp_path / "Microsoft/Internet Explorer/Quick Launch/User Pinned/TaskBar"
    pins.mkdir(parents=True)
    monkeypatch.setattr(shortcuts, "_desktop_shortcut", lambda: tmp_path / "Hearth.lnk")
    shortcuts.ctypes.windll.ole32.CoInitialize(None)
    wrong = shortcuts.ShortcutDetails(str(python), "-m hearth", here, right.icon)
    other = shortcuts.ShortcutDetails("C:\\Windows\\explorer.exe", "", here, right.icon)
    for name, content in (("Hearth.lnk", wrong), ("Other.lnk", other)):
        with shortcuts._Link() as link:
            link.write(pins / name, content)
    before = (pins / "Other.lnk").read_bytes()
    written = shortcuts.refresh(right, str(tmp_path))
    assert written == [shortcuts.start_menu_shortcut(str(tmp_path)), pins / "Hearth.lnk"]
    assert (pins / "Other.lnk").read_bytes() == before
    for path in written:
        assert taskbar.APP_ID.encode("utf-16-le") in path.read_bytes()
        with shortcuts._Link() as link:
            link.load(path)
            assert link.target().lower() == str(python).lower()
            assert link.arguments() == right.arguments
