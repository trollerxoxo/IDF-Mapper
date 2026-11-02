"""ASHRAE 90.1-2010 institutional space-type densities + token classifier."""

from __future__ import annotations

import re
from dataclasses import dataclass

_NON_LETTERS = re.compile(r"[^A-Za-z]+")


@dataclass(frozen=True)
class AshraeSpaceType:
    canonical_name: str
    people_per_m2: float
    lights_w_per_m2: float
    equip_w_per_m2: float
    aliases: tuple[str, ...]


# Generic aliases only — no model-specific prefixes. Dropped short collisions (it, off).
ASHRAE_90_1_2010_INSTITUTIONAL: dict[str, AshraeSpaceType] = {
    "classroom": AshraeSpaceType(
        canonical_name="Classroom / Lecture / Training",
        people_per_m2=0.25,
        lights_w_per_m2=13.35,
        equip_w_per_m2=14.96,
        aliases=("class", "classroom", "lecture", "seminar"),
    ),
    "auditorium": AshraeSpaceType(
        canonical_name="Auditorium (School / University)",
        people_per_m2=1.61,
        lights_w_per_m2=15.07,
        equip_w_per_m2=2.69,
        aliases=("auditorium", "theatre", "hall"),
    ),
    "office": AshraeSpaceType(
        canonical_name="Office - Academic / Enclosed",
        people_per_m2=0.054,
        lights_w_per_m2=11.95,
        equip_w_per_m2=8.07,
        aliases=("office", "faculty", "admin"),
    ),
    "meeting": AshraeSpaceType(
        canonical_name="Conference / Meeting Room",
        people_per_m2=0.538,
        lights_w_per_m2=13.24,
        equip_w_per_m2=8.07,
        aliases=("mtg", "meeting", "conference", "boardroom"),
    ),
    "studio": AshraeSpaceType(
        canonical_name="Studio / Educational Lab",
        people_per_m2=0.15,
        lights_w_per_m2=15.07,
        equip_w_per_m2=16.15,
        aliases=("studio", "lab", "laboratory", "design"),
    ),
    "corridor": AshraeSpaceType(
        canonical_name="Corridor / Transition / Atrium",
        people_per_m2=0.0,
        lights_w_per_m2=7.10,
        equip_w_per_m2=0.0,
        aliases=("corr", "corridor", "atrium", "hallway", "lobby"),
    ),
    "washroom": AshraeSpaceType(
        canonical_name="Restroom / Washroom",
        people_per_m2=0.0,
        lights_w_per_m2=10.55,
        equip_w_per_m2=0.0,
        aliases=("wash", "washroom", "restroom", "toilet", "wc"),
    ),
    "storage_mech": AshraeSpaceType(
        canonical_name="Storage / Mechanical / Electrical",
        people_per_m2=0.0,
        lights_w_per_m2=8.50,
        equip_w_per_m2=1.08,
        aliases=("storage", "store", "mech", "mechanical", "elec"),
    ),
    "server_room": AshraeSpaceType(
        canonical_name="Computer / Server Room",
        people_per_m2=0.0,
        lights_w_per_m2=18.41,
        equip_w_per_m2=269.10,
        aliases=("server", "serverroom", "data", "telecom"),
    ),
    "circulation_shafts": AshraeSpaceType(
        canonical_name="Circulation Shafts / Stairs / Plenums",
        people_per_m2=0.0,
        lights_w_per_m2=0.0,
        equip_w_per_m2=0.0,
        aliases=(
            "shaft",
            "shafts",
            "plenum",
            "stair",
            "stairs",
            "elev",
            "elevator",
            "court",
        ),
    ),
}


def classify_space_type(name: str) -> str | None:
    """Return canonical table key for letter-tokens in ``name``, else None.

    Split on non-letters. Longest matching alias wins.
    """
    tokens = {t.lower() for t in _NON_LETTERS.split(name) if t}
    if not tokens:
        return None
    best: str | None = None
    best_len = 0
    for key, spec in ASHRAE_90_1_2010_INSTITUTIONAL.items():
        for alias in spec.aliases:
            if alias in tokens and len(alias) > best_len:
                best = key
                best_len = len(alias)
    return best
