"""Built-in test pieces, written as STL."""

import struct


def _box(x0, y0, z0, x1, y1, z1):
    p = [(x0, y0, z0), (x1, y0, z0), (x1, y1, z0), (x0, y1, z0), (x0, y0, z1), (x1, y0, z1), (x1, y1, z1), (x0, y1, z1)]
    quads = [(0, 3, 2, 1), (4, 5, 6, 7), (0, 1, 5, 4), (1, 2, 6, 5), (2, 3, 7, 6), (3, 0, 4, 7)]
    return [t for a, b, c, d in quads for t in ((p[a], p[b], p[c]), (p[a], p[c], p[d]))]


def _stl(tris):
    out = [b"\0" * 80, struct.pack("<I", len(tris))]
    for t in tris:
        out.append(struct.pack("<12fH", 0, 0, 0, *(v for pt in t for v in pt), 0))
    return b"".join(out)


def first_layer(size):
    """Five thin squares, one in each corner and one in the middle."""
    s, h, m = 30, 0.24, (size - 30) / 2
    spots = [(0, 0), (size - s, 0), (0, size - s), (size - s, size - s), (m, m)]
    return _stl([t for x, y in spots for t in _box(x, y, 0, x + s, y + s, h)])


def cube():
    return _stl(_box(0, 0, 0, 20, 20, 20))


def step_block():
    """Three steps, 5, 10 and 15 mm high, to measure with calipers."""
    return _stl(_box(0, 0, 0, 60, 20, 5) + _box(20, 0, 5, 60, 20, 10) + _box(40, 0, 10, 60, 20, 15))
