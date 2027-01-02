"""End-to-end audiovisual pipeline reusing the existing SRT4U services.

MEDIA/SUBTITLE
→ transcription (TranscriptionService) → cleaning (SubtitleService)
→ analytics → QA → optional translation (TranslationService via
SubtitleService.translate_subtitles) → final analytics → final QA
→ export (SubtitleService.format_output) → optional burn-in (FFmpeg,
same recipe as VideoBurnerService).

No domain logic is duplicated: every stage delegates to the service that
already owns it. The pipeline only orchestrates, times, records, and
serializes. Cancellation is cooperative between stages (plus inside
transcription and burn-in); translation inherits the existing
never-raise/keep-original behavior of ``translate_subtitles``.
"""

import os
import threading
import time
from dataclasses import asdict, dataclass, field
from typing import Any, Callable, Dict, List, Optional, cast

from ..logging_setup import get_logger
from .atomic_write import atomic_write_text
from .config_service import ConfigService
from .subtitle_service import (
    SubtitleCancelledError,
    SubtitleItem,
    SubtitleService,
    read_subtitle_file,
)
from .transcription_cohere import COHERE_MODELS, MODEL_ID
from .transcription_models import TranscriptionResult
from .transcription_providers import (
    TranscriptionCancelledError,
    TranscriptionError,
)
from .transcription_service import (
    MEDIA_EXTENSIONS,
    VIDEO_EXTENSIONS,
    TranscriptionService,
)
from .translation_service import TranslationService

logger = get_logger("pipeline")

SUBTITLE_EXTENSIONS = {".srt", ".vtt", ".ass", ".ssa", ".txt"}
EXPORT_FORMATS = ("srt", "vtt", "ass")


def _same_file_path(first: str, second: str) -> bool:
    """Compare normalized paths and existing filesystem identities (hard links)."""
    if os.path.normcase(os.path.realpath(first)) == os.path.normcase(
        os.path.realpath(second)
    ):
        return True
    try:
        return os.path.samefile(first, second)
    except OSError:
        return False


STAGE_TRANSCRIBE = "transcription"
STAGE_PARSE = "parse"
STAGE_CLEAN = "cleaning"
STAGE_ANALYZE = "analytics"
STAGE_QA = "qa"
STAGE_TRANSLATE = "translation"
STAGE_ANALYZE_FINAL = "analytics_final"
STAGE_QA_FINAL = "qa_final"
STAGE_EXPORT = "export"
STAGE_BURN = "burn_in"

STATUS_OK = "ok"
STATUS_SKIPPED = "skipped"
STATUS_FAILED = "failed"
STATUS_CANCELLED = "cancelled"

ProgressCallback = Callable[[str, object], None]
BurnRunner = Callable[..., str]


class PipelineConfigError(Exception):
    """Invalid configuration or input; distinct from execution failures."""


class PipelineStageError(Exception):
    """Execution failure bound to a stage, carrying a stable error type."""

    def __init__(self, stage: str, error_type: str, message: str) -> None:
        super().__init__(message)
        self.stage = stage
        self.error_type = error_type


