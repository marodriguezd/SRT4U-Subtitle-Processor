"""Whisper transcription backend over ``faster-whisper`` (optional dependency).

Why faster-whisper: pip-installable on Windows/Linux/macOS, fast on CPU via
CTranslate2 (``int8``), optional CUDA acceleration, and no torch-sized
dependency like ``openai-whisper``. The import is lazy so the base product
works without it; absence surfaces as ``TranscriptionNotInstalledError``.

Privacy: fully local inference, no network calls besides the one-time model
download from Hugging Face (announced to the user before running).
"""

import math
import os
import threading
import time
from typing import Any, Dict, List, Optional

from ..logging_setup import get_logger
from .config_service import ConfigService
from .transcription_models import (
    TranscriptionMetrics,
    TranscriptionResult,
    TranscriptionSegment,
)
from .transcription_providers import (
    ProgressCallback,
    TranscriptionCancelledError,
    TranscriptionConfig,
    TranscriptionError,
    TranscriptionFFmpegError,
    TranscriptionInvalidFileError,
    TranscriptionMemoryError,
    TranscriptionModelError,
    TranscriptionNotInstalledError,
    TranscriptionProvider,
    TranscriptionRegistry,
    TranscriptionUnknownError,
)

logger = get_logger("transcription")

INSTALL_HINT = "transcription unavailable: install the extra with python -m pip install '.[transcription]'"

#: Model -> (approx. download size, short description). Sizes are indicative
#: for the default quantized checkpoints and are shown before any download.
WHISPER_MODELS = {
    "tiny": ("~75 MB", "minimum, fast, low quality"),
    "base": ("~145 MB", "lightweight, acceptable quality"),
    "small": ("~465 MB", "recommended balance"),
    "medium": ("~1.5 GB", "better quality, slower"),
    "large-v3": ("~3 GB", "maximum quality, slow, more RAM"),
    "turbo": ("~1.6 GB", "fast with good quality"),
}

#: Model -> Hugging Face repository that faster-whisper resolves the size
#: name to (see ``faster_whisper.utils._MODELS``). ``turbo`` is the one
#: exception to the Systran namespace: it resolves to the mobiuslabsgmbh
#: repository (now also shown as dropbox-dash on the Hub).
WHISPER_MODEL_REPOS = {
    "tiny": "Systran/faster-whisper-tiny",
    "base": "Systran/faster-whisper-base",
    "small": "Systran/faster-whisper-small",
    "medium": "Systran/faster-whisper-medium",
    "large-v3": "Systran/faster-whisper-large-v3",
    "turbo": "mobiuslabsgmbh/faster-whisper-large-v3-turbo",
}

#: Model -> pinned Hugging Face revision (commit SHA of the repository
#: HEAD, verified against the Hub API at https://huggingface.co/api/models/
#: on 2026-12-10). Passing the size name alone would download whatever
#: ``main`` points to at download time; the pin makes the one-time download
#: reproducible and auditable.
WHISPER_MODEL_REVISIONS = {
    "tiny": "d90ca5fe260221311c53c58e660288d3deb8d356",
    "base": "ebe41f70d5b6dfa9166e2c581c45c9c0cfc57b66",
    "small": "536b0662742c02347bc0e980a01041f333bce120",
    "medium": "08e178d48790749d25932bbc082711ddcfdfbc4f",
    "large-v3": "edaa852ec7e145841d8ffdb056a99866b5f0a478",
    "turbo": "0a363e9161cbc7ed1431c9597a8ceaf0c4f78fcf",
}


def model_revision(model: str) -> Optional[str]:
    """Return the pinned Hugging Face revision for ``model``, if any."""
    return WHISPER_MODEL_REVISIONS.get(model)


def _load_faster_whisper() -> Optional[Any]:
    try:
        from faster_whisper import WhisperModel

        return WhisperModel
    except ImportError, OSError, RuntimeError, AttributeError:
        return None


