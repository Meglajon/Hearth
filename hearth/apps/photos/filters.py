"""The power filter: decide which photos match, with no GUI involved.

The headline use is "photos taken while I was at work": Monday-Friday, between
two times of day, skipping bank holidays and any days off, and only trusting
timestamps that came from the camera.
"""
from __future__ import annotations

import math
import re
from dataclasses import dataclass, field
from datetime import date, datetime, time, timedelta
from functools import lru_cache
from typing import FrozenSet, Iterable, List, Optional, Set, Tuple

from .meta import PhotoMeta

EARLIEST_YEAR = 1900   # a typed year before this is a typo, not a photo
LATEST_YEAR = 2100
_YEAR_AT_START = re.compile(r"\s*'?(\d{4}|\d{2})(?!\d)")

# ------------------------------------------------------------ bank holidays


def easter_sunday(year: int) -> date:
    """Anonymous Gregorian algorithm."""
    a = year % 19
    b, c = divmod(year, 100)
    d, e = divmod(b, 4)
    f = (b + 8) // 25
    g = (b - f + 1) // 3
    h = (19 * a + b - d - g + 15) % 30
    i, k = divmod(c, 4)
    l = (32 + 2 * e + 2 * i - h - k) % 7
    m = (a + 11 * h + 22 * l) // 451
    month, day = divmod(h + l - 7 * m + 114, 31)
    return date(year, month, day + 1)


def _first_monday(year: int, month: int) -> date:
    d = date(year, month, 1)
    return d + timedelta(days=(7 - d.weekday()) % 7)


def _last_monday(year: int, month: int) -> date:
    d = date(year + (month == 12), month % 12 + 1, 1) - timedelta(days=1)
    return d - timedelta(days=d.weekday())


# One-off changes to the usual pattern (England & Wales).
_SPECIAL_ADD = {
    2020: [date(2020, 5, 8)],                       # VE Day (replaced early May Monday)
    2022: [date(2022, 6, 2), date(2022, 6, 3), date(2022, 9, 19)],
    2023: [date(2023, 5, 8)],                       # Coronation
}
_SPECIAL_REMOVE = {
    2020: [date(2020, 5, 4)],
    2022: [date(2022, 5, 30)],                      # late May moved to 2 June
}


@lru_cache(maxsize=None)
def uk_bank_holidays(year: int) -> FrozenSet[date]:
    """Bank holidays for England & Wales, worked out by rule (with known one-offs)."""
    days: Set[date] = set()

    new_year = date(year, 1, 1)
    if new_year.weekday() == 5:
        new_year += timedelta(days=2)
    elif new_year.weekday() == 6:
        new_year += timedelta(days=1)
    days.add(new_year)

    easter = easter_sunday(year)
    days.add(easter - timedelta(days=2))            # Good Friday
    days.add(easter + timedelta(days=1))            # Easter Monday
    days.add(_first_monday(year, 5))                # Early May
    days.add(_last_monday(year, 5))                 # Spring
    days.add(_last_monday(year, 8))                 # Summer

    xmas, boxing = date(year, 12, 25), date(year, 12, 26)
    wd = xmas.weekday()
    if wd == 4:                                     # Fri 25th, Sat 26th -> Mon 28th
        boxing = date(year, 12, 28)
    elif wd == 5:                                   # Sat, Sun -> Mon 27th, Tue 28th
        xmas, boxing = date(year, 12, 27), date(year, 12, 28)
    elif wd == 6:                                   # Sun 25th -> Tue 27th; Mon 26th stays
        xmas = date(year, 12, 27)
    days.update((xmas, boxing))

    days.update(_SPECIAL_ADD.get(year, []))
    days.difference_update(_SPECIAL_REMOVE.get(year, []))
    return frozenset(days)


def is_bank_holiday(d: date) -> bool:
    return d in uk_bank_holidays(d.year)


# ------------------------------------------------------------ geography


