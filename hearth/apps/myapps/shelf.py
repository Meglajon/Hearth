"""The list of the user's own apps, keeping it tidy, and finding ones to add. No Qt here.

An app is a program or file on this computer, or a web page. Hearth only keeps its name and
where it is: taking one off the list never touches the app itself.
"""
from __future__ import annotations

import json
import os
import re
import subprocess
import sys
from dataclasses import asdict, dataclass, replace
from pathlib import Path
from typing import Dict, Iterable, List, Mapping, Optional, Set, Tuple
from urllib.parse import urlsplit

from ...core.updates import REPOSITORY, Fetch, UpdateError, fetch

WEB, FILE = "web", "file"
OWNER = REPOSITORY.split("/")[0]            # the GitHub account the apps are kept in
PAGES_URL = f"https://api.github.com/users/{OWNER}/repos?per_page=100"
ON_COMPUTER, OTHER_PAGES = "On this computer", "More"         # groups for apps without one
WEB_PAGE_FILES = (".html", ".htm")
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
    section: str = ""               # the group it's shown in, such as "Games"
    about: str = ""                 # a sentence or two about it
    picture: str = ""               # the web address of its picture
    repo: str = ""                  # the GitHub project it comes from
    folder: str = ""                # the copy of that project on this computer


_EXTRAS = ("section", "about", "picture", "repo", "folder")


def load(saved: object) -> List[AppLink]:
    """The list from Hearth's settings, leaving out anything that isn't a proper entry."""
    links = []
    for entry in saved if isinstance(saved, list) else []:
        try:
            link = AppLink(str(entry["name"]), str(entry["kind"]), str(entry["target"]),
                           **{name: str(entry.get(name, "")) for name in _EXTRAS})
        except (KeyError, TypeError, AttributeError):
            continue
        if link.kind in (WEB, FILE):
            links.append(link)
    return links


def dump(links: Iterable[AppLink]) -> List[dict]:
    """The list as Hearth's settings keep it."""
    return [{name: value for name, value in asdict(link).items() if value or name not in _EXTRAS}
            for link in links]


def add(links: List[AppLink], new: Iterable[AppLink]) -> List[AppLink]:
    """The list with `new` added at the end, leaving out any that are already there."""
    result, have = list(links), {key_of(link) for link in links}
    for link in new:
        if key_of(link) not in have:
            have.add(key_of(link))
            result.append(link)
    return result


def key_of(link: AppLink) -> str:
    """What makes two entries the same app: where it is, however it's spelt."""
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


# ===== keeping it tidy
def organise(links: List[AppLink], listed: List[AppLink], copies: Mapping[str, str],
             hidden: Iterable[str] = ()) -> List[AppLink]:
    """The list with every app in `listed` on it once, in that order, then everything else.

    `copies` is {GitHub project in lower case: its folder on this computer}. A page opened from
    such a folder is the same app as the one on the web, so the two become one card. Names the
    user chose are kept, and apps they took off (`hidden`, as key_of gives) stay off."""
    chosen_names = {key_of(link): link.name for link in links if not _is_automatic_name(link)}
    skip = set(hidden)
    result = [replace(link, name=chosen_names.get(key_of(link), link.name),
                      folder=copies.get(link.repo.lower(), "") if link.repo else "")
              for link in listed if key_of(link) not in skip]
    have = {key_of(link) for link in result}
    projects = {link.repo.lower() for link in result if link.repo}
    for link in links:
        repo, folder = _copy_holding(link, copies)
        if key_of(link) in have or (repo in projects and is_page_file(link)):
            continue
        have.add(key_of(link))
        result.append(replace(link, repo=repo, folder=folder) if folder else link)
    return result


def _is_automatic_name(link: AppLink) -> bool:
    """Whether Hearth made the name up from the address, so a better one can replace it."""
    parts = urlsplit(link.target)
    last = parts.path.strip("/").rsplit("/", 1)[-1] or parts.netloc
    return link.kind == WEB and link.name == name_from(last)


def is_page_file(link: AppLink) -> bool:
    """Whether this is a web page kept on this computer."""
    return link.kind == FILE and link.target.lower().endswith(WEB_PAGE_FILES)


def _copy_holding(link: AppLink, copies: Mapping[str, str]) -> Tuple[str, str]:
    """(project, folder) of the copy a file on the list belongs to, or ("", "")."""
    if link.kind == FILE:
        for repo, folder in copies.items():
            if os.path.normcase(link.target).startswith(os.path.normcase(folder) + os.sep):
                return repo, folder
    return "", ""


def by_section(links: Iterable[AppLink]) -> Dict[str, List[AppLink]]:
    """The apps in their groups. The home page's own groups come first, then programs on
    this computer, then other web pages."""
    groups: Dict[str, List[AppLink]] = {}
    for link in links:
        name = link.section or (ON_COMPUTER if link.kind == FILE else OTHER_PAGES)
        groups.setdefault(name, []).append(link)
    last = {ON_COMPUTER: 1, OTHER_PAGES: 2}
    return dict(sorted(groups.items(), key=lambda group: last.get(group[0], 0)))


def folders_of(links: Iterable[AppLink]) -> Set[str]:
    """The folders on this computer that the apps on the list have copies in."""
    return {link.folder for link in links if link.folder}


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
    return [AppLink("My home page", WEB, f"https://{site}/", repo=name) if name.lower() == site
            else AppLink(name_from(name), WEB, f"https://{site}/{name}/", repo=name) for name in names]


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
