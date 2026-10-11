"""Small 3D polygon helpers for WWR / clamping."""

from __future__ import annotations

import math

DOE_PERIMETER_DEPTH_M = 3.9624


def map_fixed_perimeter_axis(local: float, wt: float, ws: float, p: float) -> float:
    """Map AABB-local template coord (0..wt) to source-local (0..ws); fixed p edge bands.

    Callers must pass ``world - aabb_min`` (not absolute world X/Y). The footprint
    mapper then adds ``aabb_min`` back: ``ox + map(x - ox)``.
    """
    if wt <= 2 * p or ws <= 2 * p:
        return local * ws / wt if wt else local
    if local <= p:
        return local
    if local >= wt - p:
        return ws - (wt - local)
    core_t = wt - 2 * p
    return p + (local - p) * (ws - 2 * p) / core_t


def story_band_index(z: float, bands: list[float]) -> int:
    """0-based story whose floor band is at or below z (last band if above all).

    Prefer this over nearest-band for walls/ceilings after plenum removal: occupied
    ceilings sit in the gap below the next Floor band, so nearest-band wrongly
    assigns them (and wall top vertices) to the story above.
    """
    if not bands:
        raise ValueError("empty bands")
    bi = 0
    for i, b in enumerate(bands):
        if z + 1e-9 >= b:
            bi = i
        else:
            break
    return bi


def polygon_area(verts: list[tuple[float, float, float]]) -> float:
    """Surface area via Newell's method."""
    if len(verts) < 3:
        return 0.0
    nx = ny = nz = 0.0
    n = len(verts)
    for i in range(n):
        x0, y0, z0 = verts[i]
        x1, y1, z1 = verts[(i + 1) % n]
        nx += (y0 - y1) * (z0 + z1)
        ny += (z0 - z1) * (x0 + x1)
        nz += (x0 - x1) * (y0 + y1)
    return 0.5 * math.sqrt(nx * nx + ny * ny + nz * nz)


def _sub(
    a: tuple[float, float, float], b: tuple[float, float, float]
) -> tuple[float, float, float]:
    return (a[0] - b[0], a[1] - b[1], a[2] - b[2])


def _add(
    a: tuple[float, float, float], b: tuple[float, float, float]
) -> tuple[float, float, float]:
    return (a[0] + b[0], a[1] + b[1], a[2] + b[2])


def _scale(a: tuple[float, float, float], s: float) -> tuple[float, float, float]:
    return (a[0] * s, a[1] * s, a[2] * s)


def _dot(a: tuple[float, float, float], b: tuple[float, float, float]) -> float:
    return a[0] * b[0] + a[1] * b[1] + a[2] * b[2]


def _cross(
    a: tuple[float, float, float], b: tuple[float, float, float]
) -> tuple[float, float, float]:
    return (
        a[1] * b[2] - a[2] * b[1],
        a[2] * b[0] - a[0] * b[2],
        a[0] * b[1] - a[1] * b[0],
    )


def _norm(a: tuple[float, float, float]) -> float:
    return math.sqrt(_dot(a, a))


def _unit(a: tuple[float, float, float]) -> tuple[float, float, float]:
    n = _norm(a)
    if n < 1e-12:
        return (0.0, 0.0, 0.0)
    return _scale(a, 1.0 / n)


def wall_frame(
    wall: list[tuple[float, float, float]],
) -> tuple[
    tuple[float, float, float],
    tuple[float, float, float],
    tuple[float, float, float],
]:
    """Orthonormal (origin, u, v) for a wall polygon; u along first edge."""
    origin = wall[0]
    u = _unit(_sub(wall[1], wall[0]))
    # Normal from Newell
    nx = ny = nz = 0.0
    n = len(wall)
    for i in range(n):
        x0, y0, z0 = wall[i]
        x1, y1, z1 = wall[(i + 1) % n]
        nx += (y0 - y1) * (z0 + z1)
        ny += (z0 - z1) * (x0 + x1)
        nz += (x0 - x1) * (y0 + y1)
    normal = _unit((nx, ny, nz))
    v = _unit(_cross(normal, u))
    # If degenerate (collinear), fall back to Z-up then Y-up
    if _norm(v) < 1e-9:
        up = (0.0, 0.0, 1.0) if abs(u[2]) < 0.9 else (0.0, 1.0, 0.0)
        v = _unit(_cross(up, u))
        normal = _unit(_cross(u, v))
        v = _unit(_cross(normal, u))
    return origin, u, v


def to_uv(
    pts: list[tuple[float, float, float]],
    origin: tuple[float, float, float],
    u: tuple[float, float, float],
    v: tuple[float, float, float],
) -> list[tuple[float, float]]:
    return [(_dot(_sub(p, origin), u), _dot(_sub(p, origin), v)) for p in pts]


def from_uv(
    uvs: list[tuple[float, float]],
    origin: tuple[float, float, float],
    u: tuple[float, float, float],
    v: tuple[float, float, float],
) -> list[tuple[float, float, float]]:
    return [_add(origin, _add(_scale(u, a), _scale(v, b))) for a, b in uvs]


def uv_bbox(uvs: list[tuple[float, float]]) -> tuple[float, float, float, float]:
    us = [p[0] for p in uvs]
    vs = [p[1] for p in uvs]
    return min(us), max(us), min(vs), max(vs)


def scale_about_center(
    verts: list[tuple[float, float, float]], factor: float
) -> list[tuple[float, float, float]]:
    cx = sum(v[0] for v in verts) / len(verts)
    cy = sum(v[1] for v in verts) / len(verts)
    cz = sum(v[2] for v in verts) / len(verts)
    return [
        (cx + factor * (x - cx), cy + factor * (y - cy), cz + factor * (z - cz))
        for x, y, z in verts
    ]


def clamp_polygon_to_wall(
    window: list[tuple[float, float, float]],
    wall: list[tuple[float, float, float]],
    inset: float = 0.02,
) -> list[tuple[float, float, float]]:
    """Clamp window polygon UV bbox into parent wall UV bbox (with inset)."""
    origin, u, v = wall_frame(wall)
    wall_uv = to_uv(wall, origin, u, v)
    win_uv = to_uv(window, origin, u, v)
    wumin, wumax, wvmin, wvmax = uv_bbox(wall_uv)
    wumin += inset
    wumax -= inset
    wvmin += inset
    wvmax -= inset
    if wumax <= wumin or wvmax <= wvmin:
        return window
    clamped = [
        (min(max(a, wumin), wumax), min(max(b, wvmin), wvmax)) for a, b in win_uv
    ]
    return from_uv(clamped, origin, u, v)


if __name__ == "__main__":
    p = DOE_PERIMETER_DEPTH_M
    wt, ws = 65.532, 80.0
    assert map_fixed_perimeter_axis(0.0, wt, ws, p) == 0.0
    assert map_fixed_perimeter_axis(p, wt, ws, p) == p
    assert map_fixed_perimeter_axis(wt - p, wt, ws, p) == ws - p
    assert map_fixed_perimeter_axis(wt, wt, ws, p) == ws
    mid = (p + wt - p) / 2
    mapped_mid = map_fixed_perimeter_axis(mid, wt, ws, p)
    assert p < mapped_mid < ws - p
    assert map_fixed_perimeter_axis(2.0, 5.0, 13.0, p) == 2.0 * 13.0 / 5.0
