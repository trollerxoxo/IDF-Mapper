"""Per-floor AABB scale: sx = source.width/template.width, sy = source.depth/template.depth."""

from __future__ import annotations

from idf_mod.models import BuildingLayout, ScalePlan, StoryScale


class PerFloorAabbScaleStrategy:
    """Pair stories by ascending Z index; independent sx, sy per story."""

    def plan(self, source: BuildingLayout, template: BuildingLayout) -> ScalePlan:
        if len(source) != len(template):
            raise ValueError(
                f"Story count mismatch: source has {len(source)} stories, "
                f"template has {len(template)}. Pairing requires equal counts."
            )
        if len(source) == 0:
            raise ValueError("Both layouts are empty (no stories)")

        scales: list[StoryScale] = []
        for src, tmpl in zip(source.stories, template.stories, strict=True):
            if tmpl.width <= 0 or tmpl.depth <= 0:
                raise ValueError(
                    f"Template story {tmpl.story_index} has non-positive AABB "
                    f"({tmpl.width} x {tmpl.depth})"
                )
            sx = src.width / tmpl.width
            sy = src.depth / tmpl.depth
            scales.append(
                StoryScale(
                    story_index=src.story_index,
                    sx=sx,
                    sy=sy,
                    source=src,
                    template=tmpl,
                )
            )
        return ScalePlan(scales=tuple(scales))
