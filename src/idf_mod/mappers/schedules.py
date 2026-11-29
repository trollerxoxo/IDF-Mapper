"""Copy load-schedule closures and apply vendored schedule packages."""

from __future__ import annotations

import json
import re
from pathlib import Path

from eppy.modeleditor import IDF

from idf_mod.idf_parse import load_idf

_CATALOGS = Path(__file__).resolve().parent.parent / "catalogs" / "schedules"

# Object types that form a load-schedule closure (Year/Week/Day + Compact/Constant).
_SCHEDULE_KEYS = (
    "SCHEDULE:YEAR",
    "SCHEDULE:WEEK:DAILY",
    "SCHEDULE:WEEK:COMPACT",
    "SCHEDULE:DAY:INTERVAL",
    "SCHEDULE:DAY:HOURLY",
    "SCHEDULE:DAY:LIST",
    "SCHEDULE:COMPACT",
    "SCHEDULE:CONSTANT",
    "SCHEDULE:FILE",
)
_TYPELIMIT_KEY = "SCHEDULETYPELIMITS"

_SKIP_VALUES = re.compile(
    r"^(?:"
    r"[0-9.]+|"  # numbers
    r"\d{1,2}:\d{2}|"  # hh:mm
    r"Yes|No|CONTINUOUS|DISCRETE|"
    r"Average|Sum|Maximum|Minimum"
    r")$",
    re.IGNORECASE,
)


def _objs(idf: IDF, key: str) -> list:
    objs = idf.idfobjects.get(key.upper())
    if objs is None:
        objs = idf.idfobjects.get(key)
    return list(objs or [])


def _named_index(idf: IDF) -> dict[str, object]:
    """Name → object for schedule + ScheduleTypeLimits objects."""
    out: dict[str, object] = {}
    for key in (*_SCHEDULE_KEYS, _TYPELIMIT_KEY):
        for obj in _objs(idf, key):
            name = str(getattr(obj, "Name", "") or "").strip()
            if name and name not in out:
                out[name] = obj
    return out


def _field_refs(obj) -> list[str]:
    refs: list[str] = []
    for fn in obj.fieldnames:
        if not fn or fn in ("key", "Name"):
            continue
        v = getattr(obj, fn, None)
        if v is None or v == "":
            continue
        s = str(v).strip()
        if not s or _SKIP_VALUES.match(s):
            continue
        refs.append(s)
    return refs


def copy_schedule_closure(
    dest_idf: IDF, source_idf: IDF, root_names: list[str]
) -> None:
    """Recursively copy Schedule:* / ScheduleTypeLimits from source onto dest.

    Skips names already present on dest. Walk is copy-self-then-refs so catalog
    generation and live CLI copy share insertion order within each key.
    """
    src_index = _named_index(source_idf)
    dest_index = _named_index(dest_idf)
    seen: set[str] = set()

    def visit(name: str) -> None:
        if not name or name in seen:
            return
        seen.add(name)
        if name in dest_index:
            return
        obj = src_index.get(name)
        if obj is None:
            return
        dest_idf.copyidfobject(obj)
        dest_index[name] = obj
        for ref in _field_refs(obj):
            visit(ref)

    for root in root_names:
        if root:
            visit(root)


class ScheduleMapper:
    """Apply a catalogs/schedules/<package> library + bindings."""

    def apply_package(self, template_idf: IDF, package: str) -> dict[str, str]:
        catalog = _CATALOGS / package
        lib_path = catalog / "library.idf"
        bindings_path = catalog / "bindings.json"
        if not lib_path.is_file() or not bindings_path.is_file():
            raise FileNotFoundError(
                f"Schedule package {package!r} missing library.idf or "
                f"bindings.json under {catalog}"
            )
        lib = load_idf(lib_path)
        bindings = json.loads(bindings_path.read_text(encoding="utf-8"))
        # Copy whole library; skip names already on template (e.g. ActivityLevel).
        dest_index = _named_index(template_idf)
        for key in (*_SCHEDULE_KEYS, _TYPELIMIT_KEY):
            for obj in _objs(lib, key):
                name = str(getattr(obj, "Name", "") or "").strip()
                if not name or name in dest_index:
                    continue
                template_idf.copyidfobject(obj)
                dest_index[name] = obj
        return {str(k): str(v) for k, v in bindings.items()}
