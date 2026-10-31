"""LoadMapper: area-weighted densities; keep DOE schedules; shafts in average."""

from __future__ import annotations

from pathlib import Path

import pytest

from idf_mod.cli import main
from idf_mod.idf_parse import building_surfaces, load_idf
from idf_mod.mappers.loads import LoadMapper
from idf_mod.service import MappingService

FIXTURES = Path(__file__).parent / "fixtures"
EV3 = FIXTURES / "ev3.idf"
DOE6A = FIXTURES / "6A.idf"

# Occupied A=10 @ people 0.2, lights 10, equip 8
# Occupied B=10 @ people 0.4, lights 20, equip 12
# Shaft S=10 @ lights 5 only (people/equip missing → 0)
# Expected people = (0.2*10 + 0.4*10 + 0*10)/30 = 0.2
# Expected lights = (10*10 + 20*10 + 5*10)/30 = 11.666...
# Expected equip  = (8*10 + 12*10 + 0*10)/30 = 6.666...
_SRC = """\
Version, 25.1;

Zone, A, 0, 0, 0, 0, 1, 1, autoCalculate, , 10, Yes;
Zone, B, 0, 0, 0, 0, 1, 1, autoCalculate, , 10, Yes;
Zone, S, 0, 0, 0, 0, 1, 1, autoCalculate, , 10, Yes;

Schedule:Constant, SrcOcc, Fraction, 1;
Schedule:Constant, SrcAct, Any Number, 120;
Schedule:Constant, SrcLit, Fraction, 1;
Schedule:Constant, SrcEq, Fraction, 1;

People, PA, A, SrcOcc, People/Area, , 0.2, , 0.3, , SrcAct;
People, PB, B, SrcOcc, People/Area, , 0.4, , 0.3, , SrcAct;

Lights, LA, A, SrcLit, Watts/Area, , 10, , 0, 0.4, 0.2;
Lights, LB, B, SrcLit, Watts/Area, , 20, , 0, 0.4, 0.2;
Lights, LS, S, SrcLit, Watts/Area, , 5, , 0, 0.4, 0.2;

ElectricEquipment, EA, A, SrcEq, Watts/Area, , 8, , 0, 0.5, 0;
ElectricEquipment, EB, B, SrcEq, Watts/Area, , 12, , 0, 0.5, 0;
"""

_TMPL = """\
Version, 25.1;

Zone, TZ1, 0, 0, 0, 0, 1, 1, autoCalculate, , 50, Yes;
Zone, TZ2, 0, 0, 0, 0, 1, 1, autoCalculate, , 50, Yes;

BuildingSurface:Detailed,
  TW, Wall, , TZ1, , Outdoors, , SunExposed, WindExposed, , 4,
  0, 0, 0,
  4, 0, 0,
  4, 0, 3,
  0, 0, 3;

Schedule:Constant, Occupancy_Schedule, Fraction, 1;
Schedule:Constant, Activity_Schedule, Any Number, 120;
Schedule:Constant, Lighting_Schedule, Fraction, 1;
Schedule:Constant, Equipment_Schedule, Fraction, 1;

ZoneList,
  OldWholeBuilding,
  TZ1,
  TZ2;

People, OldPeople, OldWholeBuilding, Occupancy_Schedule, People/Area, , 0.05, , 0.3, , Activity_Schedule;
Lights, OldLights, OldWholeBuilding, Lighting_Schedule, Watts/Area, , 1.0, , 0, 0, 0;
ElectricEquipment, OldEquip, OldWholeBuilding, Equipment_Schedule, Watts/Area, , 1.0, , 0, 0.5, 0;
"""


def test_load_mapper_shaft_in_average_keeps_doe_schedules():
    out = LoadMapper().apply_text(_TMPL, _SRC)
    idf = load_idf(out)

    people = list(idf.idfobjects.get("PEOPLE", []))
    lights = list(idf.idfobjects.get("LIGHTS", []))
    equip = list(idf.idfobjects.get("ELECTRICEQUIPMENT", []))
    assert len(people) == 1
    assert len(lights) == 1
    assert len(equip) == 1

    p, lit, eq = people[0], lights[0], equip[0]
    assert str(p.Zone_or_ZoneList_or_Space_or_SpaceList_Name) == "MappedLoads"
    assert str(lit.Zone_or_ZoneList_or_Space_or_SpaceList_Name) == "MappedLoads"
    assert str(eq.Zone_or_ZoneList_or_Space_or_SpaceList_Name) == "MappedLoads"

    assert float(p.People_per_Floor_Area) == pytest.approx(0.2)
    assert float(lit.Watts_per_Floor_Area) == pytest.approx(35.0 / 3.0)
    assert float(eq.Watts_per_Floor_Area) == pytest.approx(20.0 / 3.0)

    # DOE schedules kept — not source Src*
    assert str(p.Number_of_People_Schedule_Name) == "Occupancy_Schedule"
    assert str(p.Activity_Level_Schedule_Name) == "Activity_Schedule"
    assert str(lit.Schedule_Name) == "Lighting_Schedule"
    assert str(eq.Schedule_Name) == "Equipment_Schedule"

    zl = [o for o in idf.idfobjects.get("ZONELIST", []) if str(o.Name) == "MappedLoads"]
    assert len(zl) == 1
    members = {
        str(getattr(zl[0], f"Zone_{i}_Name"))
        for i in (1, 2)
        if getattr(zl[0], f"Zone_{i}_Name", None)
    }
    assert members == {"TZ1", "TZ2"}


