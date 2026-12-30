"""Opening a web app in a window of its own, without the browser's tabs and address bar.
No Qt here.

It uses the user's usual browser, because that is where a game's saved progress is. Browsers
that can't show a page this way (Firefox, Safari) open an ordinary tab instead.
"""
from __future__ import annotations

import logging
import re
import subprocess
import sys
from pathlib import Path
from typing import List, Optional

log = logging.getLogger("hearth.myapps")

CAN_SHOW_AN_APP = ("chrome.exe", "msedge.exe", "brave.exe", "vivaldi.exe")
_CHOICE = r"Software\Microsoft\Windows\Shell\Associations\UrlAssociations\https\UserChoice"


def program_in(command: str) -> str:
    """The program in a Windows command line such as '"C:\\x\\chrome.exe" -- "%1"'."""
    found = re.match(r'\s*"([^"]+)"|\s*(\S+)', command)
    return (found[1] or found[2]) if found else ""


def usual_browser() -> str:
    """The full path of the browser Windows opens web pages with, or "" if unknown."""
    if not sys.platform.startswith("win"):
        return ""
    import winreg
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, _CHOICE) as key:
            kind = winreg.QueryValueEx(key, "ProgId")[0]
        return program_in(winreg.QueryValue(winreg.HKEY_CLASSES_ROOT, rf"{kind}\shell\open\command"))
    except OSError:
        return ""


def app_window_command(address: str, browser: str) -> Optional[List[str]]:
    """The command that opens `address` in its own window, or None if `browser` can't."""
    if Path(browser.replace("\\", "/")).name.lower() not in CAN_SHOW_AN_APP:
        return None
    return [browser, f"--app={address}"]


def open_window(address: str) -> bool:
    """Open a web app in its own window. False if it has to be an ordinary tab instead."""
    command = app_window_command(address, usual_browser())
    if command is None:
        return False
    try:
        subprocess.Popen(command)
        return True
    except OSError:
        log.exception("Couldn't open %s in its own window", address)
        return False
