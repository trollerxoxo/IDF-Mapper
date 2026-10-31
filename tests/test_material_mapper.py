"""MaterialMapper: library replace + role-based construction assignment."""

from __future__ import annotations

from pathlib import Path

from idf_mod.cli import main
from idf_mod.idf_parse import building_surfaces, fenestration_surfaces, load_idf
from idf_mod.mappers.material import MaterialMapper
from idf_mod.service import MappingService

FIXTURES = Path(__file__).parent / "fixtures"
EV3 = FIXTURES / "ev3.idf"
DOE6A = FIXTURES / "6A.idf"

# Minimal Material + Construction so eppy accepts the objects.
_SRC = """\
Version, 25.1;

Material,
  SrcMat, Rough, 0.1, 0.5, 800, 1000, 0.9, 0.7, 0.7;

Construction,
  SrcExtWall, SrcMat;

Zone, Z1, 0, 0, 0, 0, 1, 1, autoCalculate, , , Yes;

BuildingSurface:Detailed,
  W1, Wall, SrcExtWall, Z1, , Outdoors, , SunExposed, WindExposed, , 4,
  0, 0, 0,
  5, 0, 0,
  5, 0, 3,
  0, 0, 3;
"""

_TMPL = """\
Version, 25.1;

Material,
  TmplMat, Rough, 0.2, 0.4, 700, 900, 0.9, 0.7, 0.7;

Construction,
  Typical Insulated Exterior Mass Wall, TmplMat;

Zone, TZ, 0, 0, 0, 0, 1, 1, autoCalculate, , , Yes;

BuildingSurface:Detailed,
  TW, Wall, Typical Insulated Exterior Mass Wall, TZ, , Outdoors, , SunExposed, WindExposed, , 4,
  0, 0, 0,
  4, 0, 0,
  4, 0, 3,
  0, 0, 3;
"""


def test_material_mapper_synthetic_library_replace():
    out = MaterialMapper().apply_text(_TMPL, _SRC)
    idf = load_idf(out)
    names = {str(o.Name) for o in idf.idfobjects.get("CONSTRUCTION", [])}
    assert "SrcExtWall" in names
    assert "Typical Insulated Exterior Mass Wall" not in names
    mats = {str(o.Name) for o in idf.idfobjects.get("MATERIAL", [])}
    assert "SrcMat" in mats
    assert "TmplMat" not in mats
    walls = [
        o
        for o in building_surfaces(idf)
        if str(o.Surface_Type or "").lower() == "wall"
    ]
    assert walls
    assert all(str(o.Construction_Name) == "SrcExtWall" for o in walls)


def test_ev3_to_6a_materials(tmp_path: Path):
    out = tmp_path / "mapped.idf"
    MappingService().map_footprint(
        EV3, DOE6A, out, skip_wall_height=True, skip_wwr=True, skip_loads=True
    )
    idf = load_idf(out)
    constructions = {str(o.Name) for o in idf.idfobjects.get("CONSTRUCTION", [])}
    assert "Typical Insulated Exterior Mass Wall R-2.44" not in constructions
    assert any("Exterior Wall (Mass)" in n and not n.endswith("_FLIPPED") for n in constructions)

    outdoor_walls = [
        o
        for o in building_surfaces(idf)
        if str(o.Surface_Type or "").lower() == "wall"
        and str(o.Outside_Boundary_Condition or "").lower() == "outdoors"
    ]
    assert outdoor_walls
    for o in outdoor_walls:
        assert str(o.Construction_Name) == (
            "90.1-2019 Nonresidential CZ 5 Exterior Wall (Mass)"
        )

    windows = [
        o
        for o in fenestration_surfaces(idf)
        if str(o.Surface_Type or "").lower() == "window"
    ]
    assert windows
    for o in windows:
        assert str(o.Construction_Name) == (
            "90.1-2019 Nonresidential CZ 5 Glazing (Operable)"
        )

    # InteriorFurnishings wiped with library; InternalMass retargeted.
    im = list(idf.idfobjects.get("INTERNALMASS", []))
    assert im
    assert all(str(o.Construction_Name) == "defaultConstruction" for o in im)


def test_cli_map_materials(tmp_path: Path):
    geom = tmp_path / "geom.idf"
    mats = tmp_path / "mats.idf"
    out = tmp_path / "out.idf"
    geom.write_text(_TMPL, encoding="utf-8")
    mats.write_text(_SRC, encoding="utf-8")
    assert main(["map-materials", str(geom), str(mats), "-o", str(out)]) == 0
    idf = load_idf(out)
    assert "SrcExtWall" in {str(o.Name) for o in idf.idfobjects.get("CONSTRUCTION", [])}
    wall = building_surfaces(idf)[0]
    assert str(wall.Construction_Name) == "SrcExtWall"
    # Geometry host verts unchanged (template was 4 m wide on X).
    assert float(wall.Vertex_2_Xcoordinate) == 4.0
