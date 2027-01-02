"""Hearth's own name and icon on the Windows taskbar. No Qt here.

Hearth runs inside Python (pythonw.exe), so left alone Windows files its taskbar button
under Python: Python's icon, and pinning it pins a bare Python that doesn't start
Hearth. Two things fix that:
  * an "app ID" of Hearth's own for the whole program, set before any window exists, so
    Windows gives Hearth a button of its own;
  * on the main window, the ID plus how to start Hearth again ("relaunch" details), its
    name and its icon, so the button - and a pin made from it - show Hearth's icon and
    start Hearth.
Everything here does nothing (and returns False) on Mac and Linux.
"""
from __future__ import annotations

import ctypes
import logging
import os
import sys
from pathlib import Path
from typing import Callable

log = logging.getLogger("hearth")

APP_ID = "Hearth.Desktop"       # Hearth's taskbar ID; changing it unpins existing pins
LAUNCHER = "Hearth.pyw"         # in Hearth's folder: starts Hearth from wherever it's run

_VT_LPWSTR = 31                 # PROPVARIANT type: a wide string
# System.AppUserModel.* property keys: a shared GUID, then the property number
_APP_MODEL_GUID = "{9F4C2855-9F79-4B39-A8D0-E1D42DE1D5F3}"
_RELAUNCH_COMMAND, _RELAUNCH_ICON, _RELAUNCH_NAME, ID_PROPERTY = 2, 3, 4, 5
IID_PROPERTY_STORE = "{886D8EEB-8CF2-4446-8D02-CDBA1DBDCF99}"
# IPropertyStore method slots (after IUnknown's three)
RELEASE, _SET_VALUE, _COMMIT = 2, 6, 7


class _Guid(ctypes.Structure):
    _fields_ = [("data1", ctypes.c_uint32), ("data2", ctypes.c_uint16),
                ("data3", ctypes.c_uint16), ("data4", ctypes.c_ubyte * 8)]


class _PropertyKey(ctypes.Structure):
    _fields_ = [("fmtid", _Guid), ("pid", ctypes.c_uint32)]


class _PropVariant(ctypes.Structure):
    # a type tag, three reserved words, then the value (sized to the largest member)
    _fields_ = [("vt", ctypes.c_uint16), ("reserved1", ctypes.c_uint16),
                ("reserved2", ctypes.c_uint16), ("reserved3", ctypes.c_uint16),
                ("text", ctypes.c_wchar_p), ("padding", ctypes.c_void_p)]


def is_windows() -> bool:
    """True on Windows, the only system with app IDs."""
    return sys.platform.startswith("win")


def let_another_window_forward() -> None:
    """Allow another program to bring its window to the front, which Windows otherwise stops."""
    if is_windows():
        ctypes.windll.user32.AllowSetForegroundWindow(-1)       # -1: whichever one asks


def guid(text: str) -> _Guid:
    """A GUID structure from its usual '{xxxxxxxx-xxxx-...}' spelling."""
    hexes = text.strip("{}").split("-")
    tail = bytes.fromhex(hexes[3] + hexes[4])
    return _Guid(int(hexes[0], 16), int(hexes[1], 16), int(hexes[2], 16),
                 (ctypes.c_ubyte * 8)(*tail))


def set_app_id(app_id: str = APP_ID) -> bool:
    """Give the whole program Hearth's taskbar ID. Must run before the first window is
    made. Returns True when it was set."""
    if not is_windows():
        return False
    try:
        result = ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID(app_id)
        return result == 0
    except Exception:
        log.exception("Couldn't give Hearth its own taskbar button")
        return False


def pythonw_for(executable: str) -> str:
    """The windowless Python next to `executable` (so a pin doesn't open a console), or
    `executable` itself when there isn't one."""
    folder, name = os.path.split(executable)
    if name.lower() == "python.exe":
        windowless = os.path.join(folder, "pythonw.exe")
        if os.path.exists(windowless):
            return windowless
    return executable


def console_python_for(executable: str) -> str:
    """The ordinary Python next to a windowless one, for programs whose messages are read;
    `executable` itself when there isn't one."""
    folder, name = os.path.split(executable)
    if name.lower() == "pythonw.exe":
        console = os.path.join(folder, "python.exe")
        if os.path.exists(console):
            return console
    return executable


def relaunch_command(executable: str, hearth_folder: str) -> str:
    """The command line that starts Hearth again, as Windows stores it for a pin."""
    return f'"{pythonw_for(executable)}" "{os.path.join(hearth_folder, LAUNCHER)}"'


def set_window_details(window_handle: int, command: str, name: str, icon_file: str,
                       app_id: str = APP_ID) -> bool:
    """Tell the taskbar a window is Hearth's: its ID, the command that starts it again,
    its name and its icon (used by the button and by a pin made from it). Returns True
    when Windows took them."""
    if not is_windows() or not window_handle:
        return False
    try:
        return _write_window_properties(window_handle, [
            (ID_PROPERTY, app_id), (_RELAUNCH_COMMAND, command),
            (_RELAUNCH_NAME, name), (_RELAUNCH_ICON, f"{icon_file},0")])
    except Exception:
        log.exception("Couldn't give the taskbar Hearth's name and icon")
        return False


def _write_window_properties(window_handle: int, values: list) -> bool:
    """Write System.AppUserModel properties (number, text) onto a window."""
    store = ctypes.c_void_p()
    iid = guid(IID_PROPERTY_STORE)
    result = ctypes.windll.shell32.SHGetPropertyStoreForWindow(
        ctypes.c_void_p(window_handle), ctypes.byref(iid), ctypes.byref(store))
    if result != 0 or not store:
        return False
    try:
        return write_properties(store, values)
    finally:
        com_method(store, RELEASE)()


def com_method(pointer: ctypes.c_void_p, slot: int, *argument_types: type) -> Callable[..., int]:
    """Method number `slot` of a Windows COM object, ready to call without its first
    argument (the object itself). Only usable on Windows."""
    table = ctypes.cast(ctypes.cast(pointer, ctypes.POINTER(ctypes.c_void_p))[0],
                        ctypes.POINTER(ctypes.c_void_p))
    method = ctypes.WINFUNCTYPE(ctypes.c_long, ctypes.c_void_p, *argument_types)(table[slot])
    return lambda *arguments: method(pointer, *arguments)


def write_properties(store: ctypes.c_void_p, values: list) -> bool:
    """Write System.AppUserModel properties (number, text) into a property store: a
    window's or a shortcut's. Returns True when Windows took them all."""
    set_value = com_method(store, _SET_VALUE, ctypes.POINTER(_PropertyKey),
                           ctypes.POINTER(_PropVariant))
    ok = True
    for number, text in values:
        key = _PropertyKey(guid(_APP_MODEL_GUID), number)
        value = _PropVariant(vt=_VT_LPWSTR, text=text)
        ok = set_value(ctypes.byref(key), ctypes.byref(value)) == 0 and ok
    return com_method(store, _COMMIT)() == 0 and ok


def hearth_folder() -> str:
    """The folder Hearth is installed in (the one holding the hearth package)."""
    return str(Path(__file__).resolve().parent.parent.parent)
