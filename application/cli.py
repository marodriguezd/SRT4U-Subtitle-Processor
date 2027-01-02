"""Headless command-line interface for SRT4U subtitle processing."""

import argparse
import csv
import io
import ipaddress
import json
import sys
from fractions import Fraction
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Tuple, cast

from .services.atomic_write import atomic_write_text
from .services.history_store import record_result_safely, record_safely
from .services.subtitle_analytics import SubtitleAnalytics
from .services.subtitle_qa import QAReport
from .services.subtitle_service import (
    SubtitleService,
    fps_conversion_factor,
    parse_scale_factor,
)
from .services.translation_providers import ProviderRegistry
from .version import APP_VERSION

#: Deep-audit L7: the provider catalogue lives in the registry, so the CLI,
#: the API and the GUI can never accept different provider names.
TRANSLATION_PROVIDERS = ProviderRegistry.names()

SUPPORTED_EXTENSIONS = {".srt", ".vtt", ".ass", ".ssa", ".txt"}
PIPELINE_OPTIONS = {
    "clean",
    "translate",
    "source_language",
    "target_language",
    "engine",
    "target_format",
    "convert_to",
    "parallel",
    "shift_ms",
    "scale",
    "fps_from",
    "fps_to",
}


def _is_loopback_bind_host(host: str) -> bool:
    """Return True only for a literal loopback IP or the ``localhost`` name.

    A string prefix such as ``127.`` is not a safe test: hostnames like
    ``127.example.com`` would be trusted and could resolve elsewhere.
    Wildcard addresses (``0.0.0.0``, ``::``) are never loopback.
    """
    candidate = host.strip()
    if candidate.startswith("[") and candidate.endswith("]"):
        candidate = candidate[1:-1]
    if candidate.lower() == "localhost":
        return True
    try:
        address = ipaddress.ip_address(candidate)
    except ValueError:
        return False
    return address.is_loopback and not address.is_unspecified


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="srt4u",
        description="Process and analyze subtitles from the command line without launching the desktop UI.",
    )
    parser.add_argument("--version", action="version", version=APP_VERSION)
    subparsers = parser.add_subparsers(dest="command", required=True)
    process = subparsers.add_parser(
        "process", help="clean, translate, or convert one or more subtitle files"
    )
    process.add_argument("input", nargs="+", help="input file(s) or directory")
    process.add_argument(
        "-o",
        "--output",
        help="output file or directory for batch processing",
    )
    process.add_argument("--config", help="declarative pipeline preset in JSON format")
    process.add_argument(
        "--clean",
        action=argparse.BooleanOptionalAction,
        default=None,
        help="clean promotional and spam lines (use --no-clean to disable)",
    )
    process.add_argument(
        "--translate",
        action=argparse.BooleanOptionalAction,
        default=None,
        help="translate subtitles (use --no-translate to disable)",
    )
    process.add_argument(
        "--source", dest="source_language", help="source language code (default: auto)"
    )
    process.add_argument(
        "--target",
        dest="target_language",
        help="target language code (required when translating)",
    )
    process.add_argument(
        "--engine",
        choices=TRANSLATION_PROVIDERS,
        help="translation engine configured in SRT4U (Ollama/OpenRouter use OpenAI-compatible endpoint)",
    )
    process.add_argument(
        "--marian-unit",
        type=int,
        choices=(1, 2, 3),
        default=None,
        help="Marian sentence-unit size in cues (1-3; default: configured)",
    )
    process.add_argument(
        "--polish",
        action=argparse.BooleanOptionalAction,
        default=None,
        help="polish the Marian translation's register with the local Qwen 4B layer",
    )
    process.add_argument(
        "--format",
        dest="target_format",
        choices=("srt", "vtt", "ass", "ssa", "txt"),
        help="output format; defaults to preserving each input format",
    )
    process.add_argument(
        "--sequential",
        action="store_true",
        default=None,
        help="disable parallel translation",
    )
    process.add_argument(
        "--shift-ms",
        type=int,
        default=None,
        help="shift every cue by this many milliseconds (may be negative)",
    )
    process.add_argument(
        "--scale",
        default=None,
        help="scale every timestamp by this exact decimal factor (e.g. 1.0427083)",
    )
    process.add_argument(
        "--fps-from",
        default=None,
        help="source framerate of a framerate conversion (exact decimal, e.g. 23.976)",
    )
    process.add_argument(
        "--fps-to",
        default=None,
        help="target framerate of a framerate conversion (exact decimal, e.g. 25)",
    )
    process.add_argument(
        "--stats",
        action="store_true",
        help="print translation metrics summary at the end",
    )
    process.add_argument(
        "--stats-json",
        action="store_true",
        help="output translation metrics as JSON",
    )
    process.add_argument(
        "--db",
        default=None,
        help="path to history database (default: user history database)",
    )
    process.add_argument(
        "--no-history",
        action="store_true",
        help="do not record this run in local history",
    )

    for command, help_text in (
        ("analyze", "calculate content, timing, and quality metrics"),
        ("qa", "validate deterministic subtitle quality rules"),
    ):
        analysis = subparsers.add_parser(command, help=help_text)
        analysis.add_argument("input", help="subtitle file to inspect")
        analysis.add_argument(
            "--json", action="store_true", help="emit valid JSON to stdout"
        )
        analysis.add_argument(
            "--csv", action="store_true", help="emit CSV (equivalent to --format csv)"
        )
        if command == "qa":
            analysis.add_argument(
                "--strict",
                action="store_true",
                help="exit with code 1 on errors or warnings",
            )
            analysis.add_argument(
                "--repair",
                action="store_true",
                help="write a repaired copy next to the input and report on it",
            )
            analysis.add_argument(
                "--repair-rule",
                action="append",
                default=None,
                metavar="RULE",
                help="repair only this QA rule (repeatable; implies --repair)",
            )
            analysis.add_argument(
                "--repair-finding",
                nargs=2,
                default=None,
                metavar=("RULE", "INDEX"),
                help="repair one finding by rule and cue index (implies --repair)",
            )
        analysis.add_argument("-o", "--output", help="save report to a file")
        analysis.add_argument("--format", choices=("json", "csv"), help="export format")
        analysis.add_argument(
            "--db",
            default=None,
            help="path to history database (default: user history database)",
        )

    benchmark = subparsers.add_parser(
        "benchmark", help="benchmark providers on a fixed subtitle dataset"
    )
    benchmark.add_argument(
        "dataset",
        nargs="?",
        default=None,
        help="dataset file or directory (default: internal versioned dataset)",
    )
    benchmark.add_argument(
        "--providers",
        default="marian",
        help="comma-separated provider names (e.g. marian,google,deepl,ollama)",
    )
    benchmark.add_argument(
        "--source", dest="source_language", default="en", help="source language code"
    )
    benchmark.add_argument(
        "--target", dest="target_language", default="es", help="target language code"
    )
    benchmark.add_argument(
        "--runs", type=int, default=1, help="runs per provider (default: 1)"
    )
    benchmark.add_argument(
        "--output", help="save JSON report to file (stdout if omitted)"
    )
    benchmark.add_argument("--output-csv", help="save benchmark runs to CSV")
    benchmark.add_argument(
        "--include-texts",
        action="store_true",
        help="include input/output cue texts in the report",
    )
    benchmark.add_argument(
        "--max-retries",
        type=int,
        default=0,
        help="retry attempts on transient errors (default: 0)",
    )
    benchmark.add_argument(
        "--no-fallback",
        action="store_true",
        help="disable provider fallbacks",
    )
    benchmark.add_argument(
        "--store",
        action="store_true",
        help="save results to local SQLite history store",
    )
    benchmark.add_argument(
        "--db",
        default=None,
        help="path to history database (default: user history database)",
    )

    history = subparsers.add_parser("history", help="inspect local execution history")
    history.add_argument("--provider", default=None, help="filter by provider")
    history.add_argument(
        "--operation",
        default=None,
        choices=(
            "process",
            "analyze",
            "qa",
            "benchmark",
            "transcription",
            "pipeline",
            "extraction",
            "merge",
            "split",
        ),
        help="filter by operation type",
    )
    history.add_argument(
        "--limit", type=int, default=20, help="maximum number of rows (default: 20)"
    )
    history.add_argument("--errors-only", action="store_true", help="only failed runs")
    history.add_argument(
        "--fallback-only", action="store_true", help="only runs with fallback"
    )
    history.add_argument(
        "--json", action="store_true", help="emit valid JSON to stdout"
    )
    history.add_argument(
        "--stats",
        action="store_true",
        help="show aggregates instead of individual rows",
    )
    history.add_argument(
        "--db",
        default=None,
        help="path to history database (default: user history database)",
    )

    transcribe = subparsers.add_parser(
        "transcribe", help="transcribe audio/video to subtitles with a local model"
    )
    transcribe.add_argument("input", help="audio or video input file")
    transcribe.add_argument(
        "-o",
        "--output",
        help="output subtitle file (.srt/.vtt/.ass; default: *_transcribed)",
    )
    transcribe.add_argument(
        "--provider",
        default="cohere",
        choices=("cohere",),
        help="transcription provider (default: cohere)",
    )
    transcribe.add_argument(
        "--model",
        default=None,
        choices=("cohere-transcribe-2-nano",),
        help="transcription model (default: the Cohere model)",
    )
    transcribe.add_argument(
        "--language",
        default="auto",
        help="language code or auto for detection (default: auto)",
    )
    transcribe.add_argument(
        "--format",
        dest="target_format",
        default="srt",
        choices=("srt", "vtt", "ass"),
        help="subtitle format (default: srt)",
    )
    transcribe.add_argument(
        "--device",
        default="auto",
        choices=("auto", "cpu", "cuda"),
        help="inference device (default: auto)",
    )
    transcribe.add_argument(
        "--db",
        default=None,
        help="path to history database (default: user history database)",
    )
    transcribe.add_argument(
        "--no-history",
        action="store_true",
        help="do not record this run in local history",
    )
    transcribe.add_argument(
        "--stats-json",
        action="store_true",
        help="emit transcription metrics as JSON",
    )
    transcribe.add_argument(
        "--no-hotwords",
        action="store_true",
        help="disable the hot-word bias and correction layer",
    )
    transcribe.add_argument(
        "--hotword-domain",
        action="append",
        default=None,
        metavar="NAME",
        help="activate a domain-scoped hot-word list (repeatable)",
    )

    extract = subparsers.add_parser(
        "extract",
        help="extract a text subtitle track embedded in a video file",
    )
    extract.add_argument("input", help="video file with embedded subtitle tracks")
    extract.add_argument(
        "--list",
        action="store_true",
        help="only list the embedded subtitle tracks (image tracks are named, not extracted)",
    )
    extract.add_argument(
        "--track",
        type=int,
        default=None,
        help="track number from --list (default: the container's default text track)",
    )
    extract.add_argument(
        "-o",
        "--output",
        help="output subtitle file (default: *_extracted.<format>)",
    )
    extract.add_argument(
        "--format",
        dest="target_format",
        default=None,
        choices=("srt", "vtt", "ass"),
        help="output format (default: the track's native format)",
    )
    extract.add_argument(
        "--db",
        default=None,
        help="path to history database (default: user history database)",
    )
    extract.add_argument(
        "--no-history",
        action="store_true",
        help="do not record this run in local history",
    )
    extract.add_argument(
        "--stats-json",
        action="store_true",
        help="emit the extraction result as JSON",
    )

    merge = subparsers.add_parser(
        "merge",
        help="merge subtitle files end to end (each starts where the previous ends)",
    )
    merge.add_argument(
        "inputs", nargs="+", help="subtitle files (.srt/.vtt), in merge order"
    )
    merge.add_argument(
        "-o",
        "--output",
        help="output subtitle file (default: first input's name + _merged)",
    )
    merge.add_argument(
        "--db",
        default=None,
        help="path to history database (default: user history database)",
    )
    merge.add_argument(
        "--no-history",
        action="store_true",
        help="do not record this run in local history",
    )
    merge.add_argument(
        "--stats-json",
        action="store_true",
        help="emit the merge result as JSON",
    )

    split = subparsers.add_parser(
        "split", help="split a subtitle file in two, by time or by cue count"
    )
    split.add_argument("input", help="subtitle file (.srt/.vtt)")
    cut = split.add_mutually_exclusive_group(required=True)
    cut.add_argument(
        "--at",
        dest="at",
        default=None,
        help="cut time: HH:MM:SS.mmm (shared grammar) or plain seconds",
    )
    cut.add_argument(
        "--count",
        type=int,
        default=None,
        help="number of cues that stay in the first part",
    )
    split.add_argument(
        "--output-dir",
        default=None,
        help="directory for the two parts (default: next to the input)",
    )
    split.add_argument(
        "--db",
        default=None,
        help="path to history database (default: user history database)",
    )
    split.add_argument(
        "--no-history",
        action="store_true",
        help="do not record this run in local history",
    )
    split.add_argument(
        "--stats-json",
        action="store_true",
        help="emit the split result as JSON",
    )

    pipeline = subparsers.add_parser(
        "pipeline",
        help="media pipeline: transcribe, clean, QA, translate, export, and optional burn-in",
    )
    pipeline.add_argument("input", help="input audio, video, or subtitle file")
    pipeline.add_argument(
        "-o", "--output", help="output subtitle path (default: *_pipeline.<format>)"
    )
    pipeline.add_argument(
        "--transcribe",
        action=argparse.BooleanOptionalAction,
        default=None,
        help="transcribe media input (default: auto based on input file)",
    )
    pipeline.add_argument(
        "--transcription-provider",
        default="cohere",
        choices=("cohere",),
        help="transcription provider (default: cohere)",
    )
    pipeline.add_argument(
        "--model",
        default=None,
        choices=("cohere-transcribe-2-nano",),
        help="transcription model (default: the Cohere model)",
    )
    pipeline.add_argument(
        "--language",
        default="auto",
        help="transcription language code or auto (default: auto)",
    )
    pipeline.add_argument(
        "--device",
        default="auto",
        choices=("auto", "cpu", "cuda"),
        help="inference device (default: auto)",
    )
    pipeline.add_argument(
        "--clean",
        action=argparse.BooleanOptionalAction,
        default=True,
        help="cleaning stage (use --no-clean to disable)",
    )
    pipeline.add_argument(
        "--qa",
        action=argparse.BooleanOptionalAction,
        default=True,
        help="deterministic QA stage (use --no-qa to skip)",
    )
    pipeline.add_argument(
        "--strict",
        action="store_true",
        help="strict QA stops pipeline on errors or warnings",
    )
    pipeline.add_argument(
        "--translate",
        action=argparse.BooleanOptionalAction,
        default=False,
        help="translation stage (use --no-translate to disable)",
    )
    pipeline.add_argument(
        "--source", dest="source_language", default="auto", help="source language code"
    )
    pipeline.add_argument(
        "--target", dest="target_language", help="target language code for translation"
    )
    pipeline.add_argument(
        "--provider",
        default="marian",
        choices=TRANSLATION_PROVIDERS,
        help="translation provider (default: marian)",
    )
    pipeline.add_argument(
        "--marian-unit",
        type=int,
        choices=(1, 2, 3),
        default=None,
        help="Marian sentence-unit size in cues (1-3; default: configured)",
    )
    pipeline.add_argument(
        "--polish",
        action=argparse.BooleanOptionalAction,
        default=None,
        help="polish the Marian translation's register with the local Qwen 4B layer",
    )
    pipeline.add_argument(
        "--max-retries",
        type=int,
        default=0,
        help="retry attempts on transient errors (default: 0)",
    )
    pipeline.add_argument(
        "--no-fallback",
        action="store_true",
        help="disable provider fallback",
    )
    pipeline.add_argument(
        "--format",
        dest="target_format",
        default="srt",
        choices=("srt", "vtt", "ass"),
        help="output subtitle format (default: srt)",
    )
    pipeline.add_argument(
        "--burn-in",
        action="store_true",
        help="burn final subtitles into video (requires --video-output)",
    )
    pipeline.add_argument(
        "--video-output", help="output video path with burned-in subtitles"
    )
    pipeline.add_argument(
        "--db",
        default=None,
        help="path to history database (default: user history database)",
    )
    pipeline.add_argument(
        "--no-history",
        action="store_true",
        help="do not record this run in local history",
    )
    pipeline.add_argument(
        "--stats-json",
        action="store_true",
        help="emit structured result as JSON",
    )

    serve = subparsers.add_parser(
        "serve", help="launch local REST API server (FastAPI)"
    )
    serve.add_argument(
        "--host",
        default="127.0.0.1",
        help="listening interface (default: 127.0.0.1, localhost only)",
    )
    serve.add_argument(
        "--port", type=int, default=8000, help="listening port (default: 8000)"
    )
    serve.add_argument(
        "--allow-remote",
        action="store_true",
        help="allow binding to non-loopback network interfaces (unauthenticated)",
    )
    return parser


