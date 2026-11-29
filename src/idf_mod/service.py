"""FastAPI-ready facade for IDF footprint / height / WWR / material / load mapping."""

from __future__ import annotations

from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any

from idf_mod.extraction import ExtractConfig, LayoutExtractor
from idf_mod.idf_parse import load_idf, write_idf
from idf_mod.mappers.footprint import FootprintMapper
from idf_mod.mappers.hvac import HvacMapper
from idf_mod.mappers.loads import LoadMapper, schedules_from_bindings
from idf_mod.mappers.material import MaterialMapper
from idf_mod.mappers.plenum import PlenumRemover
from idf_mod.mappers.schedules import ScheduleMapper
from idf_mod.mappers.special_days import SpecialDaysMapper
from idf_mod.mappers.wall_height import WallHeightMapper
from idf_mod.mappers.wwr import WwrMapper
from idf_mod.models import BuildingLayout, FloorMetrics, ScalePlan
from idf_mod.schemas import Step1Payload, Step2Payload, Step3Payload
from idf_mod.strategies.per_floor_aabb import PerFloorAabbScaleStrategy

_TEMPLATES = Path(__file__).resolve().parent / "templates"


def _building_objs(idf) -> list:
    objs = idf.idfobjects.get("BUILDING")
    if objs is None:
        objs = idf.idfobjects.get("Building")
    return list(objs or [])


def _north_axis_from(idf) -> float:
    objs = _building_objs(idf)
    if not objs:
        return 0.0
    return float(getattr(objs[0], "North_Axis", 0) or 0)


def _set_north_axis(idf, deg: float) -> None:
    objs = _building_objs(idf)
    if objs:
        objs[0].North_Axis = deg


@dataclass
class MappingResult:
    source_layout: BuildingLayout
    template_layout: BuildingLayout
    plan: ScalePlan
    output_path: Path


@dataclass
class PayloadMappingResult:
    source_layout: BuildingLayout
    template_layout: BuildingLayout
    plan: ScalePlan
    output_path: Path
    loads: dict[str, Any] | None = None


def layout_from_stories(
    stories: list[Any], *, source_path: str | None = None
) -> BuildingLayout:
    """Synthetic BuildingLayout from payload story width/depth/floor_to_floor."""
    metrics: list[FloorMetrics] = []
    z = 0.0
    for s in stories:
        story = int(s.story) if hasattr(s, "story") else int(s["story"])
        width = float(s.width) if hasattr(s, "width") else float(s["width"])
        depth = float(s.depth) if hasattr(s, "depth") else float(s["depth"])
        f2f = (
            float(s.floor_to_floor)
            if hasattr(s, "floor_to_floor")
            else float(s["floor_to_floor"])
        )
        metrics.append(
            FloorMetrics(
                story_index=story,
                z_level=z,
                area=width * depth,
                xmin=0.0,
                xmax=width,
                ymin=0.0,
                ymax=depth,
            )
        )
        z += f2f
    return BuildingLayout(stories=metrics, source_path=source_path)


def resolve_template(template: str | Path) -> Path:
    """Resolve a stem / ``*.idf`` name / absolute path to a template IDF."""
    p = Path(template)
    if p.is_file():
        return p
    name = p.name if p.suffix else f"{p.name}.idf"
    if not name.lower().endswith(".idf"):
        name = f"{name}.idf"
    candidate = _TEMPLATES / name
    if candidate.is_file():
        return candidate
    raise FileNotFoundError(f"Template not found: {template}")


