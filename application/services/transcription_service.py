"""Transcription coordinator shared by the GUI, CLI, and API.

Validates media inputs, resolves the backend through ``TranscriptionRegistry``,
and converts results to ``SubtitleItem``/SRT/VTT via ``SubtitleService`` so
transcription flows into Analytics, QA, cleaning, translation, and burn-in.
"""

import os
import threading
from typing import List, Optional, Sequence, cast

from ..logging_setup import get_logger
from .config_service import ConfigService
from .subtitle_service import SubtitleItem, SubtitleService
from .transcription_cohere import MODEL_ID
from .transcription_models import TranscriptionResult
from .transcription_providers import (
    ProgressCallback,
    TranscriptionConfig,
    TranscriptionError,
    TranscriptionFormatError,
    TranscriptionInvalidFileError,
    TranscriptionProvider,
    TranscriptionRegistry,
)

logger = get_logger("transcription")

VIDEO_EXTENSIONS = {".mp4", ".mkv", ".webm", ".mov", ".avi", ".m4v", ".mpg", ".mpeg"}
AUDIO_EXTENSIONS = {
    ".mp3",
    ".wav",
    ".m4a",
    ".ogg",
    ".oga",
    ".opus",
    ".flac",
    ".aac",
    ".wma",
}
MEDIA_EXTENSIONS = VIDEO_EXTENSIONS | AUDIO_EXTENSIONS

PROVIDER_ENV_VAR = "SRT4U_TRANSCRIPTION_PROVIDER"
DEFAULT_PROVIDER = "cohere"


class TranscriptionService:
    """Backend-agnostic transcription entry point (no heavy imports here)."""

    def __init__(
        self,
        config_service: Optional[ConfigService] = None,
        subtitle_service: Optional[SubtitleService] = None,
    ) -> None:
        self.config_service = config_service
        self.subtitle_service = subtitle_service or SubtitleService()

    @staticmethod
    def default_provider() -> str:
        return (
            os.environ.get(PROVIDER_ENV_VAR, DEFAULT_PROVIDER).strip()
            or DEFAULT_PROVIDER
        )

    @staticmethod
    def validate_media(media_path: str) -> str:
        """Return the lowercase extension or raise a normalized error."""
        if not media_path or not os.path.isfile(media_path):
            raise TranscriptionInvalidFileError(
                f"media file not found: {media_path or '(empty)'}"
            )
        suffix = os.path.splitext(media_path)[1].lower()
        if suffix not in MEDIA_EXTENSIONS:
            raise TranscriptionFormatError(
                f"unsupported media format: {suffix or '(no extension)'} "
                f"(supported: {', '.join(sorted(MEDIA_EXTENSIONS))})"
            )
        return suffix

    def check_available(self, provider_name: Optional[str] = None) -> str:
        """Resolve the provider and fail clearly when its backend is missing."""
        name = (provider_name or self.default_provider()).strip() or DEFAULT_PROVIDER
        provider = TranscriptionRegistry.get(name, self.config_service)
        if not provider.is_available():
            raise TranscriptionError(
                f"provider '{name}' is not available on this machine"
            )
        return name

    def transcribe_file(
        self,
        media_path: str,
        *,
        provider_name: Optional[str] = None,
        model: Optional[str] = None,
        language: Optional[str] = None,
        device: Optional[str] = None,
        beam_size: Optional[int] = None,
        temperature: Optional[float] = None,
        vad_filter: bool = False,
        hotwords_enabled: Optional[bool] = None,
        hotword_domains: Optional[Sequence[str]] = None,
        progress_callback: Optional[ProgressCallback] = None,
        cancel_event: Optional[threading.Event] = None,
    ) -> TranscriptionResult:
        self.validate_media(media_path)
        name = (provider_name or self.default_provider()).strip() or DEFAULT_PROVIDER
        provider = TranscriptionRegistry.get(name, self.config_service)
        if hotwords_enabled is None:
            hotwords_enabled = bool(self._config_value("hotwords_enabled", True))
        if hotword_domains is None:
            configured = self._config_value("hotword_domains", ())
            hotword_domains = (
                tuple(str(item) for item in configured)
                if isinstance(configured, (list, tuple))
                else ()
            )
        config = TranscriptionConfig(
            model=model or self._default_model(provider),
            language=language or "auto",
            device=device or "auto",
            beam_size=beam_size,
            temperature=temperature,
            vad_filter=vad_filter,
            hotwords_enabled=hotwords_enabled,
            hotword_domains=tuple(hotword_domains),
        )
        return cast(
            TranscriptionResult,
            provider.transcribe(
                media_path,
                config,
                progress_callback=progress_callback,
                cancel_event=cancel_event,
            ),
        )

    def to_subtitle_items(self, result: TranscriptionResult) -> List[SubtitleItem]:
        return result.to_subtitle_items()

    def render(self, result: TranscriptionResult, output_format: str = "srt") -> str:
        """Format transcription cues reusing the existing subtitle formatters."""
        fmt = (output_format or "srt").lower().lstrip(".")
        if fmt not in {"srt", "vtt", "ass"}:
            raise TranscriptionError(
                f"unsupported output format: {output_format} (use srt, vtt or ass)"
            )
        return self.subtitle_service.format_output(self.to_subtitle_items(result), fmt)

    def _config_value(self, key: str, default: object) -> object:
        # Settings-backed defaults follow the configured model pattern:
        # an unreadable value falls back instead of failing the run.
        if self.config_service is None:
            return default
        try:
            return self.config_service.get(key, default)
        except Exception:  # noqa: BLE001
            logger.debug("Could not read the configured %s; using default", key)
            return default

    def _default_model(self, provider: Optional[TranscriptionProvider] = None) -> str:
        # A single-model provider (Cohere) has exactly one possible default.
        if provider is not None:
            models = provider.supported_models()
            if len(models) == 1:
                return models[0]
        if self.config_service is not None:
            try:
                value = str(
                    self.config_service.get("transcription_model", MODEL_ID)
                ).strip()
                if value:
                    return value
            except Exception:  # noqa: BLE001
                logger.debug(
                    "Could not read the configured transcription model; "
                    "using the Cohere model"
                )
        return MODEL_ID