@dataclass
class PipelineConfig:
    """Explicit pipeline settings; ``validate`` separates config from run errors."""

    input_media: str
    output_subtitle: Optional[str] = None
    transcription_enabled: bool = True
    transcription_provider: str = "cohere"
    transcription_model: str = MODEL_ID
    transcription_language: str = "auto"
    transcription_device: str = "auto"
    clean_enabled: bool = True
    qa_enabled: bool = True
    qa_strict: bool = False
    translation_enabled: bool = False
    source_language: str = "auto"
    target_language: Optional[str] = None
    provider: str = "marian"
    max_retries: int = 0
    fallback_enabled: bool = True
    output_format: str = "srt"
    burn_in_enabled: bool = False
    output_video: Optional[str] = None
    burn_quality: str = "high"

    def validate(self) -> "PipelineConfig":
        source = self.input_media or ""
        if not source or not os.path.isfile(source):
            raise PipelineConfigError("input file not found or unreadable")
        suffix = os.path.splitext(source)[1].lower()
        if suffix not in MEDIA_EXTENSIONS and suffix not in SUBTITLE_EXTENSIONS:
            raise PipelineConfigError(
                f"unsupported input extension: {suffix or '(no extension)'}"
            )
        is_media = suffix in MEDIA_EXTENSIONS
        if is_media and not self.transcription_enabled:
            raise PipelineConfigError(
                "the input is audio/video but transcription is disabled"
            )
        if self.output_format not in EXPORT_FORMATS:
            raise PipelineConfigError(
                f"unsupported output format: {self.output_format} (use srt, vtt or ass)"
            )
        if self.translation_enabled and not (self.target_language or "").strip():
            raise PipelineConfigError(
                "target_language is required when translation is enabled"
            )
        if (
            isinstance(self.max_retries, bool)
            or not isinstance(self.max_retries, int)
            or self.max_retries < 0
        ):
            raise PipelineConfigError("max_retries must be a non-negative integer")
        if self.transcription_device not in {"auto", "cpu", "cuda"}:
            raise PipelineConfigError("transcription_device must be auto, cpu or cuda")
        if not (self.transcription_language or "").strip():
            raise PipelineConfigError("transcription_language cannot be empty")
        if not (self.source_language or "").strip():
            raise PipelineConfigError("source_language cannot be empty")
        if not (self.provider or "").strip():
            raise PipelineConfigError("provider cannot be empty")
        if self.transcription_provider != "cohere":
            raise PipelineConfigError(
                "unsupported transcription provider: "
                f"{self.transcription_provider} (supported: cohere)"
            )
        catalogue = COHERE_MODELS
        if (
            self.transcription_enabled
            and is_media
            and self.transcription_model not in catalogue
        ):
            raise PipelineConfigError(
                "unsupported transcription model: "
                f"{self.transcription_model} (supported: {', '.join(catalogue)})"
            )
        # L8: strict QA with QA disabled looks like a gate but is skipped;
        # reject the combination consistently across CLI/API/GUI.
        if self.qa_strict and not self.qa_enabled:
            raise PipelineConfigError(
                "qa_strict requires qa_enabled: strict QA cannot be enforced "
                "while the QA stage is disabled"
            )
        if self.burn_in_enabled:
            if not is_media or suffix not in VIDEO_EXTENSIONS:
                raise PipelineConfigError("burn-in requires a video as input")
            if not (self.output_video or "").strip():
                raise PipelineConfigError(
                    "output_video is required when burn-in is enabled"
                )
        elif self.output_video:
            raise PipelineConfigError("output_video requires burn-in to be enabled")

        if self.output_subtitle is not None and not self.output_subtitle.strip():
            raise PipelineConfigError("output_subtitle cannot be empty")

        subtitle_output = self.output_subtitle
        if subtitle_output is None:
            base, _ = os.path.splitext(source)
            subtitle_output = f"{base}_pipeline.{self.output_format}"
        if _same_file_path(source, subtitle_output) or (
            self.output_video and _same_file_path(source, self.output_video)
        ):
            raise PipelineConfigError("outputs cannot overwrite the input")
        if self.output_video and _same_file_path(subtitle_output, self.output_video):
            raise PipelineConfigError("video and subtitle outputs must be different")

        # Validation is side-effect free (S-6): directories are only created by
        # the stages that write, so a rejected run leaves no artifacts.
        return self

    def is_media_input(self) -> bool:
        return os.path.splitext(self.input_media)[1].lower() in MEDIA_EXTENSIONS


@dataclass
class PipelineStage:
    name: str
    status: str = STATUS_SKIPPED
    duration_ms: int = 0
    detail: Dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


