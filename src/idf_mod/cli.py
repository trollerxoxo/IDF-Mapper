"""Thin CLI — paths are arguments only; no baked-in fixture names in library code."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from idf_mod.extraction import doe_plenum_exclude
from idf_mod.mappers.loads import LoadMapper
from idf_mod.mappers.material import MaterialMapper
from idf_mod.service import MappingService

_MAP_STEPS = {"map-step1", "map-step2", "map-step3"}


def _add_map_args(p: argparse.ArgumentParser) -> None:
    p.add_argument("source", type=Path, help="Detailed source IDF")
    p.add_argument("template", type=Path, help="DOE / template IDF")
    p.add_argument(
        "-o",
        "--output",
        type=Path,
        required=True,
        help="Output IDF path",
    )
    p.add_argument(
        "--exclude-plenums",
        action="store_true",
        help="Exclude plenum zones when extracting (also default-stripped in map)",
    )
    p.add_argument(
        "--skip-plenum",
        action="store_true",
        help="Do not strip plenum zones/surfaces before mapping",
    )
    p.add_argument(
        "--skip-wall-height",
        action="store_true",
        help="Skip per-story floor-to-floor wall height matching",
    )
    p.add_argument(
        "--skip-wwr",
        action="store_true",
        help="Skip building-wide WWR window scaling",
    )
    p.add_argument(
        "--skip-material",
        action="store_true",
        help="Skip source material/construction library replace",
    )
    p.add_argument(
        "--print-plan",
        action="store_true",
        help="Print per-story sx, sy JSON to stdout",
    )


def _build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog="idf-mod",
        description=(
            "Map a detailed source IDF onto a DOE template in three steps: "
            "geometry+materials, then ASHRAE loads+HVAC, then calibrated densities."
        ),
    )
    sub = p.add_subparsers(dest="cmd", required=True)

    extract = sub.add_parser("extract", help="Print per-story AABB metrics as JSON")
    extract.add_argument("idf", type=Path, help="Path to source or template IDF")
    extract.add_argument(
        "--exclude-plenums",
        action="store_true",
        help="Exclude zones whose names contain 'plenum' (DOE template helper)",
    )

    s1 = sub.add_parser(
        "map-step1",
        help="Geometry + materials (plenums, footprint, wall height, WWR, constructions)",
    )
    _add_map_args(s1)
    s2 = sub.add_parser(
        "map-step2",
        help="Step 1 + area-weighted loads + HVAC (VAV:NoReheat, perimeter HW baseboards)",
    )
    _add_map_args(s2)
    s2.add_argument(
        "--skip-hvac",
        action="store_true",
        help="Run step 2 without HVAC morph (keep DOE VAV:Reheat)",
    )
    s3 = sub.add_parser(
        "map-step3",
        help="Step 2 + calibrated source people/lights/plug densities (DOE schedules kept)",
    )
    _add_map_args(s3)
    s3.add_argument(
        "--skip-hvac",
        action="store_true",
        help="Run step 3 without HVAC morph (keep DOE VAV:Reheat)",
    )

    mats = sub.add_parser(
        "map-materials",
        help="Replace materials/constructions only (keep geometry as-is)",
    )
    mats.add_argument(
        "geometry",
        type=Path,
        help="IDF whose geometry is kept (surfaces, zones, vertices)",
    )
    mats.add_argument(
        "materials",
        type=Path,
        help="IDF whose Material*/Construction* library is copied",
    )
    mats.add_argument(
        "-o",
        "--output",
        type=Path,
        required=True,
        help="Output IDF path",
    )

    loads = sub.add_parser(
        "map-loads",
        help="Replace people/lights/plug densities only (keep geometry as-is)",
    )
    loads.add_argument(
        "geometry",
        type=Path,
        help="IDF whose geometry and DOE load schedules are kept",
    )
    loads.add_argument(
        "loads",
        type=Path,
        help="IDF whose people/lights/plug densities are area-weighted onto geometry",
    )
    loads.add_argument(
        "-o",
        "--output",
        type=Path,
        required=True,
        help="Output IDF path",
    )
    return p


def main(argv: list[str] | None = None) -> int:
    args = _build_parser().parse_args(argv)

    if args.cmd == "map-materials":
        out = MaterialMapper().apply(args.geometry, args.materials, args.output)
        print(f"Wrote {out}", file=sys.stderr)
        return 0

    if args.cmd == "map-loads":
        out = LoadMapper().apply(args.geometry, args.loads, args.output)
        print(f"Wrote {out}", file=sys.stderr)
        return 0

    exclude = doe_plenum_exclude if getattr(args, "exclude_plenums", False) else None
    # Map pipeline strips plenums by default; extract-only still uses exclude flag.
    svc = MappingService.with_exclude(exclude_zone=exclude)

    if args.cmd == "extract":
        layout = svc.extract(args.idf)
        payload = [
            {
                "story": s.story_index,
                "z": s.z_level,
                "area": s.area,
                "width": s.width,
                "depth": s.depth,
                "xmin": s.xmin,
                "xmax": s.xmax,
                "ymin": s.ymin,
                "ymax": s.ymax,
                "zones": sorted(s.zone_names),
                "shafts": sorted(s.shaft_zone_names),
            }
            for s in layout.stories
        ]
        print(json.dumps(payload, indent=2))
        return 0

    if args.cmd in _MAP_STEPS:
        result = svc.map_footprint(
            args.source,
            args.template,
            args.output,
            skip_plenum=args.skip_plenum,
            skip_wall_height=args.skip_wall_height,
            skip_wwr=args.skip_wwr,
            skip_material=args.skip_material,
            skip_loads=args.cmd == "map-step1",
            skip_hvac=args.cmd == "map-step1" or getattr(args, "skip_hvac", False),
            skip_schedules=args.cmd != "map-step3",
        )
        if args.print_plan:
            plan = [
                {
                    "story": sc.story_index,
                    "sx": sc.sx,
                    "sy": sc.sy,
                    "source_width": sc.source.width,
                    "source_depth": sc.source.depth,
                    "template_width": sc.template.width,
                    "template_depth": sc.template.depth,
                }
                for sc in result.plan.scales
            ]
            print(json.dumps(plan, indent=2))
        print(f"Wrote {result.output_path}", file=sys.stderr)
        return 0

    return 1


if __name__ == "__main__":
    raise SystemExit(main())
