"""Where Hearth keeps its own data (settings, caches, databases)."""
from __future__ import annotations

import os
import sys
from pathlib import Path

from .. import APP_NAME


OLD_NAME = "LifeTools"          # the app's name before it became Hearth
_resolved = None


def _platform_root() -> Path:
    if sys.platform.startswith("win"):
        return Path(os.environ.get("APPDATA", Path.home() / "AppData" / "Roaming"))
    if sys.platform == "darwin":
        return Path.home() / "Library" / "Application Support"
    return Path(os.environ.get("XDG_DATA_HOME", Path.home() / ".local" / "share"))


def data_dir() -> Path:
    """Per-user data folder. Override with the HEARTH_HOME environment variable.

    The first time Hearth runs, the old LifeTools folder (settings, photo
    catalogue, thumbnails, downloaded mail) is renamed to Hearth so nothing is lost.
    If it can't be renamed (e.g. the old version is still open) it is used in place.
    """
    global _resolved
    override = os.environ.get("HEARTH_HOME")
    if override:
        base = Path(override)
    elif _resolved is not None:
        return _resolved
    else:
        root = _platform_root()
        base, old = root / APP_NAME, root / OLD_NAME
        if not base.exists() and old.is_dir():
            try:
                old.rename(base)
            except OSError:
                base = old
        _resolved = base
    base.mkdir(parents=True, exist_ok=True)
    return base


def app_data_dir(app_id: str) -> Path:
    d = data_dir() / app_id
    d.mkdir(parents=True, exist_ok=True)
    return d


def pictures_dir() -> Path:
    p = Path.home() / "Pictures"
    return p if p.is_dir() else Path.home()


def documents_dir() -> Path:
    p = Path.home() / "Documents"
    return p if p.is_dir() else Path.home()


def app_icon_path() -> Path:
    """Hearth's icon file: the .ico (all sizes, for Windows) if it's there, else the .png."""
    icon = Path(__file__).resolve().parents[1] / "icon.ico"
    return icon if icon.exists() else icon.with_suffix(".png")
