"""The list of the user's own apps, and finding ones to add. No Qt here.

An app is a program or file on this computer, or a web page. Hearth only keeps its name and
where it is: taking one off the list never touches the app itself.
"""
from __future__ import annotations

import json
import os
import re
import subprocess
import sys
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Iterable, List, Optional

from ...core.updates import REPOSITORY, Fetch, UpdateError, fetch

WEB, FILE = "web", "file"
OWNER = REPOSITORY.split("/")[0]            # the GitHub account the apps are kept in
PAGES_URL = f"https://api.github.com/users/{OWNER}/repos?per_page=100"
STARTS_WITH = (".bat", ".cmd", ".pyw", ".exe", ".lnk")      # what counts as a way to start an app
# files beside an app that aren't the app
_NOT_THE_APP = re.compile(r"install|setup|unins|test|build|error|update|fix|debug|clean", re.IGNORECASE)
_SAYS_START = re.compile(r"^(start|run|open|launch|play)\b", re.IGNORECASE)


@dataclass(frozen=True)
class AppLink:
    """One app on the list."""

    name: str
    kind: str                       # WEB or FILE
    target: str                     # a web address, or the full path of a file or folder


def load(saved: object) -> List[AppLink]:
    """The list from Hearth's settings, leaving out anything that isn't a proper entry."""
    links = []
    for entry in saved if isinstance(saved, list) else []:
        try:
            link = AppLink(str(entry["name"]), str(entry["kind"]), str(entry["target"]))
        except (KeyError, TypeError):
            continue
        if link.kind in (WEB, FILE):
            links.append(link)
    return links


def dump(links: Iterable[AppLink]) -> List[dict]:
    """The list as Hearth's settings keep it."""
    return [asdict(link) for link in links]


def add(links: List[AppLink], new: Iterable[AppLink]) -> List[AppLink]:
    """The list with `new` added at the end, leaving out any that are already there."""
    result, have = list(links), {_key(link) for link in links}
    for link in new:
        if _key(link) not in have:
            have.add(_key(link))
            result.append(link)
    return result


def _key(link: AppLink) -> str:
    return link.target.rstrip("/").lower() if link.kind == WEB else os.path.normcase(link.target)


def web_address(text: str) -> Optional[str]:
    """`text` as a full web address, or None if it isn't one."""
    address = text.strip()
    if not re.match(r"[a-z][a-z0-9+.-]*:", address, re.IGNORECASE):
        address = "https://" + address
    return address if re.fullmatch(r"https?://[^\s/]+\.[^\s]+", address, re.IGNORECASE) else None


def name_from(text: str) -> str:
    """A friendly name from a file or folder name: 'uncle-jumps' becomes 'Uncle jumps'."""
    name = re.sub(r"[-_]+", " ", text).strip()
    return name[:1].upper() + name[1:]


# ===== finding apps
def find_starter(folder: Path) -> Optional[Path]:
    """The file that starts the app in `folder`, or None when nothing there looks like one."""
    ranked = []
    try:
        files = [path for path in folder.iterdir() if path.is_file()]
    except OSError:
        return None
    plain = re.sub(r"[^a-z0-9]", "", folder.name.lower())
    for path in files:
        ending = path.suffix.lower()
        if ending not in STARTS_WITH or _NOT_THE_APP.search(path.stem):
            continue
        same_name = re.sub(r"[^a-z0-9]", "", path.stem.lower()) == plain
        ranked.append((not same_name, not _SAYS_START.match(path.stem), STARTS_WITH.index(ending),
                       path.name.lower(), path))
    if ranked:
        return min(ranked)[-1]
    page = folder / "index.html"        # a web app that opens straight from its folder
    return page if page.is_file() else None


def find_on_computer(github_folder: Path, leave_out: Path) -> List[AppLink]:
    """Apps in the folders GitHub Desktop keeps, apart from Hearth itself (`leave_out`)."""
    if not github_folder.is_dir():
        return []
    found = []
    for folder in sorted(github_folder.iterdir(), key=lambda path: path.name.lower()):
        if not folder.is_dir() or folder.name.startswith(".") or folder == leave_out:
            continue
        starter = find_starter(folder)
        if starter is not None:
            found.append(AppLink(name_from(folder.name), FILE, str(starter)))
    return found


def find_on_web(get: Fetch = fetch) -> List[AppLink]:
    """The account's public GitHub projects that have a web page of their own. Empty when
    GitHub can't be reached."""
    try:
        projects = json.loads(get(PAGES_URL))
        names = sorted((str(project["name"]) for project in projects if project.get("has_pages")),
                       key=str.lower)
    except (UpdateError, ValueError, KeyError, TypeError, AttributeError):
        return []
    site = f"{OWNER.lower()}.github.io"
    return [AppLink(name_from(name), WEB, f"https://{site}/" if name.lower() == site
                    else f"https://{site}/{name}/") for name in names]


# ===== opening
def exists(link: AppLink) -> bool:
    """Whether the app is still where it was. Web pages are taken on trust."""
    return link.kind == WEB or os.path.exists(link.target)


def start_file(target: str) -> None:
    """Open a file or folder as a double-click would, from its own folder. Raises OSError
    if it can't."""
    folder = os.path.dirname(target)
    if sys.platform.startswith("win"):
        os.startfile(target, cwd=folder)
        return
    subprocess.Popen(["open" if sys.platform == "darwin" else "xdg-open", target], cwd=folder)
