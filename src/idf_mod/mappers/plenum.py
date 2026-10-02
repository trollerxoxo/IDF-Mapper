"""Remove DOE-style plenum zones and retarget occupied surfaces that referenced them."""

from __future__ import annotations

import statistics
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

from eppy.modeleditor import IDF

from idf_mod.idf_parse import (
    building_surfaces,
    fenestration_surfaces,
    idf_to_text,
    load_idf,
    set_surface_vertices,
    surface_vertices,
    write_idf,
    zones,
)


def default_plenum_zone(name: str) -> bool:
    """True when zone name contains 'plenum' (DOE template convention)."""
    return "plenum" in name.lower()


@dataclass(frozen=True)
class PlenumRemoveResult:
    text: str
    removed_zones: tuple[str, ...]
    removed_surfaces: int
    retargeted_surfaces: int
    roofs_reassigned: int


# Objects safe to delete when they reference a plenum zone by name.
_ALLOWED_DELETE_TYPES = {
    "ZONEINFILTRATION:DESIGNFLOWRATE",
    "ZONEINFILTRATION:EFFECTIVELEAKAGEAREA",
    "ZONEINFILTRATION:FLOWCOEFFICIENT",
    "ZONEMIXING",
    "ZONECROSSMIXING",
    "ZONEREFRESHMENTAIRSTREAM",
}


class PlenumRemover:
    """
    Strip plenum zones + surfaces; retarget occupied OBC refs; keep a roof.

    Reassigned plenum roofs are dropped onto the top occupied ceiling Z so the
    residual plenum height gap is closed before wall-height scaling.

    Detection is a callable (default: name contains 'plenum') — no fixed zone lists.
    """

    def __init__(
        self, is_plenum_zone: Callable[[str], bool] | None = None
    ) -> None:
        self.is_plenum_zone = is_plenum_zone or default_plenum_zone

    def apply(self, idf_path: str | Path, output_path: str | Path | None = None) -> Path:
        idf = load_idf(idf_path)
        self.apply_idf(idf)
        out = Path(output_path) if output_path else Path(idf_path)
        write_idf(idf, out)
        return out

    def apply_text(self, text: str) -> PlenumRemoveResult:
        idf = load_idf(text)
        return self.apply_idf(idf)

    def apply_idf(self, idf: IDF) -> PlenumRemoveResult:
        plenum_zones = {
            str(z.Name)
            for z in zones(idf)
            if z.Name and self.is_plenum_zone(str(z.Name))
        }
        if not plenum_zones:
            return PlenumRemoveResult(idf_to_text(idf), (), 0, 0, 0)

        surfaces = building_surfaces(idf)
        plenum_surface_names: set[str] = set()
        plenum_roofs: list = []
        for obj in surfaces:
            zn = str(obj.Zone_Name or "")
            if zn not in plenum_zones:
                continue
            plenum_surface_names.add(str(obj.Name))
            if str(obj.Surface_Type or "").lower() == "roof":
                plenum_roofs.append(obj)

        top_zone = _top_occupied_zone(surfaces, plenum_zones)

        retargeted = 0
        roofs_reassigned = 0

        # Reassign plenum roofs to top occupied zone, then drop onto its ceiling.
        for obj in plenum_roofs:
            if not top_zone:
                raise ValueError(
                    "Plenum roof found but no occupied zone to reassign it to"
                )
            obj.Zone_Name = top_zone
            roofs_reassigned += 1
            plenum_surface_names.discard(str(obj.Name))

        # Close residual plenum height: roof Z → top occupied ceiling Z so
        # WallHeightMapper scales both with the same factor and they stay coincident.
        ceiling_z = _top_occupied_ceiling_z(surfaces, plenum_zones, top_zone)
        if plenum_roofs and ceiling_z is not None:
            for obj in plenum_roofs:
                verts = surface_vertices(obj)
                if not verts:
                    continue
                set_surface_vertices(
                    obj, [(x, y, ceiling_z) for x, y, _z in verts]
                )

        # Retarget occupied surfaces that pointed at plenum surfaces → Adiabatic.
        for obj in surfaces:
            zn = str(obj.Zone_Name or "")
            if zn in plenum_zones:
                continue
            obc = str(obj.Outside_Boundary_Condition or "")
            if obc.lower() != "surface":
                continue
            obc_obj = str(obj.Outside_Boundary_Condition_Object or "")
            if obc_obj not in plenum_surface_names:
                continue
            obj.Outside_Boundary_Condition = "Adiabatic"
            obj.Outside_Boundary_Condition_Object = ""
            sun = str(obj.Sun_Exposure or "")
            if sun.lower() in {"sunexposed", "nosun"}:
                obj.Sun_Exposure = "NoSun"
            wind = str(obj.Wind_Exposure or "")
            if wind.lower() in {"windexposed", "nowind"}:
                obj.Wind_Exposure = "NoWind"
            retargeted += 1

        # Delete remaining plenum BuildingSurface:Detailed (not reassigned roofs).
        removed_surfaces = 0
        for obj in list(building_surfaces(idf)):
            zn = str(obj.Zone_Name or "")
            if zn in plenum_zones and str(obj.Name) in plenum_surface_names:
                idf.removeidfobject(obj)
                removed_surfaces += 1

        # Any wall still poking above the occupied ceiling is a leftover stub.
        if plenum_roofs and ceiling_z is not None:
            removed_surfaces += _collapse_wall_stubs_above(idf, ceiling_z)

        # Delete plenum Zone objects.
        for obj in list(zones(idf)):
            if str(obj.Name) in plenum_zones:
                idf.removeidfobject(obj)

        # Delete allowed companion objects that reference plenum zones; fail otherwise.
        dangling: list[str] = []
        for key, objs in list(idf.idfobjects.items()):
            if key in {"ZONE", "BUILDINGSURFACE:DETAILED"}:
                continue
            for obj in list(objs):
                fields = [str(f) for f in obj.obj[1:]]  # skip type key
                name = str(getattr(obj, "Name", "") or (fields[0] if fields else ""))
                refs_plenum = any(f in plenum_zones for f in fields)
                if not refs_plenum and name and self.is_plenum_zone(name):
                    refs_plenum = True
                if not refs_plenum:
                    continue
                if key in _ALLOWED_DELETE_TYPES or (name and self.is_plenum_zone(name)):
                    idf.removeidfobject(obj)
                else:
                    dangling.append(f"{key}:{name}")

        if dangling:
            raise ValueError(
                "Cannot remove plenums: unsupported objects still reference them: "
                + ", ".join(sorted(dangling)[:12])
            )

        remaining = [
            str(z.Name)
            for z in zones(idf)
            if z.Name and self.is_plenum_zone(str(z.Name))
        ]
        if remaining:
            raise ValueError(f"Plenum zones still present after cleanup: {remaining}")

        return PlenumRemoveResult(
            text=idf_to_text(idf),
            removed_zones=tuple(sorted(plenum_zones)),
            removed_surfaces=removed_surfaces,
            retargeted_surfaces=retargeted,
            roofs_reassigned=roofs_reassigned,
        )


