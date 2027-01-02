"""Hearth's Windows shortcuts: Start menu, Desktop and taskbar pin. No Qt here.

A pin only stays put, with Hearth's icon, when the shortcut behind it carries the same
"app ID" as the running program. Ordinary shortcuts have none, so Windows took the pin and
the open window for two different programs. This writes the ID into Hearth's shortcuts:

    python -m hearth.core.shortcuts

It runs as a little program of its own (see `refresh_in_background`), so that a fault while
talking to Windows can never take Hearth down with it.
"""
from __future__ import annotations

import ctypes
import logging
import os
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import List, Optional

from . import taskbar
from .. import APP_NAME, __version__

log = logging.getLogger("hearth")

_CLSID_SHELL_LINK = "{00021401-0000-0000-C000-000000000046}"
_IID_SHELL_LINK = "{000214F9-0000-0000-C000-000000000046}"
_IID_PERSIST_FILE = "{0000010B-0000-0000-C000-000000000046}"
# IShellLinkW and IPersistFile method slots, counted from the start of their tables
_QUERY = 0
_GET_ARGUMENTS, _SET_DESCRIPTION, _SET_FOLDER, _SET_ARGUMENTS = 10, 7, 9, 11
_SET_ICON, _GET_PATH, _SET_PATH = 17, 3, 20
_LOAD, _SAVE = 5, 6
_IN_PROCESS = 1                     # CLSCTX_INPROC_SERVER
_ICONS_CHANGED = 0x08000000         # SHCNE_ASSOCCHANGED: "look at the icons again"
_LONGEST_TEXT = 2048                # characters read back from a shortcut


@dataclass(frozen=True)
class ShortcutDetails:
    """What one of Hearth's shortcuts holds."""

    target: str
    arguments: str
    folder: str
    icon: str


def hearth_details(executable: str, folder: str) -> ShortcutDetails:
    """The right contents for any Hearth shortcut, given the Python running it."""
    return ShortcutDetails(target=taskbar.pythonw_for(executable),
                           arguments=f'"{os.path.join(folder, taskbar.LAUNCHER)}"',
                           folder=folder,
                           icon=os.path.join(folder, "hearth", "icon.ico"))


def signature(details: ShortcutDetails) -> str:
    """A short text that changes whenever the shortcuts need writing again."""
    return f"{__version__}|{taskbar.APP_ID}|{details.target}|{details.folder}"


def start_menu_shortcut(appdata: str) -> Path:
    """Where Hearth's Start menu shortcut goes."""
    return Path(appdata) / "Microsoft" / "Windows" / "Start Menu" / "Programs" / f"{APP_NAME}.lnk"


def taskbar_pins(appdata: str) -> List[Path]:
    """The shortcuts behind everything pinned to this user's taskbar."""
    folder = (Path(appdata) / "Microsoft" / "Internet Explorer" / "Quick Launch"
              / "User Pinned" / "TaskBar")
    return sorted(folder.glob("*.lnk")) if folder.is_dir() else []


def belongs_to_hearth(target: str, arguments: str, folder: str) -> bool:
    """Whether a shortcut starts this copy of Hearth."""
    inside = os.path.normcase(folder).rstrip("\\/")
    places = (os.path.normcase(target), os.path.normcase(arguments))
    if not any(inside + os.sep in place for place in places):
        return False
    # with nothing after it, it's a pin that only starts Hearth's own Python: also ours
    return (not arguments.strip() or taskbar.LAUNCHER.lower() in arguments.lower()
            or "-m hearth" in arguments)


