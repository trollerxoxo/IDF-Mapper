"""Full material/construction library replace from source onto template."""

from __future__ import annotations

import json
from collections import Counter
from pathlib import Path

from eppy.modeleditor import IDF

from idf_mod.idf_parse import (
    building_surfaces,
    fenestration_surfaces,
    idf_to_text,
    load_idf,
    write_idf,
)

_CATALOGS = Path(__file__).resolve().parent.parent / "catalogs" / "envelopes"

_FLIPPED = "_FLIPPED"


def _is_library_key(key: str) -> bool:
    k = key.upper()
    return (
        k.startswith("MATERIAL")
        or k.startswith("WINDOWMATERIAL")
        or k.startswith("CONSTRUCTION")
    )


def _library_keys(idf: IDF) -> list[str]:
    return [k for k in idf.idfobjects if _is_library_key(k) and idf.idfobjects[k]]


def _regular_construction_names(idf: IDF) -> set[str]:
    return {str(o.Name) for o in idf.idfobjects.get("CONSTRUCTION", [])}


def _strip_flipped(name: str) -> str:
    if name.endswith(_FLIPPED):
        return name[: -len(_FLIPPED)]
    return name


def _majority(counter: Counter[str]) -> str | None:
    if not counter:
        return None
    # Prefer non-_FLIPPED on ties via already-stripped keys; then alphabetical.
    return sorted(counter.items(), key=lambda kv: (-kv[1], kv[0]))[0][0]


def _library_glob(names: set[str], needle: str) -> str | None:
    needle_l = needle.lower()
    hits = sorted(
        n
        for n in names
        if needle_l in n.lower() and not n.endswith(_FLIPPED)
    )
    return hits[0] if hits else None


