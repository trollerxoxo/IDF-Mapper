"""Schedule closure copy + calibrated package apply."""

from __future__ import annotations

from pathlib import Path

import pytest

from idf_mod.idf_parse import load_idf
from idf_mod.mappers.loads import LoadMapper, schedules_from_bindings
from idf_mod.mappers.schedules import ScheduleMapper, copy_schedule_closure
from idf_mod.service import MappingService

FIXTURES = Path(__file__).parent / "fixtures"
EV3 = FIXTURES / "ev3.idf"
DOE6A = FIXTURES / "6A.idf"

_MINI_SRC = """\
Version, 25.1;

ScheduleTypeLimits, Fraction, 0, 1, CONTINUOUS;
Schedule:Day:Interval,
  MiniDay, Fraction, No,
  24:00, 0.5;
Schedule:Week:Daily,
  MiniWeek,
  MiniDay, MiniDay, MiniDay, MiniDay, MiniDay, MiniDay, MiniDay,
  MiniDay, MiniDay, MiniDay, MiniDay, MiniDay;
Schedule:Year,
  MiniYear, Fraction,
  MiniWeek, 1, 1, 12, 31;
Schedule:Constant, MiniAct, Any Number, 120;
"""

_MINI_DEST = """\
Version, 25.1;

ScheduleTypeLimits, Any Number;
Zone, TZ1, 0, 0, 0, 0, 1, 1, autoCalculate, , 50, Yes;
Schedule:Constant, Occupancy_Schedule, Fraction, 1;
Schedule:Constant, Activity_Schedule, Any Number, 120;
Schedule:Constant, Lighting_Schedule, Fraction, 1;
Schedule:Constant, Equipment_Schedule, Fraction, 1;
People, OldPeople, TZ1, Occupancy_Schedule, People/Area, , 0.05, , 0.3, , Activity_Schedule;
Lights, OldLights, TZ1, Lighting_Schedule, Watts/Area, , 1.0, , 0, 0, 0;
ElectricEquipment, OldEquip, TZ1, Equipment_Schedule, Watts/Area, , 1.0, , 0, 0.5, 0;
"""


def test_copy_schedule_closure_synthetic():
    src = load_idf(_MINI_SRC)
    dest = load_idf(_MINI_DEST)
    copy_schedule_closure(dest, src, ["MiniYear", "MiniAct"])

    years = {str(o.Name) for o in (dest.idfobjects.get("SCHEDULE:YEAR") or [])}
    weeks = {str(o.Name) for o in (dest.idfobjects.get("SCHEDULE:WEEK:DAILY") or [])}
    days = {str(o.Name) for o in (dest.idfobjects.get("SCHEDULE:DAY:INTERVAL") or [])}
    consts = {str(o.Name) for o in (dest.idfobjects.get("SCHEDULE:CONSTANT") or [])}
    limits = {str(o.Name) for o in (dest.idfobjects.get("SCHEDULETYPELIMITS") or [])}

    assert "MiniYear" in years
    assert "MiniWeek" in weeks
    assert "MiniDay" in days
    assert "MiniAct" in consts
    assert "Fraction" in limits
    # Already on dest — not duplicated
    assert sum(1 for o in dest.idfobjects.get("SCHEDULETYPELIMITS") or [] if str(o.Name) == "Any Number") == 1


def test_apply_package_binds_lights_schedule():
    tmpl = load_idf(DOE6A)
    bindings = ScheduleMapper().apply_package(tmpl, "ev3_calibrated")
    assert bindings["lighting"] == "EV3 Lighting Fraction"
    sched = schedules_from_bindings(bindings)
    LoadMapper().apply_calibrated(
        tmpl,
        people_per_m2=0.2,
        lights_w_per_m2=5.0,
        equip_w_per_m2=4.0,
        schedules=sched,
    )
    lights = list(tmpl.idfobjects.get("LIGHTS") or [])
    assert len(lights) == 1
    assert str(lights[0].Schedule_Name) == "EV3 Lighting Fraction"
    assert str(lights[0].Schedule_Name) != "Lighting_Schedule"


def test_step3_no_uw_special_days_cli(tmp_path: Path):
    out = tmp_path / "out.idf"
    MappingService().map_footprint(
        EV3,
        DOE6A,
        out,
        skip_schedules=False,
        skip_hvac=True,
        skip_wall_height=True,
        skip_wwr=True,
    )
    idf = load_idf(out)
    special = list(
        idf.idfobjects.get("RUNPERIODCONTROL:SPECIALDAYS")
        or idf.idfobjects.get("RunPeriodControl:SpecialDays")
        or []
    )
    assert special == []
    lights = list(idf.idfobjects.get("LIGHTS") or [])
    assert lights
    assert str(lights[0].Schedule_Name) == "EV3 Lighting Fraction"
    # Known day profile from the calibrated year tree
    day_names = {
        str(o.Name) for o in (idf.idfobjects.get("SCHEDULE:DAY:INTERVAL") or [])
    }
    assert any("EV3 Lighting Fraction" in n for n in day_names)
