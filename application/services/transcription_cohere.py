"""Cohere Transcribe provider running the pinned CrispASR companion binary.

CrispASR is an external binary (like FFmpeg): the runtime and the GGUF model
download on first use, pinned by version and sha256, and every run records
the backend the runtime itself declares in its log. A run whose declared
backend cannot be read, or that differs from the expected one, surfaces that
fact in the result instead of silently degrading to CPU.
"""

from __future__ import annotations

import hashlib
import http.client
import json
import os
import platform as platform_module
import re
import shutil
import subprocess
import sys
import tarfile
import tempfile
import threading
import time
import urllib.request
import wave
import zipfile
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass
from pathlib import Path
from typing import Dict, List, Optional, Tuple

from ..logging_setup import get_logger
from .transcription_models import (
    TranscriptionMetrics,
    TranscriptionResult,
    TranscriptionSegment,
)
from .transcription_pre_asr import (
    OSCILLATION_SWITCH_THRESHOLD,
    WINDOW_CAP_MS,
    SpeechSegment,
    build_routing_windows,
    parse_vad_segments,
    uncovered_speech,
)
from .transcription_providers import (
    ProgressCallback,
    TranscriptionCancelledError,
    TranscriptionConfig,
    TranscriptionError,
    TranscriptionFFmpegError,
    TranscriptionModelError,
    TranscriptionNotInstalledError,
    TranscriptionProvider,
    TranscriptionRegistry,
    TranscriptionUnknownError,
)

logger = get_logger("transcription")

CRISPASR_VERSION = "0.8.61"
_CRISPASR_RELEASE = (
    f"https://github.com/CrispStrobe/CrispASR/releases/download/v{CRISPASR_VERSION}"
)

MODEL_ID = "cohere-transcribe-2-nano"
MODEL_REPO = "cstr/cohere-transcribe-2.0-nano-GGUF"
MODEL_REVISION = "e6ea048e799a67d0d41085ccb48d72f34a6aaecb"
MODEL_FILENAME = "cohere-transcribe-2-nano-q8_0.gguf"
MODEL_SHA256 = "190d17c4cc5eb57cea55d4b8dae41ec1c033c6f7e8a7bd1efcd526d0cc4e9037"
MODEL_SIZE_BYTES = 504_498_240
MODEL_URL = (
    f"https://huggingface.co/{MODEL_REPO}/resolve/{MODEL_REVISION}/{MODEL_FILENAME}"
)

# Model catalogue: model id -> (size, description).
COHERE_MODELS: Dict[str, Tuple[str, str]] = {
    MODEL_ID: ("481 MB", "Cohere Transcribe 2.0 Nano, local CrispASR runtime"),
}

# The model card lists fifteen languages; anything else is rejected up front
# instead of failing cryptically inside the runtime.
COHERE_LANGUAGES = (
    "ar",
    "de",
    "en",
    "es",
    "fr",
    "hi",
    "id",
    "it",
    "ja",
    "ko",
    "nl",
    "pl",
    "pt",
    "vi",
    "zh",
)

# Fragment loop: 60 s chunks, 5 s overlap (study design); seam policy is P3.
CHUNK_SECONDS = 60
OVERLAP_SECONDS = 5

# Ladder figures from the ASR study (width 3 peaked at 3.4 GB on 4 GB);
# P0 re-measures them on the target laptop, so they stay parameters.
VRAM_PER_INSTANCE_MIB = 1200
MAX_PARALLEL_WIDTH = 3

# Segmentation ceilings for the direct P1 grouping of words into cues.
MAX_SEGMENT_MS = 7000
MAX_SEGMENT_CHARS = 84
GAP_BREAK_MS = 700

_SENTENCE_END = re.compile(r"[.!?…][\"'”’)\]]*$")
_BACKEND_TOKEN = re.compile(r"backend\s+([A-Za-z]+)\d*")
_LOAD_BACKEND = re.compile(r"load_backend: loaded\s+([A-Za-z]+)\s+backend")
_DURATION = re.compile(r"Duration:\s*(\d+):(\d+):(\d+)\.(\d+)")


@dataclass(frozen=True)
class RuntimeAsset:
    """One pinned CrispASR release asset and the backend it must declare."""

    variant: str
    filename: str
    sha256: str
    size_bytes: int
    backend: str

    @property
    def url(self) -> str:
        return f"{_CRISPASR_RELEASE}/{self.filename}"


RUNTIME_ASSETS: Dict[str, RuntimeAsset] = {
    asset.variant: asset
    for asset in (
        RuntimeAsset(
            "linux-x86_64-cuda13",
            "crispasr-linux-x86_64-cuda13.tar.gz",
            "0dc8f26fade208a5fdd87381f6b8ea35a7f76fecc718243ccc3badff4ff60db8",
            233_149_687,
            "cuda",
        ),
        RuntimeAsset(
            "linux-x86_64-vulkan",
            "crispasr-linux-x86_64-vulkan.tar.gz",
            "479b57c950200bd191a06682e1b08a46b99c21768c23bc0984a88ca9a20b33c3",
            73_376_746,
            "vulkan",
        ),
        RuntimeAsset(
            "linux-x86_64",
            "crispasr-linux-x86_64.tar.gz",
            "f1ada06d9b60820d5367df9b1b4f53aca3197000c2228821a9faa93cc8de474b",
            46_010_891,
            "cpu",
        ),
        RuntimeAsset(
            "darwin-arm64",
            "crispasr-macos-arm64.tar.gz",
            "d01952d298a0e9f865b0bb73fb83996acc9e54119445e6582405fdc6068f3e5e",
            19_436_865,
            "metal",
        ),
        RuntimeAsset(
            "windows-x86_64-cuda13",
            "crispasr-windows-x86_64-cuda13.zip",
            "3de98a08ba70cc2f4ff89faba7c421eda56b12bd042307db2f2483b4cd316009",
            615_309_198,
            "cuda",
        ),
        RuntimeAsset(
            "windows-x86_64-vulkan",
            "crispasr-windows-x86_64-vulkan.zip",
            "528de6bcf1c98691a7c6900ab2599c194725b62613b77429ea534b43b70a8071",
            38_348_609,
            "vulkan",
        ),
        RuntimeAsset(
            "windows-x86_64",
            "crispasr-windows-x86_64-cpu.zip",
            "35dcb2920a5b0f8f2f9c4f70245baa3ba02b3ad67658e6415273898bb9ae7dee",
            10_057_571,
            "cpu",
        ),
    )
}

