"""The user's own web apps and games, read from the list on their GitHub home page. No Qt here.

The home page keeps its projects in a JavaScript list called SECTIONS (see that project's
README). Reading the same list means a game added there turns up in Hearth too, with the
same name, picture and group. The list is only ever read as data; none of the page is run.
"""
from __future__ import annotations

import re
from pathlib import Path
from typing import Any, Iterable, Iterator, List
from urllib.parse import urljoin, urlsplit

from ...core.updates import REPOSITORY, Fetch, UpdateError, fetch
from .shelf import OTHER_PAGES, OWNER, WEB, AppLink, find_on_web, key_of, web_address

SITE = f"https://{OWNER.lower()}.github.io/"
HOME_PAGE_URL = f"https://raw.githubusercontent.com/{OWNER}/{OWNER}.github.io/main/index.html"
LARGEST_PICTURE = 3 << 20           # bytes; the home page's pictures are around 50 KB
_TOKEN = re.compile(r"""\s+|//[^\n]*|/\*.*?\*/
                        |(?P<text>"(?:[^"\\\n]|\\.)*"|'(?:[^'\\\n]|\\.)*')
                        |(?P<word>[A-Za-z_$][\w$]*|-?\d+(?:\.\d+)?)
                        |(?P<mark>[\[\]{}:,+])""", re.DOTALL | re.VERBOSE)
_END = ("end", "")
_ESCAPE = re.compile(r"\\(u[0-9a-fA-F]{4}|.)", re.DOTALL)


# ===== reading the page's list
def _unescape(quoted: str) -> str:
    def one(match: "re.Match[str]") -> str:
        code = match[1]
        return chr(int(code[1:], 16)) if len(code) == 5 else {"n": "\n", "t": "\t"}.get(code, code)
    return _ESCAPE.sub(one, quoted[1:-1])


def _tokens(source: str, start: int) -> Iterator[tuple]:
    """(kind, text) for each piece of plain data from `start`, then _END for ever once
    there's something that isn't (such as the ';' after the list)."""
    match = _TOKEN.match(source, start)
    while match is not None and match.end() > start:
        start = match.end()
        if match.lastgroup:
            yield match.lastgroup, match[match.lastgroup]
        match = _TOKEN.match(source, start)
    while True:
        yield _END


def _value(tokens: Iterator[tuple], first: tuple) -> tuple:
    """(value, the token after it) for the value that starts with `first`."""
    kind, text = first
    if kind == "text":
        value, following = _unescape(text), next(tokens)
        while following == ("mark", "+"):           # "long words " + "joined up"
            kind, text = next(tokens)
            if kind != "text":
                raise ValueError("only words can be joined")
            value, following = value + _unescape(text), next(tokens)
        return value, following
    if kind == "word":
        return text, next(tokens)
    if first == _END or text not in "[{":
        raise ValueError(f"unexpected {text!r}")
    is_list, closing = text == "[", {"[": "]", "{": "}"}[text]
    result: Any = [] if is_list else {}
    token = next(tokens)
    while token != ("mark", closing):
        name = ""
        if not is_list:
            name = _unescape(token[1]) if token[0] == "text" else token[1]
            if next(tokens) != ("mark", ":"):
                raise ValueError(f"no value for {name!r}")
            token = next(tokens)
        value, token = _value(tokens, token)
        if is_list:
            result.append(value)
        else:
            result[name] = value
        if token == ("mark", ","):
            token = next(tokens)
        elif token != ("mark", closing):
            raise ValueError("a comma is missing")
    return result, next(tokens)


def read_sections(page: str) -> List[dict]:
    """The home page's SECTIONS list. Raises ValueError if it isn't there or can't be read."""
    start = re.search(r"\bSECTIONS\s*=\s*(?=\[)", page)
    if not start:
        raise ValueError("no SECTIONS list")
    tokens = _tokens(page, start.end())
    sections, _ = _value(tokens, next(tokens))
    return [section for section in sections if isinstance(section, dict)]


# ===== turning it into apps
def _to_link(section: str, project: dict) -> AppLink:
    """One project as an app. Raises an error of some kind if it isn't a proper one."""
    address = web_address(project["links"][0]["url"])
    if address is None:
        raise ValueError("no web address")
    picture = urljoin(SITE, project.get("image", "")) if project.get("image") else ""
    return AppLink(project["name"], WEB, address, section=section, about=project.get("text", ""),
                   picture=picture if picture.startswith(SITE) else "", repo=project.get("repo", ""))


def listed_apps(page: str) -> List[AppLink]:
    """Every app on the home page that opens in a browser, in the page's order. Hearth is
    left out: this is Hearth."""
    links = []
    for section in read_sections(page):
        for project in section.get("projects", []):
            try:
                link = _to_link(str(section.get("title", OTHER_PAGES)), project)
            except (ValueError, KeyError, IndexError, TypeError, AttributeError):
                continue                            # one bad entry mustn't hide the others
            if urlsplit(link.target).netloc == urlsplit(SITE).netloc:
                links.append(link)
    return links


def find_listed(get: Fetch = fetch) -> List[AppLink]:
    """The home page's apps, then any other GitHub project with a web page. Raises
    UpdateError when GitHub can't be reached or the list can't be read."""
    page = get(HOME_PAGE_URL).decode("utf-8", "replace")
    try:
        links = listed_apps(page)
    except (ValueError, RecursionError) as error:
        raise UpdateError("The list of apps on your home page couldn't be read, so no new ones "
                          "were added.") from error
    have = {key_of(link) for link in links}
    repos = {link.repo.lower() for link in links if link.repo} | {REPOSITORY.split("/")[1].lower()}
    more = [link for link in find_on_web(get) if key_of(link) not in have and link.repo.lower() not in repos]
    return links + more


# ===== pictures
def picture_path(link: AppLink, folder: Path) -> Path:
    """Where an app's picture is kept on this computer."""
    return folder / re.sub(r"[^\w.-]", "_", urlsplit(link.picture).path.rsplit("/", 1)[-1])


def fetch_pictures(links: Iterable[AppLink], folder: Path, get: Fetch = fetch) -> None:
    """Download the pictures that aren't here yet. One that can't be had is tried again
    next time: a card without a picture still works."""
    folder.mkdir(parents=True, exist_ok=True)
    for link in links:
        path = picture_path(link, folder)
        if not link.picture or path.exists():
            continue
        try:
            data = get(link.picture)
            if len(data) <= LARGEST_PICTURE:
                part = path.with_name(path.name + ".part")
                part.write_bytes(data)
                part.replace(path)
        except (UpdateError, OSError):
            continue