class MaterialMapper:
    """
    Wipe template Material*/WindowMaterial*/Construction* library, copy from
    source, then retarget surfaces by (Surface_Type, OBC) / fenestration type.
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

    def apply_idf(self, template_idf: IDF, source_idf: IDF) -> None:
        self._wipe_library(template_idf)
        self._copy_library(template_idf, source_idf)
        roles, fen_roles = self._build_role_maps(source_idf)
        regular = _regular_construction_names(template_idf)
        self._assign_surfaces(template_idf, roles, regular)
        self._assign_fenestration(template_idf, fen_roles)
        self._fix_internal_mass(template_idf, regular)

    def apply_package(self, template_idf: IDF, package: str) -> None:
        """Apply a catalog envelope package; ``doe`` is a no-op."""
        if package == "doe":
            return
        catalog = _CATALOGS / package
        lib_path = catalog / "library.idf"
        roles_path = catalog / "roles.json"
        if not lib_path.is_file() or not roles_path.is_file():
            raise FileNotFoundError(
                f"Envelope package {package!r} missing library.idf or roles.json "
                f"under {catalog}"
            )
        lib = load_idf(lib_path)
        data = json.loads(roles_path.read_text(encoding="utf-8"))
        roles = {
            tuple(k.split("|", 1)): v for k, v in data["building"].items()
        }
        fen_roles = dict(data["fenestration"])
        self._wipe_library(template_idf)
        self._copy_library(template_idf, lib)
        regular = _regular_construction_names(template_idf)
        self._assign_surfaces(template_idf, roles, regular)
        self._assign_fenestration(template_idf, fen_roles)
        self._fix_internal_mass(template_idf, regular)

    def _wipe_library(self, idf: IDF) -> None:
        for key in list(idf.idfobjects.keys()):
            if not _is_library_key(key):
                continue
            # Clear in place so eppy keeps the key.
            objs = idf.idfobjects[key]
            while objs:
                idf.removeidfobject(objs[0])

    def _copy_library(self, template_idf: IDF, source_idf: IDF) -> None:
        for key in _library_keys(source_idf):
            for obj in list(source_idf.idfobjects[key]):
                template_idf.copyidfobject(obj)

    def _build_role_maps(
        self, source_idf: IDF
    ) -> tuple[dict[tuple[str, str], str], dict[str, str]]:
        regular = _regular_construction_names(source_idf)
        building: dict[tuple[str, str], Counter[str]] = {}
        for obj in building_surfaces(source_idf):
            name = str(obj.Construction_Name or "")
            base = _strip_flipped(name)
            if base not in regular and name not in regular:
                continue
            winner = base if base in regular else name
            st = str(obj.Surface_Type or "")
            obc = str(obj.Outside_Boundary_Condition or "")
            building.setdefault((st, obc), Counter())[winner] += 1

        fen: dict[str, Counter[str]] = {}
        for obj in fenestration_surfaces(source_idf):
            name = str(obj.Construction_Name or "")
            base = _strip_flipped(name)
            if base not in regular and name not in regular:
                continue
            winner = base if base in regular else name
            st = str(obj.Surface_Type or "") or "Window"
            fen.setdefault(st, Counter())[winner] += 1

        roles: dict[tuple[str, str], str] = {}
        for key, counts in building.items():
            winner = _majority(counts)
            if winner:
                roles[key] = winner
        fen_roles: dict[str, str] = {}
        for key, counts in fen.items():
            winner = _majority(counts)
            if winner:
                fen_roles[key] = winner
        return roles, fen_roles

    def _resolve_building(
        self,
        st: str,
        obc: str,
        roles: dict[tuple[str, str], str],
        regular: set[str],
    ) -> str | None:
        exact = roles.get((st, obc))
        if exact:
            return exact

        st_l = st.lower()
        obc_l = obc.lower()

        if st_l == "floor" and obc_l == "ground":
            hit = roles.get(("Floor", "Outdoors")) or _library_glob(
                regular, "Ground Slab"
            )
            if hit:
                return hit

        if st_l == "wall" and obc_l.startswith("ground"):
            hit = (
                roles.get(("Wall", "Outdoors"))
                or roles.get(("Wall", "Surface"))
                or _library_glob(regular, "Ground Wall")
            )
            if hit:
                return hit

        # Same Surface_Type, other OBCs (covers Adiabatic / Surface vs Outdoors).
        for alt in ("Outdoors", "Surface", "Ground", "Adiabatic"):
            hit = roles.get((st, alt))
            if hit:
                return hit

        # Library names present but unused on source surfaces (modular packages).
        if st_l == "wall":
            return (
                _library_glob(regular, "Interior Partition")
                or _library_glob(regular, "Partition")
                or roles.get(("Wall", "Outdoors"))
                or _library_glob(regular, "Exterior Wall")
            )
        if st_l in ("ceiling", "floor"):
            return (
                _library_glob(regular, "Inter-Floor")
                or _library_glob(regular, "Interior")
                or _library_glob(regular, "Slab")
                or roles.get(("Floor", "Ground"))
                or _library_glob(regular, "Ground Slab")
            )
        if st_l == "roof":
            return _library_glob(regular, "Roof")

        if "defaultConstruction" in regular:
            return "defaultConstruction"
        return None

    def _assign_surfaces(
        self,
        template_idf: IDF,
        roles: dict[tuple[str, str], str],
        regular: set[str],
    ) -> None:
        for obj in building_surfaces(template_idf):
            st = str(obj.Surface_Type or "")
            obc = str(obj.Outside_Boundary_Condition or "")
            name = self._resolve_building(st, obc, roles, regular)
            if not name:
                raise ValueError(
                    f"No source construction for role ({st}, {obc})"
                )
            obj.Construction_Name = name

    def _assign_fenestration(
        self, template_idf: IDF, fen_roles: dict[str, str]
    ) -> None:
        regular = _regular_construction_names(template_idf)
        # Source may define window constructions without fenestration surfaces.
        fallback = (
            fen_roles.get("Window")
            or _library_glob(regular, "Window")
            or _library_glob(regular, "Glazing")
            or _library_glob(regular, "Skylight")
        )
        for obj in fenestration_surfaces(template_idf):
            st = str(obj.Surface_Type or "") or "Window"
            name = fen_roles.get(st) or fallback
            if not name:
                raise ValueError(
                    f"No source construction for fenestration role ({st},)"
                )
            obj.Construction_Name = name

    def _fix_internal_mass(
        self, template_idf: IDF, regular: set[str]
    ) -> None:
        objs = list(template_idf.idfobjects.get("INTERNALMASS", []))
        if not objs:
            return
        if "defaultConstruction" in regular:
            for obj in objs:
                obj.Construction_Name = "defaultConstruction"
            return
        for obj in objs:
            template_idf.removeidfobject(obj)