@dataclass
class PipelineResult:
    """Structured outcome; JSON-safe via ``to_dict`` (no media bytes)."""

    success: bool = False
    cancelled: bool = False
    failed_stage: Optional[str] = None
    stages: List[PipelineStage] = field(default_factory=list)
    transcription_result: Optional[TranscriptionResult] = None
    translation_metrics: Optional[Any] = None
    # Actual translation failures (cues retaining original source text).
    # Distinct from translation_metrics.number_of_cues, which counts processed cues.
    translation_failures: int = 0
    analytics_before: Optional[Dict[str, Any]] = None
    qa_before: Optional[Dict[str, Any]] = None
    analytics_after: Optional[Dict[str, Any]] = None
    qa_after: Optional[Dict[str, Any]] = None
    cleaning: Dict[str, Any] = field(default_factory=dict)
    output_content: str = ""
    output_format: str = "srt"
    output_subtitle: Optional[str] = None
    output_video: Optional[str] = None
    total_duration_ms: int = 0
    media_duration_ms: Optional[int] = None
    # P1: advisory parser findings; they never flip ``success`` but must reach
    # the API/CLI/GUI/history.
    parse_issues: List[Dict[str, Any]] = field(default_factory=list)
    errors: List[Dict[str, str]] = field(default_factory=list)
    warnings: List[str] = field(default_factory=list)

    @property
    def stages_completed(self) -> int:
        return sum(1 for stage in self.stages if stage.status == STATUS_OK)

    def to_dict(self) -> Dict[str, Any]:
        metrics = self.translation_metrics
        return {
            "success": self.success,
            "cancelled": self.cancelled,
            "failed_stage": self.failed_stage,
            "stages": [stage.to_dict() for stage in self.stages],
            "stages_completed": self.stages_completed,
            "transcription": (
                self.transcription_result.to_dict()
                if self.transcription_result is not None
                else None
            ),
            "translation_metrics": (metrics.to_dict() if metrics is not None else None),
            "translation_failures": self.translation_failures,
            "analytics_before": self.analytics_before,
            "qa_before": self.qa_before,
            "analytics_after": self.analytics_after,
            "qa_after": self.qa_after,
            "cleaning": dict(self.cleaning),
            "output_content": self.output_content,
            "output_format": self.output_format,
            "output_subtitle": self.output_subtitle,
            "output_video": self.output_video,
            "total_duration_ms": self.total_duration_ms,
            "media_duration_ms": self.media_duration_ms,
            "parse_issues": list(self.parse_issues),
            "errors": list(self.errors),
            "warnings": list(self.warnings),
        }


