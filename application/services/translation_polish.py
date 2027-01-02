"""Optional register-polish layer over Marian output, powered by Qwen 4B.

The polish layer is not a translation provider: it never translates from
scratch. When the user enables it, Marian's finished translation is passed
through a local Qwen3.5-4B (llama.cpp ``llama-server`` companion binary,
pinned like the CrispASR runtime) that polishes register and fluency block
by block, with the previous block — original plus polished text — as
context, the configuration the translation study measured (L4-C). Because
the prompt shows each cue's source beside its draft, the layer can also
restore a source fragment the draft omitted: on the study corpus, 25 of
309 polished cues gained sentences that way, every addition faithful to
the source and none invented. The runtime and the model download only
when the layer is first activated (decision 4-A), each pinned by version
and SHA-256. If the layer fails, the caller keeps Marian's translation
untouched and the failure is declared in the polish report; nothing
falls back anywhere in silence.
"""

from __future__ import annotations

import hashlib
import http.client
import json
import os
import platform as platform_module
import re
import shutil
import socket
import subprocess
import sys
import tarfile
import threading
import time
import urllib.request
import zipfile
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Dict, List, Optional, Tuple

from ..logging_setup import get_logger
from .translation_providers import (
    ProviderConfigurationError,
    ProviderNetworkError,
    ProviderResponseError,
    TranslationProviderError,
)

logger = get_logger("translation")

LLAMA_VERSION = "b13368"
_LLAMA_RELEASE = (
    f"https://github.com/ggml-org/llama.cpp/releases/download/{LLAMA_VERSION}"
)

MODEL_ID = "qwen3.5-4b-q4-k-m"
MODEL_REPO = "unsloth/Qwen3.5-4B-GGUF"
MODEL_REVISION = "e87f176479d0855a907a41277aca2f8ee7a09523"
MODEL_FILENAME = "Qwen3.5-4B-Q4_K_M.gguf"
MODEL_SHA256 = "00fe7986ff5f6b463e62455821146049db6f9313603938a70800d1fb69ef11a4"
MODEL_SIZE_BYTES = 2_740_937_888
MODEL_URL = (
    f"https://huggingface.co/{MODEL_REPO}/resolve/{MODEL_REVISION}/{MODEL_FILENAME}"
)

# The study's context configuration: blocks of 12 cues, previous block as
# context, temperature 0, 8192 tokens of server context.
BLOCK_SIZE = 12
CONTEXT_TOKENS = 8192
BLOCK_MAX_TOKENS = 1600
SERVER_START_TIMEOUT_S = 300.0
BLOCK_TIMEOUT_S = 600.0

_SYSTEM_PROMPT = (
    "You are a professional subtitle editor. You polish draft subtitle "
    "translations for register consistency and fluency, keeping each "
    "draft's meaning, formatting tags, punctuation and line breaks. "
    "Output ONLY the polished text, without commentary."
)

_LANGUAGE_NAMES = {
    "en": "English",
    "es": "Spanish",
    "de": "German",
    "fr": "French",
    "it": "Italian",
    "pt": "Portuguese",
    "ja": "Japanese",
    "ko": "Korean",
    "zh": "Chinese (Simplified)",
    "ru": "Russian",
}

_LOAD_BACKEND = re.compile(r"load_backend: loaded\s+([A-Za-z]+)\s+backend")
_OFFLOADED = re.compile(r"offloaded\s+(\d+)\s*/\s*(\d+)\s+layers to GPU")
_BUFFER_DEVICE = re.compile(r"([A-Za-z]+[0-9]*)\s+model buffer size")
_NUMBERED_LINE = re.compile(r"\s*\[?(\d{1,3})\]?\s*[:.)\-]?\s+(.*\S)\s*$")
_THINK_BLOCK = re.compile(r"<think>.*?</think>", re.S)


def language_name(code: str) -> str:
    """English display name for a product language code (prompt wording)."""
    cleaned = (code or "").strip().casefold()
    if cleaned.startswith("zh"):
        return _LANGUAGE_NAMES["zh"]
    return _LANGUAGE_NAMES.get(cleaned.split("-")[0], cleaned)


