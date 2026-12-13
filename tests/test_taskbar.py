"""Hearth's own button and icon on the Windows taskbar (rather than Python's)."""
from __future__ import annotations

import ctypes
import os
import subprocess
import sys
import textwrap
from pathlib import Path

from hearth.core import taskbar

REPO = Path(__file__).resolve().parent.parent


def test_guids_are_read_the_windows_way():
    g = taskbar.guid("{9F4C2855-9F79-4B39-A8D0-E1D42DE1D5F3}")
    assert (g.data1, g.data2, g.data3) == (0x9F4C2855, 0x9F79, 0x4B39)
    assert bytes(g.data4) == bytes.fromhex("A8D0E1D42DE1D5F3")


def test_the_structures_are_the_size_windows_expects():
    assert ctypes.sizeof(taskbar._PropertyKey) == 20
    assert ctypes.sizeof(taskbar._PropVariant) == 8 + 2 * ctypes.sizeof(ctypes.c_void_p)


def test_a_pin_starts_hearth_without_a_console(tmp_path):
    (tmp_path / "python.exe").write_bytes(b"")
    (tmp_path / "pythonw.exe").write_bytes(b"")
    folder = "C:\\Hearth"
    command = taskbar.relaunch_command(str(tmp_path / "python.exe"), folder)
    launcher = os.path.join(folder, "Hearth.pyw")
    assert command == f'"{tmp_path / "pythonw.exe"}" "{launcher}"'
    assert taskbar.pythonw_for(str(tmp_path / "other.exe")) == str(tmp_path / "other.exe")


def test_the_launcher_is_in_hearths_folder():
    assert (Path(taskbar.hearth_folder()) / taskbar.LAUNCHER).is_file()
    assert Path(taskbar.hearth_folder()) == REPO


def test_nothing_happens_off_windows(monkeypatch):
    monkeypatch.setattr(taskbar, "is_windows", lambda: False)
    assert not taskbar.set_app_id()
    assert not taskbar.set_window_details(123, "x", "Hearth", "icon.ico")


def test_the_app_id_is_given_to_windows(monkeypatch):
    given = []

    class Shell:
        def SetCurrentProcessExplicitAppUserModelID(self, app_id):
            given.append(app_id)
            return 0

    class Windll:
        shell32 = Shell()

    monkeypatch.setattr(taskbar, "is_windows", lambda: True)
    monkeypatch.setattr(ctypes, "windll", Windll(), raising=False)
    assert taskbar.set_app_id()
    assert given == [taskbar.APP_ID]


def test_the_app_id_is_set_before_any_window_can_exist(tmp_path):
    # Windows ignores the ID once the program has windows, so it has to come before the
    # QApplication; this runs in a fresh Python, where no QApplication exists yet
    script = textwrap.dedent("""
        import os, sys
        os.environ["QT_QPA_PLATFORM"] = "offscreen"
        from PySide6.QtWidgets import QApplication
        from hearth import app
        from hearth.core import taskbar
        seen = []
        taskbar.set_app_id = lambda *a: seen.append(QApplication.instance() is None)
        app.create_app(["hearth"])
        print("before" if seen == [True] else f"after {seen}")
    """)
    out = subprocess.run([sys.executable, "-c", script], cwd=REPO, capture_output=True,
                         text=True, timeout=120)
    assert out.stdout.strip().endswith("before"), out.stdout + out.stderr


def test_the_main_window_gets_hearths_name_icon_and_relaunch(app, monkeypatch):
    from PySide6.QtWidgets import QWidget

    from hearth import app as shell
    told = {}
    monkeypatch.setattr(taskbar, "set_window_details",
                        lambda handle, command, name, icon: told.update(
                            handle=handle, command=command, name=name, icon=icon) or True)
    window = QWidget()
    assert shell.label_taskbar_button(window)
    assert told["handle"] == int(window.winId()) and told["name"] == "Hearth"
    assert told["command"].endswith('Hearth.pyw"') and told["icon"].endswith("icon.ico")
