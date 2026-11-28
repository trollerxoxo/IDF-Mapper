"""Match per-story floor-to-floor wall heights from the source model."""

from __future__ import annotations

import statistics
from pathlib import Path

from eppy.modeleditor import IDF

from idf_mod.extraction import LayoutExtractor
from idf_mod.geom import story_band_index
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
from idf_mod.models import BuildingLayout


class WallHeightMapper:
    """
    Scale/shift each template story's Z so occupied F2F matches the source story.

    Source heights: consecutive Floor-band deltas for stories 1..n-1; top story
    uses median exterior-wall height near the top band. Stories are restacked
    with no plenum gaps (new floor[i+1] = new floor[i] + target_height[i]).
    """

    def __init__(self, extractor: LayoutExtractor | None = None) -> None:
        self.extractor = extractor or LayoutExtractor()

    def apply(
        self,
        template_path: str | Path,
        source_path: str | Path,
        output_path: str | Path,
        source_layout: BuildingLayout | None = None,
        template_layout: BuildingLayout | None = None,
    ) -> Path:
        tmpl = load_idf(template_path)
        src = load_idf(source_path)
        src_layout = source_layout or self.extractor.extract_idf(
            src, source_path=str(source_path)
        )
        tmpl_layout = template_layout or self.extractor.extract_idf(
            tmpl, source_path=str(template_path)
        )
        self.apply_idf(tmpl, src, src_layout, tmpl_layout)
        out = Path(output_path)
        write_idf(tmpl, out)
        return out

    def apply_text(
        self,
        template_text: str,
        source_text: str,
        source_layout: BuildingLayout,
        template_layout: BuildingLayout,
    ) -> str:
        tmpl = load_idf(template_text)
        src = load_idf(source_text)
        self.apply_idf(tmpl, src, source_layout, template_layout)
        return idf_to_text(tmpl)

    def apply_idf(
        self,
        template_idf: IDF,
        source_idf: IDF | None,
        source_layout: BuildingLayout | None,
        template_layout: BuildingLayout,
        *,
        target_heights: list[float] | None = None,
    ) -> None:
        # ponytail: skip when story counts differ; auto floor-count / height
        # matching across unequal plates is future work.
        if target_heights is not None:
            target_h = list(target_heights)
            n = len(template_layout)
            if len(target_h) != n or n == 0:
                return
        else:
            if source_idf is None or source_layout is None:
                raise ValueError("source_idf/layout required without target_heights")
            if len(source_layout) != len(template_layout):
                return
            n = len(source_layout)
            if n == 0:
                return
            target_h = story_heights_from_source(source_idf, source_layout)

        self.apply_heights(template_idf, template_layout, target_h)

    def apply_heights(
        self,
        template_idf: IDF,
        template_layout: BuildingLayout,
        target_heights: list[float],
    ) -> None:
        n = len(template_layout)
        if n == 0 or len(target_heights) != n:
            return
        target_h = list(target_heights)
        old_bands = [s.z_level for s in template_layout.stories]
        old_h = story_wall_heights(template_idf, old_bands)

        new_floors = [old_bands[0]]
        for i in range(n - 1):
            new_floors.append(new_floors[-1] + target_h[i])

        for obj in building_surfaces(template_idf) + fenestration_surfaces(
            template_idf
        ):
            verts = surface_vertices(obj)
            if not verts:
                continue
            zs = [v[2] for v in verts]
            # Assign by lowest vertex Z → floor band at-or-below (not nearest).
            # Occupied ceilings sit in the former-plenum gap below the next Floor
            # band; nearest-band would stretch them with the story above.
            z_ref = min(zs)
            bi = story_band_index(z_ref, old_bands)
            oh = old_h[bi]
            if oh <= 1e-9:
                continue
            scale = target_h[bi] / oh
            z0_old = old_bands[bi]
            z0_new = new_floors[bi]
            new_verts = [
                (x, y, z0_new + (z - z0_old) * scale) for x, y, z in verts
            ]
            if new_verts != list(verts):
                set_surface_vertices(obj, new_verts)


def story_heights_from_source(
    source: str | IDF, source_layout: BuildingLayout
) -> list[float]:
    """Per-story F2F heights: band deltas, then top exterior-wall median."""
    idf = source if isinstance(source, IDF) else load_idf(source)
    bands = [s.z_level for s in source_layout.stories]
    n = len(bands)
    heights: list[float] = []
    for i in range(n - 1):
        heights.append(bands[i + 1] - bands[i])
    top = story_wall_heights(idf, bands)[-1]
    heights.append(top)
    return heights


def story_wall_heights(source: str | IDF, bands: list[float]) -> list[float]:
    """Median exterior-wall height per story band (fallback: band spacing / 3 m)."""
    idf = source if isinstance(source, IDF) else load_idf(source)
    buckets: list[list[float]] = [[] for _ in bands]
    for obj in building_surfaces(idf):
        st = str(obj.Surface_Type or "")
        if st.lower() != "wall":
            continue
        if not is_outdoors(obj):
            continue
        verts = surface_vertices(obj)
        if len(verts) < 3:
            continue
        zs = [v[2] for v in verts]
        h = max(zs) - min(zs)
        if h <= 1e-6:
            continue
        bi = story_band_index(min(zs), bands)
        buckets[bi].append(h)

    out: list[float] = []
    for i, hs in enumerate(buckets):
        if hs:
            out.append(statistics.median(hs))
        elif i + 1 < len(bands):
            out.append(max(0.5, bands[i + 1] - bands[i]))
        elif i > 0:
            out.append(max(0.5, bands[i] - bands[i - 1]))
        else:
            out.append(3.0)
    return out
