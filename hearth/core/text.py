"""Small text helpers shared by Hearth's tools. No Qt here."""
from __future__ import annotations


def human_size(n: float) -> str:
    """A number of bytes as people read it: '812 KB', '3.4 MB', '1.2 GB'."""
    for unit in ("bytes", "KB", "MB", "GB"):
        if n < 1024 or unit == "GB":
            return f"{n:,.0f} {unit}" if unit in ("bytes", "KB") else f"{n:,.1f} {unit}"
        n /= 1024
    return f"{n:,.1f} GB"