# The Linux CUDA tarball ships no libcudart/libcublas, and without them ggml
# falls back to CPU in silence; the study's fix (CUDA 13 wheels) is pinned here.


@dataclass(frozen=True)
class CudaWheel:
    """One pinned PyPI wheel carrying CUDA 13 runtime libraries."""

    filename: str
    url: str
    sha256: str
    size_bytes: int


CUDA_WHEELS: Tuple[CudaWheel, ...] = (
    CudaWheel(
        filename=(
            "nvidia_cuda_runtime-13.5.76-py3-none-manylinux2014_x86_64"
            ".manylinux_2_17_x86_64.whl"
        ),
        url=(
            "https://files.pythonhosted.org/packages/88/50/"
            "3e587a53bc63b696945a9d40b61c30d4bf96d811883fd84f0b745a3981ce/"
            "nvidia_cuda_runtime-13.5.76-py3-none-manylinux2014_x86_64"
            ".manylinux_2_17_x86_64.whl"
        ),
        sha256="9b23c3a1cfd00e47ab730c5f74c5ae75521feb803bf4e65b7870e8b6bbff5f13",
        size_bytes=2_510_506,
    ),
    CudaWheel(
        filename="nvidia_cublas-13.8.2.12-py3-none-manylinux_2_27_x86_64.whl",
        url=(
            "https://files.pythonhosted.org/packages/04/36/"
            "c6f716dbd080fa030e6056261f238fb82c2b78d94e5074460740f61384b3/"
            "nvidia_cublas-13.8.2.12-py3-none-manylinux_2_27_x86_64.whl"
        ),
        sha256="21721774d8e7044debec3034ecc1a8cd22e173eb6dae5d7f5f8a014852382894",
        size_bytes=439_349_182,
    ),
)
_CUDA_LIB_PREFIXES = ("libcudart.so", "libcublas.so", "libcublasLt.so")


def cohere_dir(config_service: Optional[object] = None) -> Path:
    """Root for the downloaded runtime and model (env-overridable)."""
    override = os.environ.get("SRT4U_COHERE_DIR")
    if override:
        return Path(override).expanduser()
    config_dir = getattr(config_service, "config_dir", None)
    if not isinstance(config_dir, str) or not config_dir:
        from .config_service import ConfigService

        config_dir = ConfigService().config_dir
    return Path(config_dir) / "cohere"


def platform_supported(sys_platform: str, machine: str) -> bool:
    """True when a pinned CrispASR asset exists for this platform at all."""
    if sys_platform == "darwin":
        return machine in ("arm64", "aarch64")
    if sys_platform in ("linux", "win32"):
        return machine in ("x86_64", "AMD64", "amd64")
    return False


def select_runtime_asset(
    sys_platform: str,
    machine: str,
    device: str,
    *,
    has_nvidia: bool,
    has_vulkan_gpu: bool,
) -> Optional[RuntimeAsset]:
    """Pick the ladder step for this machine; None when unsupported."""
    if not platform_supported(sys_platform, machine):
        return None
    if sys_platform == "darwin":
        return RUNTIME_ASSETS["darwin-arm64"]
    prefix = "linux" if sys_platform == "linux" else "windows"
    if device == "cpu":
        return RUNTIME_ASSETS[f"{prefix}-x86_64"]
    if device == "cuda" or has_nvidia:
        return RUNTIME_ASSETS[f"{prefix}-x86_64-cuda13"]
    if has_vulkan_gpu:
        return RUNTIME_ASSETS[f"{prefix}-x86_64-vulkan"]
    return RUNTIME_ASSETS[f"{prefix}-x86_64"]


