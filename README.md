# IDF Mapper

UV Python package that maps a detailed source IDF onto a DOE template floor plate
in three steps: geometry + materials, then area-weighted loads + HVAC, then
detailed source schedules.

## Features (v2)

- **PlenumRemover** — drop DOE plenum zones/surfaces; retarget occupied OBC refs; keep roof
- **Generic floor detection** — story bands from Floor-surface Z clustering (no `Floor_n` names)
- **Vertical shafts** — stairs/elevators included on every story they span (geometry, not names)
- **Per-floor AABB scale** — outer plate matches source W×D; DOE perimeter band depth stays **3.9624 m** (piecewise XY map; uniform fallback on tiny synthetic plates)
- **WallHeightMapper** — per-story floor-to-floor heights from the source (decision 1A)
- **WwrMapper** — one building-wide WWR; scale template windows about center (decision 2A)
- **MaterialMapper** — wipe template `Material*` / `WindowMaterial*` / `Construction*`, copy from source, retarget surfaces by `(Surface_Type, OBC)` (fenestration by `Surface_Type`); `InternalMass` → source `defaultConstruction` or removed
- **LoadMapper** — wipe template People/Lights/ElectricEquipment; keep DOE schedule names; emit whole-building loads on `MappedLoads` ZoneList. Step 2 (`skip_schedules=True`) area-weights ASHRAE 90.1-2010 densities from classified space types; step 3 / `map-loads` uses calibrated source People/Lights/ElectricEquipment densities (shafts included at 0 when missing)
- **HvacMapper** — in-place morph of template `VAV:Reheat` → source-majority `VAV:NoReheat`; HW baseboards on perimeter zones only; DOE air/plant loops and HVAC schedules kept. Source FCU/PTAC skipped.
- **Stubs** — detailed schedule mapping raises `NotImplementedError` (`map-step3`)
- **FastAPI-ready** — call `MappingService.map_footprint(...)` from a route later

## Install

```bash
uv sync --extra dev
```

## CLI

```bash
# Per-story metrics (JSON)
uv run idf-mod extract path/to/source.idf

# Step 1: plenums → footprint → wall height → WWR → materials
uv run idf-mod map-step1 path/to/source.idf path/to/template.idf -o out.idf --print-plan

# Step 2: step 1 + loads + HVAC (VAV:NoReheat, perimeter HW baseboards)
uv run idf-mod map-step2 source.idf template.idf -o out.idf

# Step 3: step 2 + detailed schedules (raises until schedules exist)
uv run idf-mod map-step3 source.idf template.idf -o out.idf

# Optional geometry skips (any step)
uv run idf-mod map-step1 source.idf template.idf -o out.idf --skip-wwr --skip-wall-height --skip-material

# Materials only: keep geometry from A, constructions from B
uv run idf-mod map-materials geometry_a.idf materials_b.idf -o out.idf

# Loads only: keep geometry + DOE schedules from A, densities from B
uv run idf-mod map-loads geometry_a.idf loads_b.idf -o out.idf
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
| `ev3.idf` | Real detailed **source** model (`ev3_step3_complete_modified`) |
| `6A.idf` | Real DOE **Institutional 6A** / College-University template |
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
  mappers/               Plenum, Footprint, WallHeight, WWR, Material, Loads, HVAC
  service.py             MappingService facade
  cli.py                 Thin CLI
```

IDF objects (zones, `BuildingSurface:Detailed`, `FenestrationSurface:Detailed`, …)
are loaded and edited through **eppy** against the vendored 25.1 IDD.
