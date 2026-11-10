"""UW academic-calendar RunPeriodControl:SpecialDays."""

from __future__ import annotations

from pathlib import Path

from idf_mod.idf_parse import load_idf
from idf_mod.mappers.special_days import SpecialDaysMapper, _UW_HOLIDAYS
from idf_mod.service import MappingService

FIXTURES = Path(__file__).parent / "fixtures"
EV3 = FIXTURES / "ev3.idf"
DOE6A = FIXTURES / "6A.idf"
_KEY = "RUNPERIODCONTROL:SPECIALDAYS"


def _uw_by_name(idf):
    objs = idf.idfobjects.get(_KEY.upper()) or idf.idfobjects.get(_KEY) or []
    return {str(o.Name): o for o in objs if str(o.Name).startswith("UW_")}


def test_uw_special_days_map_step1(tmp_path: Path):
    out = tmp_path / "out.idf"
    MappingService().map_footprint(
        EV3, DOE6A, out, skip_loads=True, skip_hvac=True
    )
    by_name = _uw_by_name(load_idf(out))
    assert len(by_name) == len(_UW_HOLIDAYS) == 13
    for name, start, days in _UW_HOLIDAYS:
        o = by_name[name]
        assert str(o.Start_Date) == start
        assert int(o.Duration) == days
        assert o.Special_Day_Type == "Holiday"

    idf = load_idf(DOE6A)
    mapper = SpecialDaysMapper()
    mapper.apply_idf(idf)
    mapper.apply_idf(idf)
    assert len(_uw_by_name(idf)) == 13
