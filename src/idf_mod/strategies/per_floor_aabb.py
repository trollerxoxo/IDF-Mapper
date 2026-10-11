"""Per-floor AABB scale: sx = source.width/template.width, sy = source.depth/template.depth."""

from __future__ import annotations

from idf_mod.models import BuildingLayout, ScalePlan, StoryScale


class PerFloorAabbScaleStrategy:
    """Pair stories by ascending Z index; independent sx, sy per story."""

    def plan(self, source: BuildingLayout, template: BuildingLayout) -> ScalePlan:
        if len(source) == 0 or len(template) == 0:
            raise ValueError("Both layouts need at least one story")

        # ponytail: unequal counts clamp to last source story; auto floor-count
        # matching (insert/drop stories) is future work.
        scales: list[StoryScale] = []
        n_src = len(source.stories)
        for i, tmpl in enumerate(template.stories):
            src = source.stories[min(i, n_src - 1)]
            if tmpl.width <= 0 or tmpl.depth <= 0:
                raise ValueError(
                    f"Template story {tmpl.story_index} has non-positive AABB "
                    f"({tmpl.width} x {tmpl.depth})"
                )
            sx = src.width / tmpl.width
            sy = src.depth / tmpl.depth
            scales.append(
                StoryScale(
                    story_index=tmpl.story_index,
                    sx=sx,
                    sy=sy,
                    source=src,
                    template=tmpl,
                )
            )
        return ScalePlan(scales=tuple(scales))
