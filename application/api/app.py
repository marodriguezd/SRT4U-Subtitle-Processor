"""Local SRT4U REST API: a thin HTTP interface over application services.

GUI, CLI and API share the same ``SubtitleService`` / ``TranslationService`` /
``HistoryStore`` core. No business logic lives in the routes; the domain never
imports FastAPI.
"""

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Any

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse

from .jobs import JobManager, JobQueueFullError
from .routes import (
    analyze,
    benchmarks,
    health,
    history,
    jobs,
    pipeline,
    qa,
    transcribe,
    translate,
)
from .schemas import (
    APP_VERSION,
    PipelineResultModel,
    ProcessResultModel,
    TranscriptionResultModel,
    TranslationResultModel,
)

API_PREFIX = "/api/v1"


def create_app(job_manager: JobManager | None = None) -> FastAPI:
    """Application factory (a fresh JobManager per app unless given)."""

    @asynccontextmanager
    async def lifespan(application: FastAPI) -> AsyncIterator[None]:
        """Always release the job pool: it owns real worker threads."""
        try:
            yield
        finally:
            application.state.jobs.shutdown()

    app = FastAPI(
        lifespan=lifespan,
        title="SRT4U Subtitle Processor",
        description=(
            "Local REST API over the existing SRT4U core: analysis, QA, "
            "translation, processing and history. Local use only, no authentication."
        ),
        version=APP_VERSION,
    )
    app.state.jobs = job_manager if job_manager is not None else JobManager()

    @app.exception_handler(JobQueueFullError)
    async def _queue_full(request: Request, exc: JobQueueFullError) -> JSONResponse:  # noqa: ANN001, ANN202
        return JSONResponse(
            status_code=503,
            content={"detail": "job queue is full, please retry later"},
            headers={"Retry-After": "30"},
        )

    @app.exception_handler(Exception)
    async def _unhandled(request: Request, exc: Exception) -> JSONResponse:  # noqa: ANN001, ANN202
        from .deps import logger as api_logger

        api_logger.error("Unhandled API error (%s)", type(exc).__name__)
        return JSONResponse(status_code=500, content={"detail": "internal error"})

    for module in (
        health,
        analyze,
        qa,
        translate,
        transcribe,
        pipeline,
        history,
        benchmarks,
        jobs,
    ):
        app.include_router(module.router, prefix=API_PREFIX)

    # Job payloads are plain dicts, so FastAPI cannot infer their shape; extend
    # the schema with the job-result models. Runtime responses stay dicts.
    original_openapi = app.openapi
    job_result_models = (
        ProcessResultModel,
        TranslationResultModel,
        TranscriptionResultModel,
        PipelineResultModel,
    )

    def openapi_with_result_models() -> dict[str, Any]:  # noqa: ANN202
        schema = original_openapi()
        components = schema.setdefault("components", {}).setdefault("schemas", {})
        for model in job_result_models:
            if model.__name__ not in components:
                model_schema = model.model_json_schema(
                    ref_template="#/components/schemas/{model}"
                )
                definitions = model_schema.pop("$defs", {})
                components.setdefault(model.__name__, model_schema)
                for name, sub_schema in definitions.items():
                    components.setdefault(name, sub_schema)
        job_status = components.setdefault("JobStatusResponse", {})
        job_status.setdefault("properties", {})["result"] = {
            "description": (
                "Job payload; shape depends on `operation`: `process` → "
                "ProcessResultModel (includes `parse_issues`), `translate` → "
                "TranslationResultModel, `transcription` → "
                "TranscriptionResultModel, `pipeline` → pipeline result object "
                "(success/stages/parse_issues/…)."
            ),
            "anyOf": [{"type": "null"}]
            + [
                {"$ref": f"#/components/schemas/{model.__name__}"}
                for model in job_result_models
            ],
        }
        return schema

    app.openapi = openapi_with_result_models  # type: ignore[method-assign]
    return app


app = create_app()
