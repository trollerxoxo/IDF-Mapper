"""Extraction, strategy, mapper, and service tests."""

from __future__ import annotations

import re
import statistics
from collections import Counter
from pathlib import Path

import pytest

from idf_mod.extraction import ExtractConfig, LayoutExtractor, doe_plenum_exclude
from idf_mod.geom import DOE_PERIMETER_DEPTH_M, story_band_index
from idf_mod.idf_parse import (
    VENDORED_IDD,
    building_surfaces,
    load_idf,
    read_text,
    surface_vertices,
    zones,
)
from idf_mod.mappers.hvac import HvacMapper
from idf_mod.mappers.plenum import PlenumRemover
from idf_mod.mappers.wall_height import WallHeightMapper, story_heights_from_source
from idf_mod.mappers.wwr import WwrMapper, compute_wwr
from idf_mod.service import MappingService
from idf_mod.strategies.per_floor_aabb import PerFloorAabbScaleStrategy

FIXTURES = Path(__file__).parent / "fixtures"
EV3 = FIXTURES / "ev3.idf"
DOE6A = FIXTURES / "6A.idf"
SHAFT = FIXTURES / "synthetic_shaft.idf"
TEMPLATE2 = FIXTURES / "synthetic_template_2story.idf"
PLENUM = FIXTURES / "synthetic_plenum.idf"
SRC2 = FIXTURES / "synthetic_source_2story.idf"


def test_fixtures_exist():
    assert EV3.is_file() and EV3.stat().st_size > 100_000
    assert DOE6A.is_file() and DOE6A.stat().st_size > 100_000
    assert SHAFT.is_file()
    assert TEMPLATE2.is_file()
    assert PLENUM.is_file()
    assert SRC2.is_file()


def test_vendored_idd_is_ep_25_1():
    assert VENDORED_IDD.is_file()
    head = VENDORED_IDD.read_text(encoding="utf-8", errors="replace")[:200]
    assert "IDD_Version 25.1" in head


def test_fixtures_are_ep_25_1():
    for path in (EV3, DOE6A):
        text = read_text(path)
        assert re.search(r"Version\s*,\s*25\.1", text), path


def test_real_ev3_extracts_stories_and_multi_story_shafts():
    layout = LayoutExtractor().extract(EV3)
    assert len(layout) == 4
    for s in layout.stories:
        assert s.width > 0 and s.depth > 0
    counts: Counter[str] = Counter()
    for s in layout.stories:
        counts.update(s.shaft_zone_names)
    multi = [z for z, n in counts.items() if n > 1]
    assert multi, "expected shaft footprint unioned onto multiple stories"


def test_real_6a_extract_with_plenum_exclude():
    layout = LayoutExtractor(ExtractConfig(exclude_zone=doe_plenum_exclude)).extract(
        DOE6A
    )
    assert len(layout) == 4
    for s in layout.stories:
        assert s.width == pytest.approx(65.532, rel=1e-3)
        assert s.depth == pytest.approx(25.908, rel=1e-3)
        assert all("plenum" not in z.lower() for z in s.zone_names)


def test_real_ev3_to_6a_scale_plan():
    svc = MappingService.with_exclude(exclude_zone=doe_plenum_exclude)
    src = svc.extract(EV3)
    tmpl = svc.extract(DOE6A)
    assert len(src) == len(tmpl) == 4
    plan = svc.plan_scales(src, tmpl)
    assert len(plan.scales) == 4
    for sc in plan.scales:
        assert sc.sx > 0 and sc.sy > 0


def test_unnamed_shaft_geometry_only():
    layout = LayoutExtractor().extract(SHAFT)
    assert len(layout) == 2
    for s in layout.stories:
        assert "VerticalCore" in s.shaft_zone_names
    assert layout.story(1).width == pytest.approx(13.0)
    assert layout.story(2).width == pytest.approx(13.0)


def test_per_floor_aabb_scale_and_mapper_roundtrip(tmp_path: Path):
    svc = MappingService(strip_plenums=False)
    source = svc.extract(SHAFT)
    template = svc.extract(TEMPLATE2)
    plan = svc.plan_scales(source, template)
    assert len(plan.scales) == 2
    assert plan.for_story(1).sx == pytest.approx(13 / 5)
    assert plan.for_story(1).sy == pytest.approx(8 / 4)

    out = tmp_path / "scaled.idf"
    result = svc.map_footprint(
        SHAFT,
        TEMPLATE2,
        out,
        skip_wall_height=True,
        skip_wwr=True,
        skip_material=True,  # synthetics have no Construction library
        skip_loads=True,  # synthetics have no People/Lights/Equipment
    )
    assert out.is_file()
    scaled = LayoutExtractor().extract(result.output_path)
    assert scaled.story(1).width == pytest.approx(13.0)
    assert scaled.story(1).depth == pytest.approx(8.0)
    assert scaled.story(2).width == pytest.approx(13.0)
    assert scaled.story(2).depth == pytest.approx(8.0)


