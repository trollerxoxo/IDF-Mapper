"""Generic Z-band layout extraction — no model-specific zone or floor names."""

from __future__ import annotations

import statistics
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

from eppy.modeleditor import IDF

from idf_mod.idf_parse import building_surfaces, load_idf, surface_vertices
from idf_mod.models import BuildingLayout, FloorMetrics, FloorPolygon

# Default gap (m) relative to median story height for clustering floor Z levels.
_REL_GAP = 0.35


@dataclass
class ExtractConfig:
    """Optional filters — defaults are empty / conservative (nothing excluded)."""

    exclude_zone: Callable[[str], bool] | None = None
    z_gap_m: float | None = None  # absolute gap override for Z clustering
    # Drop / merge candidate story bands whose Floor area is below this fraction
    # of the largest band (filters thin mezzanines, pits, landing scraps).
    # 0 disables. Default 0.15 keeps major plates only.
    min_story_area_fraction: float = 0.15


def _cluster_sorted_z(zs: list[float], gap: float) -> list[float]:
    """1D gap clustering; returns representative (median) Z per cluster, sorted."""
    if not zs:
        return []
    ordered = sorted(zs)
    clusters: list[list[float]] = [[ordered[0]]]
    for z in ordered[1:]:
        if z - clusters[-1][-1] > gap:
            clusters.append([z])
        else:
            clusters[-1].append(z)
    return [statistics.median(c) for c in clusters]


def _nearest_band(z: float, bands: list[float]) -> int:
    """Return 0-based index of nearest band center."""
    best_i, best_d = 0, abs(z - bands[0])
    for i, b in enumerate(bands[1:], start=1):
        d = abs(z - b)
        if d < best_d:
            best_i, best_d = i, d
    return best_i


def _prune_thin_bands(
    bands: list[float],
    floor_polys: list[FloorPolygon],
    min_fraction: float,
) -> list[float]:
    """Keep bands with enough Floor area; thin bands merge into nearest keeper."""
    if min_fraction <= 0 or len(bands) <= 1:
        return bands
    areas = [0.0 for _ in bands]
    for fp in floor_polys:
        areas[_nearest_band(fp.median_z, bands)] += fp.shoelace_area()
    peak = max(areas) if areas else 0.0
    if peak <= 0:
        return bands
    keep = [b for b, a in zip(bands, areas, strict=True) if a >= peak * min_fraction]
    return keep if keep else bands


def _aabb(points: list[tuple[float, float]]) -> tuple[float, float, float, float]:
    xs = [p[0] for p in points]
    ys = [p[1] for p in points]
    return min(xs), max(xs), min(ys), max(ys)


def _zone_xy_footprint(
    zone: str,
    floors: list[FloorPolygon],
    all_verts_by_zone: dict[str, list[tuple[float, float, float]]],
) -> list[tuple[float, float]]:
    """Horizontal footprint: floor polygons if any, else all zone vertex XY."""
    pts: list[tuple[float, float]] = []
    for fp in floors:
        if fp.zone == zone:
            pts.extend(fp.xy)
    if pts:
        return pts
    for v in all_verts_by_zone.get(zone, []):
        pts.append((v[0], v[1]))
    return pts