class WhisperProvider(TranscriptionProvider):
    """Local Whisper transcription via faster-whisper."""

    name = "whisper"

    def __init__(self, config_service: Optional[ConfigService] = None) -> None:
        self.config_service = config_service
        self._model = None
        self._model_key: Optional[tuple] = None
        self._model_lock = threading.Lock()

    def is_available(self) -> bool:
        return _load_faster_whisper() is not None

    def _load_model(
        self, WhisperModel: Any, config: TranscriptionConfig, device: str
    ) -> Any:
        """Load the model for ``device``, reusing the previous load.

        Constructing a model parses the full weight set, so the provider
        keeps the last one: a batch over N files pays the load once. Only
        one slot is kept — each model occupies hundreds of MB. A failed
        load never poisons the slot.
        """
        compute_type = "int8" if device == "cpu" else "float16"
        key = (config.model, device, compute_type)
        with self._model_lock:
            if self._model is not None and self._model_key == key:
                return self._model
            model = WhisperModel(
                config.model,
                device=device,
                compute_type=compute_type,
                download_root=os.environ.get("SRT4U_WHISPER_MODEL_DIR") or None,
                revision=model_revision(config.model),
            )
            self._model = model
            self._model_key = key
            return model

    def supported_models(self) -> List[str]:
        return list(WHISPER_MODELS)

    @staticmethod
    def model_info(model: str) -> str:
        size, description = WHISPER_MODELS.get(model, ("unknown size", "model"))
        return f"'{model}' ({size}, {description})"

    def transcribe(
        self,
        media_path: str,
        config: TranscriptionConfig,
        *,
        progress_callback: Optional[ProgressCallback] = None,
        cancel_event: Optional[threading.Event] = None,
    ) -> TranscriptionResult:
        WhisperModel = _load_faster_whisper()
        if WhisperModel is None:
            raise TranscriptionNotInstalledError(INSTALL_HINT)
        if not media_path or not os.path.isfile(media_path):
            raise TranscriptionInvalidFileError(
                f"media file not found: {media_path or '(empty)'}"
            )
        if config.model not in WHISPER_MODELS:
            raise TranscriptionModelError(
                f"unsupported model: {config.model} "
                f"(supported: {', '.join(WHISPER_MODELS)})"
            )
        if cancel_event is not None and cancel_event.is_set():
            raise TranscriptionCancelledError("transcription cancelled")

        device = self._resolve_device(config.device)
        size, _ = WHISPER_MODELS[config.model]
        logger.info(
            "Transcribing '%s' with whisper/%s on %s "
            "(model %s is downloaded once if not cached)",
            os.path.basename(media_path),
            config.model,
            device,
            size,
        )
        started = time.perf_counter()
        try:
            model = self._load_model(WhisperModel, config, device)
        except Exception as exc:
            if (
                device == "cuda"
                and (config.device or "auto").strip().casefold() == "auto"
            ):
                logger.warning(
                    "CUDA initialization failed for model '%s'; falling back to CPU (%s)",
                    config.model,
                    type(exc).__name__,
                )
                device = "cpu"
                try:
                    model = self._load_model(WhisperModel, config, device)
                except Exception as cpu_exc:
                    raise _normalize_error(cpu_exc, config.model) from cpu_exc
            else:
                raise _normalize_error(exc, config.model) from exc
        try:
            options: Dict[str, Any] = {
                "language": config.normalized_language(),
                "task": "transcribe",
                "vad_filter": config.vad_filter,
            }
            if config.beam_size is not None:
                options["beam_size"] = config.beam_size
            if config.temperature is not None:
                options["temperature"] = config.temperature
            raw_segments, info = model.transcribe(media_path, **options)
            language = getattr(info, "language", None) or (
                config.normalized_language() or "auto"
            )
            media_duration_ms = _optional_ms(getattr(info, "duration", None))
            segments: List[TranscriptionSegment] = []
            for position, raw in enumerate(raw_segments, 1):
                if cancel_event is not None and cancel_event.is_set():
                    raise TranscriptionCancelledError("transcription cancelled")
                text = (getattr(raw, "text", "") or "").strip()
                if not text:
                    continue
                start_ms = int(float(getattr(raw, "start", 0.0)) * 1000)
                end_ms = int(float(getattr(raw, "end", 0.0)) * 1000)
                segments.append(
                    TranscriptionSegment(
                        index=position,
                        start_ms=max(0, start_ms),
                        end_ms=end_ms,
                        text=text,
                    )
                )
                if progress_callback is not None:
                    payload: dict = {
                        "segments": len(segments),
                        "end_ms": end_ms,
                    }
                    if media_duration_ms:
                        payload["ratio"] = min(1.0, end_ms / media_duration_ms)
                    progress_callback("transcribing", payload)
        except TranscriptionError:
            raise
        except Exception as exc:
            raise _normalize_error(exc, config.model) from exc
        processing_ms = int((time.perf_counter() - started) * 1000)
        metrics = TranscriptionMetrics.build(
            provider=self.name,
            model=config.model,
            source_language=language,
            segments=segments,
            media_duration_ms=media_duration_ms,
            processing_duration_ms=processing_ms,
            device=device,
        )
        return TranscriptionResult(
            segments=segments,
            language=language,
            duration_ms=media_duration_ms,
            model=config.model,
            provider=self.name,
            processing_time_ms=processing_ms,
            success=True,
            metrics=metrics,
            metadata={"device": device},
        )

    @staticmethod
    def _resolve_device(device: str) -> str:
        value = (device or "auto").strip().casefold()
        if value in {"cpu", "cuda"}:
            return value
        if value != "auto":
            raise TranscriptionError(
                f"unsupported device: {device} (use auto, cpu or cuda)"
            )
        WhisperModel = _load_faster_whisper()
        if WhisperModel is not None:
            try:
                import ctranslate2

                if ctranslate2.get_cuda_device_count() > 0:
                    return "cuda"
            except Exception:  # noqa: BLE001
                logger.debug("CUDA probe failed; assuming CPU-only transcription")
        return "cpu"


