"""In-place HVAC morph: template VAV:Reheat → source-majority VAV:NoReheat.

Keeps DOE air loops, district plants, and DOE HVAC schedules. HW baseboards
go on perimeter zones only (name token). Source FCU/PTAC/etc. are skipped.
"""

from __future__ import annotations

import logging
from collections import Counter
from pathlib import Path

from eppy.modeleditor import IDF

from idf_mod.idf_parse import idf_to_text, load_idf, write_idf

log = logging.getLogger(__name__)

_SRC_TERMINAL = "AIRTERMINAL:SINGLEDUCT:VAV:NOREHEAT"
_TMPL_TERMINAL = "AIRTERMINAL:SINGLEDUCT:VAV:REHEAT"
_NOREHEAT_TYPE = "AirTerminal:SingleDuct:VAV:NoReheat"
_BASEBOARD_TYPE = "ZoneHVAC:Baseboard:Convective:Water"
_ADU_TYPE = "ZoneHVAC:AirDistributionUnit"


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


def _is_perimeter(name: str) -> bool:
    return "perimeter" in name.lower()


def _extensible_names(obj, prefix: str) -> list[str]:
    """Numbered `Prefix_1_Name` fields; skips unnumbered `Prefix_Name`."""
    members: list[str] = []
    for fn in obj.fieldnames:
        if not fn or fn in {"key", "Name"}:
            continue
        s = str(fn)
        if not s.startswith(prefix):
            continue
        rest = s[len(prefix) :]
        if not rest[:1].isdigit():
            continue
        v = getattr(obj, fn, None)
        if v is None or v == "":
            continue
        members.append(str(v))
    return members


def _majority_air_terminal_key(idf: IDF) -> str:
    counts: Counter[str] = Counter()
    for key, objs in idf.idfobjects.items():
        ku = str(key).upper()
        if ku.startswith("AIRTERMINAL:") and objs:
            counts[ku] += len(objs)
    if not counts:
        raise NotImplementedError("Source has no AirTerminal objects to morph from")
    return counts.most_common(1)[0][0]


def _zone_by_eqlist(idf: IDF) -> dict[str, str]:
    return {
        str(c.Zone_Conditioning_Equipment_List_Name): str(c.Zone_Name)
        for c in _objs(idf, "ZONEHVAC:EQUIPMENTCONNECTIONS")
        if _f(c, "Zone_Conditioning_Equipment_List_Name") and _f(c, "Zone_Name")
    }


def _eqlist_by_adu(idf: IDF) -> dict[str, object]:
    out: dict[str, object] = {}
    for eq in _objs(idf, "ZONEHVAC:EQUIPMENTLIST"):
        for i in range(1, 64):
            typ = _f(eq, f"Zone_Equipment_{i}_Object_Type")
            name = _f(eq, f"Zone_Equipment_{i}_Name")
            if not typ:
                break
            if str(typ) == _ADU_TYPE and name:
                out[str(name)] = eq
    return out


def _next_eq_slot(eq) -> int:
    for i in range(1, 64):
        if not _f(eq, f"Zone_Equipment_{i}_Object_Type"):
            return i
    raise ValueError(f"EquipmentList {eq.Name} has no free slot")


def _has_baseboard(eq) -> bool:
    for i in range(1, 64):
        typ = str(_f(eq, f"Zone_Equipment_{i}_Object_Type") or "")
        if not typ:
            return False
        if "baseboard" in typ.lower():
            return True
    return False


def _replace_named(idf: IDF, key: str, name: str, fields: dict) -> object:
    for obj in list(_objs(idf, key)):
        if str(obj.Name) == name:
            idf.removeidfobject(obj)
    obj = idf.newidfobject(key)
    for k, v in fields.items():
        setattr(obj, k, v)
    return obj


def _insert_before_tail(names: list[str], add: list[str], tail: int) -> list[str]:
    if not add:
        return names
    if len(names) >= tail:
        return names[:-tail] + add + names[-tail:]
    return names + add