def test_story_count_mismatch_clamps():
    """Unequal story counts clamp to last source story (materials still runnable)."""
    source = LayoutExtractor().extract(SHAFT)
    short = LayoutExtractor(ExtractConfig(exclude_zone=doe_plenum_exclude)).extract(
        DOE6A
    )
    assert len(source) != len(short)
    plan = PerFloorAabbScaleStrategy().plan(source, short)
    assert len(plan.scales) == len(short)
    # Extra template stories reuse the last source story's AABB.
    assert plan.scales[-1].source is source.stories[-1]


def test_hvac_stub():
    with pytest.raises(NotImplementedError):
        HvacMapper().apply(DOE6A, EV3)


def test_no_hardcoded_fixture_names_in_library():
    root = Path(__file__).resolve().parents[1] / "src" / "idf_mod"
    banned = re.compile(r"\b(ev3|6A|Floor_\d|StairShaft|Perimeter_bot|VerticalCore)\b")
    for path in root.rglob("*.py"):
        text = path.read_text(encoding="utf-8")
        hits = banned.findall(text)
        assert hits == [], f"{path} contains hardcoded tokens: {hits}"


def test_vertex_discovery_blank_n_on_doe_template():
    idf = load_idf(DOE6A)
    floors = [
        o
        for o in building_surfaces(idf)
        if str(o.Surface_Type or "").lower() == "floor"
    ]
    assert floors
    verts = surface_vertices(floors[0])
    assert len(verts) >= 3


def test_vertex_discovery_on_ev3():
    idf = load_idf(EV3)
    floors = [
        o
        for o in building_surfaces(idf)
        if str(o.Surface_Type or "").lower() == "floor"
    ]
    assert len(floors) >= 10
    assert len(surface_vertices(floors[0])) >= 3


def test_plenum_remover_synthetic():
    result = PlenumRemover().apply_text(read_text(PLENUM))
    idf = load_idf(result.text)
    zone_names = [str(z.Name) for z in zones(idf)]
    assert "Mid_Plenum_ZN" not in zone_names
    assert "Occ_Bot" in zone_names and "Occ_Top" in zone_names
    assert result.removed_zones == ("Mid_Plenum_ZN",)
    assert result.removed_surfaces >= 1
    # No surface still in a plenum zone
    for obj in building_surfaces(idf):
        zn = str(obj.Zone_Name or "")
        assert "plenum" not in zn.lower()
    # Roof reassigned onto occupied zone and dropped to top ceiling Z
    roofs = [
        o
        for o in building_surfaces(idf)
        if str(o.Surface_Type or "").lower() == "roof"
    ]
    assert roofs
    assert str(roofs[0].Zone_Name) == "Occ_Top"
    roof_z = statistics.median(v[2] for v in surface_vertices(roofs[0]))
    top_ceilings = [
        o
        for o in building_surfaces(idf)
        if str(o.Zone_Name) == "Occ_Top"
        and str(o.Surface_Type or "").lower() == "ceiling"
    ]
    assert top_ceilings
    ceil_z = statistics.median(
        v[2] for o in top_ceilings for v in surface_vertices(o)
    )
    assert roof_z == pytest.approx(ceil_z, abs=1e-6)
    assert roof_z == pytest.approx(7.0, abs=1e-6)
    # Infiltration gone
    assert list(idf.idfobjects.get("ZONEINFILTRATION:DESIGNFLOWRATE", [])) == []