def _optional_ms(seconds: object) -> Optional[int]:
    try:
        value = float(seconds)  # type: ignore[arg-type]
    except TypeError, ValueError:
        return None
    if not math.isfinite(value) or value <= 0:
        return None
    return int(value * 1000)


def _normalize_error(exc: Exception, model: str) -> TranscriptionError:
    if isinstance(exc, TranscriptionError):
        return exc
    message = str(exc)
    lowered = message.casefold()
    if "ffmpeg" in lowered or "ffprobe" in lowered:
        return TranscriptionFFmpegError(
            "FFmpeg is unavailable or could not read the file "
            "(install FFmpeg and retry)"
        )
    if (
        "out of memory" in lowered
        or "memory" in lowered
        and ("cuda" in lowered or "alloc" in lowered)
    ):
        return TranscriptionMemoryError(
            f"not enough memory for model '{model}'; "
            "try a smaller model (tiny/base/small) or close other applications"
        )
    if "no such file" in lowered or "not found" in lowered and "model" not in lowered:
        return TranscriptionInvalidFileError("invalid or unreadable media file")
    if "model" in lowered and (
        "not found" in lowered
        or "download" in lowered
        or "401" in lowered
        or "403" in lowered
    ):
        return TranscriptionModelError(
            f"model '{model}' is not available "
            f"(supported: {', '.join(WHISPER_MODELS)}); "
            "check your connection the first time; the model is downloaded once"
        )
    logger.warning("Whisper failed (%s)", type(exc).__name__)
    return TranscriptionUnknownError(
        f"whisper: unexpected error ({type(exc).__name__})"
    )


TranscriptionRegistry.register("whisper", WhisperProvider)
