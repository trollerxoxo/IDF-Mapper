"""Building-wide window-to-wall ratio matching by scaling template windows."""

from __future__ import annotations

import math
from dataclasses import dataclass
from pathlib import Path

from eppy.modeleditor import IDF

from idf_mod.geom import (
    clamp_polygon_to_wall,
    polygon_area,
    scale_about_center,
)
from idf_mod.idf_parse import (
    building_surfaces,
    fenestration_surfaces,
    idf_to_text,
    is_outdoors,
    load_idf,
    set_surface_vertices,
    surface_vertices,
    write_idf,
)


@dataclass(frozen=True)
class WwrStats:
    wall_area: float
    window_area: float

    @property
    def wwr(self) -> float:
        if self.wall_area <= 1e-12:
            return 0.0
        return self.window_area / self.wall_area


class WwrMapper:
    """
    Match one building-wide WWR: scale each exterior window about its center
    by sqrt(target_wwr / current_wwr), then clamp into the parent wall.
    """

    def apply(
        self,
        template_path: str | Path,
        source_path: str | Path,
        output_path: str | Path,
    ) -> Path:
        tmpl = load_idf(template_path)
        src = load_idf(source_path)
        self.apply_idf(tmpl, src)
        out = Path(output_path)
        write_idf(tmpl, out)
        return out

    def apply_text(self, template_text: str, source_text: str) -> str:
        tmpl = load_idf(template_text)
        src = load_idf(source_text)
        self.apply_idf(tmpl, src)
        return idf_to_text(tmpl)

    def apply_idf(
        self,
        template_idf: IDF,
        source_idf: IDF | None = None,
        *,
        target_wwr: float | None = None,
    ) -> None:
        if target_wwr is None:
            if source_idf is None:
                raise ValueError("source_idf required without target_wwr")
            target = compute_wwr(source_idf)
            if target.wall_area <= 1e-9:
                raise ValueError("Source has no exterior wall area for WWR")
            target_wwr = target.wwr
        current = compute_wwr(template_idf)
        if current.wall_area <= 1e-9 or current.window_area <= 1e-9:
            # Nothing to scale
            return
        if current.wwr <= 1e-12:
            return

        factor = math.sqrt(target_wwr / current.wwr)
        # Clamp absurd factors (ponytail: ceiling ~4× linear; upgrade = per-wall WWR)
        factor = min(max(factor, 0.05), 4.0)

        walls = {
            str(o.Name): surface_vertices(o)
            for o in building_surfaces(template_idf)
            if str(o.Surface_Type or "").lower() == "wall" and is_outdoors(o)
        }

        for obj in fenestration_surfaces(template_idf):
            st = str(obj.Surface_Type or "").lower()
            if st and st not in {"window", "glassdoor"}:
                continue
            parent = str(obj.Building_Surface_Name or "")
            wall = walls.get(parent)
            if wall is None:
                continue
            verts = surface_vertices(obj)
            if len(verts) < 3:
                continue
            scaled = scale_about_center(verts, factor)
            clamped = clamp_polygon_to_wall(scaled, wall)
            if clamped != list(verts):
                set_surface_vertices(obj, clamped)


def compute_wwr(source: str | IDF) -> WwrStats:
    """Building-wide exterior window area / exterior wall area."""
    idf = source if isinstance(source, IDF) else load_idf(source)
    wall_area = 0.0
    wall_names: set[str] = set()
    for obj in building_surfaces(idf):
        st = str(obj.Surface_Type or "")
        if st.lower() != "wall":
            continue
        if not is_outdoors(obj):
            continue
        verts = surface_vertices(obj)
        a = polygon_area(verts)
        wall_area += a
        wall_names.add(str(obj.Name))

    window_area = 0.0
    for obj in fenestration_surfaces(idf):
        parent = str(obj.Building_Surface_Name or "")
        if parent not in wall_names:
            continue
        st = str(obj.Surface_Type or "").lower()
        if st and st not in {"window", "glassdoor"}:
            continue
        verts = surface_vertices(obj)
        window_area += polygon_area(verts)

    return WwrStats(wall_area=wall_area, window_area=window_area)
