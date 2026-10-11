"""Apply per-floor sx, sy to template BuildingSurface:Detailed vertices."""

from __future__ import annotations

import logging
from collections import defaultdict
from pathlib import Path

from eppy.modeleditor import IDF

from idf_mod.extraction import LayoutExtractor
from idf_mod.geom import DOE_PERIMETER_DEPTH_M, map_fixed_perimeter_axis, story_band_index
from idf_mod.idf_parse import (
    building_surfaces,
    fenestration_surfaces,
    idf_to_text,
    load_idf,
    set_surface_vertices,
    surface_vertices,
    write_idf,
)
from idf_mod.models import BuildingLayout, ScalePlan

log = logging.getLogger(__name__)


class FootprintMapper:
    """Scale template surface XY so each story envelope matches the ScalePlan."""

    def __init__(self, extractor: LayoutExtractor | None = None) -> None:
        self.extractor = extractor or LayoutExtractor()

    def apply(
        self,
        template_path: str | Path,
        plan: ScalePlan,
        output_path: str | Path,
        template_layout: BuildingLayout | None = None,
    ) -> Path:
        idf = load_idf(template_path)
        layout = template_layout or self.extractor.extract_idf(
            idf, source_path=str(template_path)
        )
        self.apply_idf(idf, plan, layout)
        out = Path(output_path)
        write_idf(idf, out)
        return out

    def apply_text(
        self, text: str, plan: ScalePlan, template_layout: BuildingLayout
    ) -> str:
        idf = load_idf(text)
        self.apply_idf(idf, plan, template_layout)
        return idf_to_text(idf)

    def apply_idf(
        self, idf: IDF, plan: ScalePlan, template_layout: BuildingLayout
    ) -> None:
        bands = [s.z_level for s in template_layout.stories]
        scale_by_story = {s.story_index: s for s in plan.scales}
        # Origin per story: template AABB min corner (keeps SW fixed while sizing).
        origin = {
            s.story_index: (s.template.xmin, s.template.ymin) for s in plan.scales
        }
        # Debug: which zones received XY scale per story.
        scaled_zones: dict[int, set[str]] = defaultdict(set)
        scaled_counts: dict[int, int] = defaultdict(int)

        for sc in plan.scales:
            s, t = sc.source, sc.template
            log.info(
                "story %s BEFORE scale: source w=%.4f d=%.4f a=%.1f z=%.4f zones=%s | "
                "template w=%.4f d=%.4f a=%.1f z=%.4f zones=%s | Scale2D sx=%.8f sy=%.8f",
                sc.story_index,
                s.width,
                s.depth,
                s.area,
                s.z_level,
                sorted(s.zone_names),
                t.width,
                t.depth,
                t.area,
                t.z_level,
                sorted(t.zone_names),
                sc.sx,
                sc.sy,
            )

        for obj in building_surfaces(idf) + fenestration_surfaces(idf):
            verts = surface_vertices(obj)
            if not verts:
                continue
            # Story from lowest vertex Z → band at-or-below (not nearest / median).
            # After plenum strip, occupied walls/ceilings sit below the next Floor
            # band; nearest-to-median wrongly mapped them to the story above.
            z_ref = min(v[2] for v in verts)
            bi = story_band_index(z_ref, bands)
            story_index = bi + 1
            sc = scale_by_story.get(story_index)
            if sc is None:
                continue
            ox, oy = origin[story_index]
            p = DOE_PERIMETER_DEPTH_M
            tw, td = sc.template.width, sc.template.depth
            sw, sd = sc.source.width, sc.source.depth
            if tw <= 2 * p or td <= 2 * p:
                map_x = lambda lx: lx * sc.sx
                map_y = lambda ly: ly * sc.sy
            elif sw <= 2 * p or sd <= 2 * p:
                raise ValueError(
                    f"story {story_index}: source plate {sw:.4f}x{sd:.4f} m "
                    f"cannot fit DOE perimeter depth {p} m on both sides"
                )
            else:
                map_x = lambda lx: map_fixed_perimeter_axis(lx, tw, sw, p)
                map_y = lambda ly: map_fixed_perimeter_axis(ly, td, sd, p)
            # (x-ox) is template-local 0..tw (AABB min at origin); map then re-add ox.
            new_verts = [
                (ox + map_x(x - ox), oy + map_y(y - oy), z) for x, y, z in verts
            ]
            if new_verts != list(verts):
                set_surface_vertices(obj, new_verts)
                scaled_counts[story_index] += 1
                zn = getattr(obj, "Zone_Name", None)
                if zn:
                    scaled_zones[story_index].add(str(zn))

        for sc in plan.scales:
            log.info(
                "story %s AFTER footprint scale: scaled_surfaces=%s zones=%s",
                sc.story_index,
                scaled_counts.get(sc.story_index, 0),
                sorted(scaled_zones.get(sc.story_index, ())),
            )