def _load_pipeline(config_path: Optional[str]) -> Dict[str, Any]:
    if not config_path:
        return {}
    try:
        with open(config_path, "r", encoding="utf-8") as config_file:
            document = json.load(config_file)
    except (OSError, json.JSONDecodeError) as exc:
        raise ValueError(
            f"could not read the JSON preset ({type(exc).__name__})"
        ) from exc
    if not isinstance(document, dict):
        raise ValueError("the preset must be a JSON object")
    pipeline = document.get("pipeline", document)
    if not isinstance(pipeline, dict):
        raise ValueError("the 'pipeline' property must be a JSON object")
    unknown = set(pipeline) - PIPELINE_OPTIONS
    if unknown:
        raise ValueError(f"unknown options in the preset: {', '.join(sorted(unknown))}")
    normalized = dict(pipeline)
    if "convert_to" in normalized:
        if "target_format" in normalized:
            raise ValueError("use either 'convert_to' or 'target_format', not both")
        normalized["target_format"] = normalized.pop("convert_to")
    for key in ("clean", "translate", "parallel"):
        if key in normalized and not isinstance(normalized[key], bool):
            raise ValueError(f"'{key}' must be true or false")
    return normalized


def _resolve_options(
    args: argparse.Namespace, parser: argparse.ArgumentParser
) -> Dict[str, Any]:
    try:
        options = _load_pipeline(args.config)
    except ValueError as exc:
        parser.error(str(exc))
    cli_options = {
        "clean": args.clean,
        "translate": args.translate,
        "source_language": args.source_language,
        "target_language": args.target_language,
        "engine": args.engine,
        "target_format": args.target_format,
        "shift_ms": args.shift_ms,
        "scale": args.scale,
        "fps_from": args.fps_from,
        "fps_to": args.fps_to,
    }
    for key, value in cli_options.items():
        if value is not None:
            options[key] = value
    if args.sequential:
        options["parallel"] = False
    options.setdefault("clean", False)
    options.setdefault("translate", False)
    options.setdefault("source_language", "auto")
    options.setdefault("engine", "marian")
    options.setdefault("parallel", True)
    if options.get("translate") and not options.get("target_language"):
        parser.error("--target is required when --translate is enabled")
    if options.get("target_format") not in (None, "srt", "vtt", "ass", "ssa", "txt"):
        parser.error("the preset contains an unsupported output format")
    # The registry is the single source of truth (same list the ``--engine``
    # choice uses), so a preset can never accept a provider the CLI rejects.
    if (
        not isinstance(options["engine"], str)
        or options["engine"].strip().casefold() not in TRANSLATION_PROVIDERS
    ):
        parser.error("the preset contains an unsupported translation engine")
    if not isinstance(options["parallel"], bool):
        parser.error("'parallel' must be true or false")
    if not isinstance(options["source_language"], str):
        parser.error("'source_language' must be a language code")
    if options.get("target_language") is not None and not isinstance(
        options["target_language"], str
    ):
        parser.error("'target_language' must be a language code")
    shift_ms = options.get("shift_ms", 0)
    if isinstance(shift_ms, bool) or not isinstance(shift_ms, int):
        parser.error("'shift_ms' must be an integer number of milliseconds")
    options["shift_ms"] = shift_ms
    options["scale_factor"] = _resolve_scale_factor(options, parser)
    return options


