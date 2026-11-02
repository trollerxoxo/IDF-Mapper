"""HvacMapper: in-place VAV:Reheat → NoReheat; perimeter HW baseboards only."""

from __future__ import annotations

from pathlib import Path

import pytest

from idf_mod.cli import main
from idf_mod.idf_parse import load_idf
from idf_mod.mappers.hvac import HvacMapper

FIXTURES = Path(__file__).parent / "fixtures"
EV3 = FIXTURES / "ev3.idf"
DOE6A = FIXTURES / "6A.idf"

_SRC = """\
Version, 25.1;
AirTerminal:SingleDuct:VAV:NoReheat,
  Src VAV, Always On Discrete, Out, In, Autosize, Constant, 0.3, Autosize;
"""

_SRC_REHEAT = """\
Version, 25.1;
AirTerminal:SingleDuct:VAV:Reheat,
  Src VAV, Always On Discrete, Damper Out, In, Autosize, Constant, 0.3, 0, ,
  Coil:Heating:Water, Src Coil, Autosize, 0, Out, 0.001, Reverse, 0, 0.75, 40;
"""

_TMPL = """\
Version, 25.1;

Schedule:Constant, Always On Discrete 1, OnOff, 1;

Zone, Core_ZN;
Zone, Perimeter_east_ZN;

AirTerminal:SingleDuct:VAV:Reheat,
  VAV Core, Always On Discrete 1, Core Damper Out, Core AT In,
  Autosize, Constant, 0.3, 0, , Coil:Heating:Water, Core Rht Coil,
  Autosize, 0, Core AT Out, 0.001, Reverse, 0, 0.75, 40;
AirTerminal:SingleDuct:VAV:Reheat,
  VAV Perim, Always On Discrete 1, Perim Damper Out, Perim AT In,
  Autosize, Constant, 0.3, 0, , Coil:Heating:Water, Perim Rht Coil,
  Autosize, 0, Perim AT Out, 0.001, Reverse, 0, 0.75, 40;

ZoneHVAC:AirDistributionUnit,
  ADU Core, Core AT Out, AirTerminal:SingleDuct:VAV:Reheat, VAV Core;
ZoneHVAC:AirDistributionUnit,
  ADU Perim, Perim AT Out, AirTerminal:SingleDuct:VAV:Reheat, VAV Perim;

ZoneHVAC:EquipmentList,
  Core_ZN Equipment List, SequentialLoad,
  ZoneHVAC:AirDistributionUnit, ADU Core, 1, 1, , ;
ZoneHVAC:EquipmentList,
  Perimeter_east_ZN Equipment List, SequentialLoad,
  ZoneHVAC:AirDistributionUnit, ADU Perim, 1, 1, , ;

ZoneHVAC:EquipmentConnections,
  Core_ZN, Core_ZN Equipment List, Core In, , Core Air, Core Ret;
ZoneHVAC:EquipmentConnections,
  Perimeter_east_ZN, Perimeter_east_ZN Equipment List, Perim In, , Perim Air, Perim Ret;

Coil:Heating:Water,
  Core Rht Coil, Always On Discrete 1, Autosize, Autosize,
  Core Rht Win, Core Rht Wout, Core Damper Out, Core AT Out,
  UFactorTimesAreaAndDesignWaterFlowRate, Autosize, 82.2, 12.8, 71.1, 40, 0.5;
Coil:Heating:Water,
  Perim Rht Coil, Always On Discrete 1, Autosize, Autosize,
  Perim Rht Win, Perim Rht Wout, Perim Damper Out, Perim AT Out,
  UFactorTimesAreaAndDesignWaterFlowRate, Autosize, 82.2, 12.8, 71.1, 40, 0.5;
Coil:Heating:Water,
  HW Htg Coil, Always On Discrete 1, Autosize, Autosize,
  AHU HW In, AHU HW Out, AHU Air In, AHU Air Out,
  UFactorTimesAreaAndDesignWaterFlowRate, Autosize, 82.2, 12.8, 71.1, 40, 0.5;

PlantLoop,
  DistrictHeating, Water, , , Node HW SP, 100, 0, Autosize, 0, Autocalculate,
  Node HW Sup In, Node HW Sup Out, HW Supply Branches, HW Supply Connectors,
  Node HW Dem In, Node HW Dem Out, HW Demand Branches, HW Demand Connectors,
  Optimal, , SingleSetpoint;

Branch, HW Demand Inlet Branch, , Pipe:Adiabatic, HW Dem In Pipe, Node HW Dem In, Node HW Dem Spl;
Branch, HW AHU Branch, , Coil:Heating:Water, HW Htg Coil, AHU HW In, AHU HW Out;
Branch, HW Core Rht Branch, , Coil:Heating:Water, Core Rht Coil, Core Rht Win, Core Rht Wout;
Branch, HW Perim Rht Branch, , Coil:Heating:Water, Perim Rht Coil, Perim Rht Win, Perim Rht Wout;
Branch, HW Demand Bypass Branch, , Pipe:Adiabatic, HW Dem Bypass Pipe, Node HW Byp In, Node HW Byp Out;
Branch, HW Demand Outlet Branch, , Pipe:Adiabatic, HW Dem Out Pipe, Node HW Mix, Node HW Dem Out;

BranchList, HW Demand Branches,
  HW Demand Inlet Branch, HW AHU Branch, HW Core Rht Branch, HW Perim Rht Branch,
  HW Demand Bypass Branch, HW Demand Outlet Branch;

Connector:Splitter, HW Demand Splitter, HW Demand Inlet Branch,
  HW AHU Branch, HW Core Rht Branch, HW Perim Rht Branch, HW Demand Bypass Branch;
Connector:Mixer, HW Demand Mixer, HW Demand Outlet Branch,
  HW AHU Branch, HW Core Rht Branch, HW Perim Rht Branch, HW Demand Bypass Branch;
"""