@dataclass(frozen=True)
class CudartAsset:
    """The llama.cpp release's own CUDA runtime bundle for a CUDA variant."""

    filename: str
    sha256: str
    size_bytes: int

    @property
    def url(self) -> str:
        return f"{_LLAMA_RELEASE}/{self.filename}"


@dataclass(frozen=True)
class RuntimeAsset:
    """One pinned llama.cpp release asset and the backend it must declare."""

    variant: str
    filename: str
    sha256: str
    size_bytes: int
    backend: str
    cudart: Optional[CudartAsset] = None

    @property
    def url(self) -> str:
        return f"{_LLAMA_RELEASE}/{self.filename}"


_UBUNTU_CUDART = CudartAsset(
    "cudart-llama-b13368-bin-ubuntu-cuda-13.5-x64.tar.gz",
    "23b3f4a151e762dc15690450a4504b6d0e32cce441a6b6fbe9ae9c5cb3cb875d",
    444_080_035,
)
_WINDOWS_CUDART = CudartAsset(
    "cudart-llama-bin-win-cuda-13.5-x64.zip",
    "c2bf4cc202bfbaaa7a0b75f5082457c3811326947bb216059b72839d844e9cba",
    426_314_199,
)

RUNTIME_ASSETS: Dict[str, RuntimeAsset] = {
    asset.variant: asset
    for asset in (
        RuntimeAsset(
            "linux-x86_64-cuda13",
            "llama-b13368-bin-ubuntu-cuda-13.5-x64.tar.gz",
            "5e02a5c20816617e12a1a80bccb28adb796effd60a277280bedece458d7f3ebd",
            227_579_048,
            "cuda",
            _UBUNTU_CUDART,
        ),
        RuntimeAsset(
            "linux-x86_64-vulkan",
            "llama-b13368-bin-ubuntu-vulkan-x64.tar.gz",
            "cf3808175fe69d93f2b5283a9585638603cb61a7b4e6bb7e03fc2f8994ebddd5",
            29_003_767,
            "vulkan",
        ),
        RuntimeAsset(
            "linux-x86_64",
            "llama-b13368-bin-ubuntu-x64.tar.gz",
            "20bc773e5520fd593df1cd7f51d9845f4b7e565296fbda940db739727358ba83",
            24_501_903,
            "cpu",
        ),
        RuntimeAsset(
            "darwin-arm64",
            "llama-b13368-bin-macos-arm64.tar.gz",
            "615d610946ca893197d29d6fe4fced29db4a65aafc06c6883617902cdf8b066c",
            17_629_551,
            "metal",
        ),
        RuntimeAsset(
            "windows-x86_64-cuda13",
            "llama-b13368-bin-win-cuda-13.5-x64.zip",
            "587ec596e095bfdfa796197e47a8cd7116e580bf654d853f46fa5dd6e4efe70e",
            229_711_961,
            "cuda",
            _WINDOWS_CUDART,
        ),
        RuntimeAsset(
            "windows-x86_64-vulkan",
            "llama-b13368-bin-win-vulkan-x64.zip",
            "77549767d85ad0fa04d8c5823394baad7b24ee032e2f444b065c65d51e125a07",
            30_696_248,
            "vulkan",
        ),
        RuntimeAsset(
            "windows-x86_64",
            "llama-b13368-bin-win-cpu-x64.zip",
            "6ddc1b22f4d41c191097cb1474e6ccc64d76f006c2b178cb04c61e64cddc103f",
            27_446_602,
            "cpu",
        ),
    )
}


def polish_dir(config_service: Optional[object] = None) -> Path:
    """Root for the downloaded runtime and model (env-overridable)."""
    override = os.environ.get("SRT4U_POLISH_DIR")
    if override:
        return Path(override).expanduser()
    config_dir = getattr(config_service, "config_dir", None)
    if not isinstance(config_dir, str) or not config_dir:
        from .config_service import ConfigService

        config_dir = ConfigService().config_dir
    return Path(config_dir) / "polish"


