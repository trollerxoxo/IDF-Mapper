"""Area-weighted people / lights / plug densities from source onto template."""

from __future__ import annotations

import logging
from dataclasses import dataclass
from pathlib import Path

from eppy.modeleditor import IDF

from idf_mod.ashrae import ASHRAE_90_1_2010_INSTITUTIONAL, classify_space_type
from idf_mod.idf_parse import (
    building_surfaces,
    idf_to_text,
    load_idf,
    surface_vertices,
    write_idf,
    zones,
)
from idf_mod.mappers.schedules import copy_schedule_closure

log = logging.getLogger(__name__)

_ZONE_LIST_NAME = "MappedLoads"

# eppy field shared by People / Lights / ElectricEquipment
_ZONE_FIELD = "Zone_or_ZoneList_or_Space_or_SpaceList_Name"


@dataclass(frozen=True)
class _TemplateSchedules:
    occupancy: str | None = None
    activity: str | None = None
    lighting: str | None = None
    equipment: str | None = None


@dataclass(frozen=True)
class _DensityAgg:
    people_per_m2: float
    lights_w_per_m2: float
    equip_w_per_m2: float
    people_frac_radiant: float
    lights_frac_radiant: float
    lights_frac_visible: float
    lights_return_air: float
    equip_frac_radiant: float
    equip_frac_latent: float
    equip_frac_lost: float
    has_people: bool
    has_lights: bool
    has_equip: bool


def _objs(idf: IDF, key: str) -> list:
    objs = idf.idfobjects.get(key.upper())
    if objs is None:
        objs = idf.idfobjects.get(key)
    return list(objs or [])


def _f(obj, name: str, default=None):
    v = getattr(obj, name, default)
    if v is None or v == "":
        return default
    return v


def _float(obj, name: str, default: float = 0.0) -> float:
    v = _f(obj, name)
    if v is None or v == "":
        return default
    try:
        return float(v)
    except (TypeError, ValueError):
        return default


def _zone_area(zone_obj) -> float:
    a = _float(zone_obj, "Floor_Area", 0.0)
    return a if a > 0 else 0.0


def _floor_areas_from_surfaces(idf: IDF) -> dict[str, float]:
    """Shoelace XY area of Floor surfaces, summed per zone."""
    out: dict[str, float] = {}
    for obj in building_surfaces(idf):
        if str(obj.Surface_Type or "").lower() != "floor":
            continue
        zn = str(obj.Zone_Name or "")
        if not zn:
            continue
        verts = surface_vertices(obj)
        if len(verts) < 3:
            continue
        area = 0.0
        n = len(verts)
        for i in range(n):
            x1, y1, _ = verts[i]
            x2, y2, _ = verts[(i + 1) % n]
            area += x1 * y2 - x2 * y1
        out[zn] = out.get(zn, 0.0) + abs(area) * 0.5
    return out


def _zone_areas(idf: IDF, zone_objs: dict) -> dict[str, float]:
    """Prefer Zone.Floor_Area; fall back to Floor-surface shoelace; else 1.0."""
    from_surf = _floor_areas_from_surfaces(idf)
    areas: dict[str, float] = {}
    for name, z in zone_objs.items():
        a = _zone_area(z)
        if a <= 0:
            a = from_surf.get(name, 0.0)
        areas[name] = a if a > 0 else 1.0
    return areas


def _method(obj) -> str:
    return str(
        _f(obj, "Number_of_People_Calculation_Method")
        or _f(obj, "Design_Level_Calculation_Method")
        or ""
    ).strip()


def _people_density(obj) -> float | None:
    m = _method(obj).lower()
    if m == "people/area":
        return _float(obj, "People_per_Floor_Area", 0.0)
    if m == "area/person":
        ap = _float(obj, "Floor_Area_per_Person", 0.0)
        return (1.0 / ap) if ap > 0 else 0.0
    return None  # People count / absolute — not a density


def _watts_area(obj) -> float | None:
    m = _method(obj).lower()
    if m == "watts/area":
        return _float(obj, "Watts_per_Floor_Area", 0.0)
    return None


