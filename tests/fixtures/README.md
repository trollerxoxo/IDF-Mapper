# Test fixtures

| File | Role |
|------|------|
| `ev3.idf` | Real detailed **source** model (`ev3_step3_complete_modified`, EnergyPlus **25.1**) |
| `6A.idf` | Real DOE climate-**6A** / **Institutional** (College-University) **template** (EnergyPlus **25.1**) |
| `synthetic_shaft.idf` | Minimal 2-story IDF with an unnamed multi-story shaft (EP 25.1 fields) |
| `synthetic_template_2story.idf` | Matching 2-story rectangle for shaft↔template scale round-trips |
| `synthetic_plenum.idf` | Tiny template with a mid-floor plenum + window (unit tests) |
| `synthetic_source_2story.idf` | Source twin for height / WWR unit tests |

Synthetics use EP **25.1** `BuildingSurface:Detailed` field order (Space Name after
Zone Name) so eppy + the vendored `V25-1-0-Energy+.idd` parse vertices correctly.

`ev3.idf` and `6A.idf` are the real project fixtures. They are **test/CLI
arguments only** — library code does not special-case their names or zone lists.

The map-step pipeline strips plenum zones by default (`PlenumRemover`). Thin Floor
Z-bands (area below 15% of the largest band by default) are pruned so occupied
stories align for `idf-mod map-step1 tests/fixtures/ev3.idf tests/fixtures/6A.idf ...`.