def parallel_width(backend: str, vram_mib: Optional[int]) -> int:
    """Co-resident instances for a backend; only CUDA has a measured rule."""
    if backend != "cuda" or not vram_mib:
        return 1
    return max(1, min(MAX_PARALLEL_WIDTH, vram_mib // VRAM_PER_INSTANCE_MIB))


def probe_nvidia() -> Tuple[bool, Optional[int]]:
    """(present, total VRAM MiB) from nvidia-smi; absence is not an error."""
    exe = shutil.which("nvidia-smi")
    if not exe:
        return False, None
    try:
        proc = subprocess.run(
            [
                exe,
                "--query-gpu=memory.total",
                "--format=csv,noheader,nounits",
            ],
            capture_output=True,
            text=True,
            timeout=10,
            check=False,
        )
    except OSError, subprocess.SubprocessError:
        return False, None
    if proc.returncode != 0:
        return False, None
    for line in proc.stdout.splitlines():
        line = line.strip()
        if line.isdigit():
            return True, int(line)
    return False, None


def probe_vulkan_gpu(sys_platform: str) -> bool:
    """Heuristic discrete/integrated GPU presence for the Vulkan step."""
    if sys_platform == "linux":
        drm = Path("/sys/class/drm")
        try:
            cards = sorted(drm.glob("card[0-9]*"))
        except OSError:
            return False
        for card in cards:
            try:
                vendor = (
                    (card / "device" / "vendor").read_text(encoding="ascii").strip()
                )
            except OSError:
                continue
            if vendor in ("0x8086", "0x1002", "0x10de"):
                return True
        return False
    if sys_platform == "win32":
        system32 = Path(os.environ.get("SystemRoot", r"C:\Windows")) / "System32"
        return (system32 / "vulkan-1.dll").exists()
    return False


def normalize_backend(token: str) -> str:
    """Map a raw ggml backend token (CUDA0, MTL0, Vulkan0) to its step name."""
    cleaned = token.strip().upper().rstrip("0123456789")
    return {
        "CUDA": "cuda",
        "CPU": "cpu",
        "VULKAN": "vulkan",
        "MTL": "metal",
        "METAL": "metal",
    }.get(cleaned, cleaned.lower())


def parse_backend_declaration(stderr_text: str) -> Optional[str]:
    """Read the backend CrispASR declares for the Cohere model in its log.

    The authoritative line is the ``cohere_v2:`` banner (``backend CUDA0``);
    the ggml ``load_backend`` lines are the fallback (the accelerator counts,
    because a CPU backend library is always loaded alongside it).
    """
    for line in stderr_text.splitlines():
        if "cohere_v2" in line and "backend" in line:
            match = _BACKEND_TOKEN.search(line)
            if match:
                return normalize_backend(match.group(1))
    loaded = [
        normalize_backend(m.group(1)) for m in _LOAD_BACKEND.finditer(stderr_text)
    ]
    for candidate in ("cuda", "vulkan", "metal"):
        if candidate in loaded:
            return candidate
    if "cpu" in loaded:
        return "cpu"
    return None


@dataclass(frozen=True)
class _Word:
    start_ms: int
    end_ms: int
    text: str


def _word_from_json(raw: object) -> Optional[_Word]:
    if not isinstance(raw, dict):
        return None
    text = raw.get("text")
    if not isinstance(text, str) or not text.strip():
        return None
    start: Optional[int] = None
    end: Optional[int] = None
    offsets = raw.get("offsets")
    if isinstance(offsets, dict):
        raw_start, raw_end = offsets.get("from"), offsets.get("to")
        if isinstance(raw_start, int) and isinstance(raw_end, int):
            start, end = raw_start, raw_end
    if start is None or end is None:
        t0, t1 = raw.get("t0"), raw.get("t1")
        if isinstance(t0, (int, float)) and isinstance(t1, (int, float)):
            start, end = int(t0 * 10), int(t1 * 10)
    if start is None or end is None:
        return None
    return _Word(start, max(end, start + 1), text.strip())


def parse_ojf_words(payload: object) -> Tuple[List[_Word], Optional[str]]:
    """Chunk-local words and the detected language from a ``-ojf`` payload."""
    words: List[_Word] = []
    language: Optional[str] = None
    if not isinstance(payload, dict):
        return words, language
    crisp = payload.get("crispasr")
    if isinstance(crisp, dict):
        raw_language = crisp.get("language")
        if isinstance(raw_language, str) and raw_language:
            language = raw_language
    entries = payload.get("transcription")
    if not isinstance(entries, list):
        return words, language
    for entry in entries:
        if not isinstance(entry, dict):
            continue
        raw_words = entry.get("words")
        if isinstance(raw_words, list) and raw_words:
            for raw in raw_words:
                word = _word_from_json(raw)
                if word is not None:
                    words.append(word)
            continue
        # A block without word timings still contributes its text span.
        text = entry.get("text")
        offsets = entry.get("offsets")
        if isinstance(text, str) and text.strip() and isinstance(offsets, dict):
            start, end = offsets.get("from"), offsets.get("to")
            if isinstance(start, int) and isinstance(end, int):
                words.append(_Word(start, max(end, start + 1), text.strip()))
    words.sort(key=lambda word: (word.start_ms, word.end_ms))
    return words, language


def chunk_bounds(duration_ms: int) -> List[Tuple[int, int]]:
    """(start, end) ms windows: 60 s chunks stepped by 55 s."""
    if duration_ms <= 0:
        return [(0, 0)]
    step_ms = (CHUNK_SECONDS - OVERLAP_SECONDS) * 1000
    size_ms = CHUNK_SECONDS * 1000
    bounds: List[Tuple[int, int]] = []
    start = 0
    while True:
        end = min(start + size_ms, duration_ms)
        bounds.append((start, end))
        if end >= duration_ms:
            return bounds
        start += step_ms


def assemble_segments(
    chunk_words: List[List[_Word]], bounds: List[Tuple[int, int]]
) -> List[TranscriptionSegment]:
    """Merge per-chunk words into cues with the direct P1 grouping policy.

    Each chunk owns the words starting before the next chunk starts, so the
    overlap is never double-counted; grouping breaks on sentence-final
    punctuation, long pauses and the safety ceilings above.
    """
    owned: List[_Word] = []
    for index, words in enumerate(chunk_words):
        if index + 1 < len(bounds):
            limit = bounds[index + 1][0]
            owned.extend(word for word in words if word.start_ms < limit)
        else:
            owned.extend(words)
    owned.sort(key=lambda word: (word.start_ms, word.end_ms))
    return _group_words_into_segments(owned)


def _group_words_into_segments(words: List[_Word]) -> List[TranscriptionSegment]:
    """Group time-ordered words into cues (sentence end, pause, ceilings)."""
    segments: List[TranscriptionSegment] = []
    current: List[_Word] = []

    def flush() -> None:
        if not current:
            return
        text = " ".join(word.text for word in current).strip()
        if text:
            segments.append(
                TranscriptionSegment(
                    index=len(segments) + 1,
                    start_ms=current[0].start_ms,
                    end_ms=max(word.end_ms for word in current),
                    text=text,
                )
            )
        current.clear()

    for word in words:
        if current:
            gap = word.start_ms - current[-1].end_ms
            span = word.end_ms - current[0].start_ms
            chars = (
                sum(len(item.text) for item in current) + len(current) + len(word.text)
            )
            if gap > GAP_BREAK_MS or span > MAX_SEGMENT_MS or chars > MAX_SEGMENT_CHARS:
                flush()
        current.append(word)
        if _SENTENCE_END.search(word.text):
            flush()
    flush()
    return segments


# One decoded span of the routed timeline: (start, end, language, words).
# The language is None when the decode carried no detection at all.
RoutedUnit = Tuple[int, int, Optional[str], List[_Word]]


def _word_stream(units: List[RoutedUnit]) -> List[Tuple[_Word, Optional[str]]]:
    """Every decoded word with its unit's language, in timeline order."""
    stream = [(word, unit[2]) for unit in units for word in unit[3]]
    stream.sort(key=lambda item: (item[0].start_ms, item[0].end_ms))
    return stream


def assemble_routed_units(units: List[RoutedUnit]) -> List[TranscriptionSegment]:
    """Assemble cues per language run; no cue ever crosses a language change.

    The word stream is cut wherever the language changes — a rescue
    inside a window splits the window's run around it — and each run is
    assembled on its own and annotated with its language.
    """
    segments: List[TranscriptionSegment] = []
    run_words: List[_Word] = []
    run_language: Optional[str] = None

    def flush() -> None:
        if run_words:
            for segment in _group_words_into_segments(run_words):
                segment.language = run_language
                segments.append(segment)
        run_words.clear()

    for word, language in _word_stream(units):
        if run_words and language != run_language:
            flush()
        run_language = language
        run_words.append(word)
    flush()
    segments.sort(key=lambda segment: (segment.start_ms, segment.end_ms))
    for position, segment in enumerate(segments, 1):
        segment.index = position
    return segments


def language_groups(
    units: List[RoutedUnit],
) -> List[Tuple[Optional[str], int, int, int]]:
    """(language, start, end, word count) per maximal same-language run."""
    groups: List[Tuple[Optional[str], int, int, int]] = []
    for word, language in _word_stream(units):
        if groups and groups[-1][0] == language:
            prev = groups[-1]
            groups[-1] = (
                language,
                prev[1],
                max(prev[2], word.end_ms),
                prev[3] + 1,
            )
        else:
            groups.append((language, word.start_ms, word.end_ms, 1))
    return groups


def _sha256_of(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for block in iter(lambda: handle.read(1 << 20), b""):
            digest.update(block)
    return digest.hexdigest()


def _download_pinned(
    url: str,
    dest: Path,
    *,
    sha256: str,
    size_bytes: int,
    item: str,
    progress_callback: Optional[ProgressCallback],
) -> None:
    """Download to a ``.part`` sibling, verify the pin, then move into place."""
    dest.parent.mkdir(parents=True, exist_ok=True)
    part = dest.with_suffix(dest.suffix + ".part")
    request = urllib.request.Request(url, headers={"User-Agent": "SRT4U"})
    digest = hashlib.sha256()
    downloaded = 0
    last_pct = -1
    try:
        with (
            urllib.request.urlopen(request, timeout=60) as response,
            part.open("wb") as handle,
        ):
            while True:
                block = response.read(1 << 20)
                if not block:
                    break
                handle.write(block)
                digest.update(block)
                downloaded += len(block)
                if progress_callback is not None and size_bytes > 0:
                    pct = int(downloaded * 100 // size_bytes)
                    if pct != last_pct:
                        last_pct = pct
                        progress_callback(
                            "downloading",
                            {
                                "item": item,
                                "downloaded": downloaded,
                                "total": size_bytes,
                                "pct": pct,
                            },
                        )
    except OSError, http.client.HTTPException:
        part.unlink(missing_ok=True)
        raise TranscriptionModelError(
            f"Could not download {dest.name}; check the connection and retry"
        ) from None
    if digest.hexdigest() != sha256:
        part.unlink(missing_ok=True)
        raise TranscriptionModelError(
            f"Checksum mismatch for {dest.name}; the download was discarded"
        )
    part.replace(dest)


def _extract_archive(archive: Path, tree: Path) -> None:
    """Extract a runtime archive, refusing members that escape the tree."""
    if tree.exists():
        shutil.rmtree(tree)
    tree.mkdir(parents=True)
    if archive.name.endswith(".zip"):
        with zipfile.ZipFile(archive) as bundle:
            for member in bundle.namelist():
                target = (tree / member).resolve()
                if not str(target).startswith(str(tree.resolve())):
                    raise TranscriptionModelError(
                        f"Runtime archive member escapes its folder: {member}"
                    )
                bundle.extract(member, tree)
    else:
        with tarfile.open(archive, "r:gz") as bundle:
            bundle.extractall(tree, filter="data")


class CohereProvider(TranscriptionProvider):
    """Cohere Transcribe 2.0 Nano via the pinned CrispASR companion binary."""

    name = "cohere"

    def __init__(self, config_service: Optional[object] = None) -> None:
        self.config_service = config_service
        self._lib_dir: Optional[Path] = None
        self._vram_mib: Optional[int] = None

    def is_available(self) -> bool:
        override = os.environ.get("SRT4U_COHERE_BIN")
        if override:
            return Path(override).expanduser().is_file()
        return platform_supported(sys.platform, platform_module.machine())

    def supported_models(self) -> List[str]:
        return list(COHERE_MODELS)

    def _installed_binary(self, root: Path, asset: RuntimeAsset) -> Optional[Path]:
        marker = root / "install.json"
        if not marker.is_file():
            return None
        try:
            data = json.loads(marker.read_text(encoding="utf-8"))
        except OSError, json.JSONDecodeError:
            return None
        if (
            data.get("version") != CRISPASR_VERSION
            or data.get("variant") != asset.variant
            or data.get("sha256") != asset.sha256
        ):
            return None
        relative = data.get("binary")
        if not isinstance(relative, str):
            return None
        binary = root / relative
        return binary if binary.is_file() else None

    def _ensure_cuda_libs(
        self, root: Path, progress_callback: Optional[ProgressCallback]
    ) -> Path:
        lib_dir = root / "lib"
        marker = lib_dir / "cuda-libs.json"
        expected = {wheel.filename: wheel.sha256 for wheel in CUDA_WHEELS}
        if marker.is_file():
            try:
                recorded = json.loads(marker.read_text(encoding="utf-8"))
            except OSError, json.JSONDecodeError:
                recorded = None
            if recorded == expected and any(lib_dir.glob("libcublas.so*")):
                return lib_dir
        lib_dir.mkdir(parents=True, exist_ok=True)
        for wheel in CUDA_WHEELS:
            archive = root / wheel.filename
            _download_pinned(
                wheel.url,
                archive,
                sha256=wheel.sha256,
                size_bytes=wheel.size_bytes,
                item="cuda_libs",
                progress_callback=progress_callback,
            )
            with zipfile.ZipFile(archive) as bundle:
                for member in bundle.namelist():
                    base = Path(member).name
                    if base.startswith(_CUDA_LIB_PREFIXES):
                        (lib_dir / base).write_bytes(bundle.read(member))
            archive.unlink(missing_ok=True)
        marker.write_text(json.dumps(expected, sort_keys=True), encoding="utf-8")
        return lib_dir

    def _ensure_runtime(
        self, asset: RuntimeAsset, progress_callback: Optional[ProgressCallback]
    ) -> Path:
        root = cohere_dir(self.config_service) / "runtime" / asset.variant
        installed = self._installed_binary(root, asset)
        if installed is not None:
            if asset.variant == "linux-x86_64-cuda13":
                lib_dir = root / "lib"
                self._lib_dir = lib_dir if lib_dir.is_dir() else None
            return installed
        root.mkdir(parents=True, exist_ok=True)
        archive = root / asset.filename
        logger.info(
            "Downloading the CrispASR %s runtime (%s, %.0f MB) on first use",
            CRISPASR_VERSION,
            asset.variant,
            asset.size_bytes / 1_000_000,
        )
        _download_pinned(
            asset.url,
            archive,
            sha256=asset.sha256,
            size_bytes=asset.size_bytes,
            item="runtime",
            progress_callback=progress_callback,
        )
        tree = root / "tree"
        _extract_archive(archive, tree)
        archive.unlink(missing_ok=True)
        exe_names = (
            ("crispasr.exe", "crispasr") if sys.platform == "win32" else ("crispasr",)
        )
        candidates = [
            path
            for path in tree.rglob("*")
            if path.is_file() and path.name in exe_names
        ]
        if not candidates:
            raise TranscriptionModelError(
                "The CrispASR runtime archive did not contain the binary"
            )
        binary = min(candidates, key=lambda path: len(path.parts))
        if sys.platform != "win32":
            binary.chmod(binary.stat().st_mode | 0o111)
        if asset.variant == "linux-x86_64-cuda13":
            self._lib_dir = self._ensure_cuda_libs(root, progress_callback)
        marker_data = {
            "version": CRISPASR_VERSION,
            "variant": asset.variant,
            "sha256": asset.sha256,
            "binary": str(binary.relative_to(root)),
        }
        (root / "install.json").write_text(
            json.dumps(marker_data, sort_keys=True), encoding="utf-8"
        )
        return binary

    def _ensure_model(self, progress_callback: Optional[ProgressCallback]) -> Path:
        override = os.environ.get("SRT4U_COHERE_MODEL")
        if override:
            path = Path(override).expanduser()
            if not path.is_file():
                raise TranscriptionModelError(
                    f"Cohere model override not found: {path.name}"
                )
            return path
        path = cohere_dir(self.config_service) / "models" / MODEL_FILENAME
        if path.is_file() and path.stat().st_size == MODEL_SIZE_BYTES:
            # Size alone does not prove the cached bytes are the pinned
            # model, so acceptance re-hashes (once per run, ~1 s).
            if _sha256_of(path) == MODEL_SHA256:
                return path
            logger.warning(
                "The cached Cohere model failed its checksum; downloading it again"
            )
        logger.info(
            "Downloading the Cohere Transcribe model (%.0f MB) on first use",
            MODEL_SIZE_BYTES / 1_000_000,
        )
        _download_pinned(
            MODEL_URL,
            path,
            sha256=MODEL_SHA256,
            size_bytes=MODEL_SIZE_BYTES,
            item="model",
            progress_callback=progress_callback,
        )
        return path

    def _ffmpeg(self) -> str:
        from .video_burner_service import VideoBurnerService

        path = VideoBurnerService.get_ffmpeg_path()
        if not path:
            raise TranscriptionFFmpegError("FFmpeg is not available on this system")
        return path

    def _runtime_env(self, binary: Path) -> Dict[str, str]:
        env = dict(os.environ)
        extra = [str(binary.parent)]
        if self._lib_dir is not None:
            extra.insert(0, str(self._lib_dir))
        if sys.platform == "win32":
            env["PATH"] = os.pathsep.join(extra + [env.get("PATH", "")])
        elif sys.platform == "darwin":
            key = "DYLD_LIBRARY_PATH"
            env[key] = os.pathsep.join(extra + ([env[key]] if env.get(key) else []))
        else:
            key = "LD_LIBRARY_PATH"
            env[key] = os.pathsep.join(extra + ([env[key]] if env.get(key) else []))
        return env

    def _run_process(
        self,
        argv: List[str],
        env: Dict[str, str],
        cancel_event: Optional[threading.Event],
        timeout_s: float,
    ) -> Tuple[int, str]:
        """Run a child to completion; cancellation and timeout stay typed."""
        process = subprocess.Popen(
            argv,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.PIPE,
            text=True,
            encoding="utf-8",
            errors="replace",
            env=env,
        )
        deadline = time.monotonic() + timeout_s
        while True:
            try:
                _out, err = process.communicate(timeout=0.25)
                return process.returncode, err or ""
            except subprocess.TimeoutExpired:
                if cancel_event is not None and cancel_event.is_set():
                    process.terminate()
                    try:
                        process.communicate(timeout=5)
                    except subprocess.TimeoutExpired:
                        process.kill()
                        process.communicate()
                    raise TranscriptionCancelledError(
                        "transcription cancelled"
                    ) from None
                if time.monotonic() > deadline:
                    process.kill()
                    process.communicate()
                    raise TranscriptionUnknownError(
                        "CrispASR did not finish in time"
                    ) from None

    def _run_crispasr(
        self,
        binary: Path,
        env: Dict[str, str],
        model_path: Path,
        wav_path: Path,
        out_prefix: Path,
        language: Optional[str],
        cancel_event: Optional[threading.Event],
    ) -> Tuple[dict, str]:
        """One CrispASR run; returns the -ojf payload and declared backend."""
        argv = [
            str(binary),
            "-m",
            str(model_path),
            "-f",
            str(wav_path),
            "-ojf",
            "-of",
            str(out_prefix),
        ]
        if language:
            argv += ["-l", language]
        returncode, stderr = self._run_process(argv, env, cancel_event, timeout_s=1800)
        if returncode != 0:
            tail = stderr.strip()[-300:]
            raise TranscriptionUnknownError(
                f"CrispASR exited with code {returncode}: {tail}"
            )
        declared = parse_backend_declaration(stderr)
        if declared is None:
            raise TranscriptionUnknownError(
                "CrispASR did not declare its backend in its log"
            )
        json_path = Path(str(out_prefix) + ".json")
        try:
            payload = json.loads(json_path.read_text(encoding="utf-8"))
        except OSError, json.JSONDecodeError:
            raise TranscriptionUnknownError(
                "CrispASR did not produce a readable -ojf result"
            ) from None
        if not isinstance(payload, dict):
            raise TranscriptionUnknownError("CrispASR produced an invalid result")
        return payload, declared

    def _probe_backend(
        self,
        binary: Path,
        env: Dict[str, str],
        model_path: Path,
        cancel_event: Optional[threading.Event],
        work_dir: Path,
    ) -> str:
        """Startup probe: 1 s of silence must declare the expected backend."""
        silence = work_dir / "probe-silence.wav"
        with wave.open(str(silence), "wb") as handle:
            handle.setnchannels(1)
            handle.setsampwidth(2)
            handle.setframerate(16000)
            handle.writeframes(b"\x00\x00" * 16000)
        _payload, declared = self._run_crispasr(
            binary, env, model_path, silence, work_dir / "probe", "en", cancel_event
        )
        return declared

    def _media_duration_ms(self, ffmpeg: str, media_path: str) -> int:
        try:
            proc = subprocess.run(
                [ffmpeg, "-i", media_path],
                capture_output=True,
                text=True,
                timeout=60,
                check=False,
            )
        except OSError, subprocess.SubprocessError:
            raise TranscriptionFFmpegError(
                "FFmpeg could not probe the media file"
            ) from None
        match = _DURATION.search(proc.stderr or "")
        if not match:
            raise TranscriptionFFmpegError("FFmpeg could not read the media duration")
        hours, minutes, seconds, centis = (int(part) for part in match.groups())
        return ((hours * 60 + minutes) * 60 + seconds) * 1000 + centis * 10

    def _extract_chunk(
        self,
        ffmpeg: str,
        media_path: str,
        start_ms: int,
        end_ms: int,
        dest: Path,
    ) -> None:
        argv = [
            ffmpeg,
            "-y",
            "-ss",
            f"{start_ms / 1000:.3f}",
            "-t",
            f"{(end_ms - start_ms) / 1000:.3f}",
            "-i",
            media_path,
            "-vn",
            "-ac",
            "1",
            "-ar",
            "16000",
            str(dest),
        ]
        try:
            proc = subprocess.run(
                argv, capture_output=True, text=True, timeout=600, check=False
            )
        except OSError, subprocess.SubprocessError:
            raise TranscriptionFFmpegError(
                "FFmpeg could not extract an audio chunk"
            ) from None
        if proc.returncode != 0 or not dest.is_file():
            raise TranscriptionFFmpegError("FFmpeg could not extract an audio chunk")

    def _extract_audio(self, ffmpeg: str, media_path: str, dest: Path) -> None:
        """The whole media as one 16 kHz mono WAV, the pre-ASR working copy."""
        argv = [
            ffmpeg,
            "-y",
            "-i",
            media_path,
            "-vn",
            "-ac",
            "1",
            "-ar",
            "16000",
            str(dest),
        ]
        try:
            proc = subprocess.run(
                argv, capture_output=True, text=True, timeout=600, check=False
            )
        except OSError, subprocess.SubprocessError:
            raise TranscriptionFFmpegError(
                "FFmpeg could not extract the audio track"
            ) from None
        if proc.returncode != 0 or not dest.is_file():
            raise TranscriptionFFmpegError("FFmpeg could not extract the audio track")

    def _run_vad_stage(
        self,
        binary: Path,
        env: Dict[str, str],
        model_path: Path,
        wav_path: Path,
        cancel_event: Optional[threading.Event],
        work_dir: Path,
    ) -> List[SpeechSegment]:
        """Silero silence map from a separate ``--vad``-only run of the binary.

        The flag is never combined with a transcription run (with
        ``cohere_v2`` it ends rc=0 without transcribing); as its own
        stage that is the point — only the VAD segment lines are read,
        and output that cannot be verified whole fails typed.
        """
        returncode, stderr = self._run_process(
            [
                str(binary),
                "-m",
                str(model_path),
                "-f",
                str(wav_path),
                "--vad",
                "--vad-export",
                str(work_dir / "vad-bounds.json"),
                "-of",
                str(work_dir / "vad"),
            ],
            env,
            cancel_event,
            timeout_s=1800,
        )
        if returncode != 0:
            tail = stderr.strip()[-300:]
            raise TranscriptionUnknownError(
                f"CrispASR VAD stage exited with code {returncode}: {tail}"
            )
        try:
            return parse_vad_segments(stderr)
        except ValueError as exc:
            raise TranscriptionUnknownError(
                f"CrispASR VAD stage output could not be verified: {exc}"
            ) from exc

    def transcribe(
        self,
        media_path: str,
        config: TranscriptionConfig,
        *,
        progress_callback: Optional[ProgressCallback] = None,
        cancel_event: Optional[threading.Event] = None,
    ) -> TranscriptionResult:
        started = time.perf_counter()
        if config.model not in COHERE_MODELS:
            raise TranscriptionModelError(
                f"unsupported Cohere model: {config.model} "
                f"(supported: {', '.join(COHERE_MODELS)})"
            )
        language = config.normalized_language()
        if language is not None:
            language = language.split("-")[0]
            if language not in COHERE_LANGUAGES:
                raise TranscriptionError(
                    f"unsupported language for Cohere: {language} "
                    f"(supported: {', '.join(COHERE_LANGUAGES)})"
                )
        device = (config.device or "auto").strip().casefold()
        if device not in ("auto", "cpu", "cuda"):
            device = "auto"

        override = os.environ.get("SRT4U_COHERE_BIN")
        asset: Optional[RuntimeAsset] = None
        expected: Optional[str] = None
        if override:
            binary = Path(override).expanduser()
            if not binary.is_file():
                raise TranscriptionNotInstalledError(
                    f"CrispASR override not found: {binary.name}"
                )
            expected = {"cpu": "cpu", "cuda": "cuda"}.get(device)
        else:
            has_nvidia, self._vram_mib = (
                (False, None) if device == "cpu" else probe_nvidia()
            )
            has_vulkan = (
                device == "auto" and not has_nvidia and probe_vulkan_gpu(sys.platform)
            )
            asset = select_runtime_asset(
                sys.platform,
                platform_module.machine(),
                device,
                has_nvidia=has_nvidia,
                has_vulkan_gpu=has_vulkan,
            )
            if asset is None:
                raise TranscriptionNotInstalledError(
                    "No CrispASR runtime is published for this platform"
                )
            expected = asset.backend
            binary = self._ensure_runtime(asset, progress_callback)
        env = self._runtime_env(binary)
        model_path = self._ensure_model(progress_callback)
        ffmpeg = self._ffmpeg()
        duration_ms = self._media_duration_ms(ffmpeg, media_path)

        with tempfile.TemporaryDirectory(prefix="srt4u-cohere-") as tmp:
            work_dir = Path(tmp)
            declared = self._probe_backend(
                binary, env, model_path, cancel_event, work_dir
            )
            mismatch = expected is not None and declared != expected
            if progress_callback is not None:
                progress_callback(
                    "backend",
                    {
                        "backend": declared,
                        "expected": expected,
                        "mismatch": mismatch,
                    },
                )
            if mismatch:
                logger.warning(
                    "CrispASR declared backend %s, expected %s; "
                    "the declared backend is the one reported",
                    declared,
                    expected,
                )
            width = parallel_width(declared, self._vram_mib)

            # Pre-ASR: one working WAV, the Silero map, routing windows.
            audio_wav = work_dir / "audio.wav"
            self._extract_audio(ffmpeg, media_path, audio_wav)
            speech = self._run_vad_stage(
                binary, env, model_path, audio_wav, cancel_event, work_dir
            )
            windows = build_routing_windows(speech, duration_ms)
            declarations = {declared}
            work_backends: set[str] = set()
            signalled: set[str] = set()

            def note_backend(unit_backend: str, label: str) -> None:
                declarations.add(unit_backend)
                work_backends.add(unit_backend)
                if unit_backend != declared and unit_backend not in signalled:
                    # A unit fell off the probe's backend: say so now,
                    # not only in the finished result's metadata.
                    signalled.add(unit_backend)
                    logger.warning(
                        "CrispASR %s declared backend %s, "
                        "the startup probe declared %s",
                        label,
                        unit_backend,
                        declared,
                    )
                    if progress_callback is not None:
                        progress_callback(
                            "backend_diverged",
                            {
                                "backend": unit_backend,
                                "probe_backend": declared,
                                "expected": expected,
                                "backend_diverged": True,
                            },
                        )

            def decode(
                tag: str, start_ms: int, end_ms: int, run_language: Optional[str]
            ) -> Tuple[List[_Word], str, Optional[str]]:
                if cancel_event is not None and cancel_event.is_set():
                    raise TranscriptionCancelledError("transcription cancelled")
                wav = work_dir / f"{tag}.wav"
                self._extract_chunk(ffmpeg, str(audio_wav), start_ms, end_ms, wav)
                payload, unit_backend = self._run_crispasr(
                    binary,
                    env,
                    model_path,
                    wav,
                    work_dir / tag,
                    run_language,
                    cancel_event,
                )
                words, detected = parse_ojf_words(payload)
                shifted = [
                    _Word(word.start_ms + start_ms, word.end_ms + start_ms, word.text)
                    for word in words
                ]
                return shifted, unit_backend, detected

            def unit_language(
                detected: Optional[str], fallback: Optional[str]
            ) -> Optional[str]:
                # No detection and no legitimate fallback means the
                # annotation stays None; a language is never invented.
                if language is not None:
                    return language
                if detected:
                    return detected.split("-")[0].casefold()
                return fallback

            units: List[RoutedUnit] = []
            window_languages: Dict[int, Optional[str]] = {}
            if windows:
                with ThreadPoolExecutor(max_workers=width) as pool:
                    futures = {
                        pool.submit(
                            decode,
                            f"window-{index}",
                            window.start_ms,
                            window.end_ms,
                            language,
                        ): index
                        for index, window in enumerate(windows)
                    }
                    completed = 0
                    for future in as_completed(futures):
                        index = futures[future]
                        words, unit_backend, detected = future.result()
                        note_backend(unit_backend, f"window {index}")
                        window = windows[index]
                        resolved = unit_language(detected, None)
                        window_languages[index] = resolved
                        units.append((window.start_ms, window.end_ms, resolved, words))
                        completed += 1
                        if progress_callback is not None:
                            progress_callback(
                                "transcribing",
                                {
                                    "segments": len(assemble_routed_units(units)),
                                    "ratio": completed / len(windows),
                                },
                            )

            # Coverage rescue (auto language only): speech the engine
            # dropped inside a committed window is decoded on its own.
            rescued = 0
            if language is None and units:
                word_spans = [
                    (word.start_ms, word.end_ms) for unit in units for word in unit[3]
                ]
                gaps = uncovered_speech(speech, word_spans)
                if gaps:
                    with ThreadPoolExecutor(max_workers=width) as pool:
                        rescue_futures = {
                            pool.submit(
                                decode,
                                f"rescue-{index}",
                                gap.start_ms,
                                gap.end_ms,
                                None,
                            ): gap
                            for index, gap in enumerate(gaps)
                        }
                        for future in as_completed(rescue_futures):
                            gap = rescue_futures[future]
                            words, unit_backend, detected = future.result()
                            note_backend(unit_backend, "rescue")
                            if not words:
                                continue
                            owner = next(
                                (
                                    window_languages[index]
                                    for index, window in enumerate(windows)
                                    if window.start_ms <= gap.start_ms
                                    and gap.end_ms <= window.end_ms
                                ),
                                None,
                            )
                            resolved = unit_language(detected, owner)
                            units.append((gap.start_ms, gap.end_ms, resolved, words))
                            rescued += 1

        segments = assemble_routed_units(units)
        groups = language_groups(units)
        switches = len(groups) - 1 if groups else 0
        oscillation = language is None and switches >= OSCILLATION_SWITCH_THRESHOLD
        if groups:
            dominant = max(groups, key=lambda group: group[3])[0] or "en"
        else:
            dominant = "en"
        final_language = language or dominant
        if oscillation:
            logger.warning(
                "Language detection switched %d times in one file; "
                "short inserts in another language may be missed",
                switches,
            )
            if progress_callback is not None:
                progress_callback(
                    "language_oscillation",
                    {
                        "language_oscillation": True,
                        "language_switches": switches,
                        "languages": sorted(
                            {group[0] for group in groups if group[0] is not None}
                        ),
                    },
                )
        processing_ms = int((time.perf_counter() - started) * 1000)
        all_declarations = sorted(declarations)
        # The headline backend is the one the work ran on, never the probe's
        # when the units diverged from it ("mixed" when they split).
        headline = declared
        if work_backends and work_backends != {declared}:
            mismatch = True
            headline = next(iter(work_backends)) if len(work_backends) == 1 else "mixed"
        metrics = TranscriptionMetrics.build(
            provider=self.name,
            model=config.model,
            source_language=final_language,
            segments=segments,
            media_duration_ms=duration_ms,
            processing_duration_ms=processing_ms,
            device=headline,
        )
        return TranscriptionResult(
            segments=segments,
            language=final_language,
            duration_ms=duration_ms,
            model=config.model,
            provider=self.name,
            processing_time_ms=processing_ms,
            success=True,
            metrics=metrics,
            metadata={
                "device": headline,
                "backend": headline,
                "backend_probe": declared,
                "backend_expected": expected,
                "backend_mismatch": mismatch,
                "backend_declarations": all_declarations,
                "runtime": f"crispasr {CRISPASR_VERSION}",
                "runtime_variant": asset.variant if asset else "external",
                "parallel_width": width,
                "window_seconds": WINDOW_CAP_MS // 1000,
                "vad_speech_segments": len(speech),
                "routed_windows": len(windows),
                "rescued_spans": rescued,
                "languages": sorted(
                    {group[0] for group in groups if group[0] is not None}
                ),
                "language_spans": [
                    {"language": group[0], "start_ms": group[1], "end_ms": group[2]}
                    for group in groups
                ],
                "language_switches": switches,
                "language_oscillation_warning": oscillation,
            },
        )


TranscriptionRegistry.register("cohere", CohereProvider)