def _names(idf, key: str) -> set[str]:
    return {str(o.Name) for o in (idf.idfobjects.get(key, []) or [])}


def test_synthetic_noreheat_perimeter_baseboard_only():
    out = HvacMapper().apply_text(_TMPL, _SRC)
    idf = load_idf(out)

    assert not list(idf.idfobjects.get("AIRTERMINAL:SINGLEDUCT:VAV:REHEAT") or [])
    terms = list(idf.idfobjects.get("AIRTERMINAL:SINGLEDUCT:VAV:NOREHEAT") or [])
    assert {str(o.Name) for o in terms} == {"VAV Core", "VAV Perim"}
    assert all(str(o.Availability_Schedule_Name) == "Always On Discrete 1" for o in terms)

    adu_types = {
        str(o.Air_Terminal_Name): str(o.Air_Terminal_Object_Type)
        for o in idf.idfobjects.get("ZONEHVAC:AIRDISTRIBUTIONUNIT", [])
    }
    assert adu_types["VAV Core"] == "AirTerminal:SingleDuct:VAV:NoReheat"
    assert adu_types["VAV Perim"] == "AirTerminal:SingleDuct:VAV:NoReheat"

    bbs = list(idf.idfobjects.get("ZONEHVAC:BASEBOARD:CONVECTIVE:WATER") or [])
    assert {str(o.Name) for o in bbs} == {"Perimeter_east_ZN HW Baseboard"}
    assert str(bbs[0].Availability_Schedule_Name) == "Always On Discrete 1"

    coils = _names(idf, "COIL:HEATING:WATER")
    assert "HW Htg Coil" in coils
    assert "Core Rht Coil" not in coils
    assert "Perim Rht Coil" not in coils

    branches = _names(idf, "BRANCH")
    assert "HW AHU Branch" in branches
    assert "HW Core Rht Branch" not in branches
    assert "Perimeter_east_ZN Baseboard Branch" in branches

    bl = next(
        o
        for o in idf.idfobjects.get("BRANCHLIST", [])
        if str(o.Name) == "HW Demand Branches"
    )
    bl_names = [
        str(getattr(bl, f"Branch_{i}_Name"))
        for i in range(1, 12)
        if getattr(bl, f"Branch_{i}_Name", None)
    ]
    assert bl_names[0] == "HW Demand Inlet Branch"
    assert bl_names[-2:] == ["HW Demand Bypass Branch", "HW Demand Outlet Branch"]
    assert "Perimeter_east_ZN Baseboard Branch" in bl_names
    assert "HW AHU Branch" in bl_names
    assert "HW Core Rht Branch" not in bl_names

    sp = next(
        o
        for o in idf.idfobjects.get("CONNECTOR:SPLITTER", [])
        if str(o.Name) == "HW Demand Splitter"
    )
    sp_out = [
        str(getattr(sp, f"Outlet_Branch_{i}_Name"))
        for i in range(1, 12)
        if getattr(sp, f"Outlet_Branch_{i}_Name", None)
    ]
    assert sp_out[-1] == "HW Demand Bypass Branch"
    assert "Perimeter_east_ZN Baseboard Branch" in sp_out
    assert "HW Core Rht Branch" not in sp_out