def _rewrite_lists(
    idf: IDF,
    drop: set[str],
    add: list[str],
    *,
    only_if_drop: bool,
    branch_list_name: str | None = None,
) -> None:
    """Drop reheat branches; insert baseboard branches before bypass/outlet.

    BranchList tail is bypass+outlet (2). Splitter/mixer tail is bypass (1).
    """
    for bl in list(_objs(idf, "BRANCHLIST")):
        if branch_list_name and str(bl.Name) != branch_list_name:
            continue
        names = _extensible_names(bl, "Branch_")
        hit = any(n in drop for n in names)
        if only_if_drop and not hit:
            continue
        if not hit and not add:
            continue
        kept = [n for n in names if n not in drop]
        new = _insert_before_tail(kept, add, 2)
        fields = {"Name": str(bl.Name)}
        for i, n in enumerate(new, start=1):
            fields[f"Branch_{i}_Name"] = n
        _replace_named(idf, "BRANCHLIST", str(bl.Name), fields)

        demand = set(kept)
        for sp in list(_objs(idf, "CONNECTOR:SPLITTER")):
            outlets = _extensible_names(sp, "Outlet_Branch_")
            if not demand.intersection(outlets) and not any(n in drop for n in outlets):
                continue
            kept_o = [n for n in outlets if n not in drop]
            new_o = _insert_before_tail(kept_o, add, 1)
            fields = {
                "Name": str(sp.Name),
                "Inlet_Branch_Name": str(sp.Inlet_Branch_Name),
            }
            for i, n in enumerate(new_o, start=1):
                fields[f"Outlet_Branch_{i}_Name"] = n
            _replace_named(idf, "CONNECTOR:SPLITTER", str(sp.Name), fields)
        for mx in list(_objs(idf, "CONNECTOR:MIXER")):
            inlets = _extensible_names(mx, "Inlet_Branch_")
            if not demand.intersection(inlets) and not any(n in drop for n in inlets):
                continue
            kept_i = [n for n in inlets if n not in drop]
            new_i = _insert_before_tail(kept_i, add, 1)
            fields = {
                "Name": str(mx.Name),
                "Outlet_Branch_Name": str(mx.Outlet_Branch_Name),
            }
            for i, n in enumerate(new_i, start=1):
                fields[f"Inlet_Branch_{i}_Name"] = n
            _replace_named(idf, "CONNECTOR:MIXER", str(mx.Name), fields)


def _heating_demand_list_name(idf: IDF) -> str:
    for pl in _objs(idf, "PLANTLOOP"):
        nm = str(pl.Name or "").lower()
        if "heating" in nm and "service" not in nm:
            name = _f(pl, "Demand_Side_Branch_List_Name")
            if name:
                return str(name)
    for pl in _objs(idf, "PLANTLOOP"):
        if "heat" in str(pl.Name or "").lower():
            name = _f(pl, "Demand_Side_Branch_List_Name")
            if name:
                return str(name)
    raise ValueError("No heating PlantLoop demand BranchList to attach baseboards")


def _attach_baseboards(idf: IDF, drop: set[str], add: list[str]) -> None:
    if drop:
        _rewrite_lists(idf, drop, add, only_if_drop=True)
        return
    if not add:
        return
    _rewrite_lists(
        idf, set(), add, only_if_drop=False, branch_list_name=_heating_demand_list_name(idf)
    )