def platform_supported(sys_platform: str, machine: str) -> bool:
    """True when a pinned llama.cpp asset exists for this platform at all."""
    if sys_platform == "darwin":
        return machine in ("arm64", "aarch64")
    if sys_platform in ("linux", "win32"):
        return machine in ("x86_64", "AMD64", "amd64")
    return False


def select_runtime_asset(
    sys_platform: str,
    machine: str,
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
    if has_nvidia:
        return RUNTIME_ASSETS[f"{prefix}-x86_64-cuda13"]
    if has_vulkan_gpu:
        return RUNTIME_ASSETS[f"{prefix}-x86_64-vulkan"]
    return RUNTIME_ASSETS[f"{prefix}-x86_64"]


def probe_nvidia() -> bool:
    """True when nvidia-smi answers; absence is not an error."""
    exe = shutil.which("nvidia-smi")
    if not exe:
        return False
    try:
        proc = subprocess.run(
            [exe, "--query-gpu=name", "--format=csv,noheader"],
            capture_output=True,
            text=True,
            timeout=10,
            check=False,
        )
    except OSError, subprocess.SubprocessError:
        return False
    return proc.returncode == 0 and bool(proc.stdout.strip())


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
    """Map a raw ggml backend token (CUDA, MTL, Vulkan) to its step name."""
    cleaned = token.strip().upper().rstrip("0123456789")
    return {
        "CUDA": "cuda",
        "CPU": "cpu",
        "VULKAN": "vulkan",
        "MTL": "metal",
        "METAL": "metal",
    }.get(cleaned, cleaned.lower())


def parse_backend_declaration(log_text: str) -> Optional[str]:
    """Read the backend the polish runtime declared in its log.

    Two forms of evidence, both from the real b13368 log: the ggml loader
    line (``load_backend: loaded X backend``) when the build emits it, and
    llama-server's own placement record — the ``offloaded N/M layers to
    GPU`` line plus the per-device model buffer lines. Zero offloaded
    layers declare the CPU; a full offload declares the accelerator that
    holds a model buffer; a partial offload is outside every
    configuration this layer requests, so it declares nothing.
    """
    loaded = [
        normalize_backend(match.group(1)) for match in _LOAD_BACKEND.finditer(log_text)
    ]
    for candidate in ("cuda", "vulkan", "metal"):
        if candidate in loaded:
            return candidate
    if "cpu" in loaded:
        return "cpu"
    offloaded = _OFFLOADED.search(log_text)
    if offloaded is None:
        return None
    layers, total = int(offloaded.group(1)), int(offloaded.group(2))
    if layers == 0:
        return "cpu"
    if total == 0 or layers != total:
        return None
    devices = {
        normalize_backend(match.group(1)) for match in _BUFFER_DEVICE.finditer(log_text)
    }
    for candidate in ("cuda", "vulkan", "metal"):
        if candidate in devices:
            return candidate
    return None


def strip_thinking(text: str) -> str:
    """Remove a reasoning block the model may emit despite the template."""
    return _THINK_BLOCK.sub("", text).strip()


def build_block_prompt(
    sources: List[str],
    drafts: List[str],
    previous: List[Tuple[str, str]],
    source_language: str,
    target_language: str,
) -> str:
    """User message for one block, in the study's context format."""
    source_name = language_name(source_language)
    target_name = language_name(target_language)
    source_tag = (source_language or "").strip().upper().split("-")[0]
    target_tag = (target_language or "").strip().upper().split("-")[0]
    parts: List[str] = []
    if previous:
        parts.append(
            f"Context, previous subtitles ({source_name} original / "
            f"{target_name} translation):"
        )
        for source_text, polished_text in previous:
            parts.append(f"{source_tag}: {_one_line(source_text)}")
            parts.append(f"{target_tag}: {_one_line(polished_text)}")
        parts.append("")
    parts.append(
        f"Polish the following {len(sources)} draft subtitles, from "
        f"{source_name} to {target_name}. Reply with exactly {len(sources)} "
        "lines, one per subtitle, each line starting with its number in "
        "square brackets, containing only the polished translation:"
    )
    for index, (source_text, draft_text) in enumerate(
        zip(sources, drafts, strict=True), start=1
    ):
        parts.append(f"[{index}] original: {_one_line(source_text)}")
        parts.append(f"[{index}] draft: {_one_line(draft_text)}")
    return "\n".join(parts)


def _one_line(text: str) -> str:
    return " ".join(text.split())


def parse_block_response(text: str, size: int) -> List[Optional[str]]:
    """One polished line per block position; None where the reply has none."""
    found: Dict[int, str] = {}
    for line in strip_thinking(text).splitlines():
        match = _NUMBERED_LINE.match(line)
        if match:
            index = int(match.group(1))
            if 1 <= index <= size and index not in found:
                found[index] = match.group(2).strip()
    return [found.get(index) for index in range(1, size + 1)]


def _acceptable(polished: Optional[str], source: str, draft: str) -> Optional[str]:
    """The polished line, or None when the draft must be kept for the cue.

    A line that comes back empty or echoing the untranslated original is
    not a polish; the cue keeps Marian's draft instead of a half-result.
    """
    if polished is None:
        return None
    cleaned = polished.strip()
    if not cleaned:
        return None
    if cleaned.casefold() == _one_line(source).casefold():
        return None
    return cleaned


@dataclass
class PolishReport:
    """Declared outcome of one polish pass over a translated file."""

    status: str  # "applied", "failed" or "skipped"
    model: Optional[str] = None
    backend: Optional[str] = None
    backend_expected: Optional[str] = None
    backend_diverged: bool = False
    polished_cues: int = 0
    total_cues: int = 0
    error_type: Optional[str] = None
    notice: Optional[str] = None

    def to_dict(self) -> Dict[str, object]:
        return {
            "status": self.status,
            "model": self.model,
            "backend": self.backend,
            "backend_expected": self.backend_expected,
            "backend_diverged": self.backend_diverged,
            "polished_cues": self.polished_cues,
            "total_cues": self.total_cues,
            "error_type": self.error_type,
            "notice": self.notice,
        }


class PolishCancelledError(Exception):
    """The caller cancelled the run between polish blocks."""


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
    progress_callback: Optional[Callable[[str, object], None]],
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
        raise ProviderNetworkError(
            f"could not download {dest.name}; check the connection and retry"
        ) from None
    if digest.hexdigest() != sha256:
        part.unlink(missing_ok=True)
        raise ProviderResponseError(
            f"checksum mismatch for {dest.name}; the download was discarded"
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
                    raise ProviderResponseError(
                        f"runtime archive member escapes its folder: {member}"
                    )
                bundle.extract(member, tree)
    else:
        with tarfile.open(archive, "r:gz") as bundle:
            bundle.extractall(tree, filter="data")


def _free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


class QwenPolishService:
    """Runs the pinned llama-server and polishes Marian output in blocks."""

    def __init__(self, config_service: Optional[object] = None) -> None:
        self.config_service = config_service
        self.model: Optional[str] = None
        self.backend: Optional[str] = None

    def is_available(self) -> bool:
        override = os.environ.get("SRT4U_LLAMA_BIN")
        if override:
            return Path(override).expanduser().is_file()
        return platform_supported(sys.platform, platform_module.machine())

    def _installed_binary(self, root: Path, asset: RuntimeAsset) -> Optional[Path]:
        marker = root / "install.json"
        if not marker.is_file():
            return None
        try:
            data = json.loads(marker.read_text(encoding="utf-8"))
        except OSError, json.JSONDecodeError:
            return None
        if (
            data.get("version") != LLAMA_VERSION
            or data.get("variant") != asset.variant
            or data.get("sha256") != asset.sha256
        ):
            return None
        relative = data.get("binary")
        if not isinstance(relative, str):
            return None
        binary = root / relative
        return binary if binary.is_file() else None

    def _ensure_runtime(
        self, asset: RuntimeAsset, progress_callback: Optional[Callable]
    ) -> Tuple[Path, Optional[Path]]:
        """Install the pinned runtime; returns (server binary, lib dir)."""
        root = polish_dir(self.config_service) / "runtime" / asset.variant
        installed = self._installed_binary(root, asset)
        if installed is not None:
            cudart_dir = root / "cudart"
            return installed, cudart_dir if cudart_dir.is_dir() else None
        root.mkdir(parents=True, exist_ok=True)
        archive = root / asset.filename
        logger.info(
            "Downloading the llama.cpp %s runtime (%s, %.0f MB) on first use",
            LLAMA_VERSION,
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
        lib_dir: Optional[Path] = None
        if asset.cudart is not None:
            # The CUDA builds ship no CUDA runtime (the study's silent-CPU
            # incident); the release's own cudart bundle rides alongside.
            cudart_archive = root / asset.cudart.filename
            _download_pinned(
                asset.cudart.url,
                cudart_archive,
                sha256=asset.cudart.sha256,
                size_bytes=asset.cudart.size_bytes,
                item="cuda_libs",
                progress_callback=progress_callback,
            )
            lib_dir = root / "cudart"
            _extract_archive(cudart_archive, lib_dir)
            cudart_archive.unlink(missing_ok=True)
        exe_names = (
            ("llama-server.exe", "llama-server")
            if sys.platform == "win32"
            else ("llama-server",)
        )
        candidates = [
            path
            for path in tree.rglob("*")
            if path.is_file() and path.name in exe_names
        ]
        if not candidates:
            raise ProviderResponseError(
                "the llama.cpp runtime archive did not contain llama-server"
            )
        binary = min(candidates, key=lambda path: len(path.parts))
        if sys.platform != "win32":
            binary.chmod(binary.stat().st_mode | 0o111)
        marker_data = {
            "version": LLAMA_VERSION,
            "variant": asset.variant,
            "sha256": asset.sha256,
            "binary": str(binary.relative_to(root)),
        }
        (root / "install.json").write_text(
            json.dumps(marker_data, sort_keys=True), encoding="utf-8"
        )
        return binary, lib_dir

    def _ensure_model(self, progress_callback: Optional[Callable]) -> Path:
        override = os.environ.get("SRT4U_POLISH_MODEL")
        if override:
            path = Path(override).expanduser()
            if not path.is_file():
                raise ProviderConfigurationError(
                    f"polish model override not found: {path.name}"
                )
            return path
        path = polish_dir(self.config_service) / "models" / MODEL_FILENAME
        if path.is_file() and path.stat().st_size == MODEL_SIZE_BYTES:
            # Size alone does not prove the cached bytes are the pinned
            # model, so acceptance re-hashes (once per run).
            if _sha256_of(path) == MODEL_SHA256:
                return path
            logger.warning(
                "The cached polish model failed its checksum; downloading it again"
            )
        logger.info(
            "Downloading the Qwen3.5-4B polish model (%.0f MB) on first use",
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

    def _runtime_env(self, binary: Path, lib_dir: Optional[Path]) -> Dict[str, str]:
        env = dict(os.environ)
        extra = [str(binary.parent)]
        if lib_dir is not None:
            # The cudart bundle nests its libraries one level down on Linux.
            lib_candidates = [lib_dir, *sorted(lib_dir.rglob("lib"))]
            extra = [str(path) for path in lib_candidates if path.is_dir()] + extra
        if sys.platform == "win32":
            env["PATH"] = os.pathsep.join(extra + [env.get("PATH", "")])
        elif sys.platform == "darwin":
            key = "DYLD_LIBRARY_PATH"
            env[key] = os.pathsep.join(extra + ([env[key]] if env.get(key) else []))
        else:
            key = "LD_LIBRARY_PATH"
            env[key] = os.pathsep.join(extra + ([env[key]] if env.get(key) else []))
        return env

    def _start_server(
        self,
        binary: Path,
        env: Dict[str, str],
        model_path: Path,
        backend: str,
        log_path: Path,
    ) -> Tuple[subprocess.Popen, int]:
        """Start llama-server on a free loopback port and await its health."""
        port = _free_port()
        argv = [
            str(binary),
            "-m",
            str(model_path),
            "-ngl",
            "0" if backend == "cpu" else "99",
            "-c",
            str(CONTEXT_TOKENS),
            # Debug verbosity: the placement lines that declare the
            # backend only reach the log at this level (measured, b13368).
            "-lv",
            "4",
            "--host",
            "127.0.0.1",
            "--port",
            str(port),
        ]
        log_handle = log_path.open("wb")
        process = subprocess.Popen(
            argv, stdout=log_handle, stderr=subprocess.STDOUT, env=env
        )
        deadline = time.monotonic() + SERVER_START_TIMEOUT_S
        while time.monotonic() < deadline:
            if process.poll() is not None:
                log_handle.close()
                raise ProviderResponseError(
                    "the polish runtime exited before it was ready"
                )
            try:
                with urllib.request.urlopen(
                    f"http://127.0.0.1:{port}/health", timeout=3
                ) as response:
                    if response.status == 200:
                        # The child keeps its own descriptor; the parent
                        # handle must close so the log can be re-read.
                        log_handle.close()
                        return process, port
            except OSError, http.client.HTTPException:
                time.sleep(1.0)
        process.kill()
        process.wait()
        log_handle.close()
        raise ProviderResponseError("the polish runtime did not become ready")

    @staticmethod
    def _stop_server(process: subprocess.Popen) -> None:
        if process.poll() is not None:
            return
        process.terminate()
        try:
            process.wait(timeout=15)
        except subprocess.TimeoutExpired:
            process.kill()
            process.wait()

    def _chat(self, port: int, user_prompt: str) -> str:
        payload = {
            "messages": [
                {"role": "system", "content": _SYSTEM_PROMPT},
                {"role": "user", "content": user_prompt},
            ],
            "temperature": 0.0,
            "max_tokens": BLOCK_MAX_TOKENS,
            "chat_template_kwargs": {"enable_thinking": False},
        }
        request = urllib.request.Request(
            f"http://127.0.0.1:{port}/chat/completions",
            data=json.dumps(payload).encode("utf-8"),
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        try:
            with urllib.request.urlopen(request, timeout=BLOCK_TIMEOUT_S) as response:
                data = json.loads(response.read().decode("utf-8"))
        except OSError, http.client.HTTPException, json.JSONDecodeError:
            raise ProviderNetworkError(
                "the polish runtime did not answer a block request"
            ) from None
        choices = data.get("choices") if isinstance(data, dict) else None
        if not choices:
            raise ProviderResponseError("the polish runtime returned no choices")
        content = choices[0].get("message", {}).get("content")
        if not isinstance(content, str):
            raise ProviderResponseError("the polish runtime returned no text")
        return content

    def polish(
        self,
        sources: List[str],
        drafts: List[str],
        source_language: str,
        target_language: str,
        *,
        progress_callback: Optional[Callable[[str, object], None]] = None,
        cancel_event: Optional[threading.Event] = None,
    ) -> Tuple[List[str], PolishReport]:
        """Polish drafts block by block; failures keep the drafts, declared.

        Returns ``(texts, report)`` where ``texts`` is one entry per input:
        the polished line where the layer produced an acceptable one, the
        untouched draft everywhere else.
        """
        total = len(drafts)
        report = PolishReport(status="failed", model=MODEL_ID, total_cues=total)
        try:
            texts = self._polish_or_raise(
                sources,
                drafts,
                source_language,
                target_language,
                report,
                progress_callback=progress_callback,
                cancel_event=cancel_event,
            )
        except PolishCancelledError:
            raise
        except TranslationProviderError as exc:
            report.error_type = exc.error_type
            report.notice = (
                "Register polish was enabled but could not run "
                f"({exc.error_type}); the Marian translation was kept as is."
            )
            logger.warning(
                "Polish layer failed: error_type=%s; keeping the Marian output",
                exc.error_type,
            )
            return list(drafts), report
        report.status = "applied"
        return texts, report

    def _polish_or_raise(
        self,
        sources: List[str],
        drafts: List[str],
        source_language: str,
        target_language: str,
        report: PolishReport,
        *,
        progress_callback: Optional[Callable[[str, object], None]],
        cancel_event: Optional[threading.Event],
    ) -> List[str]:
        if not self.is_available():
            raise ProviderConfigurationError(
                "no pinned llama.cpp runtime exists for this platform"
            )
        override = os.environ.get("SRT4U_LLAMA_BIN")
        if override:
            binary = Path(override).expanduser()
            if not binary.is_file():
                raise ProviderConfigurationError(
                    f"llama-server override not found: {binary.name}"
                )
            lib_dir: Optional[Path] = None
            expected: Optional[str] = None
            asset_backend = "cpu"
        else:
            asset = select_runtime_asset(
                sys.platform,
                platform_module.machine(),
                has_nvidia=probe_nvidia(),
                has_vulkan_gpu=probe_vulkan_gpu(sys.platform),
            )
            if asset is None:
                raise ProviderConfigurationError(
                    "no pinned llama.cpp runtime exists for this platform"
                )
            binary, lib_dir = self._ensure_runtime(asset, progress_callback)
            expected = asset.backend
            asset_backend = asset.backend
        model_path = self._ensure_model(progress_callback)
        env = self._runtime_env(binary, lib_dir)
        log_path = polish_dir(self.config_service) / "llama-server.log"
        log_path.parent.mkdir(parents=True, exist_ok=True)
        process, port = self._start_server(
            binary, env, model_path, asset_backend, log_path
        )
        try:
            declared = parse_backend_declaration(
                log_path.read_text(encoding="utf-8", errors="replace")
            )
            if declared is None:
                raise ProviderResponseError(
                    "the polish runtime did not declare its backend in its log"
                )
            self.backend = declared
            report.backend = declared
            report.backend_expected = expected
            if expected is not None and declared != expected:
                # Same rule as the Cohere ladder: the declared backend is
                # the headline, and the divergence is named, never hidden.
                report.backend_diverged = True
                report.notice = (
                    f"Polish backend diverged: the runtime declared "
                    f"'{declared}' instead of the expected '{expected}'."
                )
                logger.warning(
                    "Polish backend diverged: declared=%s expected=%s",
                    declared,
                    expected,
                )
            return self._polish_blocks(
                port,
                sources,
                drafts,
                source_language,
                target_language,
                report,
                progress_callback=progress_callback,
                cancel_event=cancel_event,
            )
        finally:
            self._stop_server(process)

    def _polish_blocks(
        self,
        port: int,
        sources: List[str],
        drafts: List[str],
        source_language: str,
        target_language: str,
        report: PolishReport,
        *,
        progress_callback: Optional[Callable[[str, object], None]],
        cancel_event: Optional[threading.Event],
    ) -> List[str]:
        output = list(drafts)
        previous: List[Tuple[str, str]] = []
        blocks = [
            (start, min(start + BLOCK_SIZE, len(drafts)))
            for start in range(0, len(drafts), BLOCK_SIZE)
        ]
        for block_index, (start, end) in enumerate(blocks):
            if cancel_event is not None and cancel_event.is_set():
                raise PolishCancelledError("polish cancelled")
            block_sources = sources[start:end]
            block_drafts = drafts[start:end]
            prompt = build_block_prompt(
                block_sources,
                block_drafts,
                previous,
                source_language,
                target_language,
            )
            parsed = parse_block_response(self._chat(port, prompt), end - start)
            if any(line is None for line in parsed):
                # One retry of the whole block, the study's rescue shape;
                # cues still missing afterwards keep their Marian draft.
                retry = parse_block_response(self._chat(port, prompt), end - start)
                parsed = [
                    line if line is not None else retry_line
                    for line, retry_line in zip(parsed, retry, strict=True)
                ]
            for offset, line in enumerate(parsed):
                accepted = _acceptable(
                    line, block_sources[offset], block_drafts[offset]
                )
                if accepted is not None:
                    output[start + offset] = accepted
                    report.polished_cues += 1
            previous = list(
                zip(
                    block_sources,
                    output[start:end],
                    strict=True,
                )
            )
            if progress_callback is not None:
                progress_callback(
                    "polishing",
                    {"done": block_index + 1, "total": len(blocks)},
                )
        return output