def _decimal_text(value: Any, key: str) -> str:
    """Render a CLI/preset decimal (string or JSON number) as exact text."""
    if isinstance(value, bool) or not isinstance(value, (str, int, float)):
        raise ValueError(f"'{key}' must be a decimal number")
    return str(value)


def _resolve_scale_factor(
    options: Dict[str, Any], parser: argparse.ArgumentParser
) -> Optional[Fraction]:
    """Resolve the retiming scale from 'scale' or the fps pair, never both."""
    scale = options.get("scale")
    fps_from = options.get("fps_from")
    fps_to = options.get("fps_to")
    if scale is not None and (fps_from is not None or fps_to is not None):
        parser.error("use either 'scale' or the 'fps_from'/'fps_to' pair, not both")
    if (fps_from is None) != (fps_to is None):
        parser.error("'fps_from' and 'fps_to' must be given together")
    try:
        if scale is not None:
            return parse_scale_factor(_decimal_text(scale, "scale"))
        if fps_from is not None:
            return fps_conversion_factor(
                _decimal_text(fps_from, "fps_from"),
                _decimal_text(fps_to, "fps_to"),
            )
    except ValueError as exc:
        parser.error(str(exc))
    return None


def _paths_refer_to_same_file(first: Path, second: Path) -> bool:
    if first.resolve() == second.resolve():
        return True
    try:
        return first.samefile(second)
    except OSError:
        return False


def _collect_inputs(
    input_values: Iterable[str], output_directory: Optional[Path]
) -> Tuple[List[Path], Dict[Path, Path]]:
    """Collect supported files and their relative output paths before writing anything."""
    sources: List[Path] = []
    relative_paths: Dict[Path, Path] = {}
    output_root = output_directory.resolve() if output_directory else None
    for value in input_values:
        path = Path(value).expanduser().resolve()
        if path.is_file():
            candidates = [(path, Path(path.name))]
        elif path.is_dir():
            candidates = []
            for candidate in sorted(path.rglob("*")):
                resolved = candidate.resolve()
                if output_root and (
                    resolved == output_root or output_root in resolved.parents
                ):
                    continue
                if (
                    candidate.is_file()
                    and candidate.suffix.lower() in SUPPORTED_EXTENSIONS
                ):
                    candidates.append((resolved, candidate.relative_to(path)))
        else:
            raise ValueError(f"input does not exist: {path}")
        for source, relative in candidates:
            if source.suffix.lower() not in SUPPORTED_EXTENSIONS:
                raise ValueError(f"unsupported input format: {source}")
            if source not in relative_paths:
                sources.append(source)
                relative_paths[source] = relative
    if not sources:
        raise ValueError("no compatible subtitle files were found")
    destinations = list(relative_paths.values())
    if len(destinations) != len(set(destinations)):
        raise ValueError("input files share the same relative output path")
    return sources, relative_paths


