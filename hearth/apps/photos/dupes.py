"""Finding exact duplicates and look-alike shots (bursts)."""
from __future__ import annotations

import hashlib
from collections import defaultdict
from datetime import datetime
from typing import Dict, Iterable, List, Optional, Sequence, Tuple

from .meta import PhotoMeta


def file_digest(path: str) -> Optional[str]:
    h = hashlib.sha1()
    try:
        with open(path, "rb") as f:
            for chunk in iter(lambda: f.read(1 << 20), b""):
                h.update(chunk)
    except OSError:
        return None
    return h.hexdigest()


def exact_groups(metas: Iterable[PhotoMeta], progress=None) -> List[List[PhotoMeta]]:
    """Groups of byte-for-byte identical files. Only files of equal size are hashed."""
    by_size: Dict[int, List[PhotoMeta]] = defaultdict(list)
    for m in metas:
        by_size[m.size].append(m)
    candidates = [g for g in by_size.values() if len(g) > 1]
    total = sum(len(g) for g in candidates)
    done = 0
    groups: List[List[PhotoMeta]] = []
    for g in candidates:
        by_hash: Dict[str, List[PhotoMeta]] = defaultdict(list)
        for m in g:
            digest = file_digest(m.path)
            done += 1
            if progress:
                progress(done, total)
            if digest:
                by_hash[digest].append(m)
        groups.extend(sorted(v, key=keeper_rank) for v in by_hash.values() if len(v) > 1)
    groups.sort(key=lambda g: (g[0].taken or datetime.min, g[0].path))
    return groups


def keeper_rank(m: PhotoMeta):
    """Sort key: the copy most worth keeping comes first (shortest, plainest name)."""
    name = m.name.lower()
    looks_like_copy = any(t in name for t in ("copy", "(1)", "(2)", "(3)", " - copy", "_1."))
    return (looks_like_copy, len(m.path), m.path)


def hamming(a: str, b: str) -> int:
    return bin(int(a, 16) ^ int(b, 16)).count("1")


def similar_groups(metas: Sequence[PhotoMeta], max_distance: int = 6, window: int = 25,
                   max_gap_seconds: int = 120) -> List[List[PhotoMeta]]:
    """Groups of look-alike photos taken close together in time (bursts, retakes).

    Photos are compared only with their neighbours in time order, so this stays
    fast on large libraries. Within each group the sharpest photo comes first.
    """
    items = [m for m in metas if m.dhash and m.taken and m.kind == "image"]
    items.sort(key=lambda m: (m.taken, m.path))
    parent = list(range(len(items)))

    def find(i: int) -> int:
        while parent[i] != i:
            parent[i] = parent[parent[i]]
            i = parent[i]
        return i

    for i, a in enumerate(items):
        for j in range(i + 1, min(i + 1 + window, len(items))):
            b = items[j]
            if (b.taken - a.taken).total_seconds() > max_gap_seconds:
                break
            if hamming(a.dhash, b.dhash) <= max_distance:
                ra, rb = find(i), find(j)
                if ra != rb:
                    parent[rb] = ra

    buckets: Dict[int, List[PhotoMeta]] = defaultdict(list)
    for i, m in enumerate(items):
        buckets[find(i)].append(m)
    groups = [sorted(g, key=lambda m: -(m.sharp or 0.0)) for g in buckets.values() if len(g) > 1]
    groups.sort(key=lambda g: min(m.taken for m in g))
    return groups


def extras(groups: List[List[PhotoMeta]]) -> List[PhotoMeta]:
    """Everything except the first (best) photo in each group."""
    out: List[PhotoMeta] = []
    for g in groups:
        out.extend(g[1:])
    return out


def group_index(groups: List[List[PhotoMeta]]) -> Dict[str, Tuple[int, int]]:
    """path -> (group number, position within group) for ordering a results view."""
    idx: Dict[str, Tuple[int, int]] = {}
    for gi, g in enumerate(groups):
        for pi, m in enumerate(g):
            idx[m.path] = (gi, pi)
    return idx