def _extensible_members(obj, prefix: str) -> list[str]:
    members: list[str] = []
    for fn in obj.fieldnames:
        if not fn or fn == "key" or fn == "Name":
            continue
        if not str(fn).startswith(prefix):
            continue
        v = getattr(obj, fn, None)
        if v is None or v == "":
            continue
        members.append(str(v))
    return members


def _zone_list_members(idf: IDF) -> dict[str, list[str]]:
    return {
        str(zl.Name): _extensible_members(zl, "Zone_")
        for zl in _objs(idf, "ZONELIST")
    }


def _space_list_members(idf: IDF) -> dict[str, list[str]]:
    return {
        str(sl.Name): _extensible_members(sl, "Space_")
        for sl in _objs(idf, "SPACELIST")
    }


def _space_to_zone(idf: IDF) -> dict[str, str]:
    out: dict[str, str] = {}
    for sp in _objs(idf, "SPACE"):
        name = str(sp.Name)
        zn = str(_f(sp, "Zone_Name") or "").strip()
        if name and zn:
            out[name] = zn
    return out


def _expand_targets(
    target: str,
    zone_lists: dict[str, list[str]],
    space_lists: dict[str, list[str]],
    space_zones: dict[str, str],
    all_zones: set[str],
) -> list[str]:
    """Resolve Zone, ZoneList, Space, or SpaceList name → zone names."""
    if not target:
        return []
    if target in zone_lists:
        return [z for z in zone_lists[target] if z in all_zones]
    if target in all_zones:
        return [target]
    if target in space_lists:
        zones_out: list[str] = []
        for sp in space_lists[target]:
            zn = space_zones.get(sp)
            if zn and zn in all_zones:
                zones_out.append(zn)
            elif sp in all_zones:
                zones_out.append(sp)
        return zones_out
    if target in space_zones:
        zn = space_zones[target]
        return [zn] if zn in all_zones else []
    return []


def _wipe_key(idf: IDF, key: str) -> None:
    objs = idf.idfobjects.get(key.upper(), [])
    if objs is None:
        objs = idf.idfobjects.get(key, [])
    if not objs:
        return
    while objs:
        idf.removeidfobject(objs[0])


def _capture_schedules(template_idf: IDF, agg: _DensityAgg) -> _TemplateSchedules:
    """Steal DOE schedule names from template load objects for types present on source."""
    occ = act = lit = eq = None

    if agg.has_people:
        people = _objs(template_idf, "PEOPLE")
        if not people:
            raise ValueError(
                "Source has People but template has no People object "
                "to take occupancy/activity schedules from"
            )
        p0 = people[0]
        occ = str(_f(p0, "Number_of_People_Schedule_Name") or "").strip() or None
        act = str(_f(p0, "Activity_Level_Schedule_Name") or "").strip() or None
        if not occ or not act:
            raise ValueError(
                "Template People object missing occupancy or activity schedule name"
            )

    if agg.has_lights:
        lights = _objs(template_idf, "LIGHTS")
        if not lights:
            raise ValueError(
                "Source has Lights but template has no Lights object "
                "to take lighting schedule from"
            )
        lit = str(_f(lights[0], "Schedule_Name") or "").strip() or None
        if not lit:
            raise ValueError("Template Lights object missing schedule name")

    if agg.has_equip:
        equip = [
            o
            for o in _objs(template_idf, "ELECTRICEQUIPMENT")
            if _method(o).lower() == "watts/area"
        ]
        if not equip:
            equip = _objs(template_idf, "ELECTRICEQUIPMENT")
        if not equip:
            raise ValueError(
                "Source has ElectricEquipment but template has no "
                "ElectricEquipment object to take equipment schedule from"
            )
        eq = str(_f(equip[0], "Schedule_Name") or "").strip() or None
        if not eq:
            raise ValueError("Template ElectricEquipment object missing schedule name")

    return _TemplateSchedules(
        occupancy=occ, activity=act, lighting=lit, equipment=eq
    )