class MediaPipeline:
    """Orchestrator; one instance per run (never shared across threads)."""

    def __init__(
        self,
        config_service: Optional[ConfigService] = None,
        transcription_service: Optional[TranscriptionService] = None,
        subtitle_service: Optional[SubtitleService] = None,
        burn_runner: Optional[BurnRunner] = None,
    ) -> None:
        self.config_service = config_service
        self.transcription_service = transcription_service or TranscriptionService(
            config_service
        )
        self.subtitle_service = subtitle_service or SubtitleService()
        self.burn_runner: BurnRunner = burn_runner or run_burn_in_sync

    def run(
        self,
        config: PipelineConfig,
        *,
        progress_callback: Optional[ProgressCallback] = None,
        cancel_event: Optional[threading.Event] = None,
    ) -> PipelineResult:
        config.validate()
        if cancel_event is not None and cancel_event.is_set():
            return PipelineResult(
                cancelled=True,
                output_format=config.output_format,
                stages=[PipelineStage(name=stage) for stage in STAGE_ORDER],
            )
        if config.output_subtitle is None:
            config.output_subtitle = self._default_output(config)
        result = PipelineResult(output_format=config.output_format)
        started = time.perf_counter()
        items: List[SubtitleItem] = []
        stages = STAGE_ORDER

        def emit(stage: str, payload: object = None) -> None:
            if progress_callback is not None:
                progress_callback(stage, payload if payload is not None else {})

        def check_cancel(stage: str) -> None:
            if cancel_event is not None and cancel_event.is_set():
                raise PipelineStageError(stage, "cancelled", "pipeline cancelled")

        try:
            for stage in stages:
                stage_started = time.perf_counter()
                emit(stage, {"state": "started"})
                stage_error: Optional[PipelineStageError] = None
                try:
                    check_cancel(stage)
                    if not self._is_applicable(stage, config):
                        self._close_stage(
                            result, stage, STATUS_SKIPPED, stage_started, {}
                        )
                        emit(stage, {"state": STATUS_SKIPPED})
                        continue
                    items, detail = self._run_stage(
                        stage, config, result, items, emit, cancel_event
                    )
                except PipelineStageError as exc:
                    stage_error = exc
                except Exception:
                    # Contract: run() returns a result, never raises: an
                    # unexpected stage failure is wrapped, detail logged.
                    logger.exception("Pipeline stage '%s' failed unexpectedly", stage)
                    stage_error = PipelineStageError(
                        stage, "internal_error", "stage failed unexpectedly"
                    )
                else:
                    stage_error = None
                if stage_error is not None:
                    self._close_stage(
                        result,
                        stage,
                        STATUS_CANCELLED
                        if stage_error.error_type == "cancelled"
                        else STATUS_FAILED,
                        stage_started,
                        {"error_type": stage_error.error_type},
                    )
                    if stage_error.error_type == "cancelled":
                        result.cancelled = True
                    else:
                        result.failed_stage = stage_error.stage
                    result.errors.append(
                        {
                            "stage": stage_error.stage,
                            "error_type": stage_error.error_type,
                            "message": str(stage_error),
                        }
                    )
                    emit(stage, {"state": result.stages[-1].status})
                    break
                self._close_stage(result, stage, STATUS_OK, stage_started, detail)
                emit(stage, {"state": STATUS_OK})
            else:
                result.success = True
        finally:
            result.total_duration_ms = int((time.perf_counter() - started) * 1000)
        return result

    @staticmethod
    def _is_applicable(stage: str, config: PipelineConfig) -> bool:
        if stage == STAGE_TRANSCRIBE:
            return config.is_media_input()
        if stage == STAGE_PARSE:
            return not config.is_media_input()
        if stage == STAGE_CLEAN:
            return config.clean_enabled
        if stage in {STAGE_QA, STAGE_QA_FINAL}:
            return config.qa_enabled
        if stage == STAGE_TRANSLATE:
            return config.translation_enabled
        if stage == STAGE_BURN:
            return config.burn_in_enabled
        return True

    def _close_stage(
        self,
        result: PipelineResult,
        stage: str,
        status: str,
        stage_started: float,
        detail: Dict[str, Any],
    ) -> None:
        for existing in result.stages:
            if existing.name == stage:
                existing.status = status
                existing.duration_ms = int((time.perf_counter() - stage_started) * 1000)
                existing.detail.update(detail)
                return
        result.stages.append(
            PipelineStage(
                name=stage,
                status=status,
                duration_ms=int((time.perf_counter() - stage_started) * 1000),
                detail=detail,
            )
        )

    def _run_stage(
        self,
        stage: str,
        config: PipelineConfig,
        result: PipelineResult,
        items: List[SubtitleItem],
        emit: Callable[[str, object], None],
        cancel_event: Optional[threading.Event],
    ) -> tuple:
        if stage == STAGE_TRANSCRIBE:
            return self._stage_transcribe(config, result, emit, cancel_event), {}
        if stage == STAGE_PARSE:
            return self._stage_parse(config, result), {}
        if stage == STAGE_CLEAN:
            return self._stage_clean(config, result, items), dict(result.cleaning)
        if stage == STAGE_ANALYZE:
            analytics, _ = self.subtitle_service.analyze_subtitles(
                items, file_format=config.output_format
            )
            result.analytics_before = analytics.to_dict()
            detail = {"subtitle_count": analytics.content.subtitle_count}
            return items, detail
        if stage == STAGE_QA:
            return self._stage_qa(config, result, items, before=True), {}
        if stage == STAGE_TRANSLATE:
            return (
                self._stage_translate(config, result, items, emit, cancel_event),
                {},
            )
        if stage == STAGE_ANALYZE_FINAL:
            analytics, _ = self.subtitle_service.analyze_subtitles(
                items, file_format=config.output_format
            )
            result.analytics_after = analytics.to_dict()
            detail = {"subtitle_count": analytics.content.subtitle_count}
            return items, detail
        if stage == STAGE_QA_FINAL:
            return self._stage_qa(config, result, items, before=False), {}
        if stage == STAGE_EXPORT:
            return self._stage_export(config, result, items), {
                "output_subtitle": result.output_subtitle
            }
        if stage == STAGE_BURN:
            return self._stage_burn(config, result, items, emit, cancel_event), {
                "output_video": result.output_video
            }
        raise PipelineStageError(stage, "unknown", f"unknown stage: {stage}")

    def _stage_transcribe(
        self,
        config: PipelineConfig,
        result: PipelineResult,
        emit: Callable[[str, object], None],
        cancel_event: Optional[threading.Event],
    ) -> List[SubtitleItem]:
        try:
            transcription = self.transcription_service.transcribe_file(
                config.input_media,
                provider_name=config.transcription_provider,
                model=config.transcription_model,
                language=config.transcription_language,
                device=config.transcription_device,
                progress_callback=lambda step, payload: emit(STAGE_TRANSCRIBE, payload),
                cancel_event=cancel_event,
            )
        except TranscriptionCancelledError:
            raise PipelineStageError(
                STAGE_TRANSCRIBE, "cancelled", "pipeline cancelled"
            ) from None
        except TranscriptionError as exc:
            raise PipelineStageError(
                STAGE_TRANSCRIBE, exc.error_type, str(exc)
            ) from exc
        result.transcription_result = transcription
        result.media_duration_ms = transcription.duration_ms
        return self.transcription_service.to_subtitle_items(transcription)

    def _stage_parse(
        self, config: PipelineConfig, result: PipelineResult
    ) -> List[SubtitleItem]:
        try:
            # BOM/UTF-16/CP1252 detection lives in ``read_subtitle_file``, so the
            # pipeline cannot re-introduce mojibake the GUI/CLI read correctly.
            content = read_subtitle_file(config.input_media)
            file_format = self.subtitle_service.detect_format(
                content, config.input_media
            )
            parsed = self.subtitle_service.parse_subtitles(content, file_format)
        except (OSError, UnicodeError, ValueError) as exc:
            raise PipelineStageError(
                STAGE_PARSE, "invalid_file", "could not read the subtitle"
            ) from exc

        if not parsed:
            raise PipelineStageError(
                STAGE_PARSE, "invalid_file", "the subtitle contains no cues"
            )
        # P1: keep the parser's structural findings alive for the result,
        # history and every presentation layer.
        issues = list(getattr(self.subtitle_service, "last_parse_issues", []) or [])
        if issues:
            result.parse_issues = [issue.to_dict() for issue in issues]
            result.warnings.append(
                f"parse: {len(issues)} block(s) not used "
                f"({', '.join(sorted({issue.kind for issue in issues}))})"
            )
        return parsed

    def _stage_clean(
        self,
        config: PipelineConfig,
        result: PipelineResult,
        items: List[SubtitleItem],
    ) -> List[SubtitleItem]:
        cleaned, _total, removed = self.subtitle_service.clean_subtitles(items)
        result.cleaning = {
            "lines_removed": removed,
            "items_before": len(items),
            "items_after": len(cleaned),
        }
        if removed:
            result.warnings.append(f"cleaning: {removed} lines removed")
        return cleaned

    def _stage_qa(
        self,
        config: PipelineConfig,
        result: PipelineResult,
        items: List[SubtitleItem],
        *,
        before: bool,
    ) -> List[SubtitleItem]:
        stage = STAGE_QA if before else STAGE_QA_FINAL
        report = self.subtitle_service.qa_subtitles(
            items, file_format=config.output_format
        )
        payload = report.to_dict()
        if before:
            result.qa_before = payload
        else:
            result.qa_after = payload
        gate = report.strict_passed if config.qa_strict else report.passed
        if not gate:
            if config.qa_strict:
                raise PipelineStageError(
                    stage,
                    "qa_failed",
                    f"Strict QA: {report.error_count} error(s), "
                    f"{report.warning_count} warning(s)",
                )
            result.warnings.append(
                f"QA: {report.error_count} error(s), {report.warning_count} warning(s)"
            )
        return items

    def _stage_translate(
        self,
        config: PipelineConfig,
        result: PipelineResult,
        items: List[SubtitleItem],
        emit: Callable[[str, object], None],
        cancel_event: Optional[threading.Event],
    ) -> List[SubtitleItem]:
        translation_service = TranslationService(
            self.config_service,
            max_retries=config.max_retries,
            fallbacks=None if config.fallback_enabled else {},
        )
        worker = SubtitleService(
            translation_service, batch_size=self.subtitle_service.batch_size
        )

        def _progress(step: str, payload: object) -> None:
            if cancel_event is not None and cancel_event.is_set():
                raise TranscriptionCancelledError("pipeline cancelled")
            emit(STAGE_TRANSLATE, payload)

        # An "auto" source resolves to the transcription's detected
        # language: local Marian cannot detect it on its own.
        source_language = config.source_language
        if source_language.strip().casefold() == "auto":
            transcription = result.transcription_result
            if transcription is not None and transcription.language:
                source_language = transcription.language
        try:
            translated = worker.translate_subtitles(
                items=items,
                target_language=config.target_language or "",
                source_language=source_language,
                engine=config.provider,
                parallel=False,
                progress_callback=_progress,
                cancel_event=cancel_event,
            )
        except TranscriptionCancelledError, SubtitleCancelledError:
            raise PipelineStageError(
                STAGE_TRANSLATE, "cancelled", "pipeline cancelled"
            ) from None
        metrics = worker.last_translation_metrics
        result.translation_metrics = metrics
        failures = worker.last_translation_failures
        result.translation_failures = failures or 0
        if (
            metrics is not None
            and not metrics.success
            and failures >= metrics.number_of_cues
        ):
            raise PipelineStageError(
                STAGE_TRANSLATE,
                metrics.error_type or "translation_error",
                f"translation failed ({metrics.error_type or 'unknown'})",
            )
        if failures:
            result.warnings.append(
                f"translation: {failures} cues kept the original text"
            )
        return translated

    def _stage_export(
        self,
        config: PipelineConfig,
        result: PipelineResult,
        items: List[SubtitleItem],
    ) -> List[SubtitleItem]:
        if not items:
            raise PipelineStageError(
                STAGE_EXPORT, "export_error", "nothing to export (0 cues)"
            )
        try:
            content = self.subtitle_service.format_output(items, config.output_format)
        except (ValueError, TypeError) as exc:
            raise PipelineStageError(
                STAGE_EXPORT, "export_error", "could not format the subtitle"
            ) from exc
        destination = config.output_subtitle or self._default_output(config)
        try:
            # L9: stage in a sibling temp and rename, so a failed write cannot
            # destroy the previous good file.
            atomic_write_text(destination, content, encoding="utf-8")
        except OSError as exc:
            raise PipelineStageError(
                STAGE_EXPORT, "export_error", "could not write the output file"
            ) from exc
        result.output_content = content
        result.output_subtitle = destination
        return items

    def _stage_burn(
        self,
        config: PipelineConfig,
        result: PipelineResult,
        items: List[SubtitleItem],
        emit: Callable[[str, object], None],
        cancel_event: Optional[threading.Event],
    ) -> List[SubtitleItem]:
        try:
            output = self.burn_runner(
                config.input_media,
                items,
                config.output_video or "",
                progress_callback=lambda payload: emit(STAGE_BURN, payload),
                cancel_event=cancel_event,
                quality=config.burn_quality,
            )
        except TranscriptionCancelledError:
            raise PipelineStageError(
                STAGE_BURN, "cancelled", "pipeline cancelled"
            ) from None
        except PipelineStageError:
            raise
        except Exception as exc:
            logger.error("Burn-in failed (%s)", type(exc).__name__)
            raise PipelineStageError(
                STAGE_BURN, "burn_in_error", "subtitle burn-in failed"
            ) from exc
        result.output_video = output
        return items

    @staticmethod
    def _default_output(config: PipelineConfig) -> str:
        base, _ = os.path.splitext(config.input_media)
        return f"{base}_pipeline.{config.output_format}"


