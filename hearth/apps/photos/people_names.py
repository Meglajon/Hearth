"""Listing people by name: the orders the People lists can be sorted in, and finding a
name from a few typed letters. No Qt here.
"""
from __future__ import annotations

from typing import Iterable, Tuple

SORT_MOST = "most"          # most photos first
SORT_FIRST = "first"        # first name A-Z
SORT_SURNAME = "surname"    # surname A-Z (the last word of the name)
SORT_CHOICES = [(SORT_MOST, "Most photos"), (SORT_FIRST, "First name A–Z"),
                (SORT_SURNAME, "Surname A–Z")]


def surname_key(name: str) -> Tuple[str, str]:
    """How a name sorts by surname: 'Katie Barnes' by 'barnes', then 'katie barnes'."""
    words = name.casefold().split()
    return (words[-1] if words else "", " ".join(words))


def sort_people(everyone: Iterable, by: str) -> list:
    """People (anything with .name and .faces) in the order chosen: SORT_MOST,
    SORT_FIRST or SORT_SURNAME. An unknown choice counts as SORT_MOST."""
    everyone = list(everyone)
    if by == SORT_FIRST:
        return sorted(everyone, key=lambda p: p.name.casefold())
    if by == SORT_SURNAME:
        return sorted(everyone, key=lambda p: surname_key(p.name))
    return sorted(everyone, key=lambda p: (-p.faces, p.name.casefold()))


def name_matches(name: str, typed: str) -> bool:
    """True when every word typed is the start of a word in the name, ignoring capitals:
    'jan', 'barn' and 'j b' all match 'Janis Barnes'. Nothing typed matches everyone."""
    words = name.casefold().split()
    return all(any(w.startswith(part) for w in words) for part in typed.casefold().split())