def _format_for(
    source: Path, options: Dict[str, Any], output_file: Optional[Path]
) -> str:
    selected = options.get("target_format")
    if selected:
        return cast(str, selected)
    if output_file and output_file.suffix:
        output_suffix = output_file.suffix.lower().lstrip(".")
        if output_suffix in {"srt", "vtt", "ass", "ssa", "txt"}:
            return output_suffix
    return (
        "ass" if source.suffix.lower() == ".ssa" else source.suffix.lower().lstrip(".")
    )


def _process(args: argparse.Namespace, parser: argparse.ArgumentParser) -> int:
    options = _resolve_options(args, parser)
    input_paths = [Path(value).expanduser().resolve() for value in args.input]
    has_directory = any(path.is_dir() for path in input_paths)
    batch_mode = has_directory or len(input_paths) > 1
    output_argument = Path(args.output).expanduser() if args.output else None
    if batch_mode:
        if output_argument:
            output_directory = output_argument.resolve()
        elif len(input_paths) == 1 and input_paths[0].is_dir():
            output_directory = (
                input_paths[0].parent / f"{input_paths[0].name}_processed"
            )
        else:
            output_directory = Path.cwd() / "srt4u-output"
        output_file = None
    else:
        output_directory = None
        output_file = output_argument.resolve() if output_argument else None
    try:
        sources, relative_paths = _collect_inputs(args.input, output_directory)
    except ValueError as exc:
        parser.error(str(exc))
    if output_file and any(
        _paths_refer_to_same_file(output_file, source) for source in sources
    ):
        parser.error("the output file cannot overwrite the input file")
    if batch_mode:
        if output_directory is None:
            parser.error("the output of a batch must be a directory")
        if output_directory.exists() and not output_directory.is_dir():
            parser.error("the output of a batch must be a directory")
        batch_destinations = []
        for source in sources:
            selected_format = _format_for(source, options, None)
            destination = output_directory / relative_paths[source]
            if options.get("target_format") or source.suffix.lower() == ".ssa":
                destination = destination.with_suffix(f".{selected_format}")
            if any(
                _paths_refer_to_same_file(destination, source_file)
                for source_file in sources
            ):
                parser.error("the output cannot overwrite an input file")
            batch_destinations.append(destination.resolve())
        if len(batch_destinations) != len(set(batch_destinations)) or any(
            _paths_refer_to_same_file(first, second)
            for index, first in enumerate(batch_destinations)
            for second in batch_destinations[index + 1 :]
        ):
            parser.error("several files would produce the same output path")

    service = SubtitleService()
    if getattr(args, "marian_unit", None) is not None:
        # In-memory only: the flag scopes this run, never the saved settings.
        service.translation_service.config_service.config["marian_unit_size"] = (
            args.marian_unit
        )
    if getattr(args, "polish", None) is not None:
        # In-memory only: the flag scopes this run, never the saved settings.
        service.translation_service.config_service.config["polish_enabled"] = (
            args.polish
        )
    failed = 0
    translation_failures = 0
    for source in sources:
        if batch_mode:
            if output_directory is None:
                parser.error("the output of a batch must be a directory")
            destination = output_directory / relative_paths[source]
            selected_format = _format_for(source, options, None)
            if options.get("target_format"):
                destination = destination.with_suffix(f".{selected_format}")
            elif source.suffix.lower() == ".ssa":
                destination = destination.with_suffix(".ass")
        else:
            selected_format = _format_for(source, options, output_file)
            destination = output_file or source.with_name(
                f"{source.stem}_processed.{selected_format}"
            )
        try:
            result = service.process_subtitles(
                file_path=str(source),
                do_clean=options["clean"],
                do_translate=options["translate"],
                target_language=options.get("target_language"),
                source_language=options["source_language"],
                # Single source of truth: pass the identifier through.
                # ProviderRegistry resolves ollama/llm/openai aliases.
                engine=options["engine"],
                target_format=selected_format,
                parallel=options["parallel"],
                shift_ms=options["shift_ms"],
                scale_factor=options["scale_factor"],
            )
            destination.parent.mkdir(parents=True, exist_ok=True)
            atomic_write_text(str(destination), result.output_content, encoding="utf-8")
            translation_failures += result.stats.translation_failures
            print(
                f"OK {source} -> {destination} "
                f"({result.stats.processed_items_count} cues, {result.stats.elapsed_time:.2f}s)"
            )
            if args.stats and result.translation_metrics is not None:
                metrics = result.translation_metrics
                print(
                    f"Provider: {metrics.provider} | Model: {metrics.model or 'unknown'} | "
                    f"Cues: {metrics.number_of_cues} | Duration: "
                    f"{metrics.duration_ms if metrics.duration_ms is not None else 'unknown'}ms | "
                    f"Retries: {metrics.retry_count} | Status: "
                    f"{'success' if metrics.success else metrics.error_type or 'failed'}"
                )
                if metrics.polish_notice:
                    print(f"Polish: {metrics.polish_notice}")
                elif metrics.polish_applied:
                    print(
                        f"Polish: applied to {metrics.polish_cues} cues "
                        f"(backend: {metrics.polish_backend or 'unknown'})"
                    )
            if args.stats_json and result.translation_metrics is not None:
                print(
                    json.dumps(
                        result.translation_metrics.to_dict(),
                        ensure_ascii=False,
                        sort_keys=True,
                    )
                )
            if result.stats.translation_failures:
                print(
                    f"WARNING: {result.stats.translation_failures} cues were not translated",
                    file=sys.stderr,
                )
            if result.parse_issues:
                kinds = ", ".join(sorted({issue.kind for issue in result.parse_issues}))
                print(
                    f"WARNING: {len(result.parse_issues)} block(s) of the file could not "
                    f"be processed ({kinds}); check the input file",
                    file=sys.stderr,
                )
            if not args.no_history:
                record_result_safely(
                    result,
                    args.db,
                    operation="process",
                    file_path=str(source),
                    file_format=selected_format,
                    source_language=options["source_language"],
                    target_language=options.get("target_language"),
                    engine=options["engine"],
                )
        except Exception as exc:  # noqa: BLE001
            failed += 1
            print(
                f"ERROR: could not process the file ({type(exc).__name__})",
                file=sys.stderr,
            )
            if not args.no_history:
                record_safely(
                    "process",
                    args.db,
                    file_path=str(source),
                    source_language=options["source_language"],
                    target_language=options.get("target_language"),
                    provider=options["engine"],
                    requested_provider=options["engine"],
                    success=0,
                    error_type="processing",
                )
    print(
        f"Summary: {len(sources) - failed}/{len(sources)} files processed; "
        f"{translation_failures} translation failures."
    )
    return 1 if failed or translation_failures else 0


def _analysis_payload(
    command: str, analytics: SubtitleAnalytics, qa_report: QAReport
) -> Dict[str, Any]:
    if command == "qa":
        return qa_report.to_dict()
    return {"analytics": analytics.to_dict(), "qa": qa_report.to_dict()}


def _csv_report(command: str, payload: Dict[str, Any]) -> str:
    output = io.StringIO(newline="")
    if command == "qa":
        writer = csv.DictWriter(
            output,
            fieldnames=("severity", "rule", "subtitle_index", "message", "metadata"),
        )
        writer.writeheader()
        for finding in payload["findings"]:
            row = dict(finding)
            row["metadata"] = json.dumps(
                row["metadata"], ensure_ascii=False, sort_keys=True
            )
            writer.writerow(row)
        return output.getvalue()

    flattened: Dict[str, Any] = {}
    for group, metrics in payload["analytics"].items():
        for name, value in metrics.items():
            flattened[f"{group}.{name}"] = (
                json.dumps(value, ensure_ascii=False, sort_keys=True)
                if isinstance(value, (dict, list))
                else value
            )
    writer = csv.DictWriter(output, fieldnames=list(flattened))
    writer.writeheader()
    writer.writerow(flattened)
    return output.getvalue()