def test_unsupported_source_majority_raises():
    with pytest.raises(NotImplementedError, match="VAV:NoReheat"):
        HvacMapper().apply_text(_TMPL, _SRC_REHEAT)


def test_ev3_to_6a_morph():
    tmpl = load_idf(DOE6A)
    src = load_idf(EV3)
    HvacMapper().apply_idf(tmpl, src)

    reheat = list(tmpl.idfobjects.get("AIRTERMINAL:SINGLEDUCT:VAV:REHEAT") or [])
    noreheat = list(tmpl.idfobjects.get("AIRTERMINAL:SINGLEDUCT:VAV:NOREHEAT") or [])
    assert reheat == []
    assert len(noreheat) == 20
    assert all(
        str(o.Availability_Schedule_Name) in {"Always On Discrete 1", "Always On Discrete"}
        for o in noreheat
    )

    bbs = list(tmpl.idfobjects.get("ZONEHVAC:BASEBOARD:CONVECTIVE:WATER") or [])
    assert len(bbs) == 16
    assert all("perimeter" in str(o.Name).lower() for o in bbs)
    assert all("core" not in str(o.Name).lower() for o in bbs)

    coils = _names(tmpl, "COIL:HEATING:WATER")
    assert not any("rht coil" in n.lower() for n in coils)
    assert any(n.startswith("HW Htg Coil") for n in coils)

    dual = list(tmpl.idfobjects.get("THERMOSTATSETPOINT:DUALSETPOINT") or [])
    assert dual
    assert all(str(o.Heating_Setpoint_Temperature_Schedule_Name) == "HTGSETP_SCH_NO_OPTIMUM" for o in dual)
    assert all(str(o.Cooling_Setpoint_Temperature_Schedule_Name) == "CLGSETP_SCH_NO_OPTIMUM" for o in dual)

    fcu = list(tmpl.idfobjects.get("ZONEHVAC:FOURPIPEFANCOIL") or [])
    ptac = list(tmpl.idfobjects.get("ZONEHVAC:PACKAGEDTERMINALAIRCONDITIONER") or [])
    assert fcu == [] and ptac == []


def test_cli_map_step2_morphs_hvac(tmp_path: Path):
    out = tmp_path / "mapped.idf"
    assert (
        main(
            [
                "map-step2",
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
    assert not list(idf.idfobjects.get("AIRTERMINAL:SINGLEDUCT:VAV:REHEAT") or [])
    assert list(idf.idfobjects.get("AIRTERMINAL:SINGLEDUCT:VAV:NOREHEAT") or [])
    people = list(idf.idfobjects.get("PEOPLE", []))
    assert any(str(o.Name) == "Mapped People" for o in people)
