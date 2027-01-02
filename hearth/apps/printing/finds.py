"""Finding designs on the 3D printing sites and putting them in the parts library. No Qt here.

The sites are shown as they are, in a window of their own (find_window.py). When a download starts there it is caught,
and Workbench adds it to the library (`server.py add`), so there is one set of rules for what
counts as a design.
"""
from __future__ import annotations

import json
import logging
import re
import sys
import zipfile
from dataclasses import dataclass, field
from pathlib import Path, PurePosixPath
from typing import List, Optional
from urllib.parse import quote_plus

from PIL import Image

from ...core.gitcopy import UpdateError, run_quietly
from ...core.taskbar import console_python_for
from .parts import SERVER

log = logging.getLogger("hearth.printing")

DESIGN_TYPES = (".stl", ".3mf", ".obj", ".step", ".stp", ".amf")
PRINT_FILE_TYPES = (".gcode", ".gco", ".g", ".bgcode")
PICTURE_SIZE = 800                      # long edge of a part's picture, in pixels
LONGEST_ADD = 600                       # seconds; a big 3MF takes PrusaSlicer a while


class FindError(Exception):
    """A design that couldn't be added, worded for the user."""


@dataclass(frozen=True)
class Site:
    """A design site: its name, first page, and search address with {} for the words."""

    name: str
    home: str
    search: str


SITES = (
    Site("Thingiverse", "https://www.thingiverse.com/", "https://www.thingiverse.com/search?q={}&type=things"),
    Site("Printables", "https://www.printables.com/model", "https://www.printables.com/search/models?q={}"),
    Site("MakerWorld", "https://makerworld.com/en", "https://makerworld.com/en/search/models?keyword={}"),
)


@dataclass(frozen=True)
class Download:
    """A file fetched from a site, and what its page said about it."""

    file: Path
    title: str
    source: str                         # the web address of its page
    picture: Optional[Path] = None


@dataclass(frozen=True)
class Added:
    """What was put in the library: the first part's id, every name, and any problem."""

    part_id: str
    names: List[str] = field(default_factory=list)
    problem: str = ""


def address_for(site: Site, words: str) -> str:
    """Where to go for what was typed: a search, the site's first page, or a pasted address."""
    words = words.strip()
    if re.match(r"https?://\S+$", words):
        return words
    return site.search.format(quote_plus(words)) if words else site.home


def refusal(filename: str) -> str:
    """Why a download isn't wanted, or "" if it is a design or a ZIP that may hold some."""
    ending = PurePosixPath(filename.lower()).suffix
    if ending in DESIGN_TYPES or ending == ".zip":
        return ""
    if ending in PRINT_FILE_TYPES:
        return ("That is a print file made for someone else's printer, so it wasn't downloaded. "
                "Choose the STL file instead.")
    return f"{filename} isn't a 3D design, so it wasn't downloaded. Look for an STL or 3MF file."


def is_checking_visitor(title: str) -> bool:
    """Whether a page, going by its title, is a "prove you're a person" check and not the site."""
    return title.strip().lower().startswith(("just a moment", "attention required"))


def name_from_title(title: str) -> str:
    """A design's name from its page's title, without the site's name, sales words or author."""
    name = re.split(r"\s+\|\s+|\s+[-–]\s+(?=(?:Thingiverse|MakerWorld|Printables|Free 3D)\b)", title)[0]
    name = re.sub(r"\s+by\s+\S+(?:\s+\S+){0,2}$", "", name).strip()
    return name[:80]


def pieces_in_zip(path: Path) -> List[str]:
    """The designs inside a ZIP, by their full names there. Raises FindError if it's damaged."""
    try:
        with zipfile.ZipFile(path) as archive:
            return [name for name in archive.namelist()
                    if PurePosixPath(name.lower()).suffix in DESIGN_TYPES and "__MACOSX" not in name]
    except (zipfile.BadZipFile, OSError) as error:
        raise FindError("That ZIP is damaged. Try downloading it again.") from error


def as_png(picture: Path) -> Optional[Path]:
    """The site's picture as a modest PNG beside it, or None if it isn't a usable picture."""
    try:
        with Image.open(picture) as image:
            small = image.convert("RGB")
        small.thumbnail((PICTURE_SIZE, PICTURE_SIZE))
        result = picture.with_name("picture-for-library.png")
        small.save(result)
        return result
    except (OSError, ValueError, Image.DecompressionBombError):
        return None


def add_to_library(download: Download, only: Optional[List[str]] = None) -> Added:
    """Have Workbench put a download in the parts library: every design in it, or just `only`
    from a ZIP. Raises FindError, in plain words, when nothing could be added."""
    picture = as_png(download.picture) if download.picture else None
    request = {"file": str(download.file), "name": download.title, "source": download.source,
               "picture": str(picture) if picture else "", "only": only}
    request_file = download.file.with_name("request.json")
    request_file.write_text(json.dumps(request), encoding="utf-8")
    try:
        result = run_quietly([console_python_for(sys.executable), "-B", str(SERVER), "add", str(request_file)],
                             SERVER.parent, LONGEST_ADD)
    except UpdateError as error:
        raise FindError("Workbench couldn't add that design. Try again in a moment.") from error
    return read_answer(result.stdout, result.stderr)


def read_answer(output: str, errors: str = "") -> Added:
    """Workbench's answer, from the last line it printed."""
    try:
        answer = json.loads(output.strip().splitlines()[-1])
        parts = answer["parts"]
        problem = str(answer["problem"])
        names, first = [str(part["name"]) for part in parts], str(parts[0]["id"]) if parts else ""
    except (ValueError, KeyError, IndexError, TypeError) as error:
        log.error("Workbench gave no proper answer: %s %s", output[-500:], errors[-2000:])
        raise FindError("Workbench couldn't add that design. The reason is in Hearth's log.") from error
    if not names:
        raise FindError(problem or "Nothing in that download could be used.")
    return Added(first, names, problem)
