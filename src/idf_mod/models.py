"""Core geometry and mapping dataclasses."""

from __future__ import annotations

from dataclasses import dataclass, field


@dataclass(frozen=True)
class FloorPolygon:
    """A horizontal polygon (typically a Floor surface) with optional zone tag."""

    name: str
    zone: str
    vertices: tuple[tuple[float, float, float], ...]  # (x, y, z)

    @property
    def median_z(self) -> float:
        zs = [v[2] for v in self.vertices]
        zs_sorted = sorted(zs)
        n = len(zs_sorted)
        if n == 0:
            return 0.0
        mid = n // 2
        if n % 2:
            return zs_sorted[mid]
        return 0.5 * (zs_sorted[mid - 1] + zs_sorted[mid])

    @property
    def xy(self) -> tuple[tuple[float, float], ...]:
        return tuple((v[0], v[1]) for v in self.vertices)

    def shoelace_area(self) -> float:
        pts = self.xy
        if len(pts) < 3:
            return 0.0
        a = 0.0
        for i, (x0, y0) in enumerate(pts):
            x1, y1 = pts[(i + 1) % len(pts)]
            a += x0 * y1 - x1 * y0
        return abs(a) * 0.5


@dataclass
class FloorMetrics:
    """Aggregated footprint metrics for one story band."""

    story_index: int  # 1-based, ascending Z
    z_level: float
    area: float
    xmin: float
    xmax: float
    ymin: float
    ymax: float
    zone_names: frozenset[str] = field(default_factory=frozenset)
    shaft_zone_names: frozenset[str] = field(default_factory=frozenset)

    @property
    def width(self) -> float:
        return self.xmax - self.xmin

    @property
    def depth(self) -> float:
        return self.ymax - self.ymin


@dataclass
class BuildingLayout:
    """Per-story footprint layout extracted from an IDF."""

    stories: list[FloorMetrics]
    source_path: str | None = None

    def __len__(self) -> int:
        return len(self.stories)

    def story(self, index_1based: int) -> FloorMetrics:
        return self.stories[index_1based - 1]


@dataclass(frozen=True)
class StoryScale:
    story_index: int
    sx: float
    sy: float
    source: FloorMetrics
    template: FloorMetrics


@dataclass(frozen=True)
class ScalePlan:
    """Per-story scale factors from a RatioStrategy."""

    scales: tuple[StoryScale, ...]

    def for_story(self, story_index: int) -> StoryScale:
        for s in self.scales:
            if s.story_index == story_index:
                return s
        raise KeyError(f"No scale for story {story_index}")
