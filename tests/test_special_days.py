"""UW academic-calendar RunPeriodControl:SpecialDays."""

from __future__ import annotations

from pathlib import Path

import pytest

from idf_mod.idf_parse import load_idf
from idf_mod.mappers.special_days import SpecialDaysMapper, _UW_HOLIDAYS
from idf_mod.payload_from_source import payload_from_source
from idf_mod.schemas import Holiday
from idf_mod.service import MappingService, _north_axis_from

FIXTURES = Path(__file__).parent / "fixtures"
EV3 = FIXTURES / "ev3.idf"
DOE6A = FIXTURES / "6A.idf"
_KEY = "RUNPERIODCONTROL:SPECIALDAYS"


def _special_by_name(idf):
    objs = idf.idfobjects.get(_KEY.upper()) or idf.idfobjects.get(_KEY) or []
    return {str(o.Name): o for o in objs}


def _uw_by_name(idf):
    return {
        n: o
        for n, o in _special_by_name(idf).items()
        if n.startswith("UW_")
    }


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


def test_special_days_custom_list_full_replace():
    idf = load_idf(DOE6A)
    mapper = SpecialDaysMapper()
    mapper.apply_idf(idf)  # seed UW defaults
    assert len(_uw_by_name(idf)) == 13

    custom = [
        Holiday(name="Custom_A", start="3/1", duration_days=2),
        ("Custom_B", "6/15", 1, "Holiday"),
    ]
    mapper.apply_idf(idf, custom)
    by_name = _special_by_name(idf)
    assert set(by_name) == {"Custom_A", "Custom_B"}
    assert str(by_name["Custom_A"].Start_Date) == "3/1"
    assert int(by_name["Custom_A"].Duration) == 2
    assert str(by_name["Custom_B"].Start_Date) == "6/15"


def test_special_days_empty_list_clears():
    idf = load_idf(DOE6A)
    mapper = SpecialDaysMapper()
    mapper.apply_idf(idf)
    assert len(_uw_by_name(idf)) == 13
    mapper.apply_idf(idf, [])
    assert _special_by_name(idf) == {}


def test_special_days_none_uses_uw_default():
    idf = load_idf(DOE6A)
    SpecialDaysMapper().apply_idf(idf, None)
    assert len(_uw_by_name(idf)) == 13


def test_north_axis_cli_and_payload(tmp_path: Path):
    svc = MappingService()
    cli_out = tmp_path / "cli.idf"
    payload_out = tmp_path / "payload.idf"

    svc.map_footprint(EV3, DOE6A, cli_out, skip_loads=True, skip_hvac=True)
    assert _north_axis_from(load_idf(cli_out)) == pytest.approx(55)

    payload = payload_from_source(EV3, step=1)
    assert payload.geometry.north_axis_deg == pytest.approx(55)
    svc.map_from_payload(payload, template="6A", output_path=payload_out, step=1)
    assert _north_axis_from(load_idf(payload_out)) == pytest.approx(55)