def test_cli_map_loads_preserves_geometry(tmp_path: Path):
    geom = tmp_path / "geom.idf"
    loads = tmp_path / "loads.idf"
    out = tmp_path / "out.idf"
    geom.write_text(_TMPL, encoding="utf-8")
    loads.write_text(_SRC, encoding="utf-8")
    assert main(["map-loads", str(geom), str(loads), "-o", str(out)]) == 0
    idf = load_idf(out)
    wall = building_surfaces(idf)[0]
    assert float(wall.Vertex_2_Xcoordinate) == 4.0
    people = list(idf.idfobjects.get("PEOPLE", []))
    assert people
    assert str(people[0].Number_of_People_Schedule_Name) == "Occupancy_Schedule"


def test_ev3_to_6a_loads(tmp_path: Path):
    out = tmp_path / "mapped.idf"
    LoadMapper().apply(DOE6A, EV3, out)
    idf = load_idf(out)

    people = list(idf.idfobjects.get("PEOPLE", []))
    lights = list(idf.idfobjects.get("LIGHTS", []))
    equip = [
        o
        for o in idf.idfobjects.get("ELECTRICEQUIPMENT", [])
        if str(o.Design_Level_Calculation_Method or "").lower() == "watts/area"
    ]
    assert len(people) == 1
    assert len(lights) == 1
    assert len(equip) == 1

    p, lit, eq = people[0], lights[0], equip[0]
    assert str(p.Zone_or_ZoneList_or_Space_or_SpaceList_Name) == "MappedLoads"
    assert str(p.Number_of_People_Schedule_Name) == "Occupancy_Schedule"
    assert str(p.Activity_Level_Schedule_Name) == "Activity_Schedule"
    assert str(lit.Schedule_Name) == "Lighting_Schedule"
    assert str(eq.Schedule_Name) == "Equipment_Schedule"

    # Densities changed from stock 6A whole-building values.
    assert float(p.People_per_Floor_Area) != pytest.approx(1.0 / 6.967728, rel=1e-3)
    assert float(lit.Watts_per_Floor_Area) != pytest.approx(16.1741798, rel=1e-3)
    assert float(eq.Watts_per_Floor_Area) != pytest.approx(8.49903047830835, rel=1e-3)

    # No source zone names on load objects.
    for obj in (*people, *lights, *equip):
        target = str(obj.Zone_or_ZoneList_or_Space_or_SpaceList_Name)
        assert not target.startswith("Floor_")
        assert "Stair_" not in target
        assert target == "MappedLoads"

    # Plenum zones must not be in MappedLoads (EnergyPlus return-plenum issue).
    zl = next(o for o in idf.idfobjects.get("ZONELIST", []) if str(o.Name) == "MappedLoads")
    members = [
        str(getattr(zl, fn))
        for fn in zl.fieldnames
        if fn and str(fn).startswith("Zone_") and getattr(zl, fn, None) not in (None, "")
    ]
    assert members
    assert all("plenum" not in m.lower() for m in members)
    assert float(p.People_per_Floor_Area) > 0
    assert float(lit.Watts_per_Floor_Area) > 0
    assert float(eq.Watts_per_Floor_Area) > 0