def _source_schedule_names(source_idf: IDF, agg: _DensityAgg) -> _TemplateSchedules:
    """Schedule names from the first matched People/Lights/ElectricEquipment."""
    occ = act = lit = eq = None

    if agg.has_people:
        for obj in _objs(source_idf, "PEOPLE"):
            if _people_density(obj) is None:
                continue
            occ = str(_f(obj, "Number_of_People_Schedule_Name") or "").strip() or None
            act = str(_f(obj, "Activity_Level_Schedule_Name") or "").strip() or None
            break
        if not occ or not act:
            raise ValueError(
                "Source People object missing occupancy or activity schedule name"
            )

    if agg.has_lights:
        for obj in _objs(source_idf, "LIGHTS"):
            if _watts_area(obj) is None:
                continue
            lit = str(_f(obj, "Schedule_Name") or "").strip() or None
            break
        if not lit:
            raise ValueError("Source Lights object missing schedule name")

    if agg.has_equip:
        for obj in _objs(source_idf, "ELECTRICEQUIPMENT"):
            if _method(obj).lower() == "equipmentlevel":
                continue
            if _watts_area(obj) is None:
                continue
            eq = str(_f(obj, "Schedule_Name") or "").strip() or None
            break
        if not eq:
            raise ValueError("Source ElectricEquipment object missing schedule name")

    return _TemplateSchedules(
        occupancy=occ, activity=act, lighting=lit, equipment=eq
    )


def schedules_from_bindings(bindings: dict[str, str]) -> _TemplateSchedules:
    """Map package bindings.json keys → _TemplateSchedules."""
    return _TemplateSchedules(
        occupancy=bindings.get("occupancy"),
        activity=bindings.get("activity"),
        lighting=bindings.get("lighting"),
        equipment=bindings.get("equipment"),
    )


def _aggregate(source_idf: IDF) -> _DensityAgg:
    zone_objs = {str(z.Name): z for z in zones(source_idf)}
    all_zones = set(zone_objs)
    zone_lists = _zone_list_members(source_idf)
    space_lists = _space_list_members(source_idf)
    space_zones = _space_to_zone(source_idf)
    areas = _zone_areas(source_idf, zone_objs)

    people_d: dict[str, float] = {n: 0.0 for n in all_zones}
    lights_d: dict[str, float] = {n: 0.0 for n in all_zones}
    equip_d: dict[str, float] = {n: 0.0 for n in all_zones}

    has_people = has_lights = has_equip = False
    people_matched = lights_matched = equip_matched = 0
    people_rep = lights_rep = equip_rep = None

    for obj in _objs(source_idf, "PEOPLE"):
        dens = _people_density(obj)
        if dens is None:
            continue
        has_people = True
        if people_rep is None:
            people_rep = obj
        target = str(_f(obj, _ZONE_FIELD) or "")
        for zn in _expand_targets(
            target, zone_lists, space_lists, space_zones, all_zones
        ):
            people_d[zn] = people_d.get(zn, 0.0) + dens
            people_matched += 1

    for obj in _objs(source_idf, "LIGHTS"):
        dens = _watts_area(obj)
        if dens is None:
            continue
        has_lights = True
        if lights_rep is None:
            lights_rep = obj
        target = str(_f(obj, _ZONE_FIELD) or "")
        for zn in _expand_targets(
            target, zone_lists, space_lists, space_zones, all_zones
        ):
            lights_d[zn] = lights_d.get(zn, 0.0) + dens
            lights_matched += 1

    skipped_level = 0
    for obj in _objs(source_idf, "ELECTRICEQUIPMENT"):
        m = _method(obj).lower()
        if m == "equipmentlevel":
            skipped_level += 1
            continue
        dens = _watts_area(obj)
        if dens is None:
            continue
        has_equip = True
        if equip_rep is None:
            equip_rep = obj
        target = str(_f(obj, _ZONE_FIELD) or "")
        for zn in _expand_targets(
            target, zone_lists, space_lists, space_zones, all_zones
        ):
            equip_d[zn] = equip_d.get(zn, 0.0) + dens
            equip_matched += 1

    if skipped_level:
        log.info(
            "skipped %s ElectricEquipment EquipmentLevel object(s) (not densities)",
            skipped_level,
        )

    if not all_zones:
        raise ValueError("Source IDF has no Zone objects for load averaging")

    # Load objects present but no Zone/ZoneList targets resolved → would emit 0.
    unmatched: list[str] = []
    if has_people and people_matched == 0:
        unmatched.append("People")
    if has_lights and lights_matched == 0:
        unmatched.append("Lights")
    if has_equip and equip_matched == 0:
        unmatched.append("ElectricEquipment")
    if unmatched:
        raise ValueError(
            "Source load objects did not match any Zone/ZoneList names for: "
            + ", ".join(unmatched)
        )

    total_area = sum(areas[n] for n in all_zones)
    if total_area <= 0:
        raise ValueError("Source zone floor areas sum to zero")

    def wavg(dens: dict[str, float]) -> float:
        return sum(dens.get(n, 0.0) * areas[n] for n in all_zones) / total_area

    return _DensityAgg(
        people_per_m2=wavg(people_d),
        lights_w_per_m2=wavg(lights_d),
        equip_w_per_m2=wavg(equip_d),
        people_frac_radiant=_float(people_rep, "Fraction_Radiant", 0.3)
        if people_rep is not None
        else 0.3,
        lights_frac_radiant=_float(lights_rep, "Fraction_Radiant", 0.0)
        if lights_rep is not None
        else 0.0,
        lights_frac_visible=_float(lights_rep, "Fraction_Visible", 0.0)
        if lights_rep is not None
        else 0.0,
        lights_return_air=_float(lights_rep, "Return_Air_Fraction", 0.0)
        if lights_rep is not None
        else 0.0,
        equip_frac_radiant=_float(equip_rep, "Fraction_Radiant", 0.0)
        if equip_rep is not None
        else 0.0,
        equip_frac_latent=_float(equip_rep, "Fraction_Latent", 0.0)
        if equip_rep is not None
        else 0.0,
        equip_frac_lost=_float(equip_rep, "Fraction_Lost", 0.0)
        if equip_rep is not None
        else 0.0,
        has_people=has_people,
        has_lights=has_lights,
        has_equip=has_equip,
    )