def _human_report(command: str, payload: Dict[str, Any], strict: bool = False) -> str:
    if command == "qa":
        passed = payload["strict_passed"] if strict else payload["passed"]
        lines = [
            f"QA: {'passed' if passed else 'problems found'}; "
            f"{payload['error_count']} errors, {payload['warning_count']} warnings, "
            f"{payload['info_count']} informational."
        ]
        lines.extend(
            f"{finding['severity'].upper()} [{finding['rule']}] "
            f"cue {finding['subtitle_index']}: {finding['message']}"
            for finding in payload["findings"]
        )
        if "repair" in payload:
            repair = payload["repair"]
            lines.append(
                f"Repair: wrote {repair['output_path']}; "
                f"{len(repair['actions'])} repairs applied."
            )
            for action in repair["actions"]:
                where = (
                    "all cues"
                    if action["subtitle_index"] is None
                    else f"cue {action['subtitle_index']}"
                )
                lines.append(f"REPAIRED [{action['rule']}] {where}: {action['kind']}")
            lines.extend(
                f"NOT REPAIRED [{skip['rule']}] cue {skip['subtitle_index']}: "
                f"{skip['reason']}"
                for skip in repair["skipped"]
            )
            lines.extend(
                f"DROPPED [{block['kind']}] line {block['line']}: {block['reason']}"
                for block in repair["dropped_blocks"]
            )
            after = payload["qa_after"]
            after_passed = after["strict_passed"] if strict else after["passed"]
            lines.append(
                f"QA after repair: {'passed' if after_passed else 'problems found'}; "
                f"{after['error_count']} errors, {after['warning_count']} warnings, "
                f"{after['info_count']} informational."
            )
        return "\n".join(lines) + "\n"

    metrics = payload["analytics"]
    content = metrics["content"]
    timing = metrics["timing"]
    quality = metrics["quality"]
    processing = metrics["processing"]
    return (
        f"Subtitles: {content['subtitle_count']} | duration: "
        f"{timing['total_duration_ms'] / 1000:.3f}s\n"
        f"Words: {content['total_words']} | characters: "
        f"{content['total_characters']} | lines: {content['line_count']}\n"
        f"CPS avg/max/min: {timing['average_cps']:.3f}/"
        f"{timing['max_cps']:.3f}/{timing['min_cps']:.3f} | overlaps: "
        f"{timing['overlapping_subtitles']}\n"
        f"QA: {quality['errors']} errors, {quality['warnings']} warnings | "
        f"cleaning: {processing['lines_removed']} lines removed | "
        f"time: {processing['processing_time_seconds']:.3f}s\n"
    )


def _cli_repair(args: argparse.Namespace, source: Path) -> Any:
    """Run the QA repair for the ``qa`` command's repair flags."""
    from .services.qa_repair_service import QARepairService

    only_rules = set(args.repair_rule) if getattr(args, "repair_rule", None) else None
    only_finding = None
    if getattr(args, "repair_finding", None):
        rule, index_text = args.repair_finding
        only_finding = (rule, int(index_text))
    return QARepairService().repair_file(
        str(source), only_rules=only_rules, only_finding=only_finding
    )


def _run_analysis(args: argparse.Namespace, parser: argparse.ArgumentParser) -> int:
    from .services.subtitle_qa import QARules

    source = Path(args.input).expanduser()
    try:
        service = SubtitleService(qa_rules=QARules())
        if args.command == "qa":
            qa_report = service.qa_file(str(source))
            analytics = None
        else:
            analytics, qa_report = service.analyze_file(str(source))
    except FileNotFoundError:
        print("ERROR: subtitle file not found", file=sys.stderr)
        return 2
    except Exception as exc:  # noqa: BLE001
        # One handler for every failure: the message never carries paths,
        # tracebacks or file contents, only the exception class.
        print(
            f"ERROR: could not parse the file ({type(exc).__name__})",
            file=sys.stderr,
        )
        return 2
    payload = (
        qa_report.to_dict()
        if args.command == "qa"
        else _analysis_payload(
            args.command, cast(SubtitleAnalytics, analytics), qa_report
        )
    )
    repair_result = None
    wants_repair = args.command == "qa" and (
        getattr(args, "repair", False)
        or getattr(args, "repair_rule", None)
        or getattr(args, "repair_finding", None)
    )
    if wants_repair:
        from .services.merge_split_service import SubtitleFileTooLargeError
        from .services.qa_repair_service import QARepairError

        try:
            repair_result = _cli_repair(args, source)
        except SubtitleFileTooLargeError as exc:
            print(
                f"ERROR: the file is too large ({exc.size_bytes} bytes; "
                f"limit {exc.limit_bytes})",
                file=sys.stderr,
            )
            return 2
        except QARepairError as exc:
            print(f"ERROR: repair refused ({exc.error_type})", file=sys.stderr)
            return 2
        except ValueError:
            print(
                "ERROR: --repair-finding needs a rule and a numeric cue index",
                file=sys.stderr,
            )
            return 2
        payload["repair"] = repair_result.to_dict()
        payload["qa_after"] = repair_result.report_after.to_dict()
    export_format = args.format
    if args.csv:
        if export_format == "json":
            parser.error("--csv y --format json son incompatibles")
        export_format = "csv"
    output_format = (
        Path(args.output).suffix.lower().lstrip(".") if args.output else None
    )
    if export_format is None and output_format:
        export_format = output_format
    if export_format not in (None, "json", "csv"):
        parser.error("the export format must be json or csv")
    if output_format in {"json", "csv"} and export_format not in (None, output_format):
        parser.error("the --output extension does not match the requested format")
    if args.json and export_format == "csv":
        parser.error("--json y --format csv son incompatibles")
    if export_format == "csv":
        rendered = _csv_report(args.command, payload)
    elif args.json or export_format == "json":
        rendered = (
            json.dumps(payload, ensure_ascii=False, indent=2, sort_keys=True) + "\n"
        )
    else:
        rendered = _human_report(
            args.command, payload, strict=getattr(args, "strict", False)
        )

    if args.output:
        try:
            output_path = Path(args.output).expanduser()
            output_path.parent.mkdir(parents=True, exist_ok=True)
            atomic_write_text(str(output_path), rendered, encoding="utf-8")
        except OSError as exc:
            print(
                f"ERROR: could not save the report ({type(exc).__name__})",
                file=sys.stderr,
            )
            return 2
        if not args.json:
            print(f"Report saved: {output_path}")
    else:
        sys.stdout.write(rendered)
    qa_section = payload if args.command == "qa" else payload.get("qa", {})
    if repair_result is not None:
        # The recorded run describes the repaired file's report.
        qa_section = payload["qa_after"]
    record_safely(
        args.command,
        getattr(args, "db", None),
        file_path=str(source),
        success=1 if qa_section.get("passed", True) else 0,
        qa_errors=qa_section.get("error_count", 0),
        qa_warnings=qa_section.get("warning_count", 0),
    )
    if args.command == "qa":
        final_report = qa_report
        if repair_result is not None:
            final_report = repair_result.report_after
        passed = final_report.strict_passed if args.strict else final_report.passed
        return 0 if passed else 1
    return 0


