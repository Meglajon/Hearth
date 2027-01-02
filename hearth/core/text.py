"""Small text helpers shared by Hearth's tools. No Qt here."""
from __future__ import annotations

import html
import re


def human_size(n: float) -> str:
    """A number of bytes as people read it: '812 KB', '3.4 MB', '1.2 GB'."""
    for unit in ("bytes", "KB", "MB", "GB"):
        if n < 1024 or unit == "GB":
            return f"{n:,.0f} {unit}" if unit in ("bytes", "KB") else f"{n:,.1f} {unit}"
        n /= 1024
    return f"{n:,.1f} GB"


def escape_html(text: str) -> str:
    """Text made safe to put inside HTML (&, < and > escaped; quotes left alone)."""
    return html.escape(text or "", quote=False)


def safe_filename(name: str) -> str:
    """A name Windows accepts for a file, made from one that came from somewhere else."""
    name = re.sub(r'[\\/:*?"<>|\r\n\t]+', "_", name).strip(" .")
    return name[:150] or "attachment"
