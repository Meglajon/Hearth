"""The sub-app contract and discovery.

A sub-app is a Python package inside ``hearth/apps`` whose ``__init__.py``
defines ``APP``, a subclass of :class:`SubApp`.  Drop a new folder in, restart,
and it appears in the sidebar.  Folders starting with ``_`` are ignored.
"""
from __future__ import annotations

import importlib
import pkgutil
import sys
import traceback
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable, List, Optional, Tuple

from .paths import app_data_dir
from .settings import ScopedSettings, Settings


@dataclass
class AppContext:
    """What the shell hands to each sub-app."""

    app_id: str
    settings: ScopedSettings
    data_dir: Path
    set_status: Callable[[str], None] = field(default=lambda msg: None)
    main_window: object = None


class SubApp:
    """Base class for a tool that lives in the Hearth sidebar."""

    id: str = ""            # short unique id, e.g. "photos"
    name: str = ""          # label shown in the sidebar
    icon: str = "•"         # emoji shown beside the name when the tool has no icon.png
    description: str = ""   # one line, shown on the Home page
    order: int = 100        # lower numbers appear higher in the sidebar

    def __init__(self, ctx: AppContext):
        self.ctx = ctx

    def icon_path(self) -> Optional[Path]:
        """The tool's own picture (icon.png in its folder), or None to show the emoji."""
        module = sys.modules.get(type(self).__module__)
        source = getattr(module, "__file__", None)
        if not source:
            return None
        path = Path(source).with_name("icon.png")
        return path if path.exists() else None

    def create_widget(self, parent=None):
        """Return the QWidget for this tool. Called once, the first time it is opened."""
        raise NotImplementedError

    def on_activate(self) -> None:
        """Called every time the user switches to this tool."""

    def on_close(self) -> None:
        """Called when Hearth is closing. Stop threads and save state here."""


def discover(settings: Settings, set_status=None, main_window=None
             ) -> Tuple[List[SubApp], List[Tuple[str, str]]]:
    """Import every sub-app package. Returns (apps, errors).

    A broken sub-app is reported in ``errors`` rather than stopping the others.
    """
    from .. import apps as apps_pkg

    found: List[SubApp] = []
    errors: List[Tuple[str, str]] = []
    for info in pkgutil.iter_modules(apps_pkg.__path__):
        if not info.ispkg or info.name.startswith("_"):
            continue
        try:
            module = importlib.import_module(f"{apps_pkg.__name__}.{info.name}")
            cls: Optional[type] = getattr(module, "APP", None)
            if cls is None:
                continue
            app_id = cls.id or info.name
            ctx = AppContext(
                app_id=app_id,
                settings=settings.scoped(app_id),
                data_dir=app_data_dir(app_id),
                set_status=set_status or (lambda msg: None),
                main_window=main_window,
            )
            found.append(cls(ctx))
        except Exception:
            errors.append((info.name, traceback.format_exc()))
    found.sort(key=lambda a: (a.order, a.name.lower()))
    return found, errors
