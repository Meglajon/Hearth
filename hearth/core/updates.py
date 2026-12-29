"""Finding and installing new versions of Hearth from its GitHub page. No Qt here.

Checking only downloads a small text file; nothing about this computer is sent. Settings,
photos' catalogue, mail and the parts library live elsewhere and are never touched.
"""
from __future__ import annotations

import io
import json
import logging
import os
import re
import shutil
import subprocess
import sys
import urllib.request
import zipfile
from dataclasses import dataclass, field
from pathlib import Path, PurePosixPath
from typing import Callable, List, Optional, Tuple

from .. import __version__

log = logging.getLogger("hearth")

REPOSITORY = "Meglajon/Hearth"
BRANCH = "main"
VERSION_URL = f"https://raw.githubusercontent.com/{REPOSITORY}/{BRANCH}/hearth/__init__.py"
CHANGES_URL = f"https://api.github.com/repos/{REPOSITORY}/commits?sha={BRANCH}&per_page=30"
ZIP_URL = f"https://codeload.github.com/{REPOSITORY}/zip/refs/heads/{BRANCH}"
WAIT_SECONDS = 20                   # for a web page to start answering
LARGEST_DOWNLOAD = 300 << 20        # bytes; Hearth itself is a small fraction of this
_PULL_BY_HAND = ("This copy of Hearth couldn't be updated from here. Open GitHub Desktop, choose Hearth "
                 "and press Pull origin to see why.")
_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)     # no black box flashing up

Fetch = Callable[[str], bytes]


class UpdateError(Exception):
    """An update that couldn't be done, worded for the user."""


@dataclass(frozen=True)
class Update:
    """A newer version: its number and what changed, newest first."""

    version: str
    changes: List[str] = field(default_factory=list)


# ===== checking
def version_numbers(text: str) -> Tuple[int, ...]:
    """'1.12.0' as (1, 12, 0), so versions compare properly."""
    return tuple(int(part) for part in re.findall(r"\d+", text)[:4])


def is_newer(candidate: str, current: str) -> bool:
    """Whether `candidate` is a later version than `current`."""
    return version_numbers(candidate) > version_numbers(current)


def fetch(url: str) -> bytes:
    """Download `url`. Raises UpdateError when it can't be reached."""
    request = urllib.request.Request(url, headers={"User-Agent": "Hearth", "Cache-Control": "no-cache"})
    try:
        with urllib.request.urlopen(request, timeout=WAIT_SECONDS) as reply:
            data = reply.read(LARGEST_DOWNLOAD + 1)
    except OSError as error:
        raise UpdateError("Couldn't reach GitHub. Check the internet connection, then try again.") from error
    if len(data) > LARGEST_DOWNLOAD:
        raise UpdateError("The download was far bigger than it should be, so it was stopped.")
    return data


def find_update(current: str = __version__, get: Fetch = fetch) -> Optional[Update]:
    """The newer version on GitHub, or None when this one is up to date."""
    found = re.search(r'__version__\s*=\s*"([\d.]+)"', get(VERSION_URL).decode("utf-8", "replace"))
    if not found:
        raise UpdateError("GitHub didn't say which version is the latest. Try again later.")
    latest = found[1]
    return Update(latest, _changes_since(current, get)) if is_newer(latest, current) else None


def _changes_since(current: str, get: Fetch) -> List[str]:
    """One line for each version after `current`. Empty if GitHub won't say: the list is
    a nicety, and mustn't stop an update."""
    try:
        titles = [entry["commit"]["message"].splitlines()[0] for entry in json.loads(get(CHANGES_URL))]
    except (UpdateError, ValueError, KeyError, TypeError, IndexError):
        return []
    changes = []
    for title in titles:
        match = re.match(r"Hearth ([\d.]+):\s*(.+)", title)
        if match and is_newer(match[1], current):
            changes.append(f"{match[1]}: {match[2]}")
    return changes


# ===== installing
def find_git() -> Optional[str]:
    """Git, if this computer has it: on its own, or the copy inside GitHub Desktop."""
    own = shutil.which("git")
    if own:
        return own
    desktop = Path(os.environ.get("LOCALAPPDATA", "")) / "GitHubDesktop"
    copies = list(desktop.glob("app-*/resources/app/git/cmd/git.exe")) if desktop.is_dir() else []
    return str(max(copies, key=lambda path: version_numbers(path.parents[4].name))) if copies else None


