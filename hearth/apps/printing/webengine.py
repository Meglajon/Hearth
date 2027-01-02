"""The web browser part that shows design sites in Find designs: is it here, and fetching it.
No Qt here.

It is as big as the rest of Hearth put together, and only this screen needs it, so it isn't in
requirements.txt: it is fetched the first time it's wanted. It has to match the Qt already
installed exactly, and nothing already installed is touched, because Windows can't replace
files that Hearth has open.
"""
from __future__ import annotations

import importlib
import importlib.metadata
import importlib.util
import logging
import sys
from pathlib import Path
from typing import Optional

from ...core.gitcopy import UpdateError, run_quietly
from ...core.taskbar import console_python_for

log = logging.getLogger("hearth.printing")

PACKAGE = "PySide6-WebEngine"
DOWNLOAD_SIZE = "about 125 MB"          # on Windows, for version 6.12.1


def _version(package: str) -> Optional[str]:
    try:
        return importlib.metadata.version(package)
    except importlib.metadata.PackageNotFoundError:
        return None


def requirement(qt_version: str) -> str:
    """What to ask pip for, to go with that version of Qt: '6.12.1' needs 6.12.1.anything."""
    return f"{PACKAGE}=={'.'.join(qt_version.split('.')[:3])}.*"


def is_ready() -> bool:
    """Whether web pages can be shown. Versions of Qt before 6.12 came with it built in."""
    importlib.invalidate_caches()
    if importlib.util.find_spec("PySide6.QtWebEngineWidgets") is None:
        return False
    here, qt = _version(PACKAGE), _version("PySide6-Essentials")
    return here is None or qt is None or here.split(".")[:3] == qt.split(".")[:3]


def fetch() -> None:
    """Download and install it into Hearth's own Python. Raises UpdateError if it can't."""
    qt = _version("PySide6-Essentials")
    if qt is None:
        raise UpdateError("This copy of Hearth can't add the web browser part. Run \"Install Hearth.bat\" "
                          "once, then try again.")
    result = run_quietly([console_python_for(sys.executable), "-m", "pip", "install", requirement(qt),
                          "--no-deps", "--disable-pip-version-check"], Path(sys.prefix))
    if result.returncode != 0 or not is_ready():
        log.error("pip couldn't add %s: %s", requirement(qt), result.stderr[-4000:])
        raise UpdateError("The web browser part couldn't be downloaded. Check the internet connection and "
                          "that there is 500 MB free, then try again.")