def _aggregate_ashrae(source_idf: IDF) -> _DensityAgg:
    """Area-weight ASHRAE 90.1 densities from classified source space types."""
    zone_objs = {str(z.Name): z for z in zones(source_idf)}
    if not zone_objs:
        raise ValueError("Source IDF has no Zone objects for load averaging")
    space_zones = _space_to_zone(source_idf)
    areas = _zone_areas(source_idf, zone_objs)

    space_types: dict[str, str] = {}
    for sp in _objs(source_idf, "SPACE"):
        space_types[str(sp.Name)] = str(_f(sp, "Space_Type") or "").strip()

    zone_spaces: dict[str, list[str]] = {n: [] for n in zone_objs}
    for sp_name, zn in space_zones.items():
        if zn in zone_spaces:
            zone_spaces[zn].append(sp_name)

    people_d: dict[str, float] = {}
    lights_d: dict[str, float] = {}
    equip_d: dict[str, float] = {}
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
        spec = ASHRAE_90_1_2010_INSTITUTIONAL[key]
        people_d[zn] = spec.people_per_m2
        lights_d[zn] = spec.lights_w_per_m2
        equip_d[zn] = spec.equip_w_per_m2

    if unmatched:
        raise ValueError(
            "Unmatched zone(s) for ASHRAE space-type classification: "
            + ", ".join(sorted(unmatched))
        )

    total_area = sum(areas[n] for n in zone_objs)
    if total_area <= 0:
        raise ValueError("Source zone floor areas sum to zero")

    def wavg(dens: dict[str, float]) -> float:
        return sum(dens[n] * areas[n] for n in zone_objs) / total_area

    # Always emit people/lights/equip; table zeros are real densities.
    # Fractions: existing fallbacks (no calibrated source objects).
    return _DensityAgg(
        people_per_m2=wavg(people_d),
        lights_w_per_m2=wavg(lights_d),
        equip_w_per_m2=wavg(equip_d),
        people_frac_radiant=0.3,
        lights_frac_radiant=0.0,
        lights_frac_visible=0.0,
        lights_return_air=0.0,
        equip_frac_radiant=0.0,
        equip_frac_latent=0.0,
        equip_frac_lost=0.0,
        has_people=True,
        has_lights=True,
        has_equip=True,
    )