def install(folder: Path, backup: Path, get: Fetch = fetch) -> None:
    """Bring the copy of Hearth in `folder` up to date, then its libraries if they changed.
    `backup` keeps the files that were replaced. Raises UpdateError if it can't."""
    wanted = folder / "requirements.txt"
    before = wanted.read_bytes() if wanted.exists() else b""
    git = find_git()
    if (folder / ".git").exists():
        if git is None:
            raise UpdateError("This copy of Hearth belongs to GitHub Desktop. Open GitHub Desktop, "
                              "choose Hearth and press Pull origin, then restart Hearth.")
        _pull(folder, git)
    else:
        install_zip(folder, backup, get(ZIP_URL))
    if wanted.exists() and wanted.read_bytes() != before:
        _install_libraries(folder)


def _run(command: List[str], folder: Path) -> subprocess.CompletedProcess:
    environment = {**os.environ, "GIT_TERMINAL_PROMPT": "0"}    # never wait for a password
    return subprocess.run(command, cwd=folder, capture_output=True, text=True, encoding="utf-8",
                          errors="replace", creationflags=_NO_WINDOW, env=environment, timeout=900)


def _pull(folder: Path, git: str) -> None:
    """Update a copy made with Git, refusing rather than overwriting anyone's changes."""
    asked = _run([git, "rev-parse", "--abbrev-ref", "HEAD"], folder)
    branch = asked.stdout.strip()
    if asked.returncode != 0:
        log.error("git can't read this copy: %s", asked.stderr)
        raise UpdateError(_PULL_BY_HAND)
    if branch != BRANCH:
        raise UpdateError(f"This copy of Hearth is on the branch \"{branch}\", not \"{BRANCH}\". "
                          f"Switch to {BRANCH} in GitHub Desktop, then try again.")
    if _run([git, "status", "--porcelain", "--untracked-files=no"], folder).stdout.strip():
        raise UpdateError("Some of Hearth's own files have been changed on this computer, and "
                          "updating would overwrite them. Look at the Changes tab in GitHub Desktop.")
    result = _run([git, "pull", "--ff-only", "origin", BRANCH], folder)
    if result.returncode != 0:
        log.error("git pull failed: %s", result.stderr)
        raise UpdateError(_PULL_BY_HAND)


def install_zip(folder: Path, backup: Path, data: bytes) -> None:
    """Replace Hearth's files in `folder` with those in a GitHub ZIP, keeping the old ones
    in `backup`. Everything is unpacked and checked before the first file changes."""
    new = _read_zip(data)
    if backup.exists():
        shutil.rmtree(backup)
    done: List[str] = []
    try:
        for name, content in new.items():
            target = folder / name
            if target.is_file():
                if target.read_bytes() == content:
                    continue
                kept = backup / name
                kept.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(target, kept)
            target.parent.mkdir(parents=True, exist_ok=True)
            temporary = target.with_name(target.name + ".new")
            temporary.write_bytes(content)
            os.replace(temporary, target)
            done.append(name)
    except OSError as error:
        _put_back(folder, backup, done)
        raise UpdateError("Couldn't replace Hearth's files, so the old version was put back. Close "
                          "any other Hearth window, then try again.") from error


def _read_zip(data: bytes) -> dict:
    """{path inside Hearth: contents} from a GitHub ZIP, whose files sit in one top folder."""
    files = {}
    try:
        with zipfile.ZipFile(io.BytesIO(data)) as archive:
            for info in archive.infolist():
                parts = PurePosixPath(info.filename).parts[1:]
                if info.is_dir() or not parts:
                    continue
                if ".." in parts or any(":" in part or "\\" in part for part in parts):
                    raise UpdateError("The download has a file with an unsafe name, so nothing was changed.")
                files["/".join(parts)] = archive.read(info)
    except zipfile.BadZipFile as error:
        raise UpdateError("The download was damaged, so nothing was changed. Try again.") from error
    if "hearth/__init__.py" not in files or "hearth/app.py" not in files:
        raise UpdateError("The download isn't a complete copy of Hearth, so nothing was changed.")
    return files


def _put_back(folder: Path, backup: Path, done: List[str]) -> None:
    for name in done:
        kept = backup / name
        try:
            if kept.is_file():
                shutil.copy2(kept, folder / name)
        except OSError:
            log.exception("Couldn't put back %s", name)


def _install_libraries(folder: Path) -> None:
    """Install anything new that requirements.txt asks for, into Hearth's own Python."""
    python = Path(sys.executable)
    console = python.with_name("python.exe") if python.name.lower() == "pythonw.exe" else python
    result = _run([str(console), "-m", "pip", "install", "-r", "requirements.txt",
                   "--disable-pip-version-check"], folder)
    if result.returncode != 0:
        log.error("pip failed: %s", result.stderr[-4000:])
        raise UpdateError("Hearth was updated, but a library it needs couldn't be downloaded. Close "
                          "Hearth and run \"Install Hearth.bat\" once.")
