"""RatioStrategy protocol and ScalePlan producer."""

from __future__ import annotations

from typing import Protocol

from idf_mod.models import BuildingLayout, ScalePlan


class RatioStrategy(Protocol):
    def plan(self, source: BuildingLayout, template: BuildingLayout) -> ScalePlan:
        """Compute per-story scale factors. Must fail clearly if story counts differ."""
        ...