def _top_occupied_zone(surfaces, plenum_zones: set[str]) -> str | None:
    """Pick occupied zone with the highest floor median Z."""
    best_z = float("-inf")
    best: str | None = None
    for obj in surfaces:
        zn = str(obj.Zone_Name or "")
        if not zn or zn in plenum_zones:
            continue
        if str(obj.Surface_Type or "").lower() != "floor":
            continue
        verts = surface_vertices(obj)
        if not verts:
            continue
        z = sorted(v[2] for v in verts)[len(verts) // 2]
        if z > best_z:
            best_z = z
            best = zn
    return best


def _ceiling_zs(surfaces, plenum_zones: set[str], zone: str | None) -> list[float]:
    zs: list[float] = []
    for obj in surfaces:
        zn = str(obj.Zone_Name or "")
        if not zn or zn in plenum_zones:
            continue
        if zone is not None and zn != zone:
            continue
        if str(obj.Surface_Type or "").lower() != "ceiling":
            continue
        verts = surface_vertices(obj)
        zs.extend(v[2] for v in verts)
    return zs


def _top_occupied_ceiling_z(
    surfaces, plenum_zones: set[str], top_zone: str | None
) -> float | None:
    """Median Z of the top occupied story's Ceiling surfaces (geometric)."""
    zs = _ceiling_zs(surfaces, plenum_zones, top_zone) if top_zone else []
    if zs:
        return statistics.median(zs)

    # Fallback: highest occupied ceiling plane across zones.
    by_zone: dict[str, list[float]] = {}
    for obj in surfaces:
        zn = str(obj.Zone_Name or "")
        if not zn or zn in plenum_zones:
            continue
        if str(obj.Surface_Type or "").lower() != "ceiling":
            continue
        verts = surface_vertices(obj)
        if not verts:
            continue
        by_zone.setdefault(zn, []).extend(v[2] for v in verts)
    if not by_zone:
        return None
    best = max(by_zone.values(), key=statistics.median)
    return statistics.median(best)


def _collapse_wall_stubs_above(idf: IDF, ceiling_z: float, eps: float = 1e-4) -> int:
    """Delete or clamp walls that still poke above the occupied ceiling plane."""
    removed = 0
    stub_names: set[str] = set()
    for obj in list(building_surfaces(idf)):
        if str(obj.Surface_Type or "").lower() != "wall":
            continue
        verts = surface_vertices(obj)
        if not verts:
            continue
        zs = [v[2] for v in verts]
        zmin, zmax = min(zs), max(zs)
        if zmax <= ceiling_z + eps:
            continue
        # Entirely at/above ceiling → leftover plenum stub; delete.
        if zmin >= ceiling_z - eps:
            stub_names.add(str(obj.Name))
            idf.removeidfobject(obj)
            removed += 1
            continue
        # Wall straddles the plane: clamp tops down to the ceiling.
        set_surface_vertices(
            obj, [(x, y, min(z, ceiling_z)) for x, y, z in verts]
        )

    if stub_names:
        for fen in list(fenestration_surfaces(idf)):
            host = str(getattr(fen, "Building_Surface_Name", "") or "")
            if host in stub_names:
                idf.removeidfobject(fen)

    return removed