# SpaceList-targeted loads (OpenStudio-style); shaft SpaceList has lights only.
_SRC_SPACELIST = """\
Version, 25.1;

Zone, ZOffice, 0, 0, 0, 0, 1, 1, autoCalculate, , 20, Yes;
Zone, ZShaft, 0, 0, 0, 0, 1, 1, autoCalculate, , 10, Yes;

Space, ZOffice Space, ZOffice, , , , OfficeType;
Space, ZShaft Space, ZShaft, , , , ShaftType;

SpaceList, OfficeType, ZOffice Space;
SpaceList, ShaftType, ZShaft Space;

Schedule:Constant, SrcOcc, Fraction, 1;
Schedule:Constant, SrcAct, Any Number, 120;
Schedule:Constant, SrcLit, Fraction, 1;
Schedule:Constant, SrcEq, Fraction, 1;

People, POffice, OfficeType, SrcOcc, People/Area, , 0.3, , 0.3, , SrcAct;
Lights, LOffice, OfficeType, SrcLit, Watts/Area, , 12, , 0, 0.4, 0.2;
Lights, LShaft, ShaftType, SrcLit, Watts/Area, , 3, , 0, 0.4, 0.2;
ElectricEquipment, EOffice, OfficeType, SrcEq, Watts/Area, , 9, , 0, 0.5, 0;
"""


def test_spacelist_targets_include_shafts_in_average():
    # people: office 0.3 on 20 m2, shaft 0 → (0.3*20 + 0*10)/30 = 0.2
    # lights: 12 on 20 + 3 on 10 → (240+30)/30 = 9
    # equip: 9 on 20 + 0 on 10 → 180/30 = 6
    out = LoadMapper().apply_text(_TMPL, _SRC_SPACELIST)
    idf = load_idf(out)
    p = idf.idfobjects["PEOPLE"][0]
    lit = idf.idfobjects["LIGHTS"][0]
    eq = idf.idfobjects["ELECTRICEQUIPMENT"][0]
    assert float(p.People_per_Floor_Area) == pytest.approx(0.2)
    assert float(lit.Watts_per_Floor_Area) == pytest.approx(9.0)
    assert float(eq.Watts_per_Floor_Area) == pytest.approx(6.0)


def test_full_map_load_densities_nonzero(tmp_path: Path):
    """Regression: full map pipeline must not emit zero people/lights/plug densities."""
    out = tmp_path / "mapped.idf"
    MappingService().map_footprint(
        EV3, DOE6A, out, skip_wall_height=True, skip_wwr=True
    )
    idf = load_idf(out)
    people = list(idf.idfobjects.get("PEOPLE", []))
    lights = list(idf.idfobjects.get("LIGHTS", []))
    equip = [
        o
        for o in idf.idfobjects.get("ELECTRICEQUIPMENT", [])
        if str(o.Design_Level_Calculation_Method or "").lower() == "watts/area"
    ]
    assert len(people) == 1 and len(lights) == 1 and len(equip) == 1
    assert float(people[0].People_per_Floor_Area) > 0
    assert float(lights[0].Watts_per_Floor_Area) > 0
    assert float(equip[0].Watts_per_Floor_Area) > 0
    # Same densities as standalone LoadMapper (reload must not change math).
    solo = tmp_path / "solo.idf"
    LoadMapper().apply(DOE6A, EV3, solo)
    s = load_idf(solo)
    assert float(people[0].People_per_Floor_Area) == pytest.approx(
        float(s.idfobjects["PEOPLE"][0].People_per_Floor_Area)
    )
    assert float(lights[0].Watts_per_Floor_Area) == pytest.approx(
        float(s.idfobjects["LIGHTS"][0].Watts_per_Floor_Area)
    )


def test_cli_map_step1_keeps_doe_loads(tmp_path: Path):
    out = tmp_path / "mapped.idf"
    assert (
        main(
            [
                "map-step1",
                str(EV3),
                str(DOE6A),
                "-o",
                str(out),
                "--skip-wall-height",
                "--skip-wwr",
            ]
        )
        == 0
    )
    idf = load_idf(out)
    people = list(idf.idfobjects.get("PEOPLE", []))
    assert people
    assert all(str(o.Name) != "Mapped People" for o in people)
    mapped = [
        o
        for o in idf.idfobjects.get("ZONELIST", [])
        if str(o.Name) == "MappedLoads"
    ]
    assert not mapped


def test_cli_map_step2_raises(tmp_path: Path):
    with pytest.raises(NotImplementedError, match="HvacMapper"):
        main(
            [
                "map-step2",
                str(tmp_path / "src.idf"),
                str(tmp_path / "tmpl.idf"),
                "-o",
                str(tmp_path / "out.idf"),
            ]
        )


def test_cli_map_step3_raises(tmp_path: Path):
    with pytest.raises(NotImplementedError, match="HvacMapper"):
        main(
            [
                "map-step3",
                str(tmp_path / "src.idf"),
                str(tmp_path / "tmpl.idf"),
                "-o",
                str(tmp_path / "out.idf"),
            ]
        )
