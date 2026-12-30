"""Self-test steps for My apps: the grouped cards and an update waiting, from a pretend
GitHub. Nothing is downloaded or opened.

Part of selftest.py; uses the same check/wait_for/shot helpers."""
from __future__ import annotations

import os
from typing import Callable


def myapps_checks(window, work: str, check: Callable, wait_for: Callable, shot: Callable) -> None:
    """Open My apps with a made-up list, one of whose apps has an update."""
    from .apps.myapps import refresh
    from .apps.myapps.shelf import FILE, WEB, AppLink

    folder = os.path.join(work, "Hollow Log")
    links = [AppLink(name, WEB, f"https://example.com/{number}/", section=section,
                     folder=folder if number == 1 else "")
             for number, (name, section) in enumerate((
                 ("Uncle Jumps", "Games"), ("Journey Through Hollow Log", "Games"), ("Clodhopper", "Games"),
                 ("Hot Shoe", "Apps & tools"), ("Stretch Ya Legs", "Apps & tools")))]
    links.append(AppLink("My tool", FILE, os.path.abspath(__file__)))
    real = refresh.refresh
    refresh.refresh = lambda *_args, **_kw: refresh.Refreshed(links, {folder: refresh.CopyState(waiting=2)})
    try:
        window.open_app("myapps")
        screen = window.widget_for("myapps")
        ok = wait_for(lambda: getattr(screen, "links", None) == links and screen.job is None, 20)
        check("my apps: lists apps in groups with an update ready", ok and screen.groups.count() == 6
              and screen.waiting() == [folder], screen.note.text() if ok else "")
        shot(window, "11_my_apps.png")
    finally:
        refresh.refresh = real
