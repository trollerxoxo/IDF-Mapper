"""eppy-backed IDF load/save and surface helpers.

All IDF object IO goes through eppy with the vendored EnergyPlus 25.1 IDD
under ``idf_mod/idd/``. Geometry/strategy logic stays in extraction + mappers.
"""

from __future__ import annotations

from io import StringIO
from pathlib import Path

from eppy.function_helpers import getcoords
from eppy.modeleditor import IDF

VENDORED_IDD = Path(__file__).resolve().parent / "idd" / "V25-1-0-Energy+.idd"

_idd_configured = False


def ensure_idd(idd_path: str | Path | None = None) -> Path:
    """Point eppy at the EP 25.1 IDD (once per process)."""
    global _idd_configured
    path = Path(idd_path) if idd_path is not None else VENDORED_IDD
    if not path.is_file():
        raise FileNotFoundError(
            f"EnergyPlus IDD not found at {path}. Expected vendored "
            f"V25-1-0-Energy+.idd under idf_mod/idd/."
        )
    if not _idd_configured:
        IDF.setiddname(str(path))
        _idd_configured = True
    return path


def load_idf(source: str | Path) -> IDF:
    """Load an IDF from a filesystem path or IDF text string."""
    ensure_idd()
    if isinstance(source, Path):
        return IDF(str(source))
    # Heuristic: existing file path vs raw IDF body
    if "\n" not in source and Path(source).is_file():
        return IDF(source)
    return IDF(StringIO(source))


def idf_to_text(idf: IDF) -> str:
    return idf.idfstr()


def write_idf(idf: IDF, path: str | Path) -> None:
    Path(path).write_text(idf.idfstr(), encoding="utf-8")


def read_text(path: str | Path) -> str:
    return Path(path).read_text(encoding="utf-8", errors="replace")


def write_text(path: str | Path, text: str) -> None:
    Path(path).write_text(text, encoding="utf-8")


def surface_vertices(obj) -> list[tuple[float, float, float]]:
    """Return clean (x, y, z) triples; stop at first incomplete vertex."""
    out: list[tuple[float, float, float]] = []
    for triple in getcoords(obj):
        if triple is None or any(c is None or c == "" for c in triple):
            break
        try:
            out.append((float(triple[0]), float(triple[1]), float(triple[2])))
        except (TypeError, ValueError):
            break
    return out


def set_surface_vertices(
    obj, vertices: list[tuple[float, float, float]]
) -> None:
    """Write Number_of_Vertices + Vertex_i_* fields via eppy."""
    n = len(vertices)
    obj.Number_of_Vertices = n
    for i, (x, y, z) in enumerate(vertices, start=1):
        setattr(obj, f"Vertex_{i}_Xcoordinate", x)
        setattr(obj, f"Vertex_{i}_Ycoordinate", y)
        setattr(obj, f"Vertex_{i}_Zcoordinate", z)


def is_outdoors(obj) -> bool:
    obc = getattr(obj, "Outside_Boundary_Condition", "") or ""
    return str(obc).lower() == "outdoors"


def building_surfaces(idf: IDF):
    return list(idf.idfobjects.get("BUILDINGSURFACE:DETAILED", []))


def fenestration_surfaces(idf: IDF):
    return list(idf.idfobjects.get("FENESTRATIONSURFACE:DETAILED", []))


def zones(idf: IDF):
    return list(idf.idfobjects.get("ZONE", []))