class MappingService:
    """
    Orchestrates plenum strip → extract → scale → wall height → WWR → materials → loads → HVAC.

    Designed so a FastAPI route can call `map_footprint` without CLI concerns.
    skip_schedules=False (step 3) uses calibrated IDF densities + source load schedules
    and skips UW SpecialDays (calendar is inside Schedule:Year).
    """

    def __init__(
        self,
        extractor: LayoutExtractor | None = None,
        strategy: PerFloorAabbScaleStrategy | None = None,
        footprint: FootprintMapper | None = None,
        materials: MaterialMapper | None = None,
        loads: LoadMapper | None = None,
        hvac: HvacMapper | None = None,
        schedules: ScheduleMapper | None = None,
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
        self.schedules = schedules or ScheduleMapper()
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
        # CLI parity: copy source Building North_Axis onto template.
        _set_north_axis(tmpl, _north_axis_from(src))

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
            # ponytail: skip_schedules=False → calibrated densities + source
            # schedule closure; True → ASHRAE densities + DOE schedule names.
            density_source = "idf" if not skip_schedules else "ashrae"
            self.loads.apply_idf(tmpl, src, density_source=density_source)

        if not skip_hvac:
            src = load_idf(source_path)
            self.hvac.apply_idf(tmpl, src)

        # Step 3: EV3 Schedule:Year already encodes the academic calendar.
        if skip_schedules:
            self.special_days.apply_idf(tmpl)
        else:
            self.special_days.apply_idf(tmpl, [])

        write_idf(tmpl, output_path)
        return MappingResult(
            source_layout=source_layout,
            template_layout=template_layout,
            plan=plan,
            output_path=output_path,
        )

    def map_from_payload(
        self,
        payload: Step1Payload | Step2Payload | Step3Payload | dict[str, Any],
        template: str | Path,
        output_path: str | Path,
        *,
        step: int,
        skip_plenum: bool | None = None,
        skip_wall_height: bool = False,
        skip_wwr: bool = False,
        skip_material: bool = False,
    ) -> PayloadMappingResult:
        """Morph DOE template from JSON facts (no source IDF on the request path)."""
        if isinstance(payload, dict):
            if step == 1:
                payload = Step1Payload.model_validate(payload)
            elif step == 2:
                payload = Step2Payload.model_validate(payload)
            elif step == 3:
                payload = Step3Payload.model_validate(payload)
            else:
                raise ValueError(f"step must be 1, 2, or 3; got {step}")

        template_path = resolve_template(template)
        output_path = Path(output_path)

        tmpl = load_idf(template_path)
        do_plenum = self.strip_plenums if skip_plenum is None else not skip_plenum
        if do_plenum:
            self.plenum.apply_idf(tmpl)

        source_layout = layout_from_stories(payload.geometry.stories)
        template_layout = self.extractor.extract_idf(
            tmpl, source_path=str(template_path)
        )
        plan = self.plan_scales(source_layout, template_layout)
        self.footprint.apply_idf(tmpl, plan, template_layout)
        _set_north_axis(tmpl, payload.geometry.north_axis_deg)

        if not skip_wall_height:
            heights = [s.floor_to_floor for s in payload.geometry.stories]
            self.wall_height.apply_heights(tmpl, template_layout, heights)

        if not skip_wwr:
            self.wwr.apply_idf(tmpl, target_wwr=payload.geometry.wwr)

        if not skip_material:
            self.materials.apply_package(
                tmpl, payload.geometry.constructions.package
            )

        loads_info: dict[str, Any] | None = None
        # Mirror CLI: step1 skip loads/hvac; step2 ashrae+hvac; step3 calibrated+hvac
        if step >= 2:
            if step == 2:
                if not isinstance(payload, Step2Payload):
                    raise TypeError("step 2 requires Step2Payload")
                zones = [
                    (z.space_type, z.area_m2) for z in payload.loads_ashrae.zones
                ]
                agg = self.loads.apply_ashrae_zones(tmpl, zones)
            else:
                if not isinstance(payload, Step3Payload):
                    raise TypeError("step 3 requires Step3Payload")
                bindings = self.schedules.apply_package(
                    tmpl, payload.schedules.package
                )
                sched = schedules_from_bindings(bindings)
                agg = self.loads.apply_calibrated(
                    tmpl,
                    schedules=sched,
                    **payload.loads_calibrated.model_dump(),
                )
            loads_info = asdict(agg)
            self.hvac.apply_idf(
                tmpl,
                majority_air_terminal=payload.hvac.majority_air_terminal,
            )

        # Empty holidays (step 3 default) clears SpecialDays; skip when package set.
        if isinstance(payload, Step3Payload) and payload.schedules.package:
            self.special_days.apply_idf(tmpl, [])
        else:
            self.special_days.apply_idf(tmpl, payload.holidays)
        write_idf(tmpl, output_path)
        return PayloadMappingResult(
            source_layout=source_layout,
            template_layout=template_layout,
            plan=plan,
            output_path=output_path,
            loads=loads_info,
        )
