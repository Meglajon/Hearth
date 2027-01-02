"""Reading the parts library that Workbench keeps, and starting Workbench and the Find designs
window. No Qt here.

Each part is a folder in Documents/Tronxy Workbench/Library holding part.json, the design
(model.stl), a print file for each set of settings, and a picture. Workbench does all the
writing, even of designs downloaded in Hearth (see finds.py); see workbench/library.py for the format.
"""
from __future__ import annotations

import json
import os
import subprocess
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import List, Optional

from ...core.paths import documents_dir
from ...core.taskbar import console_python_for, hearth_folder, pythonw_for

SERVER = Path(__file__).with_name("workbench") / "server.py"
_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)     # no black box flashing up


@dataclass(frozen=True)
class Part:
    """One part in the library, as its card shows it."""

    id: str
    name: str
    times_printed: int = 0
    last_printed: Optional[datetime] = None
    result: str = ""                    # "good", "bad" or "" for not said, of the last print
    has_design: bool = True             # False when only a ready-made print file was loaded
    picture: Optional[Path] = None
    is_prepared: bool = True            # False when it has only been downloaded so far


def library_dir() -> Path:
    """The folder Workbench keeps the parts in."""
    return documents_dir() / "Tronxy Workbench" / "Library"


def list_parts(folder: Path) -> List[Part]:
    """Every part in the library, most recently used first. Damaged ones are left out."""
    found = []
    for file in folder.glob("*/part.json"):
        try:
            data = json.loads(file.read_text(encoding="utf-8"))
            found.append((str(data.get("updated", "")), _part(file.parent, data)))
        except (OSError, ValueError, KeyError, TypeError, AttributeError):
            continue
    return [part for _, part in sorted(found, key=lambda pair: pair[0], reverse=True)]


def _part(folder: Path, data: dict) -> Part:
    prints = sorted((datetime.fromisoformat(entry["when"]), str(version.get("result", "")))
                    for version in data["versions"] for entry in version["prints"])
    picture = folder / "picture.png"
    return Part(id=folder.name, name=str(data["name"]), times_printed=len(prints),
                last_printed=prints[-1][0] if prints else None, result=prints[-1][1] if prints else "",
                has_design=bool(data.get("model")), picture=picture if picture.is_file() else None,
                is_prepared=bool(data["versions"]))


def describe(part: Part) -> str:
    """'Printed twice, last on 29 Dec 2026. Came out well.'"""
    if not part.is_prepared:
        return "Downloaded, not prepared yet"
    if part.last_printed is None:
        return "Not printed yet"
    day = f"{part.last_printed.day} {part.last_printed:%b %Y}"
    times = {1: f"Printed on {day}", 2: f"Printed twice, last on {day}"}.get(
        part.times_printed, f"Printed {part.times_printed} times, last on {day}")
    return times + {"good": ". Came out well.", "bad": ". Wasn't right."}.get(part.result, ".")


def workbench_command(executable: str, where: str = "") -> List[str]:
    """The command that opens Workbench. `where` is "" for its first page, "library",
    "part=<id>" to open a part's design, or "again=<id>" to print it again."""
    return [console_python_for(executable), "-B", str(SERVER)] + ([where] if where else [])


def start_workbench(executable: str, log_dir: Path, where: str = "") -> subprocess.Popen:
    """Open Workbench as a program of its own, so it outlives Hearth. If it's already open,
    this only opens its window at the right place."""
    log_dir.mkdir(parents=True, exist_ok=True)
    with open(log_dir / "workbench-output.txt", "wb") as output:
        return subprocess.Popen(workbench_command(executable, where), cwd=SERVER.parent,
                                stdin=subprocess.DEVNULL, stdout=output, stderr=output,
                                creationflags=_NO_WINDOW,
                                env={**os.environ, "WORKBENCH_LOGS": str(log_dir)})


def start_find_window(executable: str, words: str = "") -> subprocess.Popen:
    """Open the Find designs window, looking for `words`. If it's already open it comes to
    the front instead."""
    return subprocess.Popen([pythonw_for(executable), "-m", "hearth.apps.printing.find_window", words],
                            cwd=hearth_folder())
