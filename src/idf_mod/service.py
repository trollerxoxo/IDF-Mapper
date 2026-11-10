"""FastAPI-ready facade for IDF footprint / height / WWR / material / load mapping."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from idf_mod.extraction import ExtractConfig, LayoutExtractor
from idf_mod.idf_parse import load_idf, write_idf
from idf_mod.mappers.footprint import FootprintMapper
from idf_mod.mappers.hvac import HvacMapper
from idf_mod.mappers.loads import LoadMapper
from idf_mod.mappers.material import MaterialMapper
from idf_mod.mappers.plenum import PlenumRemover
from idf_mod.mappers.special_days import SpecialDaysMapper
from idf_mod.mappers.wall_height import WallHeightMapper
from idf_mod.mappers.wwr import WwrMapper
from idf_mod.models import BuildingLayout, ScalePlan
from idf_mod.strategies.per_floor_aabb import PerFloorAabbScaleStrategy


@dataclass
class MappingResult:
    source_layout: BuildingLayout
    template_layout: BuildingLayout
    plan: ScalePlan
    output_path: Path


class MappingService:
    """
    Orchestrates plenum strip → extract → scale → wall height → WWR → materials → loads → HVAC.

    Designed so a FastAPI route can call `map_footprint` without CLI concerns.
    skip_schedules=False selects calibrated IDF densities (step 3); DOE schedules stay.
    """

    def __init__(
        self,
        extractor: LayoutExtractor | None = None,
        strategy: PerFloorAabbScaleStrategy | None = None,
        footprint: FootprintMapper | None = None,
        materials: MaterialMapper | None = None,
        loads: LoadMapper | None = None,
        hvac: HvacMapper | None = None,
        special_days: SpecialDaysMapper | None = None,
        plenum: PlenumRemover | None = None,
        wall_height: WallHeightMapper | None = None,
        wwr: WwrMapper | None = None,
        strip_plenums: bool = True,
    ) -> None:
        self.extractor = extractor or LayoutExtractor()
        self.strategy = strategy or PerFloorAabbScaleStrategy()
        self.footprint = footprint or FootprintMapper(self.extractor)
        self.materials = materials or MaterialMapper()
        self.loads = loads or LoadMapper()
        self.hvac = hvac or HvacMapper()
        self.special_days = special_days or SpecialDaysMapper()
        self.plenum = plenum or PlenumRemover()
        self.wall_height = wall_height or WallHeightMapper(self.extractor)
        self.wwr = wwr or WwrMapper()
        self.strip_plenums = strip_plenums

    @classmethod
    def with_exclude(
        cls, exclude_zone=None, z_gap_m: float | None = None, **kwargs
    ) -> MappingService:
        return cls(
            extractor=LayoutExtractor(
                ExtractConfig(exclude_zone=exclude_zone, z_gap_m=z_gap_m)
            ),
            **kwargs,
        )

    def extract(self, idf_path: str | Path) -> BuildingLayout:
        return self.extractor.extract(idf_path)

    def plan_scales(
        self, source: BuildingLayout, template: BuildingLayout
    ) -> ScalePlan:
        return self.strategy.plan(source, template)

    def map_footprint(
        self,
        source_path: str | Path,
        template_path: str | Path,
        output_path: str | Path,
        *,
        skip_plenum: bool | None = None,
        skip_wall_height: bool = False,
        skip_wwr: bool = False,
        skip_material: bool = False,
        skip_loads: bool = False,
        skip_hvac: bool = True,
        skip_schedules: bool = True,
    ) -> MappingResult:
        source_path = Path(source_path)
        template_path = Path(template_path)
        output_path = Path(output_path)

        # Working template (plenum strip first, before footprint scale).
        tmpl = load_idf(template_path)
        do_plenum = self.strip_plenums if skip_plenum is None else not skip_plenum
        if do_plenum:
            self.plenum.apply_idf(tmpl)

        source_layout = self.extract(source_path)
        # After plenum strip, prefer geometry-only extract (no name exclude needed).
        template_layout = self.extractor.extract_idf(
            tmpl, source_path=str(template_path)
        )
        plan = self.plan_scales(source_layout, template_layout)

        self.footprint.apply_idf(tmpl, plan, template_layout)

        src = load_idf(source_path)
        if not skip_wall_height:
            self.wall_height.apply_idf(tmpl, src, source_layout, template_layout)

        if not skip_wwr:
            self.wwr.apply_idf(tmpl, src)

        if not skip_material:
            self.materials.apply_idf(tmpl, src)

        if not skip_loads:
            # Reload source so load aggregation is not affected by earlier
            # eppy mutations on the shared in-memory source IDF.
            src = load_idf(source_path)
            # ponytail: skip_schedules gates density source only (ashrae vs idf);
            # DOE schedule names stay via LoadMapper._capture_schedules.
            density_source = "idf" if not skip_schedules else "ashrae"
            self.loads.apply_idf(tmpl, src, density_source=density_source)

        if not skip_hvac:
            src = load_idf(source_path)
            self.hvac.apply_idf(tmpl, src)

        self.special_days.apply_idf(tmpl)

        write_idf(tmpl, output_path)
        return MappingResult(
            source_layout=source_layout,
            template_layout=template_layout,
            plan=plan,
            output_path=output_path,
        )
