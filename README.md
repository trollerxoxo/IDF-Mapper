# IDF Mapper

UV Python package that maps a detailed source IDF onto a DOE template floor plate
in three steps: geometry + materials, then ASHRAE loads + HVAC, then calibrated
people/lights/plug densities (DOE schedules kept).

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
- **JSON payload path** — `MappingService.map_from_payload(...)` morphs a DOE template from geometry/loads/HVAC facts (no source IDF); envelope via catalog package `doe` | `mass_ev3`
- **FastAPI demo** — `POST /map/step1|2|3` with Swagger defaults matching CLI `map-stepN(ev3, 6A)`

## Install

```bash
uv sync --extra dev
# API / Swagger demo
uv sync --extra dev --extra api
```

## CLI

```bash
# Per-story metrics (JSON)
uv run idf-mod extract path/to/source.idf

# Step 1: plenums → footprint → wall height → WWR → materials
uv run idf-mod map-step1 path/to/source.idf path/to/template.idf -o out.idf --print-plan

# Step 2: step 1 + loads + HVAC (VAV:NoReheat, perimeter HW baseboards)
uv run idf-mod map-step2 source.idf template.idf -o out.idf

# Step 3: calibrated densities (DOE schedules kept, including HVAC)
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

JSON (no source IDF) — defaults under `examples/ev3_stepN.json`:

```python
import json
from pathlib import Path
from idf_mod.service import MappingService

payload = json.loads(Path("examples/ev3_step1.json").read_text())
MappingService().map_from_payload(payload, template="6A", output_path="out.idf", step=1)
```

## API

```bash
uv run --extra api uvicorn idf_mod.api:app --reload
# Swagger: http://127.0.0.1:8000/docs
# POST /map/step1|2|3?template=6A  →  {job_id, plan, loads, download_url}
# GET  /map/download/{job_id}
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
  models.py / schemas.py   geometry dataclasses + JSON payload models
  payload_from_source.py   EV3 → examples/ev3_stepN.json extractor
  catalogs/envelopes/      mass_ev3 library.idf + roles.json
  templates/6A.idf         vendored DOE template for the API
  api.py                   FastAPI POST /map/stepN + download
  mappers/                 Plenum, Footprint, WallHeight, WWR, Material, Loads, HVAC, …
  service.py               map_footprint + map_from_payload
  cli.py                   Thin CLI (source-IDF path unchanged)
```

IDF objects (zones, `BuildingSurface:Detailed`, `FenestrationSurface:Detailed`, …)
are loaded and edited through **eppy** against the vendored 25.1 IDD.
