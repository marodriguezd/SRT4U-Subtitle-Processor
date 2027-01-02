"""Transcribe endpoint: slow local transcription runs as a JobManager job."""

from typing import Annotated, Optional, cast

from fastapi import APIRouter, File, Form, HTTPException, Request, UploadFile

from ...services.history_store import HistoryStore
from ...services.transcription_cohere import COHERE_MODELS, MODEL_ID
from ...services.transcription_providers import TranscriptionError
from ...services.transcription_service import MEDIA_EXTENSIONS, TranscriptionService
from ..deps import remove_temp, safe_detail, sanitize_upload_filename, save_upload
from ..jobs import JobError, JobManager
from ..schemas import JobCreatedResponse, TranscriptionResultModel

router = APIRouter(tags=["transcribe"])

TRANSCRIBE_MAX_BYTES = 500 * 1024 * 1024

_transcribe_note = (
    "Local transcription can take time: queues a local job "
    "polled at /jobs/{id}. The cohere provider downloads its pinned CrispASR "
    "runtime and model once on first use. "
    "The 202 response announces the requested model and its approximate "
    "one-time download size (model/model_size) before any download; the "
    "model is downloaded once from Hugging Face if it is not cached. "
    "User media is never sent to external services."
)


def _jobs_from(request: Request) -> JobManager:
    return cast(JobManager, request.app.state.jobs)


def _validate_media_extension(filename: Optional[str]) -> str:
    from pathlib import Path

    suffix = Path(filename or "").suffix.lower()
    if suffix not in MEDIA_EXTENSIONS:
        raise HTTPException(
            status_code=400,
            detail=f"unsupported media format: {suffix or '(no extension)'}",
        )
    return suffix


@router.post(
    "/transcribe",
    response_model=JobCreatedResponse,
    status_code=202,
    summary="Transcribe audio/video (job)",
    description=_transcribe_note,
)
async def transcribe(
    request: Request,
    file: UploadFile = File(  # noqa: B008
        description="Audio or video file (mp4, mkv, mp3, wav, ...)"
    ),
    provider: Annotated[
        str, Form(description="Transcription provider: cohere")
    ] = "cohere",  # noqa: B008
    model: Annotated[str, Form(description="cohere-transcribe-2-nano")] = MODEL_ID,  # noqa: B008
    language: Annotated[str, Form(description="Language code or auto")] = "auto",  # noqa: B008
    output_format: Annotated[str, Form(description="srt, vtt or ass")] = "srt",  # noqa: B008
    device: Annotated[str, Form(description="auto, cpu, or cuda")] = "auto",  # noqa: B008
) -> JobCreatedResponse:
    suffix = _validate_media_extension(file.filename)
    if provider != "cohere":
        raise HTTPException(
            status_code=422,
            detail=f"unsupported provider: {provider} (supported: cohere)",
        )
    catalogue = COHERE_MODELS
    if model not in catalogue:
        raise HTTPException(
            status_code=422,
            detail=f"unsupported model: {model} (supported: {', '.join(catalogue)})",
        )
    if output_format not in {"srt", "vtt", "ass"}:
        raise HTTPException(
            status_code=422, detail="output_format must be srt, vtt or ass"
        )
    if device not in {"auto", "cpu", "cuda"}:
        raise HTTPException(status_code=422, detail="device must be auto, cpu, or cuda")
    tmp_path = await save_upload(file, suffix, max_bytes=TRANSCRIBE_MAX_BYTES)
    filename = sanitize_upload_filename(file.filename, f"input{suffix}")

    def _work() -> dict:
        try:
            service = TranscriptionService()
            try:
                service.check_available(provider)
            except TranscriptionError as exc:
                raise JobError(safe_detail(exc)) from exc

            # No progress stream is exposed by the jobs contract, so the
            # backend runs without a callback instead of discarding payloads.
            result = service.transcribe_file(
                str(tmp_path),
                provider_name=provider,
                model=model,
                language=language,
                device=device,
            )
            content = service.render(result, output_format)
            try:
                with HistoryStore() as store:
                    store.record_transcription_result(
                        result, file_path=filename, file_format=output_format
                    )
            except Exception as exc:  # noqa: BLE001
                from ...logging_setup import get_logger

                get_logger("api").warning(
                    "Could not record the transcription (%s)", type(exc).__name__
                )
            payload = TranscriptionResultModel(
                output_content=content,
                output_format=output_format,
                language=result.language,
                processed_items_count=len(result.segments),
                metrics=(
                    result.metrics.to_dict()  # type: ignore[arg-type]
                    if result.metrics is not None
                    else None
                ),
                backend_mismatch=result.metadata.get("backend_mismatch"),
                backend_declarations=result.metadata.get("backend_declarations"),
                language_switches=result.metadata.get("language_switches"),
                language_oscillation_warning=result.metadata.get(
                    "language_oscillation_warning"
                ),
                hotword_fires=result.metadata.get("hotword_fires"),
                hotword_fire_count=result.metadata.get("hotword_fire_count"),
            )
            return payload.model_dump(mode="json")
        except TranscriptionError as exc:
            raise JobError(safe_detail(exc)) from exc
        except (OSError, UnicodeError, ValueError) as exc:
            raise JobError(safe_detail(exc)) from exc
        finally:
            remove_temp(tmp_path)

    try:
        job_id = _jobs_from(request).submit(
            "transcription", _work, on_drop=lambda: remove_temp(tmp_path)
        )
    except Exception:
        remove_temp(tmp_path)
        raise
    model_size, _description = catalogue[model]
    return JobCreatedResponse(
        job_id=job_id, status="queued", model=model, model_size=model_size
    )