def _is_plenum_zone_name(name: str) -> bool:
    return "plenum" in name.lower()


def _ensure_zone_list(idf: IDF) -> str:
    # Drop existing MappedLoads if present.
    for zl in list(_objs(idf, "ZONELIST")):
        if str(zl.Name) == _ZONE_LIST_NAME:
            idf.removeidfobject(zl)

    # Occupied zones only — Lights/Equipment on return plenums confuse EnergyPlus.
    names = sorted(
        str(z.Name)
        for z in zones(idf)
        if z.Name and not _is_plenum_zone_name(str(z.Name))
    )
    if not names:
        raise ValueError("Template has no Zone objects for MappedLoads ZoneList")

    zl = idf.newidfobject("ZONELIST")
    zl.Name = _ZONE_LIST_NAME
    for i, name in enumerate(names, start=1):
        setattr(zl, f"Zone_{i}_Name", name)
    return _ZONE_LIST_NAME


def _emit(
    idf: IDF,
    zone_list: str,
    schedules: _TemplateSchedules,
    agg: _DensityAgg,
) -> None:
    if agg.has_people:
        p = idf.newidfobject("PEOPLE")
        p.Name = "Mapped People"
        setattr(p, _ZONE_FIELD, zone_list)
        p.Number_of_People_Schedule_Name = schedules.occupancy
        p.Number_of_People_Calculation_Method = "People/Area"
        p.People_per_Floor_Area = agg.people_per_m2
        p.Fraction_Radiant = agg.people_frac_radiant
        p.Activity_Level_Schedule_Name = schedules.activity

    if agg.has_lights:
        lit = idf.newidfobject("LIGHTS")
        lit.Name = "Mapped Lights"
        setattr(lit, _ZONE_FIELD, zone_list)
        lit.Schedule_Name = schedules.lighting
        lit.Design_Level_Calculation_Method = "Watts/Area"
        lit.Watts_per_Floor_Area = agg.lights_w_per_m2
        lit.Return_Air_Fraction = agg.lights_return_air
        lit.Fraction_Radiant = agg.lights_frac_radiant
        lit.Fraction_Visible = agg.lights_frac_visible

    if agg.has_equip:
        eq = idf.newidfobject("ELECTRICEQUIPMENT")
        eq.Name = "Mapped Electric Equipment"
        setattr(eq, _ZONE_FIELD, zone_list)
        eq.Schedule_Name = schedules.equipment
        eq.Design_Level_Calculation_Method = "Watts/Area"
        eq.Watts_per_Floor_Area = agg.equip_w_per_m2
        eq.Fraction_Latent = agg.equip_frac_latent
        eq.Fraction_Radiant = agg.equip_frac_radiant
        eq.Fraction_Lost = agg.equip_frac_lost


def _aggregate_ashrae_zones(
    zones: list[tuple[str, float]],
) -> _DensityAgg:
    """Area-weight ASHRAE densities from (space_type_key, area_m2) pairs.

    Mirrors ``_aggregate_ashrae`` wavg so float results match when zone order
    and areas match the source path.
    """
    if not zones:
        raise ValueError("No ASHRAE zones provided for load averaging")

    people_d: list[float] = []
    lights_d: list[float] = []
    equip_d: list[float] = []
    areas_l: list[float] = []
    for key, area in zones:
        if key not in ASHRAE_90_1_2010_INSTITUTIONAL:
            raise ValueError(f"Unknown ASHRAE space_type {key!r}")
        spec = ASHRAE_90_1_2010_INSTITUTIONAL[key]
        people_d.append(spec.people_per_m2)
        lights_d.append(spec.lights_w_per_m2)
        equip_d.append(spec.equip_w_per_m2)
        areas_l.append(area)

    total_area = sum(areas_l)
    if total_area <= 0:
        raise ValueError("ASHRAE zone floor areas sum to zero")

    def wavg(dens: list[float]) -> float:
        return sum(d * a for d, a in zip(dens, areas_l, strict=True)) / total_area

    return _DensityAgg(
        people_per_m2=wavg(people_d),
        lights_w_per_m2=wavg(lights_d),
        equip_w_per_m2=wavg(equip_d),
        people_frac_radiant=0.3,
        lights_frac_radiant=0.0,
        lights_frac_visible=0.0,
        lights_return_air=0.0,
        equip_frac_radiant=0.0,
        equip_frac_latent=0.0,
        equip_frac_lost=0.0,
        has_people=True,
        has_lights=True,
        has_equip=True,
    )


