"""Converting between Qt's values and Python's: dates, times and key codes."""
from __future__ import annotations

from datetime import date, time

from PySide6.QtCore import QDate, QTime


def key_code(key) -> int:
    """Qt key enum -> int, whichever enum style this PySide6 version uses."""
    try:
        return int(key)
    except TypeError:
        return int(key.value)


def qdate(d: date) -> QDate:
    """A Python date as a QDate."""
    return QDate(d.year, d.month, d.day)


def pydate(q: QDate) -> date:
    """A QDate as a Python date."""
    return date(q.year(), q.month(), q.day())


def pytime(q: QTime) -> time:
    """A QTime as a Python time, to the minute."""
    return time(q.hour(), q.minute())
