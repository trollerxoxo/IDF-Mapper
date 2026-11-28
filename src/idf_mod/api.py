"""Swagger-ready FastAPI demo: JSON payload → DOE template → IDF download."""

from __future__ import annotations

import json
import tempfile
import uuid
from pathlib import Path
from typing import Annotated, Any

from fastapi import Body, FastAPI, HTTPException, Query
from fastapi.responses import FileResponse

from idf_mod.schemas import Step1Payload, Step2Payload, Step3Payload
from idf_mod.service import MappingService

_EXAMPLES = Path(__file__).resolve().parents[2] / "examples"
_TEMPLATES = Path(__file__).resolve().parent / "templates"
_JOBS = Path(tempfile.gettempdir()) / "idf_mod_jobs"
_JOBS.mkdir(parents=True, exist_ok=True)

_DEFAULT_TEMPLATE = sorted(_TEMPLATES.glob("*.idf"))[0].stem


def _load_example(step: int) -> dict[str, Any]:
    matches = sorted(_EXAMPLES.glob(f"*_step{step}.json"))
    if not matches:
        raise FileNotFoundError(f"No example JSON for step {step} under {_EXAMPLES}")
    return json.loads(matches[0].read_text(encoding="utf-8"))


def _body_example(step: int):
    return Body(
        openapi_examples={
            "default": {
                "summary": "CLI golden path",
                "value": _load_example(step),
            }
        }
    )


app = FastAPI(
    title="IDF Mapper",
    description=(
        "Map JSON building facts onto a DOE template (no source IDF). "
        "Swagger defaults match the CLI map-stepN golden path."
    ),
    version="0.2.0",
)


def _plan_summary(plan) -> list[dict[str, Any]]:
    return [
        {
            "story": sc.story_index,
            "sx": sc.sx,
            "sy": sc.sy,
            "source_width": sc.source.width,
            "source_depth": sc.source.depth,
            "template_width": sc.template.width,
            "template_depth": sc.template.depth,
        }
        for sc in plan.scales
    ]


def _run_step(
    step: int,
    payload: Step1Payload | Step2Payload | Step3Payload,
    template: str,
):
    job_id = uuid.uuid4().hex
    out = _JOBS / f"{job_id}.idf"
    result = MappingService().map_from_payload(
        payload, template=template, output_path=out, step=step
    )
    return {
        "job_id": job_id,
        "plan": _plan_summary(result.plan),
        "loads": result.loads,
        "download_url": f"/map/download/{job_id}",
    }


@app.post("/map/step1")
def map_step1(
    payload: Annotated[Step1Payload, _body_example(1)],
    template: str = Query(_DEFAULT_TEMPLATE, description="Shipped template name"),
):
    return _run_step(1, payload, template)


@app.post("/map/step2")
def map_step2(
    payload: Annotated[Step2Payload, _body_example(2)],
    template: str = Query(_DEFAULT_TEMPLATE, description="Shipped template name"),
):
    return _run_step(2, payload, template)


@app.post("/map/step3")
def map_step3(
    payload: Annotated[Step3Payload, _body_example(3)],
    template: str = Query(_DEFAULT_TEMPLATE, description="Shipped template name"),
):
    return _run_step(3, payload, template)


@app.get("/map/download/{job_id}")
def download(job_id: str):
    path = _JOBS / f"{job_id}.idf"
    if not path.is_file():
        raise HTTPException(status_code=404, detail="Unknown job_id")
    return FileResponse(
        path,
        media_type="text/plain",
        filename=f"{job_id}.idf",
    )