# ===== talking to Windows
class _Link:
    """One open shortcut (an IShellLinkW object). Use as a context manager."""

    def __enter__(self) -> "_Link":
        self.link = ctypes.c_void_p()
        clsid, iid = taskbar.guid(_CLSID_SHELL_LINK), taskbar.guid(_IID_SHELL_LINK)
        _check(ctypes.windll.ole32.CoCreateInstance(
            ctypes.byref(clsid), None, _IN_PROCESS, ctypes.byref(iid), ctypes.byref(self.link)))
        return self

    def __exit__(self, *_: object) -> None:
        taskbar.com_method(self.link, taskbar.RELEASE)()

    def _as(self, interface: str) -> ctypes.c_void_p:
        found, iid = ctypes.c_void_p(), taskbar.guid(interface)
        _check(taskbar.com_method(self.link, _QUERY, ctypes.c_void_p, ctypes.c_void_p)(
            ctypes.byref(iid), ctypes.byref(found)))
        return found

    def load(self, path: Path) -> None:
        """Open an existing shortcut file."""
        file = self._as(_IID_PERSIST_FILE)
        try:
            just_read = 0
            _check(taskbar.com_method(file, _LOAD, ctypes.c_wchar_p, ctypes.c_uint32)(
                str(path), just_read))
        finally:
            taskbar.com_method(file, taskbar.RELEASE)()

    def target(self) -> str:
        """The program the shortcut starts."""
        text = ctypes.create_unicode_buffer(_LONGEST_TEXT)
        taskbar.com_method(self.link, _GET_PATH, ctypes.c_wchar_p, ctypes.c_int, ctypes.c_void_p,
                           ctypes.c_uint32)(text, _LONGEST_TEXT, None, 0)
        return text.value

    def arguments(self) -> str:
        """What the shortcut passes to that program."""
        text = ctypes.create_unicode_buffer(_LONGEST_TEXT)
        taskbar.com_method(self.link, _GET_ARGUMENTS, ctypes.c_wchar_p, ctypes.c_int)(
            text, _LONGEST_TEXT)
        return text.value

    def write(self, path: Path, details: ShortcutDetails) -> None:
        """Fill in every detail, including the app ID, and save to `path`."""
        for slot, text in ((_SET_PATH, details.target), (_SET_ARGUMENTS, details.arguments),
                           (_SET_FOLDER, details.folder), (_SET_DESCRIPTION, APP_NAME)):
            _check(taskbar.com_method(self.link, slot, ctypes.c_wchar_p)(text))
        _check(taskbar.com_method(self.link, _SET_ICON, ctypes.c_wchar_p, ctypes.c_int)(
            details.icon, 0))
        store = self._as(taskbar.IID_PROPERTY_STORE)
        try:
            if not taskbar.write_properties(store, [(taskbar.ID_PROPERTY, taskbar.APP_ID)]):
                raise OSError("Windows didn't take Hearth's app ID")
        finally:
            taskbar.com_method(store, taskbar.RELEASE)()
        file = self._as(_IID_PERSIST_FILE)
        try:
            _check(taskbar.com_method(file, _SAVE, ctypes.c_wchar_p, ctypes.c_int)(str(path), 1))
        finally:
            taskbar.com_method(file, taskbar.RELEASE)()


def _check(result: int) -> None:
    if result < 0:                  # a failing HRESULT has its top bit set
        raise OSError(f"Windows refused a shortcut change (0x{result & 0xFFFFFFFF:08X})")


def _desktop_shortcut() -> Path:
    text = ctypes.create_unicode_buffer(_LONGEST_TEXT)
    ctypes.windll.shell32.SHGetFolderPathW(None, 0x10, None, 0, text)   # 0x10: the Desktop
    return Path(text.value or Path.home() / "Desktop") / f"{APP_NAME}.lnk"


def _is_ours(path: Path, folder: str) -> bool:
    """Whether the shortcut file at `path` exists and starts this copy of Hearth."""
    if not path.exists():
        return False
    with _Link() as link:
        link.load(path)
        return belongs_to_hearth(link.target(), link.arguments(), folder)


def refresh(details: ShortcutDetails, appdata: str) -> List[Path]:
    """Write the Start menu shortcut, and correct the Desktop one and any taskbar pin that
    start this copy of Hearth. Returns the shortcuts written."""
    written: List[Path] = []
    ctypes.windll.ole32.CoInitialize(None)
    start = start_menu_shortcut(appdata)
    start.parent.mkdir(parents=True, exist_ok=True)
    for path in [start, _desktop_shortcut(), *taskbar_pins(appdata)]:
        try:
            if path != start and not _is_ours(path, details.folder):
                continue
            # a new shortcut each time: Windows won't add an app ID to one it has loaded
            with _Link() as link:
                link.write(path, details)
            written.append(path)
        except OSError:
            log.exception("Couldn't update the shortcut %s", path)
    ctypes.windll.shell32.SHChangeNotify(_ICONS_CHANGED, 0, None, None)
    return written


def refresh_in_background(already_done: str) -> Optional[str]:
    """Start the refresh as a separate program if anything has changed since the text in
    `already_done`. Returns the new text to remember, or None when nothing was needed."""
    if not taskbar.is_windows():
        return None
    folder = taskbar.hearth_folder()
    now = signature(hearth_details(sys.executable, folder))
    if now == already_done:
        return None
    subprocess.Popen([sys.executable, "-m", "hearth.core.shortcuts"], cwd=folder)
    return now


def main() -> int:
    """Refresh the shortcuts for the copy of Hearth this file belongs to."""
    from .paths import data_dir
    logging.basicConfig(filename=str(data_dir() / "hearth.log"), level=logging.INFO,
                        format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    if not taskbar.is_windows():
        return 0
    try:
        written = refresh(hearth_details(sys.executable, taskbar.hearth_folder()),
                          os.environ["APPDATA"])
        log.info("Shortcuts updated: %s", ", ".join(str(path) for path in written))
        return 0
    except Exception:
        log.exception("Couldn't update Hearth's shortcuts")
        return 1


if __name__ == "__main__":
    sys.exit(main())
