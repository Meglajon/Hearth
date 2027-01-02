"""Looking after a folder that Git (or GitHub Desktop) keeps in step with GitHub: is there
anything newer, and fetching it without ever overwriting someone's own changes. No Qt here.

Used for Hearth itself and for the other apps listed in My apps.
"""
from __future__ import annotations

import logging
import os
import re
import subprocess
from pathlib import Path
from typing import List, Optional

log = logging.getLogger("hearth")

CHECK_SECONDS = 40                  # for GitHub to say whether there's anything newer
LONGEST_SECONDS = 900               # for a download, or installing libraries
_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)     # no black box flashing up


class UpdateError(Exception):
    """An update that couldn't be done, worded for the user."""


def run_quietly(command: List[str], folder: Path, seconds: int = LONGEST_SECONDS
                ) -> subprocess.CompletedProcess:
    """Run a command in `folder` with no window, never waiting for a password. Raises
    UpdateError if it takes longer than `seconds` or can't be started."""
    environment = {**os.environ, "GIT_TERMINAL_PROMPT": "0", "GCM_INTERACTIVE": "never"}
    try:
        return subprocess.run(command, cwd=folder, capture_output=True, text=True, encoding="utf-8",
                              errors="replace", creationflags=_NO_WINDOW, env=environment, timeout=seconds)
    except subprocess.TimeoutExpired as error:
        raise UpdateError("That took too long, so it was stopped. Check the internet connection, "
                          "then try again.") from error
    except OSError as error:
        log.exception("Couldn't run %s", command[0])
        raise UpdateError("Couldn't start the program that does the updating.") from error


def github_name(folder: Path) -> str:
    """The GitHub project a folder is a copy of ('Meglajon/hollowlog'), or "" if it isn't one."""
    try:
        config = (folder / ".git" / "config").read_text(encoding="utf-8", errors="replace")
    except OSError:
        return ""
    origin = re.search(r'\[remote "origin"\]([^\[]*)', config)
    found = origin and re.search(r"url\s*=\s*\S*github\.com[/:]([\w.-]+/[\w.-]+?)(?:\.git)?/?\s*$", origin[1],
                                 re.MULTILINE)
    return found[1] if found else ""


def _by_hand(name: str) -> str:
    return (f"This copy of {name} couldn't be updated from here. Open GitHub Desktop, choose {name} "
            "and press Pull origin to see why.")


def current_branch(folder: Path, git: str, name: str) -> str:
    """The branch the copy is on. Raises UpdateError when Git can't say."""
    asked = run_quietly([git, "rev-parse", "--abbrev-ref", "HEAD"], folder)
    branch = asked.stdout.strip()
    if asked.returncode != 0 or branch == "HEAD":       # HEAD: an old version is checked out
        log.error("git can't tell which branch %s is on: %s", folder, asked.stderr)
        raise UpdateError(_by_hand(name))
    return branch


def changes_waiting(folder: Path, git: str, name: str) -> int:
    """How many changes GitHub has that this copy doesn't. Nothing in the copy is altered."""
    branch = current_branch(folder, git, name)
    if run_quietly([git, "fetch", "--quiet", "origin", branch], folder, CHECK_SECONDS).returncode != 0:
        raise UpdateError(f"Couldn't check {name} on GitHub.")
    counted = run_quietly([git, "rev-list", "--count", "HEAD..FETCH_HEAD"], folder)
    return int(counted.stdout.strip() or 0) if counted.returncode == 0 else 0


def pull(folder: Path, git: str, name: str, only_branch: Optional[str] = None) -> None:
    """Bring a copy up to date, refusing rather than overwriting anyone's changes. With
    `only_branch`, refuses any other branch too."""
    branch = current_branch(folder, git, name)
    if only_branch and branch != only_branch:
        raise UpdateError(f"This copy of {name} is on the branch \"{branch}\", not \"{only_branch}\". "
                          f"Switch to {only_branch} in GitHub Desktop, then try again.")
    if run_quietly([git, "status", "--porcelain", "--untracked-files=no"], folder).stdout.strip():
        raise UpdateError(f"Some of {name}'s own files have been changed on this computer, and "
                          "updating would overwrite them. Look at the Changes tab in GitHub Desktop.")
    result = run_quietly([git, "pull", "--ff-only", "origin", branch], folder)
    if result.returncode != 0:
        log.error("git pull failed in %s: %s", folder, result.stderr)
        raise UpdateError(_by_hand(name))