def _run_benchmark(args: argparse.Namespace, parser: argparse.ArgumentParser) -> int:
    from .services.translation_benchmark import (
        BenchmarkConfig,
        TranslationBenchmark,
        load_benchmark_dataset,
    )
    from .services.translation_service import TranslationService

    providers = [name.strip() for name in (args.providers or "").split(",")]
    providers = [name for name in providers if name]
    if not providers:
        parser.error("--providers requires at least one provider")
    if args.runs is None or args.runs < 1:
        parser.error("--runs must be a positive integer")
    if args.max_retries is None or args.max_retries < 0:
        parser.error("--max-retries must be a non-negative integer")
    try:
        dataset = load_benchmark_dataset(args.dataset)
    except ValueError as exc:
        parser.error(str(exc))
    try:
        config = BenchmarkConfig(
            providers=providers,
            source_language=args.source_language,
            target_language=args.target_language,
            runs=args.runs,
            include_texts=args.include_texts,
        )
    except ValueError as exc:
        parser.error(str(exc))
    service = TranslationService(
        max_retries=args.max_retries,
        fallbacks={} if args.no_fallback else None,
    )
    try:
        report = TranslationBenchmark(config, translation_service=service).run(
            dataset["cues"]
        )
    except ValueError as exc:
        parser.error(str(exc))
    rendered = report.to_json()
    if args.output:
        try:
            output_path = Path(args.output).expanduser()
            output_path.parent.mkdir(parents=True, exist_ok=True)
            atomic_write_text(str(output_path), rendered, encoding="utf-8")
        except OSError as exc:
            print(
                f"ERROR: could not save the report ({type(exc).__name__})",
                file=sys.stderr,
            )
            return 2
        print(f"Report saved: {output_path}")
    else:
        sys.stdout.write(rendered)
    if args.output_csv:
        try:
            csv_path = Path(args.output_csv).expanduser()
            csv_path.parent.mkdir(parents=True, exist_ok=True)
            atomic_write_text(str(csv_path), report.to_csv(), encoding="utf-8")
        except OSError as exc:
            print(
                f"ERROR: could not save the CSV ({type(exc).__name__})",
                file=sys.stderr,
            )
            return 2
        print(f"CSV saved: {csv_path}")
    failed = sum(1 for run in report.runs if not run.success)
    print(
        f"Benchmark: {len(report.runs)} runs "
        f"({len(providers)} providers × {args.runs} runs, "
        f"{report.dataset_size} cues); {failed} failed.",
        file=sys.stderr,
    )
    if args.store:
        from .services.history_store import HistoryError, HistoryStore

        try:
            with HistoryStore(getattr(args, "db", None)) as store:
                store.record_benchmark_report(report)
            print(
                f"Benchmark {report.benchmark_id} saved to history.",
                file=sys.stderr,
            )
        except HistoryError as exc:
            print(
                f"WARNING: could not save the benchmark ({type(exc).__name__})",
                file=sys.stderr,
            )
    return 1 if failed else 0


def _run_history(args: argparse.Namespace, parser: argparse.ArgumentParser) -> int:
    from .services.history_store import HistoryError, HistoryStore

    if args.limit is None or args.limit < 1:
        parser.error("--limit must be a positive integer")
    try:
        with HistoryStore(args.db) as store:
            if args.stats:
                stats = store.run_stats(provider=args.provider)
                if args.json:
                    sys.stdout.write(
                        json.dumps(stats, ensure_ascii=False, indent=2, sort_keys=True)
                        + "\n"
                    )
                else:
                    print(
                        f"Ejecuciones: {stats['total']} "
                        f"({stats['successful']} ok, {stats['failed']} fallidas, "
                        f"{stats['fallbacks']} with fallback)"
                    )
                    avg = stats["avg_duration_ms"]
                    print(
                        "Average duration: "
                        + (f"{avg:.1f}ms" if avg is not None else "unknown")
                    )
                return 0
            rows = store.recent_runs(
                limit=args.limit,
                provider=args.provider,
                operation=args.operation,
                only_errors=args.errors_only,
                only_fallbacks=args.fallback_only,
            )
    except HistoryError as exc:
        print(
            f"ERROR: could not read the history ({type(exc).__name__})",
            file=sys.stderr,
        )
        return 2
    if args.json:
        sys.stdout.write(
            json.dumps(rows, ensure_ascii=False, indent=2, sort_keys=True) + "\n"
        )
        return 0
    if not rows:
        print("No runs recorded.")
        return 0
    for row in rows:
        status = "ok" if row.get("success") else (row.get("error_type") or "failed")
        fallback = " +fallback" if row.get("fallback_used") else ""
        print(
            f"#{row['id']} {row.get('timestamp', '')[:19]} "
            f"[{row.get('operation')}] {row.get('file_path') or row.get('benchmark_id') or ''} "
            f"provider={row.get('requested_provider') or row.get('provider') or '-'} "
            f"status={status}{fallback}"
        )
    return 0


def _run_transcribe(args: argparse.Namespace, parser: argparse.ArgumentParser) -> int:
    from .services.transcription_cohere import COHERE_MODELS, MODEL_ID
    from .services.transcription_providers import TranscriptionError
    from .services.transcription_service import TranscriptionService

    provider = args.provider
    model = args.model or MODEL_ID
    source = Path(args.input).expanduser()
    service = TranscriptionService()
    try:
        service.check_available(provider)
    except TranscriptionError as exc:
        message = f"transcription provider unavailable ({exc.error_type})"
        print(f"ERROR: {message}", file=sys.stderr)
        return 2
    catalogue = COHERE_MODELS
    size, description = catalogue.get(model, ("?", ""))
    print(
        f"Model {provider}/{model} ({size}, {description}): "
        "downloaded once if not cached.",
        file=sys.stderr,
    )
    download_marks: dict = {}

    def _progress(step: str, payload: object) -> None:
        if not isinstance(payload, dict):
            return
        if step == "downloading":
            pct = payload.get("pct")
            item = str(payload.get("item", ""))
            if isinstance(pct, int) and pct // 10 != download_marks.get(item, -1):
                download_marks[item] = pct // 10
                print(f"... downloading {item}: {pct}%", file=sys.stderr)
            return
        if step == "backend":
            note = f"... backend: {payload.get('backend')}"
            if payload.get("mismatch"):
                note += f" (expected {payload.get('expected')})"
            print(note, file=sys.stderr)
            return
        if step == "backend_diverged":
            print(
                f"... backend diverged: chunks running on {payload.get('backend')} "
                f"(probe declared {payload.get('probe_backend')})",
                file=sys.stderr,
            )
            return
        if step == "language_oscillation":
            print(
                f"... language warning: the audio switches language "
                f"{payload.get('language_switches')} times; short inserts "
                "in another language may be missed",
                file=sys.stderr,
            )
            return
        if step == "hotwords":
            print(
                f"... hot words: {payload.get('fires')} corrections applied "
                f"({payload.get('bias_terms')} bias terms)",
                file=sys.stderr,
            )
            return
        if "segments" in payload:
            ratio = payload.get("ratio")
            suffix = f" ({ratio * 100:.0f}%)" if isinstance(ratio, float) else ""
            print(f"... {payload['segments']} segments{suffix}", file=sys.stderr)

    try:
        result = service.transcribe_file(
            str(source),
            provider_name=provider,
            model=model,
            language=args.language,
            device=args.device,
            hotwords_enabled=not args.no_hotwords,
            hotword_domains=args.hotword_domain,
            progress_callback=_progress,
        )
    except TranscriptionError as exc:
        print(f"ERROR: could not transcribe ({exc.error_type})", file=sys.stderr)
        if not args.no_history:
            record_safely(
                "transcription",
                args.db,
                file_path=str(source),
                file_format=args.target_format,
                provider=provider,
                requested_provider=provider,
                model=model,
                source_language=args.language,
                success=0,
                error_type=getattr(exc, "error_type", "unknown"),
            )
        return 2
    except Exception as exc:  # noqa: BLE001
        print(f"ERROR: could not transcribe ({type(exc).__name__})", file=sys.stderr)
        if not args.no_history:
            record_safely(
                "transcription",
                args.db,
                file_path=str(source),
                file_format=args.target_format,
                provider=provider,
                requested_provider=provider,
                model=model,
                source_language=args.language,
                success=0,
                error_type="unknown",
            )
        return 2
    try:
        content = service.render(result, args.target_format)
    except TranscriptionError as exc:
        print(
            f"ERROR: could not generate the subtitles ({exc.error_type})",
            file=sys.stderr,
        )
        return 2
    if args.output:
        destination = Path(args.output).expanduser()
    else:
        destination = source.with_name(
            f"{source.stem}_transcribed.{args.target_format}"
        )
    try:
        destination.parent.mkdir(parents=True, exist_ok=True)
        atomic_write_text(str(destination), content, encoding="utf-8")
    except OSError as exc:
        print(
            f"ERROR: could not save the transcription ({type(exc).__name__})",
            file=sys.stderr,
        )
        return 2
    metrics = result.metrics
    print(
        f"OK {source} -> {destination} "
        f"({len(result.segments)} cues, language: {result.language})"
    )
    if args.stats_json and metrics is not None:
        print(
            json.dumps(metrics.to_dict(), ensure_ascii=False, sort_keys=True),
        )
    if not args.no_history:
        try:
            from .services.history_store import HistoryStore

            with HistoryStore(args.db) as store:
                store.record_transcription_result(
                    result,
                    file_path=str(source),
                    file_format=args.target_format,
                )
        except Exception as exc:  # noqa: BLE001
            print(
                f"WARNING: could not record the history ({type(exc).__name__})",
                file=sys.stderr,
            )
    return 0