STAGE_ORDER = (
    STAGE_TRANSCRIBE,
    STAGE_PARSE,
    STAGE_CLEAN,
    STAGE_ANALYZE,
    STAGE_QA,
    STAGE_TRANSLATE,
    STAGE_ANALYZE_FINAL,
    STAGE_QA_FINAL,
    STAGE_EXPORT,
    STAGE_BURN,
)


def run_burn_in_sync(
    video_path: str,
    items: List[SubtitleItem],
    output_path: str,
    *,
    progress_callback: Optional[Callable[[object], None]] = None,
    cancel_event: Optional[threading.Event] = None,
    quality: str = "high",
) -> str:
    """Headless burn-in: drives the same ``BurnInWorker`` the GUI uses.

    One implementation owns the FFmpeg command, the quality preset,
    progress parsing, cancellation and the D1 temp promotion; this
    wrapper only translates its signals into the pipeline's contract
    (return the output path, raise on failure or cancellation).
    Importing the burner requires PyQt6 (desktop extra): absence
    surfaces as a clear error.
    """
    try:
        from .video_burner_service import (
            BurnInOptions,
            BurnInWorker,
            VideoBurnerService,
            burn_destination_busy,
        )
    except ImportError as exc:
        raise PipelineStageError(
            STAGE_BURN, "burn_in_error", "burn-in requires the desktop extra (PyQt6)"
        ) from exc
    if not video_path or not os.path.isfile(video_path):
        raise PipelineStageError(STAGE_BURN, "burn_in_error", "input video not found")
    if not VideoBurnerService.get_ffmpeg_path():
        raise PipelineStageError(
            STAGE_BURN, "ffmpeg_unavailable", "FFmpeg is not available on the system"
        )
    if burn_destination_busy(output_path):
        raise PipelineStageError(
            STAGE_BURN,
            "destination_busy",
            "a burn-in operation for this output is already in progress",
        )
    if cancel_event is not None and cancel_event.is_set():
        raise TranscriptionCancelledError("pipeline cancelled")

    worker = BurnInWorker(
        video_path, output_path, items, BurnInOptions(quality_preset=quality)
    )
    outcome: Dict[str, Any] = {}
    worker.finished_success.connect(lambda path: outcome.update(result=path))
    worker.failed.connect(lambda message: outcome.update(error=message))
    worker.cancelled.connect(lambda: outcome.update(cancelled=True))
    if progress_callback is not None:
        worker.progress_updated.connect(
            lambda percent, _speed, _eta: progress_callback(
                {"ratio": min(1.0, max(0.0, percent / 100.0))}
            )
        )
    if cancel_event is not None:

        def _watch_cancel() -> None:
            while not outcome:
                if cancel_event.wait(0.1):
                    worker.cancel()
                    return

        threading.Thread(target=_watch_cancel, daemon=True).start()
    worker.run()
    if "result" in outcome:
        if progress_callback is not None:
            progress_callback({"ratio": 1.0})
        return cast(str, outcome["result"])
    if outcome.get("cancelled"):
        raise TranscriptionCancelledError("pipeline cancelled")
    logger.error("Burn-in failed: %s", outcome.get("error") or "unknown error")
    raise PipelineStageError(STAGE_BURN, "burn_in_error", "subtitle burn-in failed")


