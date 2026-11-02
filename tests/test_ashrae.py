"""Token classify + unmatched ASHRAE zones fail with names listed."""

from __future__ import annotations

import pytest

from idf_mod.ashrae import classify_space_type
from idf_mod.idf_parse import load_idf
from idf_mod.mappers.loads import _aggregate_ashrae


def test_classify_classroom_tokens():
    assert classify_space_type("EV3_Classroom") == "classroom"
    assert classify_space_type("F3_Class_1_60") == "classroom"
    assert classify_space_type("Classroom / Lecture") == "classroom"
    assert classify_space_type("Z01") is None


def test_unmatched_zone_lists_name():
    src = load_idf(
        "Version, 25.1;\n"
        "Zone, Z01, 0, 0, 0, 0, 1, 1, autoCalculate, , 10, Yes;\n"
    )
    with pytest.raises(ValueError, match="Z01"):
        _aggregate_ashrae(src)