class LayoutExtractor:
    """Extract per-story AABB + area from any IDF via Z-banded Floor geometry."""

    def __init__(self, config: ExtractConfig | None = None) -> None:
        self.config = config or ExtractConfig()

    def extract(self, idf_path: str | Path) -> BuildingLayout:
        idf = load_idf(idf_path)
        return self.extract_idf(idf, source_path=str(idf_path))

    def extract_text(self, text: str, source_path: str | None = None) -> BuildingLayout:
        return self.extract_idf(load_idf(text), source_path=source_path)

    def extract_idf(self, idf: IDF, source_path: str | None = None) -> BuildingLayout:
        exclude = self.config.exclude_zone

        floor_polys: list[FloorPolygon] = []
        all_verts_by_zone: dict[str, list[tuple[float, float, float]]] = {}
        zone_zmin: dict[str, float] = {}
        zone_zmax: dict[str, float] = {}

        for obj in building_surfaces(idf):
            zname = str(obj.Zone_Name or "")
            if exclude and zname and exclude(zname):
                continue
            verts = surface_vertices(obj)
            if not verts:
                continue
            if zname:
                all_verts_by_zone.setdefault(zname, []).extend(verts)
                zs = [v[2] for v in verts]
                zlo, zhi = min(zs), max(zs)
                zone_zmin[zname] = min(zone_zmin.get(zname, zlo), zlo)
                zone_zmax[zname] = max(zone_zmax.get(zname, zhi), zhi)

            st = str(obj.Surface_Type or "")
            if st.lower() == "floor":
                floor_polys.append(
                    FloorPolygon(
                        name=str(obj.Name),
                        zone=zname,
                        vertices=tuple(verts),
                    )
                )

        if not floor_polys:
            raise ValueError("No Floor surfaces found in IDF")

        median_zs = [fp.median_z for fp in floor_polys]
        if self.config.z_gap_m is not None:
            gap = self.config.z_gap_m
        else:
            # Estimate story height from unique Z spread; fall back to 3 m.
            uniq = sorted(set(round(z, 4) for z in median_zs))
            if len(uniq) >= 2:
                deltas = [uniq[i + 1] - uniq[i] for i in range(len(uniq) - 1)]
                med_height = statistics.median(deltas) if deltas else 3.0
            else:
                med_height = 3.0
            gap = max(0.15, med_height * _REL_GAP)

        bands = _cluster_sorted_z(median_zs, gap)
        if not bands:
            raise ValueError("Could not form story bands from Floor Z values")
        bands = _prune_thin_bands(
            bands, floor_polys, self.config.min_story_area_fraction
        )
        if not bands:
            raise ValueError("No story bands remained after thin-band pruning")

        n_stories = len(bands)
        # Story height approx for shaft detection
        if n_stories >= 2:
            story_h = statistics.median(
                [bands[i + 1] - bands[i] for i in range(n_stories - 1)]
            )
        else:
            story_h = 3.0

        # Assign single-story floor polys to bands
        band_points: list[list[tuple[float, float]]] = [[] for _ in bands]
        band_area: list[float] = [0.0 for _ in bands]
        band_zones: list[set[str]] = [set() for _ in bands]
        band_shafts: list[set[str]] = [set() for _ in bands]

        for fp in floor_polys:
            bi = _nearest_band(fp.median_z, bands)
            band_points[bi].extend(fp.xy)
            band_area[bi] += fp.shoelace_area()
            if fp.zone:
                band_zones[bi].add(fp.zone)

        # Vertical shafts: span clearly > one story, or Floor surfaces in >1 band.
        # (Do not treat a normal zone as a shaft just because its roof sits on the
        # next story's Floor Z — that falsely double-counts occupied plates.)
        floors_by_zone: dict[str, list[FloorPolygon]] = {}
        for fp in floor_polys:
            if fp.zone:
                floors_by_zone.setdefault(fp.zone, []).append(fp)

        for zone, zlo in zone_zmin.items():
            zhi = zone_zmax[zone]
            span = zhi - zlo
            floor_band_idxs = {
                _nearest_band(fp.median_z, bands) for fp in floors_by_zone.get(zone, [])
            }
            is_shaft = len(floor_band_idxs) > 1 or span > story_h * 1.25
            if not is_shaft:
                continue
            # Stories this shaft participates in: every band whose center lies
            # inside the zone Z-extent (inclusive).
            hit = [i for i, b in enumerate(bands) if zlo <= b <= zhi]
            if not hit:
                hit = sorted(floor_band_idxs) or list(range(n_stories))
            xy = _zone_xy_footprint(zone, floor_polys, all_verts_by_zone)
            if not xy:
                continue
            zone_floors = floors_by_zone.get(zone, [])
            if zone_floors:
                shaft_area = zone_floors[0].shoelace_area()
            else:
                xmin, xmax, ymin, ymax = _aabb(xy)
                shaft_area = max(0.0, (xmax - xmin) * (ymax - ymin))

            for i in hit:
                band_points[i].extend(xy)
                band_area[i] += shaft_area
                band_zones[i].add(zone)
                band_shafts[i].add(zone)

        stories: list[FloorMetrics] = []
        for i, b in enumerate(bands):
            pts = band_points[i]
            if not pts:
                # Empty band — keep zero-size metrics so pairing still fails clearly
                xmin = xmax = ymin = ymax = 0.0
            else:
                xmin, xmax, ymin, ymax = _aabb(pts)
            stories.append(
                FloorMetrics(
                    story_index=i + 1,
                    z_level=b,
                    area=band_area[i],
                    xmin=xmin,
                    xmax=xmax,
                    ymin=ymin,
                    ymax=ymax,
                    zone_names=frozenset(band_zones[i]),
                    shaft_zone_names=frozenset(band_shafts[i]),
                )
            )

        return BuildingLayout(stories=stories, source_path=source_path)


def doe_plenum_exclude(zone_name: str) -> bool:
    """Optional CLI helper: exclude zones with 'plenum' in the name (DOE templates).

    Not used by the extractor core — pass as ExtractConfig.exclude_zone when desired.
    """
    return "plenum" in zone_name.lower()