def test_plenum_remover_real_6a():
    result = PlenumRemover().apply_text(read_text(DOE6A))
    assert len(result.removed_zones) == 4
    idf = load_idf(result.text)
    zone_names = [str(z.Name) for z in zones(idf)]
    assert all("plenum" not in z.lower() for z in zone_names)
    layout = LayoutExtractor().extract_text(result.text)
    assert len(layout) == 4
    # Roof sits on the top occupied ceiling plane (residual plenum gap closed).
    roof_zs = [
        v[2]
        for o in building_surfaces(idf)
        if str(o.Surface_Type or "").lower() == "roof"
        for v in surface_vertices(o)
    ]
    ceil_by_zone: dict[str, list[float]] = {}
    for o in building_surfaces(idf):
        if str(o.Surface_Type or "").lower() != "ceiling":
            continue
        verts = surface_vertices(o)
        if not verts:
            continue
        zn = str(o.Zone_Name or "")
        ceil_by_zone.setdefault(zn, []).extend(v[2] for v in verts)
    assert roof_zs and ceil_by_zone
    top_ceil_z = max(statistics.median(zs) for zs in ceil_by_zone.values())
    assert statistics.median(roof_zs) == pytest.approx(top_ceil_z, abs=1e-4)


def test_roof_matches_top_ceiling_after_full_map(tmp_path: Path):
    """Regression: after full pipeline, roof Z == top ceiling Z (gap closed)."""
    out = tmp_path / "mapped.idf"
    MappingService().map_footprint(EV3, DOE6A, out)
    idf = load_idf(out)

    roof_zs = [
        v[2]
        for o in building_surfaces(idf)
        if str(o.Surface_Type or "").lower() == "roof"
        for v in surface_vertices(o)
    ]
    ceil_by_zone: dict[str, list[float]] = {}
    for o in building_surfaces(idf):
        if str(o.Surface_Type or "").lower() != "ceiling":
            continue
        verts = surface_vertices(o)
        if not verts:
            continue
        zn = str(o.Zone_Name or "")
        ceil_by_zone.setdefault(zn, []).extend(v[2] for v in verts)

    assert roof_zs and ceil_by_zone
    roof_z = statistics.median(roof_zs)
    top_ceil_z = max(statistics.median(zs) for zs in ceil_by_zone.values())
    assert roof_z == pytest.approx(top_ceil_z, abs=1e-3)
    # Mapped top ceiling stays at the known F2F stack height (~18.96).
    assert top_ceil_z == pytest.approx(18.96, abs=0.05)


def test_wall_height_mapper_synthetic(tmp_path: Path):
    # Strip plenum first so stories are occupied-only
    stripped = PlenumRemover().apply_text(read_text(PLENUM)).text
    src = read_text(SRC2)
    src_layout = LayoutExtractor().extract_text(src)
    tmpl_layout = LayoutExtractor().extract_text(stripped)
    assert len(src_layout) == len(tmpl_layout) == 2
    target = story_heights_from_source(src, src_layout)
    assert target[0] == pytest.approx(4.0)
    assert target[1] == pytest.approx(5.0)

    mapped = WallHeightMapper().apply_text(stripped, src, src_layout, tmpl_layout)
    out_layout = LayoutExtractor().extract_text(mapped)
    # Floors restacked: story2 floor at story1 height
    assert out_layout.story(2).z_level == pytest.approx(target[0], abs=0.05)
    # Exterior wall heights match targets
    bands = [s.z_level for s in out_layout.stories]
    from idf_mod.mappers.wall_height import story_wall_heights

    got = story_wall_heights(mapped, bands)
    assert got[0] == pytest.approx(target[0], rel=0.02)
    assert got[1] == pytest.approx(target[1], rel=0.02)


def test_wwr_mapper_synthetic():
    tmpl = PlenumRemover().apply_text(read_text(PLENUM)).text
    src = read_text(SRC2)
    before = compute_wwr(tmpl)
    after_text = WwrMapper().apply_text(tmpl, src)
    after = compute_wwr(after_text)
    target = compute_wwr(src)
    assert before.wwr > 0 and target.wwr > before.wwr
    assert after.wwr == pytest.approx(target.wwr, rel=0.15)


def test_story_band_index_keeps_ceilings_on_occupied_story():
    """After plenum strip, ceilings sit below the next Floor band — not nearest."""
    from idf_mod.geom import story_band_index

    bands = [0.0, 4.2062, 8.4124, 12.6186]
    assert story_band_index(0.0, bands) == 0
    assert story_band_index(3.048, bands) == 0  # first ceiling / wall top
    assert story_band_index(4.2062, bands) == 1
    assert story_band_index(7.2542, bands) == 1  # second ceiling
    assert story_band_index(16.8248, bands) == 3  # roof above top floor