def _extract_cue_count(output_path: str) -> Optional[int]:
    """Best-effort cue count of an extracted file, for history and JSON."""
    try:
        from .services.subtitle_service import read_subtitle_file

        service = SubtitleService()
        content = read_subtitle_file(output_path)
        items = service.parse_subtitles(
            content, service.detect_format(content, output_path)
        )
        return len(items)
    except Exception:  # noqa: BLE001
        return None


def _run_extract(args: argparse.Namespace, parser: argparse.ArgumentParser) -> int:
    from .services.embedded_subtitle_service import (
        EmbeddedSubtitleError,
        EmbeddedSubtitleService,
    )

    source = Path(args.input).expanduser()
    service = EmbeddedSubtitleService()
    try:
        probe = service.probe_tracks(str(source))
    except EmbeddedSubtitleError as exc:
        print(
            f"ERROR: could not inspect the file ({exc.error_type}): {exc}",
            file=sys.stderr,
        )
        return 2

    if args.list:
        if args.stats_json:
            payload = {
                "input": str(source),
                "tracks": [
                    {
                        "number": number,
                        "stream_index": track.stream_index,
                        "codec": track.codec,
                        "kind": track.kind,
                        "language": track.language,
                        "title": track.title,
                        "is_default": track.is_default,
                        "is_forced": track.is_forced,
                        "native_format": track.native_format,
                    }
                    for number, track in enumerate(probe.tracks)
                ],
            }
            print(json.dumps(payload, ensure_ascii=False, sort_keys=True))
        elif not probe.tracks:
            print("no embedded subtitle tracks", file=sys.stderr)
        else:
            print(f"subtitle tracks in {source}:")
            for number, track in enumerate(probe.tracks):
                if track.kind == "text":
                    detail = f"text, native format .{track.native_format}"
                elif track.kind == "image":
                    detail = "image (requires OCR; not extracted)"
                else:
                    detail = "unsupported (not extracted)"
                print(
                    f"  [{number}] stream {track.stream_index} · "
                    f"{track.describe()} — {detail}"
                )
        return 0 if probe.tracks else 2

    chosen = None
    if args.track is not None:
        if not 0 <= args.track < len(probe.tracks):
            print(
                f"ERROR: track {args.track} does not exist "
                f"({len(probe.tracks)} subtitle tracks; see --list)",
                file=sys.stderr,
            )
            return 2
        chosen = probe.tracks[args.track]
    try:
        result = service.extract(
            str(source),
            track=chosen,
            output_path=args.output,
            output_format=args.target_format,
        )
    except EmbeddedSubtitleError as exc:
        print(
            f"ERROR: could not extract ({exc.error_type}): {exc}",
            file=sys.stderr,
        )
        if not args.no_history:
            record_safely(
                "extraction",
                args.db,
                file_path=str(source),
                file_format=args.target_format,
                provider="ffmpeg",
                requested_provider="ffmpeg",
                success=0,
                error_type=exc.error_type,
            )
        return 2
    cue_count = _extract_cue_count(result.output_path)
    mode = "stream copy" if result.lossless else "converted"
    print(
        f"OK {source} -> {result.output_path} "
        f"(track: {result.track.describe()}, {mode}, {cue_count} cues)"
    )
    if chosen is None and len(probe.text_tracks) > 1:
        print(
            "NOTE: several text tracks; the container default was extracted "
            "— use --list and --track to choose another",
            file=sys.stderr,
        )
    if result.image_tracks:
        names = ", ".join(track.describe() for track in result.image_tracks)
        print(
            f"NOTE: image-based tracks were not extracted (they require OCR): {names}",
            file=sys.stderr,
        )
    if result.unsupported_tracks:
        names = ", ".join(track.describe() for track in result.unsupported_tracks)
        print(
            "NOTE: tracks with unsupported codecs were not extracted "
            f"(those codecs cannot be extracted yet): {names}",
            file=sys.stderr,
        )
    if args.stats_json:
        stats_payload = result.to_dict()
        stats_payload["cue_count"] = cue_count
        print(json.dumps(stats_payload, ensure_ascii=False, sort_keys=True))
    if not args.no_history:
        record_safely(
            "extraction",
            args.db,
            file_path=str(source),
            file_format=result.output_format,
            source_language=result.track.language,
            provider="ffmpeg",
            requested_provider="ffmpeg",
            number_of_cues=cue_count,
            duration_ms=result.duration_ms,
            success=1,
        )
    return 0


def _run_merge(args: argparse.Namespace, parser: argparse.ArgumentParser) -> int:
    from .services.merge_split_service import MergeSplitError, MergeSplitService

    inputs = [str(Path(raw).expanduser()) for raw in args.inputs]
    try:
        result = MergeSplitService().merge(inputs, output_path=args.output)
    except MergeSplitError as exc:
        print(
            f"ERROR: could not merge ({exc.error_type}): {exc}",
            file=sys.stderr,
        )
        if not args.no_history:
            record_safely(
                "merge",
                args.db,
                file_path=inputs[0] if inputs else "",
                success=0,
                error_type=exc.error_type,
            )
        return 2
    print(f"OK {' + '.join(inputs)} -> {result.output_path} ({result.cue_count} cues)")
    if args.stats_json:
        print(json.dumps(result.to_dict(), ensure_ascii=False, sort_keys=True))
    if not args.no_history:
        record_safely(
            "merge",
            args.db,
            file_path=inputs[0],
            file_format=result.output_format,
            number_of_cues=result.cue_count,
            duration_ms=result.duration_ms,
            success=1,
        )
    return 0


