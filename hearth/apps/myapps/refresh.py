"""Bringing My apps up to date: which apps there are, and which copies on this computer have
something newer on GitHub. No Qt here.

Web apps need no updating, since the newest version opens every time. What can fall behind is
a copy kept on this computer by GitHub Desktop.
"""
from __future__ import annotations

import logging
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable, Dict, Iterable, List, Optional

from ...core.gitcopy import UpdateError, changes_waiting, github_name, pull
from ...core.updates import Fetch, fetch, find_git
from . import catalogue
from .shelf import AppLink, folders_of, organise

log = logging.getLogger("hearth.myapps")


@dataclass(frozen=True)
class CopyState:
    """How one copy on this computer stands. `problem` says why it couldn't be checked."""

    waiting: int = 0                # changes GitHub has that the copy doesn't
    problem: str = ""


@dataclass
class Refreshed:
    """What a refresh found. `note` is something the user should know, if anything."""

    links: List[AppLink]
    states: Dict[str, CopyState] = field(default_factory=dict)      # by folder
    note: str = ""


def find_copies(github_folder: Path, leave_out: Path) -> Dict[str, str]:
    """{GitHub project in lower case: folder} for the copies GitHub Desktop keeps, apart from
    Hearth itself (`leave_out`), which has its own Update button."""
    if not github_folder.is_dir():
        return {}
    copies: Dict[str, str] = {}
    for folder in sorted(github_folder.iterdir(), key=lambda path: path.name.lower()):
        name = github_name(folder) if folder.is_dir() and folder != leave_out else ""
        if name:
            copies.setdefault(name.split("/")[1].lower(), str(folder))
    return copies


def check(folder: str, git: str) -> CopyState:
    """Ask GitHub whether there's anything newer than this copy. Changes nothing in it."""
    try:
        return CopyState(changes_waiting(Path(folder), git, Path(folder).name))
    except UpdateError as error:
        return CopyState(problem=str(error))


def refresh(links: List[AppLink], hidden: Iterable[str], github_folder: Path, hearth: Path,
            pictures: Path, get: Fetch = fetch,
            should_stop: Callable[[], bool] = lambda: False) -> Refreshed:
    """Look for new apps and newer versions. Works as far as it can without the internet."""
    copies = find_copies(github_folder, hearth)
    listed: List[AppLink] = []
    note = ""
    try:
        listed = catalogue.find_listed(get)
    except UpdateError as error:
        note = str(error)
    result = Refreshed(organise(links, listed, copies, hidden) if listed else list(links), note=note)
    if listed and not should_stop():
        catalogue.fetch_pictures(result.links, pictures, get)
    git = find_git()
    if git is None:
        return result
    for folder in sorted(folders_of(result.links)):
        if should_stop():
            break
        result.states[folder] = check(folder, git)
    return result


def update(folders: Iterable[str], on_done: Callable[[str], None] = lambda folder: None) -> List[str]:
    """Bring these copies up to date, one after another. Returns what went wrong, worded for
    the user; a copy with someone's own changes in it is left alone."""
    git: Optional[str] = find_git()
    if git is None:
        return ["Updating needs GitHub Desktop, or Git, on this computer."]
    problems = []
    for folder in folders:
        name = Path(folder).name
        try:
            pull(Path(folder), git, name)
        except UpdateError as error:
            log.warning("Couldn't update %s: %s", folder, error)
            problems.append(f"{name}: {error}")
            continue
        on_done(folder)
    return problems