class LoadMapper:
    """
    Wipe template People/Lights/ElectricEquipment, area-weight source densities
    over every source zone (including circulation shafts at 0 when missing), emit
    whole-building loads on MappedLoads ZoneList.

    density_source=\"ashrae\" keeps DOE schedule names; \"idf\" copies the source
    load-schedule closure and binds Mapped* objects to those names.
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
        source_idf: IDF,
        *,
        density_source: str = "idf",
    ) -> None:
        if density_source == "ashrae":
            agg = _aggregate_ashrae(source_idf)
            self.apply_agg(template_idf, agg)
        elif density_source == "idf":
            agg = _aggregate(source_idf)
            schedules = _source_schedule_names(source_idf, agg)
            roots = [
                n
                for n in (
                    schedules.occupancy,
                    schedules.activity,
                    schedules.lighting,
                    schedules.equipment,
                )
                if n
            ]
            copy_schedule_closure(template_idf, source_idf, roots)
            self.apply_agg(template_idf, agg, schedules=schedules)
        else:
            raise ValueError(f"Unknown density_source {density_source!r}")

    def apply_agg(
        self,
        template_idf: IDF,
        agg: _DensityAgg,
        schedules: _TemplateSchedules | None = None,
    ) -> _DensityAgg:
        if not (agg.has_people or agg.has_lights or agg.has_equip):
            raise ValueError(
                "Source has no People/Lights/ElectricEquipment density objects to map"
            )
        if schedules is None:
            schedules = _capture_schedules(template_idf, agg)

        _wipe_key(template_idf, "PEOPLE")
        _wipe_key(template_idf, "LIGHTS")
        _wipe_key(template_idf, "ELECTRICEQUIPMENT")

        zl = _ensure_zone_list(template_idf)
        _emit(template_idf, zl, schedules, agg)

        log.info(
            "loads mapped: people=%.6f /m2 lights=%.6f W/m2 equip=%.6f W/m2 "
            "schedules=%s/%s/%s/%s",
            agg.people_per_m2,
            agg.lights_w_per_m2,
            agg.equip_w_per_m2,
            schedules.occupancy,
            schedules.activity,
            schedules.lighting,
            schedules.equipment,
        )
        return agg

    def apply_ashrae_zones(
        self, template_idf: IDF, zones: list[tuple[str, float]]
    ) -> _DensityAgg:
        return self.apply_agg(template_idf, _aggregate_ashrae_zones(zones))

    def apply_calibrated(
        self,
        template_idf: IDF,
        *,
        people_per_m2: float,
        lights_w_per_m2: float,
        equip_w_per_m2: float,
        people_frac_radiant: float = 0.3,
        lights_frac_radiant: float = 0.0,
        lights_frac_visible: float = 0.0,
        lights_return_air: float = 0.0,
        equip_frac_radiant: float = 0.0,
        equip_frac_latent: float = 0.0,
        equip_frac_lost: float = 0.0,
        has_people: bool = True,
        has_lights: bool = True,
        has_equip: bool = True,
        schedules: _TemplateSchedules | None = None,
    ) -> _DensityAgg:
        agg = _DensityAgg(
            people_per_m2=people_per_m2,
            lights_w_per_m2=lights_w_per_m2,
            equip_w_per_m2=equip_w_per_m2,
            people_frac_radiant=people_frac_radiant,
            lights_frac_radiant=lights_frac_radiant,
            lights_frac_visible=lights_frac_visible,
            lights_return_air=lights_return_air,
            equip_frac_radiant=equip_frac_radiant,
            equip_frac_latent=equip_frac_latent,
            equip_frac_lost=equip_frac_lost,
            has_people=has_people,
            has_lights=has_lights,
            has_equip=has_equip,
        )
        return self.apply_agg(template_idf, agg, schedules=schedules)
