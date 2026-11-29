"""Extract EV3-equivalent JSON payloads from a detailed source IDF."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from idf_mod.ashrae import classify_space_type
from idf_mod.extraction import LayoutExtractor
from idf_mod.idf_parse import load_idf, zones
from idf_mod.mappers.hvac import _majority_air_terminal_key
from idf_mod.mappers.loads import (
    _aggregate,
    _f,
    _objs,
    _space_to_zone,
    _zone_areas,
)
from idf_mod.mappers.wall_height import story_heights_from_source
from idf_mod.mappers.wwr import compute_wwr
from idf_mod.mappers.special_days import _UW_HOLIDAYS
from idf_mod.schemas import (
    AshraeZone,
    Constructions,
    Geometry,
    Holiday,
    HvacSpec,
    LoadSchedules,
    LoadsAshrae,
    LoadsCalibrated,
    Step1Payload,
    Step2Payload,
    Step3Payload,
    StoryGeom,
)


def _ashrae_zones(source_idf) -> list[AshraeZone]:
    """Same classification path as LoadMapper._aggregate_ashrae, per zone."""
    zone_objs = {str(z.Name): z for z in zones(source_idf)}
    space_zones = _space_to_zone(source_idf)
    areas = _zone_areas(source_idf, zone_objs)

    space_types: dict[str, str] = {}
    for sp in _objs(source_idf, "SPACE"):
        space_types[str(sp.Name)] = str(_f(sp, "Space_Type") or "").strip()

    zone_spaces: dict[str, list[str]] = {n: [] for n in zone_objs}
    for sp_name, zn in space_zones.items():
        if zn in zone_spaces:
            zone_spaces[zn].append(sp_name)

    # ponytail: preserve zone_objs insertion order so weighted averages match
    # _aggregate_ashrae bit-for-bit (float sum order).
    out: list[AshraeZone] = []
    unmatched: list[str] = []
    for zn in zone_objs:
        key = None
        for sp_name in zone_spaces[zn]:
            st = space_types.get(sp_name) or ""
            if st:
                key = classify_space_type(st)
                if key:
                    break
        if key is None:
            key = classify_space_type(zn)
        if key is None:
            for sp_name in zone_spaces[zn]:
                key = classify_space_type(sp_name)
                if key:
                    break
        if key is None:
            unmatched.append(zn)
            continue
        out.append(AshraeZone(area_m2=areas[zn], space_type=key))
    if unmatched:
        raise ValueError(
            "Unmatched zone(s) for ASHRAE space-type classification: "
            + ", ".join(sorted(unmatched))
        )
    return out


def _north_axis_deg(source_idf) -> float:
    objs = source_idf.idfobjects.get("BUILDING")
    if objs is None:
        objs = source_idf.idfobjects.get("Building")
    objs = list(objs or [])
    if not objs:
        return 0.0
    return float(getattr(objs[0], "North_Axis", 0) or 0)


def _holidays() -> list[Holiday]:
    # Source IDFs typically lack SpecialDays; use the UW calendar the mapper injects.
    return [
        Holiday(name=n, start=s, duration_days=d) for n, s, d in _UW_HOLIDAYS
    ]


def _geometry(source_path: Path, source_idf) -> Geometry:
    layout = LayoutExtractor().extract(source_path)
    heights = story_heights_from_source(source_idf, layout)
    stories = [
        StoryGeom(
            story=s.story_index,
            width=s.width,
            depth=s.depth,
            floor_to_floor=heights[i],
        )
        for i, s in enumerate(layout.stories)
    ]
    return Geometry(
        north_axis_deg=_north_axis_deg(source_idf),
        stories=stories,
        wwr=compute_wwr(source_idf).wwr,
        constructions=Constructions(package="mass_ev3"),
    )


def _hvac(source_idf) -> HvacSpec:
    key = _majority_air_terminal_key(source_idf)
    if key == "AIRTERMINAL:SINGLEDUCT:VAV:NOREHEAT":
        return HvacSpec(
            majority_air_terminal="AirTerminal:SingleDuct:VAV:NoReheat"
        )
    return HvacSpec(majority_air_terminal=key)


def _calibrated(source_idf) -> LoadsCalibrated:
    agg = _aggregate(source_idf)
    return LoadsCalibrated(
        people_per_m2=agg.people_per_m2,
        lights_w_per_m2=agg.lights_w_per_m2,
        equip_w_per_m2=agg.equip_w_per_m2,
        people_frac_radiant=agg.people_frac_radiant,
        lights_frac_radiant=agg.lights_frac_radiant,
        lights_frac_visible=agg.lights_frac_visible,
        lights_return_air=agg.lights_return_air,
        equip_frac_radiant=agg.equip_frac_radiant,
        equip_frac_latent=agg.equip_frac_latent,
        equip_frac_lost=agg.equip_frac_lost,
        has_people=agg.has_people,
        has_lights=agg.has_lights,
        has_equip=agg.has_equip,
    )


def payload_from_source(
    source_path: str | Path, *, step: int = 3
) -> Step1Payload | Step2Payload | Step3Payload:
    """Build step-shaped payload from a detailed source IDF (e.g. EV3)."""
    path = Path(source_path)
    idf = load_idf(path)
    geom = _geometry(path, idf)
    holidays = _holidays()
    if step == 1:
        return Step1Payload(geometry=geom, holidays=holidays)
    hvac = _hvac(idf)
    if step == 2:
        return Step2Payload(
            geometry=geom,
            holidays=holidays,
            loads_ashrae=LoadsAshrae(zones=_ashrae_zones(idf)),
            hvac=hvac,
        )
    if step == 3:
        return Step3Payload(
            geometry=geom,
            holidays=[],
            loads_calibrated=_calibrated(idf),
            hvac=hvac,
            schedules=LoadSchedules(package="ev3_calibrated"),
        )
    raise ValueError(f"step must be 1, 2, or 3; got {step}")


def payload_dict(source_path: str | Path, *, step: int = 3) -> dict[str, Any]:
    return payload_from_source(source_path, step=step).model_dump()
