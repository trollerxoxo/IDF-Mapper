"""Inject UW academic calendar RunPeriodControl:SpecialDays (Holiday)."""

from __future__ import annotations

from eppy.modeleditor import IDF

_KEY = "RUNPERIODCONTROL:SPECIALDAYS"

# (name, start_date m/d, duration days) — fixed UW academic calendar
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


class SpecialDaysMapper:
    """Add UW Holiday special days; re-run safe via UW_* name prefix wipe."""

    def apply_idf(self, idf: IDF) -> None:
        for obj in list(_objs(idf, _KEY)):
            if str(getattr(obj, "Name", "")).startswith("UW_"):
                idf.removeidfobject(obj)
        for name, start, days in _UW_HOLIDAYS:
            o = idf.newidfobject(_KEY)
            o.Name = name
            o.Start_Date = start
            o.Duration = days
            o.Special_Day_Type = "Holiday"
