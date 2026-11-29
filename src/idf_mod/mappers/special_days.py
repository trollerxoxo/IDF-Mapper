"""Inject UW academic calendar RunPeriodControl:SpecialDays (Holiday)."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any, Sequence

from eppy.modeleditor import IDF

if TYPE_CHECKING:
    from idf_mod.schemas import Holiday

_KEY = "RUNPERIODCONTROL:SPECIALDAYS"

# (name, start_date m/d, duration days) — fixed UW academic calendar
# Single source of truth for schema defaults / examples / CLI None path.
_UW_HOLIDAYS: tuple[tuple[str, str, int], ...] = (
    ("UW_NewYearClosure", "1/1", 4),
    ("UW_WinterReadingWeek", "2/14", 9),
    ("UW_GoodFriday", "4/3", 1),
    ("UW_WinterStudyDays", "4/11", 2),
    ("UW_WinterSpringInterTerm", "4/26", 8),
    ("UW_VictoriaDay", "5/18", 1),
    ("UW_CanadaDay", "7/1", 1),
    ("UW_SpringStudyAndCivic", "8/1", 3),
    ("UW_LateSummerInterTerm", "8/16", 23),
    ("UW_FallReadingWeek", "10/10", 9),
    ("UW_FallStudyDays", "12/5", 2),
    ("UW_PreHolidayWrapUp", "12/23", 1),
    ("UW_HolidayShutdown", "12/24", 8),
)


def _objs(idf: IDF, key: str) -> list:
    objs = idf.idfobjects.get(key.upper())
    if objs is None:
        objs = idf.idfobjects.get(key)
    return list(objs or [])


def _normalize(item: Any) -> tuple[str, str, int, str]:
    if isinstance(item, (tuple, list)):
        name, start, days = item[0], item[1], item[2]
        day_type = item[3] if len(item) > 3 else "Holiday"
        return str(name), str(start), int(days), str(day_type)
    return (
        str(item.name),
        str(item.start),
        int(item.duration_days),
        str(getattr(item, "type", None) or "Holiday"),
    )


class SpecialDaysMapper:
    """Replace RunPeriodControl:SpecialDays; None → UW academic calendar."""

    def apply_idf(
        self,
        idf: IDF,
        holidays: Sequence[Holiday | tuple] | None = None,
    ) -> None:
        items = _UW_HOLIDAYS if holidays is None else holidays
        for obj in list(_objs(idf, _KEY)):
            idf.removeidfobject(obj)
        for item in items:
            name, start, days, day_type = _normalize(item)
            o = idf.newidfobject(_KEY)
            o.Name = name
            o.Start_Date = start
            o.Duration = days
            o.Special_Day_Type = day_type
