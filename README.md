# IDF Mapper

UV Python package that maps a detailed source IDF onto a DOE template floor plate:
strip plenums, scale per-floor XY footprints (AABB), match per-story wall heights,
then match building-wide window-to-wall ratio (WWR).

## Features (v2)

- **PlenumRemover** — drop DOE plenum zones/surfaces; retarget occupied OBC refs; keep roof
- **Generic floor detection** — story bands from Floor-surface Z clustering (no `Floor_n` names)
- **Vertical shafts** — stairs/elevators included on every story they span (geometry, not names)
- **Per-floor AABB scale** — `sx = source.width / template.width`, `sy = source.depth / template.depth`
- **WallHeightMapper** — per-story floor-to-floor heights from the source (decision 1A)
- **WwrMapper** — one building-wide WWR; scale template windows about center (decision 2A)
- **Stubs** — `MaterialMapper` / `HvacMapper` raise `NotImplementedError`
- **FastAPI-ready** — call `MappingService.map_footprint(...)` from a route later

## Install

```bash
uv sync --extra dev
```

## CLI

```bash
# Per-story metrics (JSON)
uv run idf-mod extract path/to/source.idf

# Full map: plenums → footprint → wall height → WWR
uv run idf-mod map path/to/source.idf path/to/template.idf -o out.idf --print-plan

# Optional skips
uv run idf-mod map source.idf template.idf -o out.idf --skip-wwr --skip-wall-height
```

## Library

```python
from idf_mod.service import MappingService

svc = MappingService()
result = svc.map_footprint("source.idf", "template.idf", "out.idf")
for sc in result.plan.scales:
    print(sc.story_index, sc.sx, sc.sy)
```

## Tests

```bash
uv run pytest -q
```

Fixtures under `tests/fixtures/` (EnergyPlus **25.1** for real models):

| File | Role |
|------|------|
| `ev3.idf` | Real detailed **source** model |
| `6A.idf` | Real DOE **6A** template |
| `synthetic_*.idf` | Unit fixtures (shaft, plenum, WWR) |

Library code does not hardcode `ev3`, `6A`, or zone-name lists — fixtures are
arguments / test data only. Plenum detection is a predicate (default: name
contains `plenum`). Thin Floor Z-bands (area < 15% of the largest band) are pruned.

Example output: `outputs/6A_mapped_from_ev3.idf`.

## Layout

```
src/idf_mod/
  models.py              FloorPolygon, FloorMetrics, BuildingLayout, ScalePlan
  idf_parse.py           eppy load/save + surface vertex helpers
  idd/V25-1-0-Energy+.idd  Vendored EnergyPlus 25.1 IDD (no EP install needed)
  geom.py                Polygon area / UV clamp helpers
  extraction.py          LayoutExtractor (Z-band + shafts)
  strategies/            RatioStrategy + PerFloorAabbScaleStrategy
  mappers/               Plenum, Footprint, WallHeight, WWR + Material/Hvac stubs
  service.py             MappingService facade
  cli.py                 Thin CLI
```

IDF objects (zones, `BuildingSurface:Detailed`, `FenestrationSurface:Detailed`, …)
are loaded and edited through **eppy** against the vendored 25.1 IDD.