def distance_m(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    """Great-circle distance in metres."""
    r = 6371000.0
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dp = p2 - p1
    dl = math.radians(lon2 - lon1)
    a = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 2 * r * math.asin(min(1.0, math.sqrt(a)))


# ------------------------------------------------------------ the filter


@dataclass
class FilterSpec:
    date_from: Optional[date] = None
    date_to: Optional[date] = None
    weekdays: Optional[Set[int]] = None                  # 0 = Monday ... 6 = Sunday
    time_from: Optional[time] = None
    time_to: Optional[time] = None
    exclude_bank_holidays: bool = False
    exclude_ranges: List[Tuple[date, date]] = field(default_factory=list)   # days off
    trusted_only: bool = False
    cameras: Optional[Set[str]] = None
    kinds: Optional[Set[str]] = None                     # {"image", "video"}
    origins: Optional[Set[str]] = None                   # camera/screenshot/whatsapp/other
    flags: Optional[Set[int]] = None
    text: str = ""
    gps: str = "any"                                     # any | with | without
    near: Optional[Tuple[float, float, float]] = None    # lat, lon, radius in metres
    near_mode: str = "inside"                            # inside | outside
    max_sharp: Optional[float] = None                    # "possibly blurry" threshold
    min_sharp: Optional[float] = None                    # "hide possibly blurry"
    shape: str = "any"                                   # any | landscape | portrait | square
    min_pixels: int = 0                                  # e.g. 2_000_000 for "at least 2 MP"
    only_paths: Optional[Set[str]] = None                # e.g. duplicate groups / a collection
    people_paths: Optional[Set[str]] = None              # photos with the chosen people in
    invert: bool = False

    def is_empty(self) -> bool:
        return self == FilterSpec()


def time_in_range(t: time, start: time, end: time) -> bool:
    """Inclusive range; copes with ranges that cross midnight (22:00-06:00)."""
    if start <= end:
        return start <= t <= end
    return t >= start or t <= end


def _core_match(m: PhotoMeta, s: FilterSpec) -> bool:
    if s.only_paths is not None and m.path not in s.only_paths:
        return False
    if s.people_paths is not None and m.path not in s.people_paths:
        return False
    if s.kinds is not None and m.kind not in s.kinds:
        return False
    if s.origins is not None and m.origin not in s.origins:
        return False
    if s.flags is not None and m.flag not in s.flags:
        return False
    if s.cameras is not None and m.camera not in s.cameras:
        return False
    if s.text:
        hay = m.path.lower()
        for token in s.text.lower().split():
            if token not in hay:
                return False
    if s.gps == "with" and m.lat is None:
        return False
    if s.gps == "without" and m.lat is not None:
        return False
    if s.near is not None:
        if m.lat is None or m.lon is None:
            return False                       # unknown location never matches a place filter
        inside = distance_m(m.lat, m.lon, s.near[0], s.near[1]) <= s.near[2]
        if inside != (s.near_mode == "inside"):
            return False
    if s.max_sharp is not None:
        if m.sharp is None or m.sharp > s.max_sharp:
            return False
    if s.min_sharp is not None and m.sharp is not None and m.sharp <= s.min_sharp:
        return False
    if s.shape != "any":
        if not (m.width and m.height):
            return False
        r = m.width / m.height
        if s.shape == "landscape" and r <= 1.1:
            return False
        if s.shape == "portrait" and r >= 0.91:
            return False
        if s.shape == "square" and not 0.91 <= r <= 1.1:
            return False
    if s.min_pixels and m.kind == "image" and m.width * m.height < s.min_pixels:
        return False

    uses_time = bool(s.date_from or s.date_to or s.weekdays is not None or s.time_from
                     or s.time_to or s.exclude_bank_holidays or s.exclude_ranges)
    if s.trusted_only and not m.trusted:
        return False
    if not uses_time:
        return True
    dt = m.taken
    if dt is None:
        return False
    d = dt.date()
    if s.date_from and d < s.date_from:
        return False
    if s.date_to and d > s.date_to:
        return False
    if s.weekdays is not None and d.weekday() not in s.weekdays:
        return False
    if s.time_from is not None or s.time_to is not None:
        if not m.time_known:
            return False                       # never guess a time of day
        start = s.time_from or time(0, 0)
        end = s.time_to or time(23, 59, 59)
        if not time_in_range(dt.time().replace(microsecond=0), start, end):
            return False
    if s.exclude_bank_holidays and is_bank_holiday(d):
        return False
    for a, b in s.exclude_ranges:
        if a <= d <= b:
            return False
    return True


def matches(m: PhotoMeta, s: FilterSpec) -> bool:
    return _core_match(m, s) != s.invert


def apply(items: Iterable[PhotoMeta], s: FilterSpec) -> List[PhotoMeta]:
    return [m for m in items if matches(m, s)]


def work_hours_spec(start: time = time(8, 0), end: time = time(17, 0), margin_min: int = 0,
                    days_off: Optional[List[Tuple[date, date]]] = None,
                    skip_bank_holidays: bool = True) -> FilterSpec:
    """Mon-Fri between start and end (widened by margin_min at both ends)."""
    base = datetime(2000, 1, 3)
    s = (datetime.combine(base, start) - timedelta(minutes=margin_min)).time()
    e = (datetime.combine(base, end) + timedelta(minutes=margin_min)).time()
    return FilterSpec(
        weekdays={0, 1, 2, 3, 4},
        time_from=s,
        time_to=e,
        exclude_bank_holidays=skip_bank_holidays,
        exclude_ranges=list(days_off or []),
        trusted_only=True,
    )


def suggest_work_place(metas: Iterable[PhotoMeta], days: Set[int], start: time, end: time,
                       days_off: Optional[List[Tuple[date, date]]] = None
                       ) -> Optional[Tuple[float, float, int, int]]:
    """Guess the workplace: where working-hours photos cluster on the most different days.

    Returns (lat, lon, photos there, distinct days there), or None if there isn't
    a clear enough answer (fewer than 3 different days in one spot).
    """
    spec = FilterSpec(weekdays=set(days), time_from=start, time_to=end,
                      exclude_bank_holidays=True, exclude_ranges=list(days_off or []),
                      trusted_only=True, gps="with")
    pts = [(m.lat, m.lon, m.taken.date()) for m in metas if matches(m, spec)]
    if len(pts) < 3:
        return None
    lat0 = sum(p[0] for p in pts) / len(pts)
    cell_lat = 250.0 / 111320.0                                   # about 250 m squares
    cell_lon = 250.0 / (111320.0 * max(0.2, math.cos(math.radians(lat0))))
    cells: dict = {}
    for lat, lon, day in pts:
        cells.setdefault((int(lat // cell_lat), int(lon // cell_lon)), []).append((lat, lon, day))
    best = max(cells.values(), key=lambda c: (len({d for _, _, d in c}), len(c)))
    lat = sorted(p[0] for p in best)[len(best) // 2]
    lon = sorted(p[1] for p in best)[len(best) // 2]
    near = [p for p in pts if distance_m(p[0], p[1], lat, lon) <= 300.0]
    if near:                                                      # re-centre on everything nearby
        lat = sorted(p[0] for p in near)[len(near) // 2]
        lon = sorted(p[1] for p in near)[len(near) // 2]
        near = [p for p in pts if distance_m(p[0], p[1], lat, lon) <= 300.0]
    n_days = len({d for _, _, d in near})
    if n_days < 3:
        return None
    return lat, lon, len(near), n_days


def percentile(values: List[float], pct: float) -> Optional[float]:
    """Value below which pct% of the values fall (nearest-rank)."""
    vals = sorted(v for v in values if v is not None)
    if not vals:
        return None
    k = max(0, min(len(vals) - 1, int(math.ceil(pct / 100.0 * len(vals))) - 1))
    return vals[k]


# ------------------------------------------------------------ typing a year


def parse_year(text: str, today: Optional[date] = None) -> Optional[int]:
    """The year someone typed into the Year box, or None for "all years".

    Reads "2019", "2019   (1,234)" (the list's own wording) and short forms like "19" or
    "'19". Raises ValueError when the text isn't a year that could be shown.
    """
    cleaned = text.strip()
    if cleaned.lower().startswith("all"):
        return None
    found = _YEAR_AT_START.match(cleaned)
    if not found:
        raise ValueError(f"not a year: {text!r}")
    year = int(found.group(1))
    if year < 100:
        # "19" means 2019 and "98" means 1998: a two-digit year can't be in the future
        this_year = (today or date.today()).year
        year += 2000 if 2000 + year <= this_year else 1900
    if not EARLIEST_YEAR <= year <= LATEST_YEAR:
        raise ValueError(f"year out of range: {year}")
    return year
