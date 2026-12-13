"""Deciding who is who: grouping unnamed faces into piles, and suggesting which named
person a face belongs to. No Qt here.

Works on face embeddings (see faces.py): arrays of 128 numbers of length 1, so the dot
product of two of them says how alike the faces are (1 = identical, around 0 =
strangers).
"""
from __future__ import annotations

from typing import Dict, Iterable, List, Set, Tuple

import numpy as np

SAME_PERSON = 0.363   # OpenCV's own dividing line for these models: above it, same person
SURE = 0.45           # Hearth only puts a face with a person by itself above this
MARGIN = 0.05         # ...and only when that person is clearly ahead of the next best
PILE = 0.45           # unnamed faces at least this alike go in the same pile
MAX_EXAMPLES = 60     # faces of each person a new face is compared with
BATCH = 1024          # faces compared at a time, which keeps memory use small
PILE_BATCH = 256      # smaller when grouping: piles can number tens of thousands


def examples(vectors: np.ndarray, limit: int = MAX_EXAMPLES) -> np.ndarray:
    """A spread of a person's faces to compare new faces with: their average face plus
    up to `limit` of the faces themselves, evenly spaced through the list."""
    vectors = np.asarray(vectors, dtype=np.float32)
    if vectors.size == 0:
        return np.zeros((0, 128), dtype=np.float32)
    vectors = vectors.reshape(len(vectors), -1)
    picked = vectors[np.linspace(0, len(vectors) - 1, min(limit, len(vectors))).astype(int)]
    average = vectors.mean(axis=0)
    norm = float(np.linalg.norm(average))
    if norm:
        picked = np.vstack([picked, average / norm])
    return picked


def suggest(vectors: np.ndarray, face_ids: List[int], people: Dict[int, np.ndarray],
            not_this: Set[Tuple[int, int]] = frozenset()) -> Dict[int, Tuple[int, float]]:
    """Which named person each face most likely is: face id -> (person id, how alike).

    Only confident answers are given (at least SURE alike, and MARGIN ahead of anyone
    else). `not_this` holds (face id, person id) pairs the user has ruled out.
    """
    if not people or len(face_ids) == 0:
        return {}
    person_ids = list(people)
    rows: List[np.ndarray] = []
    owner: List[int] = []
    for column, pid in enumerate(person_ids):
        rows.append(people[pid])
        owner.extend([column] * len(people[pid]))
    reference = np.vstack(rows).astype(np.float32)
    owner_index = np.asarray(owner)
    out: Dict[int, Tuple[int, float]] = {}
    for start in range(0, len(face_ids), BATCH):
        chunk = np.asarray(vectors[start:start + BATCH], dtype=np.float32)
        scores = chunk @ reference.T
        best = np.full((len(chunk), len(person_ids)), -1.0, dtype=np.float32)
        for column in range(len(person_ids)):
            best[:, column] = scores[:, owner_index == column].max(axis=1)
        for row, face_id in enumerate(face_ids[start:start + BATCH]):
            ranked = _ranked(best[row], person_ids, face_id, not_this)
            if not ranked:
                continue
            (top_score, top_person), runner_up = ranked[0], (ranked[1][0] if len(ranked) > 1 else -1.0)
            if top_score >= SURE and top_score - runner_up >= MARGIN:
                out[face_id] = (top_person, float(top_score))
    return out


def _ranked(scores: np.ndarray, person_ids: List[int], face_id: int,
            not_this: Set[Tuple[int, int]]) -> List[Tuple[float, int]]:
    """(score, person) best first, leaving out people this face was said not to be."""
    pairs = [(float(s), pid) for s, pid in zip(scores, person_ids) if (face_id, pid) not in not_this]
    return sorted(pairs, reverse=True)


def make_piles(vectors: np.ndarray, threshold: float = PILE) -> np.ndarray:
    """Group faces that look like the same person. Returns a pile number for each face;
    pile 0 is the biggest, and a face like no other gets a pile to itself."""
    vectors = np.asarray(vectors, dtype=np.float32)
    if len(vectors) == 0:
        return np.zeros(0, dtype=np.int64)
    labels = np.full(len(vectors), -1, dtype=np.int64)
    sums = np.zeros((0, vectors.shape[1]), dtype=np.float32)     # each pile's faces added up
    for start in range(0, len(vectors), PILE_BATCH):
        chunk = vectors[start:start + PILE_BATCH]
        chunk_labels = _join_piles(chunk, sums, threshold)
        chunk_labels, new_piles = _start_piles(chunk, chunk_labels, len(sums), threshold)
        sums = np.vstack([sums, np.zeros((new_piles, sums.shape[1]), dtype=np.float32)])
        np.add.at(sums, chunk_labels, chunk)
        labels[start:start + len(chunk)] = chunk_labels
    return _biggest_first(labels)


def _join_piles(chunk: np.ndarray, sums: np.ndarray, threshold: float) -> np.ndarray:
    """For each face, the existing pile whose average face it's most like (if alike
    enough), else -1."""
    chunk_labels = np.full(len(chunk), -1, dtype=np.int64)
    if len(sums):
        centres = sums / np.linalg.norm(sums, axis=1, keepdims=True)
        scores = chunk @ centres.T
        best = scores.argmax(axis=1)
        is_alike = scores[np.arange(len(chunk)), best] >= threshold
        chunk_labels[is_alike] = best[is_alike]
    return chunk_labels


def _start_piles(chunk: np.ndarray, chunk_labels: np.ndarray, next_pile: int,
                 threshold: float) -> Tuple[np.ndarray, int]:
    """New piles for the faces that joined none: each unplaced face starts a pile and
    takes along the other unplaced faces alike it. Returns the labels and how many
    piles were started."""
    rest = np.flatnonzero(chunk_labels < 0)
    first = next_pile
    if len(rest):
        alike = (chunk[rest] @ chunk[rest].T) >= threshold
        for position, row in enumerate(rest):
            if chunk_labels[row] >= 0:
                continue
            together = rest[alike[position] & (chunk_labels[rest] < 0)]
            chunk_labels[together] = next_pile
            next_pile += 1
    return chunk_labels, next_pile - first


def _biggest_first(labels: np.ndarray) -> np.ndarray:
    """Renumber piles so 0 is the biggest, 1 the next, and so on."""
    unique, counts = np.unique(labels, return_counts=True)
    order = unique[np.argsort(-counts, kind="stable")]
    renumber = np.empty(order.max() + 1, dtype=np.int64)
    renumber[order] = np.arange(len(order))
    return renumber[labels]


def photos_with(faces: Iterable[Tuple[str, int]], wanted: Set[int], together: bool) -> Set[str]:
    """Photos showing the wanted people: all of them in the same photo (`together`), or
    any of them. `faces` is (photo path, person id) for each named face."""
    found: Dict[str, Set[int]] = {}
    for path, person in faces:
        if person in wanted:
            found.setdefault(path, set()).add(person)
    if together:
        return {path for path, people in found.items() if people >= wanted}
    return set(found)