class HvacMapper:
    """Morph template zone HVAC to source-majority VAV:NoReheat + perimeter HW BB."""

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
        source_idf: IDF | None = None,
        *,
        majority_air_terminal: str | None = None,
    ) -> None:
        if majority_air_terminal is not None:
            majority = majority_air_terminal.upper().replace(" ", "")
        elif source_idf is not None:
            majority = _majority_air_terminal_key(source_idf)
        else:
            raise ValueError("source_idf or majority_air_terminal required")
        if majority != _SRC_TERMINAL:
            raise NotImplementedError(
                "HvacMapper only morphs source-majority VAV:NoReheat onto "
                f"template VAV:Reheat; majority is {majority}"
            )

        reheats = list(_objs(template_idf, _TMPL_TERMINAL))
        adu_by_term = {
            str(a.Air_Terminal_Name): a
            for a in _objs(template_idf, "ZONEHVAC:AIRDISTRIBUTIONUNIT")
            if _f(a, "Air_Terminal_Name")
        }
        eq_by_adu = _eqlist_by_adu(template_idf)
        zone_by_eq = _zone_by_eqlist(template_idf)

        snaps: list[dict] = []
        for term in reheats:
            snaps.append(
                {
                    "name": str(term.Name),
                    "avail": _f(term, "Availability_Schedule_Name") or "",
                    "outlet": term.Air_Outlet_Node_Name,
                    "inlet": term.Air_Inlet_Node_Name,
                    "max_flow": term.Maximum_Air_Flow_Rate,
                    "min_method": _f(term, "Zone_Minimum_Air_Flow_Input_Method")
                    or "Constant",
                    "min_frac": _f(term, "Constant_Minimum_Air_Flow_Fraction") or 0.3,
                    "min_flow": _f(term, "Fixed_Minimum_Air_Flow_Rate") or 0,
                    "min_sched": _f(term, "Minimum_Air_Flow_Fraction_Schedule_Name"),
                    "dsoa": _f(term, "Design_Specification_Outdoor_Air_Object_Name"),
                    "coil": _f(term, "Reheat_Coil_Name"),
                }
            )
            template_idf.removeidfobject(term)

        coil_names: set[str] = set()
        perimeter: list[tuple[str, object, str]] = []  # zone, eqlist, avail

        for s in snaps:
            nr = template_idf.newidfobject(_SRC_TERMINAL)
            nr.Name = s["name"]
            nr.Availability_Schedule_Name = s["avail"]
            nr.Air_Outlet_Node_Name = s["outlet"]
            nr.Air_Inlet_Node_Name = s["inlet"]
            nr.Maximum_Air_Flow_Rate = s["max_flow"]
            nr.Zone_Minimum_Air_Flow_Input_Method = s["min_method"]
            nr.Constant_Minimum_Air_Flow_Fraction = s["min_frac"]
            nr.Fixed_Minimum_Air_Flow_Rate = s["min_flow"]
            if s["min_sched"]:
                nr.Minimum_Air_Flow_Fraction_Schedule_Name = s["min_sched"]
            if s["dsoa"]:
                nr.Design_Specification_Outdoor_Air_Object_Name = s["dsoa"]
            if s["coil"]:
                coil_names.add(str(s["coil"]))

            adu = adu_by_term.get(s["name"])
            if adu is None:
                continue
            adu.Air_Terminal_Object_Type = _NOREHEAT_TYPE
            eq = eq_by_adu.get(str(adu.Name))
            if eq is None:
                continue
            zn = zone_by_eq.get(str(eq.Name), "")
            if _is_perimeter(zn):
                perimeter.append((zn, eq, s["avail"]))

        drop_branches: set[str] = set()
        for br in list(_objs(template_idf, "BRANCH")):
            if _f(br, "Component_1_Name") in coil_names:
                drop_branches.add(str(br.Name))
                template_idf.removeidfobject(br)

        for coil_key in (
            "COIL:HEATING:WATER",
            "COIL:HEATING:ELECTRIC",
            "COIL:HEATING:FUEL",
            "COIL:HEATING:STEAM",
        ):
            for coil in list(_objs(template_idf, coil_key)):
                if str(coil.Name) in coil_names:
                    template_idf.removeidfobject(coil)

        add_branches: list[str] = []
        seen: set[str] = set()
        for zn, eq, avail in perimeter:
            if zn in seen or _has_baseboard(eq):
                continue
            seen.add(zn)
            bb_name = f"{zn} HW Baseboard"
            br_name = f"{zn} Baseboard Branch"
            bb = template_idf.newidfobject("ZONEHVAC:BASEBOARD:CONVECTIVE:WATER")
            bb.Name = bb_name
            bb.Availability_Schedule_Name = avail
            bb.Inlet_Node_Name = f"{zn} BB HW Inlet"
            bb.Outlet_Node_Name = f"{zn} BB HW Outlet"
            bb.Heating_Design_Capacity_Method = "HeatingDesignCapacity"
            bb.Heating_Design_Capacity = "Autosize"
            bb.UFactor_Times_Area_Value = "Autosize"
            bb.Maximum_Water_Flow_Rate = "Autosize"
            bb.Convergence_Tolerance = 0.001
            slot = _next_eq_slot(eq)
            setattr(eq, f"Zone_Equipment_{slot}_Object_Type", _BASEBOARD_TYPE)
            setattr(eq, f"Zone_Equipment_{slot}_Name", bb_name)
            setattr(eq, f"Zone_Equipment_{slot}_Cooling_Sequence", slot)
            setattr(eq, f"Zone_Equipment_{slot}_Heating_or_NoLoad_Sequence", slot)
            br = template_idf.newidfobject("BRANCH")
            br.Name = br_name
            br.Component_1_Object_Type = _BASEBOARD_TYPE
            br.Component_1_Name = bb_name
            br.Component_1_Inlet_Node_Name = f"{zn} BB HW Inlet"
            br.Component_1_Outlet_Node_Name = f"{zn} BB HW Outlet"
            add_branches.append(br_name)

        _attach_baseboards(template_idf, drop_branches, add_branches)

        log.info(
            "hvac morph: noreheat=%d leftover_reheat=%d perimeter_bb=%d",
            len(_objs(template_idf, _SRC_TERMINAL)),
            len(_objs(template_idf, _TMPL_TERMINAL)),
            len(add_branches),
        )