def record_pipeline_result(
    result: PipelineResult,
    config: PipelineConfig,
    db_path: Optional[str] = None,
    *,
    file_path: Optional[str] = None,
) -> Optional[int]:
    """One main ``pipeline`` history row with execution aggregates only."""
    from .history_store import record_safely

    metrics = result.translation_metrics
    transcription = result.transcription_result
    qa_after = result.qa_after or {}
    return record_safely(
        "pipeline",
        db_path,
        file_path=file_path or config.input_media,
        file_format=config.output_format,
        source_language=(
            (transcription.language if transcription else None)
            or config.source_language
        ),
        target_language=config.target_language,
        provider=(
            (metrics.provider if metrics is not None else None)
            or (transcription.provider if transcription else None)
            or "pipeline"
        ),
        requested_provider=(
            config.provider if config.translation_enabled else "pipeline"
        ),
        model=(
            (transcription.model if transcription else None)
            or (metrics.model if metrics is not None else None)
        ),
        number_of_cues=(result.analytics_after or {})
        .get("content", {})
        .get("subtitle_count"),
        media_duration_ms=result.media_duration_ms,
        duration_ms=result.total_duration_ms,
        success=1 if result.success else 0,
        error_type=(
            result.errors[0]["error_type"]
            if result.errors and not result.success
            else None
        ),
        retry_count=(metrics.retry_count if metrics is not None else 0),
        fallback_used=(bool(metrics.fallback_used) if metrics is not None else False),
        qa_errors=qa_after.get("error_count", 0),
        qa_warnings=qa_after.get("warning_count", 0),
        translation_failures=result.translation_failures,
        parse_issues=len(result.parse_issues),
    )
