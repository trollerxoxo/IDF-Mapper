"""Parity: CLI map-stepN(ev3, 6A) == map_from_payload(examples) == API."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from idf_mod.payload_from_source import payload_from_source
from idf_mod.service import MappingService

FIXTURES = Path(__file__).parent / "fixtures"
EV3 = FIXTURES / "ev3.idf"
DOE6A = FIXTURES / "6A.idf"
EXAMPLES = Path(__file__).resolve().parents[1] / "examples"


def _norm(text: str) -> str:
    return text.replace("\r\n", "\n").replace("\r", "\n")


def _cli_flags(step: int) -> dict:
    return {
        "skip_loads": step == 1,
        "skip_hvac": step == 1,
        "skip_schedules": step != 3,
    }


@pytest.mark.parametrize("step", [1, 2, 3])
def test_examples_match_payload_from_source(step: int):
    expected = json.loads(
        (EXAMPLES / f"ev3_step{step}.json").read_text(encoding="utf-8")
    )
    got = payload_from_source(EV3, step=step).model_dump()
    assert got == expected


@pytest.mark.parametrize("step", [1, 2, 3])
def test_map_from_payload_matches_map_footprint(step: int, tmp_path: Path):
    svc = MappingService()
    cli_out = tmp_path / f"cli_step{step}.idf"
    payload_out = tmp_path / f"payload_step{step}.idf"

    svc.map_footprint(EV3, DOE6A, cli_out, **_cli_flags(step))

    payload = json.loads(
        (EXAMPLES / f"ev3_step{step}.json").read_text(encoding="utf-8")
    )
    svc.map_from_payload(payload, template="6A", output_path=payload_out, step=step)

    cli_text = _norm(cli_out.read_text(encoding="utf-8"))
    payload_text = _norm(payload_out.read_text(encoding="utf-8"))
    assert payload_text == cli_text


@pytest.mark.parametrize("step", [1, 2, 3])
def test_api_matches_cli(step: int, tmp_path: Path):
    pytest.importorskip("fastapi")
    from fastapi.testclient import TestClient

    from idf_mod.api import app

    svc = MappingService()
    cli_out = tmp_path / f"cli_step{step}.idf"
    svc.map_footprint(EV3, DOE6A, cli_out, **_cli_flags(step))
    cli_text = _norm(cli_out.read_text(encoding="utf-8"))

    payload = json.loads(
        (EXAMPLES / f"ev3_step{step}.json").read_text(encoding="utf-8")
    )
    client = TestClient(app)
    resp = client.post(f"/map/step{step}?template=6A", json=payload)
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert "job_id" in body and "download_url" in body

    dl = client.get(body["download_url"])
    assert dl.status_code == 200
    assert _norm(dl.text) == cli_text