def test_fixed_perimeter_depth_after_6a_map(tmp_path: Path):
    """Core/perimeter interface stays 3.9624 m inset; story AABB matches source."""
    out = tmp_path / "mapped.idf"
    svc = MappingService()
    result = svc.map_footprint(EV3, DOE6A, out, skip_wall_height=True, skip_wwr=True)
    idf = load_idf(out)
    layout = LayoutExtractor().extract(out)
    p = DOE_PERIMETER_DEPTH_M
    tol = 0.02
    for i, src in enumerate(result.source_layout.stories):
        story = layout.stories[i]
        xs: list[float] = []
        ys: list[float] = []
        for obj in building_surfaces(idf):
            verts = surface_vertices(obj)
            if not verts:
                continue
            bands = [s.z_level for s in layout.stories]
            if story_band_index(min(v[2] for v in verts), bands) != i:
                continue
            for x, y, _z in verts:
                xs.append(x)
                ys.append(y)
        assert xs and ys
        xmin, xmax = min(xs), max(xs)
        ymin, ymax = min(ys), max(ys)
        assert xmax - xmin == pytest.approx(src.width, rel=0.02)
        assert ymax - ymin == pytest.approx(src.depth, rel=0.02)
        assert any(abs(x - (xmin + p)) <= tol for x in xs), f"story {i+1} x inset"
        assert any(abs(x - (xmax - p)) <= tol for x in xs), f"story {i+1} x outer inset"
        assert any(abs(y - (ymin + p)) <= tol for y in ys), f"story {i+1} y inset"
        assert any(abs(y - (ymax - p)) <= tol for y in ys), f"story {i+1} y outer inset"


def test_full_pipeline_real_fixtures(tmp_path: Path):
    out = tmp_path / "mapped.idf"
    svc = MappingService()
    result = svc.map_footprint(EV3, DOE6A, out)
    assert out.is_file() and out.stat().st_size > 100_000
    idf = load_idf(out)
    # No plenum zones remain
    zone_names = [str(z.Name) for z in zones(idf)]
    assert all("plenum" not in z.lower() for z in zone_names)
    layout = LayoutExtractor().extract(out)
    assert len(layout) == 4
    src_layout = result.source_layout
    # Floor AABB matches source per story (walls must share that scale too).
    for i, src in enumerate(src_layout.stories):
        got = layout.stories[i]
        assert got.width == pytest.approx(src.width, rel=0.02), f"story {i+1} width"
        assert got.depth == pytest.approx(src.depth, rel=0.02), f"story {i+1} depth"
    # Stories 1–2 share nearly the same source footprint → mapped too.
    assert layout.story(1).width == pytest.approx(layout.story(2).width, rel=0.01)
    assert layout.story(1).depth == pytest.approx(layout.story(2).depth, rel=0.01)
    # Per-story F2F: mapped wall heights ≈ source
    target = story_heights_from_source(EV3, src_layout)
    from idf_mod.mappers.wall_height import story_wall_heights

    bands = [s.z_level for s in layout.stories]
    got = story_wall_heights(out, bands)
    for i in range(4):
        assert got[i] == pytest.approx(target[i], rel=0.08), f"story {i+1}"
    # Building WWR within tolerance
    src_wwr = compute_wwr(EV3)
    out_wwr = compute_wwr(out)
    assert out_wwr.wwr == pytest.approx(src_wwr.wwr, rel=0.12)


def test_mapped_wall_xy_matches_floor_scale_per_story(tmp_path: Path):
    """Regression: walls must not inherit the story-above Scale2D (H1/H3)."""
    from idf_mod.geom import story_band_index

    out = tmp_path / "mapped.idf"
    MappingService().map_footprint(EV3, DOE6A, out)
    idf = load_idf(out)
    layout = LayoutExtractor().extract(out)
    bands = [s.z_level for s in layout.stories]
    for i, story in enumerate(layout.stories):
        wall_xs: list[float] = []
        wall_ys: list[float] = []
        for obj in building_surfaces(idf):
            if str(obj.Surface_Type or "").lower() != "wall":
                continue
            verts = surface_vertices(obj)
            if not verts:
                continue
            if story_band_index(min(v[2] for v in verts), bands) != i:
                continue
            for x, y, _z in verts:
                wall_xs.append(x)
                wall_ys.append(y)
        assert wall_xs and wall_ys, f"story {i+1} has no walls"
        ww = max(wall_xs) - min(wall_xs)
        wd = max(wall_ys) - min(wall_ys)
        assert ww == pytest.approx(story.width, rel=0.02), f"story {i+1} wall width"
        assert wd == pytest.approx(story.depth, rel=0.02), f"story {i+1} wall depth"