def _run_split(args: argparse.Namespace, parser: argparse.ArgumentParser) -> int:
    from .services.merge_split_service import (
        MergeSplitError,
        MergeSplitService,
        parse_split_time,
    )

    source = str(Path(args.input).expanduser())
    at_ms: Optional[int] = None
    if args.at is not None:
        try:
            at_ms = parse_split_time(args.at)
        except ValueError:
            print(
                f"ERROR: invalid split time: {args.at!r} "
                "(use HH:MM:SS.mmm or plain seconds)",
                file=sys.stderr,
            )
            if not args.no_history:
                record_safely(
                    "split",
                    args.db,
                    file_path=source,
                    success=0,
                    error_type="invalid_split_time",
                )
            return 2
    part1_path = part2_path = None
    if args.output_dir is not None:
        source_path = Path(source)
        part1_path = str(
            Path(args.output_dir) / f"{source_path.stem}_part1{source_path.suffix}"
        )
        part2_path = str(
            Path(args.output_dir) / f"{source_path.stem}_part2{source_path.suffix}"
        )
    try:
        result = MergeSplitService().split(
            source,
            at_ms=at_ms,
            cue_count=args.count,
            part1_path=part1_path,
            part2_path=part2_path,
        )
    except MergeSplitError as exc:
        print(
            f"ERROR: could not split ({exc.error_type}): {exc}",
            file=sys.stderr,
        )
        if not args.no_history:
            record_safely(
                "split",
                args.db,
                file_path=source,
                success=0,
                error_type=exc.error_type,
            )
        return 2
    print(
        f"OK {source} -> {result.part1_path} + {result.part2_path} "
        f"({result.part1_cues} + {result.part2_cues} cues)"
    )
    if args.stats_json:
        print(json.dumps(result.to_dict(), ensure_ascii=False, sort_keys=True))
    if not args.no_history:
        record_safely(
            "split",
            args.db,
            file_path=source,
            file_format=result.output_format,
            number_of_cues=result.part1_cues + result.part2_cues,
            duration_ms=result.duration_ms,
            success=1,
        )
    return 0


def _run_pipeline(args: argparse.Namespace, parser: argparse.ArgumentParser) -> int:
    from .services.media_pipeline import (
        MediaPipeline,
        PipelineConfig,
        PipelineConfigError,
        record_pipeline_result,
    )
    from .services.transcription_cohere import MODEL_ID

    source = str(Path(args.input).expanduser())
    transcribe = args.transcribe
    if transcribe is None:
        suffix = Path(source).suffix.lower()
        transcribe = suffix not in {".srt", ".vtt", ".ass", ".ssa", ".txt"}
    transcription_model = args.model or MODEL_ID
    try:
        config = PipelineConfig(
            input_media=source,
            output_subtitle=str(Path(args.output).expanduser())
            if args.output
            else None,
            transcription_enabled=transcribe,
            transcription_provider=args.transcription_provider,
            transcription_model=transcription_model,
            transcription_language=args.language,
            transcription_device=args.device,
            clean_enabled=args.clean,
            qa_enabled=args.qa,
            qa_strict=args.strict,
            translation_enabled=args.translate,
            source_language=args.source_language,
            target_language=args.target_language,
            provider=args.provider,
            max_retries=args.max_retries,
            fallback_enabled=not args.no_fallback,
            output_format=args.target_format,
            burn_in_enabled=args.burn_in,
            output_video=str(Path(args.video_output).expanduser())
            if args.video_output
            else None,
        ).validate()
    except PipelineConfigError as exc:
        parser.error(str(exc))

    def _progress(stage: str, payload: object) -> None:
        if isinstance(payload, dict) and payload.get("state") == "started":
            print(f"... etapa: {stage}", file=sys.stderr)
        elif stage == "transcription" and isinstance(payload, dict):
            if payload.get("language_oscillation"):
                print(
                    f"... transcription language warning: "
                    f"{payload.get('language_switches')} language switches; "
                    "short inserts in another language may be missed",
                    file=sys.stderr,
                )
            elif payload.get("backend_diverged"):
                print(
                    f"... transcription backend diverged: {payload.get('backend')} "
                    f"(probe declared {payload.get('probe_backend')})",
                    file=sys.stderr,
                )
            elif payload.get("backend"):
                print(
                    f"... transcription backend: {payload['backend']}",
                    file=sys.stderr,
                )
            count = payload.get("segments")
            if count:
                print(f"... transcription: {count} segments", file=sys.stderr)

    pipeline_service = MediaPipeline()
    if (
        getattr(args, "marian_unit", None) is not None
        or getattr(args, "polish", None) is not None
    ):
        from .services.config_service import ConfigService

        run_config = ConfigService()
        if getattr(args, "marian_unit", None) is not None:
            run_config.config["marian_unit_size"] = args.marian_unit
        if getattr(args, "polish", None) is not None:
            # In-memory only: the flag scopes this run, never the saved settings.
            run_config.config["polish_enabled"] = args.polish
        pipeline_service = MediaPipeline(config_service=run_config)
    try:
        result = pipeline_service.run(config, progress_callback=_progress)
    except Exception as exc:  # noqa: BLE001
        print(
            f"ERROR: could not complete the pipeline ({type(exc).__name__})",
            file=sys.stderr,
        )
        return 1
    if not args.no_history:
        record_pipeline_result(result, config, args.db)
    if args.stats_json:
        print(json.dumps(result.to_dict(), ensure_ascii=False, sort_keys=True))
    else:
        for stage in result.stages:
            print(f"{stage.status:>9}  {stage.name}")
        if result.success:
            print(f"OK {source} -> {result.output_subtitle}")
            if result.output_video:
                print(f"Video: {result.output_video}")
        elif result.cancelled:
            print("Cancelled.", file=sys.stderr)
        else:
            for error in result.errors:
                print(
                    f"ERROR [{error['stage']}] {error['error_type']}: "
                    f"{error['message']}",
                    file=sys.stderr,
                )
    return 0 if result.success else 1


def _run_serve(args: argparse.Namespace, parser: argparse.ArgumentParser) -> int:
    try:
        import uvicorn
    except ImportError:
        print(
            "ERROR: the API requires the 'api' extra (python -m pip install '.[api]')",
            file=sys.stderr,
        )
        return 2
    if not 1 <= args.port <= 65535:
        parser.error("--port must be between 1 and 65535")

    is_loopback = _is_loopback_bind_host(args.host)
    if not is_loopback and not getattr(args, "allow_remote", False):
        parser.error(
            f"binding to non-loopback interface '{args.host}' exposes an unauthenticated service; "
            "pass --allow-remote to explicitly permit external access"
        )
    if not is_loopback:
        print(
            f"WARNING: SRT4U API is bound to non-loopback host '{args.host}' without authentication.",
            file=sys.stderr,
        )

    from .api.app import app as api_app

    print(
        f"SRT4U API running on http://{args.host}:{args.port} "
        f"(docs at http://{args.host}:{args.port}/docs)"
    )
    uvicorn.run(api_app, host=args.host, port=args.port, log_level="info")
    return 0


def main(argv: Optional[List[str]] = None) -> int:
    parser = _build_parser()
    args = parser.parse_args(argv)
    if args.command == "process":
        return _process(args, parser)
    if args.command in {"analyze", "qa"}:
        return _run_analysis(args, parser)
    if args.command == "benchmark":
        return _run_benchmark(args, parser)
    if args.command == "history":
        return _run_history(args, parser)
    if args.command == "transcribe":
        return _run_transcribe(args, parser)
    if args.command == "extract":
        return _run_extract(args, parser)
    if args.command == "merge":
        return _run_merge(args, parser)
    if args.command == "split":
        return _run_split(args, parser)
    if args.command == "pipeline":
        return _run_pipeline(args, parser)
    if args.command == "serve":
        return _run_serve(args, parser)
    parser.error("unrecognized command")
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
