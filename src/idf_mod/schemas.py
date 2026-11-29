"""Pydantic payloads for JSON → DOE template mapping (no source IDF)."""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field

from idf_mod.mappers.special_days import _UW_HOLIDAYS


class StoryGeom(BaseModel):
    story: int
    width: float
    depth: float
    floor_to_floor: float


class Constructions(BaseModel):
    package: Literal["doe", "mass_ev3"] = "mass_ev3"


class Geometry(BaseModel):
    north_axis_deg: float = 0.0
    stories: list[StoryGeom]
    wwr: float
    constructions: Constructions = Field(default_factory=Constructions)


class Holiday(BaseModel):
    name: str
    start: str
    duration_days: int
    type: str = "Holiday"


def _default_holidays() -> list[Holiday]:
    # ponytail: built from _UW_HOLIDAYS — do not hand-copy a second list
    return [
        Holiday(name=n, start=s, duration_days=d) for n, s, d in _UW_HOLIDAYS
    ]


class AshraeZone(BaseModel):
    area_m2: float
    space_type: str


class LoadsAshrae(BaseModel):
    zones: list[AshraeZone]


class HvacSpec(BaseModel):
    majority_air_terminal: str = "AirTerminal:SingleDuct:VAV:NoReheat"


class LoadsCalibrated(BaseModel):
    people_per_m2: float
    lights_w_per_m2: float
    equip_w_per_m2: float
    people_frac_radiant: float = 0.3
    lights_frac_radiant: float = 0.0
    lights_frac_visible: float = 0.0
    lights_return_air: float = 0.0
    equip_frac_radiant: float = 0.0
    equip_frac_latent: float = 0.0
    equip_frac_lost: float = 0.0
    has_people: bool = True
    has_lights: bool = True
    has_equip: bool = True


class LoadSchedules(BaseModel):
    package: Literal["ev3_calibrated"] = "ev3_calibrated"


class Step1Payload(BaseModel):
    geometry: Geometry
    holidays: list[Holiday] = Field(default_factory=_default_holidays)


class Step2Payload(Step1Payload):
    loads_ashrae: LoadsAshrae
    hvac: HvacSpec = Field(default_factory=HvacSpec)


class Step3Payload(Step1Payload):
    loads_calibrated: LoadsCalibrated
    hvac: HvacSpec = Field(default_factory=HvacSpec)
    schedules: LoadSchedules = Field(
        default_factory=lambda: LoadSchedules(package="ev3_calibrated")
    )
    holidays: list[Holiday] = Field(default_factory=list)  # override UW default
