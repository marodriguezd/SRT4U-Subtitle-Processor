"""Contract tests for the Qwen 4B register-polish layer (P4b).

Everything here is deterministic: downloads run against a local HTTP
mirror with tiny fake artifacts, and the llama-server is a stub script
that speaks the health/chat protocol, so the suite never downloads the
real runtime or model and never needs the network.
"""

import hashlib
import io
import re
import tarfile
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

from application.services import translation_polish as polish
from application.services.config_service import ConfigService
from application.services.subtitle_service import SubtitleItem, SubtitleService
from application.services.translation_polish import (
    QwenPolishService,
    RuntimeAsset,
    build_block_prompt,
    parse_backend_declaration,
    parse_block_response,
)
from application.services.translation_providers import ProviderResponseError
from application.services.translation_service import TranslationService

_HEX64 = re.compile(r"^[0-9a-f]{64}$")
_HEX40 = re.compile(r"^[0-9a-f]{40}$")

EXPECTED_VARIANTS = {
    "linux-x86_64-cuda13": "cuda",
    "linux-x86_64-vulkan": "vulkan",
    "linux-x86_64": "cpu",
    "darwin-arm64": "metal",
    "windows-x86_64-cuda13": "cuda",
    "windows-x86_64-vulkan": "vulkan",
    "windows-x86_64": "cpu",
}


def test_polish_catalogue_is_complete_and_well_formed():
    assert polish.LLAMA_VERSION == "b13368"
    assert {
        variant: asset.backend for variant, asset in polish.RUNTIME_ASSETS.items()
    } == EXPECTED_VARIANTS
    for variant, asset in polish.RUNTIME_ASSETS.items():
        assert asset.variant == variant
        assert _HEX64.match(asset.sha256), variant
        assert asset.size_bytes > 10_000_000, variant
        assert asset.filename.startswith(f"llama-{polish.LLAMA_VERSION}-"), variant
        # Only the CUDA variants carry the release's cudart bundle: the
        # study's silent-CPU incident is designed out, not remembered.
        if asset.backend == "cuda":
            assert asset.cudart is not None, variant
            assert _HEX64.match(asset.cudart.sha256), variant
            assert asset.cudart.size_bytes > 100_000_000, variant
        else:
            assert asset.cudart is None, variant
    assert polish.MODEL_ID == "qwen3.5-4b-q4-k-m"
    assert polish.MODEL_REPO == "unsloth/Qwen3.5-4B-GGUF"
    assert _HEX40.match(polish.MODEL_REVISION)
    assert polish.MODEL_FILENAME == "Qwen3.5-4B-Q4_K_M.gguf"
    assert _HEX64.match(polish.MODEL_SHA256)
    assert polish.MODEL_SIZE_BYTES > 2_000_000_000


def test_parse_backend_declaration_prefers_the_accelerator():
    log = (
        "load_backend: loaded CPU backend from /x/libggml-cpu.so\n"
        "load_backend: loaded CUDA backend from /x/libggml-cuda.so\n"
    )
    assert parse_backend_declaration(log) == "cuda"
    assert parse_backend_declaration("load_backend: loaded Vulkan backend") == (
        "vulkan"
    )
    assert parse_backend_declaration("load_backend: loaded MTL backend") == "metal"
    assert parse_backend_declaration("load_backend: loaded CPU backend") == "cpu"
    assert parse_backend_declaration("no declaration here") is None
    assert parse_backend_declaration("") is None


# Verbatim excerpts of a real b13368 server log (P4b measurement):
# llama-server declares placement (offloaded layers + buffers), not backends.
_REAL_CPU_LOG = (
    "0.00.030.807 I cmn  common_param: device_info:\n"
    "0.00.030.822 I cmn  common_param:   - CPU     : AMD EPYC 9D25 "
    "126-Core Processor (7997 MiB, 7997 MiB free)\n"
    "0.35.565.282 I load_tensors: offloading 0 repeating layers to GPU\n"
    "0.35.565.292 I load_tensors: offloaded 0/33 layers to GPU\n"
    "0.35.565.304 I load_tensors:   CPU_Mapped model buffer size ="
    "   497.32 MiB\n"
)

_REAL_CUDA_LOG = (
    "0.00.030.822 I cmn  common_param:   - CUDA0   : NVIDIA GeForce RTX "
    "3050 Laptop GPU (4096 MiB, 3800 MiB free)\n"
    "0.35.565.282 I load_tensors: offloading 33 repeating layers to GPU\n"
    "0.35.565.292 I load_tensors: offloaded 33/33 layers to GPU\n"
    "0.35.565.304 I load_tensors:   CUDA0 model buffer size ="
    "   2601.44 MiB\n"
    "0.35.565.310 I load_tensors:   CPU_Mapped model buffer size ="
    "     32.22 MiB\n"
)


def test_parse_backend_declaration_reads_llama_server_placement():
    assert parse_backend_declaration(_REAL_CPU_LOG) == "cpu"
    assert parse_backend_declaration(_REAL_CUDA_LOG) == "cuda"
    partial = _REAL_CUDA_LOG.replace("offloaded 33/33", "offloaded 20/33")
    assert parse_backend_declaration(partial) is None
    no_record = "0.00.122.255 I srv  llama_server: initializing ...\n"
    assert parse_backend_declaration(no_record) is None


def test_block_prompt_and_response_roundtrip():
    prompt = build_block_prompt(
        ["Hello world", "How are you?"],
        ["Hola mundo", "¿Cómo estás?"],
        [("Previous cue", "Subtítulo anterior")],
        "en",
        "es",
    )
    assert "Context, previous subtitles (English original / Spanish" in prompt
    assert "EN: Previous cue" in prompt
    assert "ES: Subtítulo anterior" in prompt
    assert "[1] original: Hello world" in prompt
    assert "[1] draft: Hola mundo" in prompt
    assert "[2] draft: ¿Cómo estás?" in prompt
    parsed = parse_block_response("[1] Hola mundo\n[2] ¿Cómo está usted?\n", 2)
    assert parsed == ["Hola mundo", "¿Cómo está usted?"]
    # A reply missing a line leaves that position empty, never shifted.
    assert parse_block_response("[2] Solo la segunda\n", 2) == [
        None,
        "Solo la segunda",
    ]
    # Reasoning blocks are stripped before parsing.
    assert parse_block_response("<think>draft</think>[1] Vale\n", 1) == ["Vale"]


def test_acceptable_rejects_echoes_and_empties():
    assert polish._acceptable("Hola", "Hello", "Hola borrador") == "Hola"
    # The model handing back the untranslated original is not a polish.
    assert polish._acceptable("Hello", "Hello", "Hola") is None
    assert polish._acceptable("  ", "Hello", "Hola") is None
    assert polish._acceptable(None, "Hello", "Hola") is None


class _Mirror:
    """Local HTTP mirror for pinned downloads (the Marian tests' idiom)."""

    def __init__(self):
        self.files = {}
        self.hits = {}
        mirror = self

        class Handler(BaseHTTPRequestHandler):
            def do_GET(self):
                mirror.hits[self.path] = mirror.hits.get(self.path, 0) + 1
                data = mirror.files.get(self.path)
                if data is None:
                    self.send_error(404)
                    return
                self.send_response(200)
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            def log_message(self, *args):
                pass

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        self.base = f"http://127.0.0.1:{self.server.server_address[1]}"

    def stop(self):
        self.server.shutdown()
        self.server.server_close()


@pytest.fixture()
def mirror():
    server = _Mirror()
    yield server
    server.stop()


def _fake_runtime_archive() -> bytes:
    buffer = io.BytesIO()
    with tarfile.open(fileobj=buffer, mode="w:gz") as bundle:
        payload = b"#!/bin/sh\nexit 0\n"
        info = tarfile.TarInfo("llama-b13368/llama-server")
        info.size = len(payload)
        info.mode = 0o755
        bundle.addfile(info, io.BytesIO(payload))
    return buffer.getvalue()


def test_runtime_acquisition_verifies_hash_and_caches(mirror, monkeypatch, tmp_path):
    blob = _fake_runtime_archive()
    asset = RuntimeAsset(
        "linux-x86_64",
        "llama-b13368-bin-ubuntu-x64.tar.gz",
        hashlib.sha256(blob).hexdigest(),
        len(blob),
        "cpu",
    )
    mirror.files[f"/{asset.filename}"] = blob
    monkeypatch.setattr(
        RuntimeAsset, "url", property(lambda self: f"{mirror.base}/{self.filename}")
    )
    monkeypatch.setenv("SRT4U_POLISH_DIR", str(tmp_path / "polish"))
    service = QwenPolishService()
    binary, lib_dir = service._ensure_runtime(asset, None)
    assert binary.is_file() and binary.name == "llama-server"
    assert lib_dir is None
    assert mirror.hits[f"/{asset.filename}"] == 1
    # Second call: the verified install marker is accepted, no re-download.
    assert service._ensure_runtime(asset, None)[0] == binary
    assert mirror.hits[f"/{asset.filename}"] == 1


def test_model_acquisition_verifies_hash_and_caches(mirror, monkeypatch, tmp_path):
    blob = b"fake-gguf-weights"
    mirror.files["/model.gguf"] = blob
    monkeypatch.setattr(polish, "MODEL_URL", f"{mirror.base}/model.gguf")
    monkeypatch.setattr(polish, "MODEL_SHA256", hashlib.sha256(blob).hexdigest())
    monkeypatch.setattr(polish, "MODEL_SIZE_BYTES", len(blob))
    monkeypatch.setenv("SRT4U_POLISH_DIR", str(tmp_path / "polish"))
    service = QwenPolishService()
    path = service._ensure_model(None)
    assert path.read_bytes() == blob
    assert mirror.hits["/model.gguf"] == 1
    # Second call: size plus re-hash accept the cache, no re-download.
    assert service._ensure_model(None) == path
    assert mirror.hits["/model.gguf"] == 1


def test_model_download_with_wrong_hash_is_discarded(mirror, monkeypatch, tmp_path):
    mirror.files["/model.gguf"] = b"tampered-weights"
    monkeypatch.setattr(polish, "MODEL_URL", f"{mirror.base}/model.gguf")
    monkeypatch.setattr(polish, "MODEL_SHA256", hashlib.sha256(b"real").hexdigest())
    monkeypatch.setattr(polish, "MODEL_SIZE_BYTES", len(b"tampered-weights"))
    monkeypatch.setenv("SRT4U_POLISH_DIR", str(tmp_path / "polish"))
    service = QwenPolishService()
    with pytest.raises(ProviderResponseError):
        service._ensure_model(None)
    root = polish.polish_dir() / "models"
    assert not (root / polish.MODEL_FILENAME).exists()


_STUB_SERVER = r"""
import json, os, re, sys
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

port = int(sys.argv[sys.argv.index("--port") + 1])
mode = os.environ.get("POLISH_STUB_MODE", "polish")
sys.stderr.write("load_backend: loaded CPU backend from /stub/libggml-cpu.so\n")
sys.stderr.flush()

class Handler(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def do_GET(self):
        if self.path == "/health":
            body = b"{}"
            self.send_response(200)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
        else:
            self.send_error(404)

    def do_POST(self):
        length = int(self.headers.get("Content-Length") or 0)
        payload = json.loads(self.rfile.read(length) or b"{}")
        user = payload["messages"][-1]["content"]
        drafts = re.findall(r"\[(\d+)\] draft: (.*)", user)
        originals = dict(re.findall(r"\[(\d+)\] original: (.*)", user))
        lines = []
        for number, draft in drafts:
            if mode == "echo":
                lines.append(f"[{number}] {originals[number]}")
            elif mode == "restore" and number == drafts[0][0]:
                lines.append(f"[{number}] Esta es una cita directa. {draft}")
            elif mode == "drop" and number == drafts[-1][0]:
                continue
            else:
                lines.append(f"[{number}] {draft} pulido")
        body = json.dumps(
            {"choices": [{"message": {"content": "\n".join(lines)}}]}
        ).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

ThreadingHTTPServer(("127.0.0.1", port), Handler).serve_forever()
"""


@pytest.fixture()
def stub_env(monkeypatch, tmp_path):
    """Point the layer at the stub server and a dummy model file."""
    stub = tmp_path / "llama-server"
    stub.write_text(f"#!/usr/bin/env python3\n{_STUB_SERVER}", encoding="utf-8")
    stub.chmod(0o755)
    model = tmp_path / "model.gguf"
    model.write_bytes(b"stub-model")
    monkeypatch.setenv("SRT4U_LLAMA_BIN", str(stub))
    monkeypatch.setenv("SRT4U_POLISH_MODEL", str(model))
    monkeypatch.setenv("SRT4U_POLISH_DIR", str(tmp_path / "polish"))
    return tmp_path


_SOURCES = ["Hello world", "How are you?", "See you tomorrow"]
_DRAFTS = ["Hola mundo", "¿Cómo estás?", "Hasta mañana"]


def test_polish_applies_with_the_stub_server(stub_env):
    service = QwenPolishService()
    texts, report = service.polish(_SOURCES, _DRAFTS, "en", "es")
    assert report.status == "applied"
    assert report.backend == "cpu"
    assert report.backend_diverged is False
    assert report.polished_cues == 3
    assert report.total_cues == 3
    assert texts == [f"{draft} pulido" for draft in _DRAFTS]


def test_polish_missing_lines_keep_their_drafts(stub_env, monkeypatch):
    monkeypatch.setenv("POLISH_STUB_MODE", "drop")
    service = QwenPolishService()
    texts, report = service.polish(_SOURCES, _DRAFTS, "en", "es")
    assert report.status == "applied"
    # The block is retried once; the cue the stub never answers keeps
    # its complete Marian draft, and the count says so.
    assert texts[-1] == _DRAFTS[-1]
    assert report.polished_cues == 2


def test_polish_echo_lines_keep_their_drafts(stub_env, monkeypatch):
    monkeypatch.setenv("POLISH_STUB_MODE", "echo")
    service = QwenPolishService()
    texts, report = service.polish(_SOURCES, _DRAFTS, "en", "es")
    assert report.status == "applied"
    assert texts == _DRAFTS
    assert report.polished_cues == 0


def test_polish_restores_a_source_fragment_the_draft_omitted(stub_env, monkeypatch):
    monkeypatch.setenv("POLISH_STUB_MODE", "restore")
    service = QwenPolishService()
    sources = ["This is a direct quote. It matters.", "Hello world"]
    drafts = ["Esto importa.", "Hola mundo"]
    texts, report = service.polish(sources, drafts, "en", "es")
    assert report.status == "applied"
    # The prompt shows the source beside the draft, so a line that
    # restores an omitted fragment is accepted and counted as polished.
    assert texts[0] == "Esta es una cita directa. Esto importa."
    assert texts[1] == "Hola mundo pulido"
    assert report.polished_cues == 2
    assert report.total_cues == 2


def test_polish_failure_keeps_drafts_and_declares(tmp_path, monkeypatch):
    dead = tmp_path / "llama-server"
    dead.write_text("#!/bin/sh\nexit 1\n", encoding="utf-8")
    dead.chmod(0o755)
    model = tmp_path / "model.gguf"
    model.write_bytes(b"stub-model")
    monkeypatch.setenv("SRT4U_LLAMA_BIN", str(dead))
    monkeypatch.setenv("SRT4U_POLISH_MODEL", str(model))
    monkeypatch.setenv("SRT4U_POLISH_DIR", str(tmp_path / "polish"))
    monkeypatch.setattr(polish, "SERVER_START_TIMEOUT_S", 30.0)
    service = QwenPolishService()
    texts, report = service.polish(_SOURCES, _DRAFTS, "en", "es")
    assert texts == _DRAFTS
    assert report.status == "failed"
    assert report.error_type == "invalid_response"
    assert report.notice is not None and "kept as is" in report.notice


class _FakeTranslationService:
    """Per-cue translation double: prefixes each cue with its target tag."""

    def __init__(self, config_service):
        self.config_service = config_service
        self.last_result = None
        self.last_error = None

    def clear_last_result(self):
        self.last_result = None
        self.last_error = None

    def supports_groups(self, provider):
        return False

    def translate_text(
        self, text, target_language, source_language="auto", engine="marian"
    ):
        self.last_result = None
        self.last_error = None
        return f"ES:{text}"


def _subtitle_service(monkeypatch, tmp_path, *, polish_enabled):
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path))
    config = ConfigService()
    config.config["polish_enabled"] = polish_enabled
    return SubtitleService(
        translation_service=_FakeTranslationService(config)  # type: ignore[arg-type]
    )


def _items():
    return [
        SubtitleItem(
            index=index + 1,
            start_ms=index * 2000,
            end_ms=index * 2000 + 1500,
            text=text,
        )
        for index, text in enumerate(_SOURCES)
    ]


class _FakePolishService:
    """Stands in for the layer: appends a marker and reports applied."""

    def __init__(self, config_service=None):
        self.config_service = config_service

    def polish(self, sources, drafts, source_language, target_language, **kwargs):
        return [f"{draft} pulido" for draft in drafts], polish.PolishReport(
            status="applied",
            model="qwen3.5-4b-q4-k-m",
            backend="cpu",
            polished_cues=len(drafts),
            total_cues=len(drafts),
        )


def test_service_polish_is_off_by_default(monkeypatch, tmp_path):
    def forbidden(config_service=None):
        raise AssertionError("the polish layer must not start when disabled")

    monkeypatch.setattr(polish, "QwenPolishService", forbidden)
    service = _subtitle_service(monkeypatch, tmp_path, polish_enabled=False)
    result = service.translate_subtitles(
        _items(), "es", source_language="en", engine="marian", parallel=False
    )
    assert [item.text for item in result] == [f"ES:{text}" for text in _SOURCES]
    assert service.last_polish_report is None
    metrics = service.last_translation_metrics
    assert metrics is not None
    assert metrics.polish_applied is False
    assert metrics.polish_notice is None


def test_service_polish_applies_and_stamps_metrics(monkeypatch, tmp_path):
    monkeypatch.setattr(polish, "QwenPolishService", _FakePolishService)
    service = _subtitle_service(monkeypatch, tmp_path, polish_enabled=True)
    result = service.translate_subtitles(
        _items(), "es", source_language="en", engine="marian", parallel=False
    )
    assert [item.text for item in result] == [f"ES:{text} pulido" for text in _SOURCES]
    # Timings and order survive the layer untouched.
    assert [(item.start_ms, item.end_ms) for item in result] == [
        (0, 1500),
        (2000, 3500),
        (4000, 5500),
    ]
    report = service.last_polish_report
    assert report is not None and report.status == "applied"
    metrics = service.last_translation_metrics
    assert metrics is not None
    assert metrics.polish_applied is True
    assert metrics.polish_backend == "cpu"
    assert metrics.polish_cues == 3
    assert metrics.success is True


def test_service_polish_is_skipped_for_other_providers(monkeypatch, tmp_path):
    def forbidden(config_service=None):
        raise AssertionError("the polish layer must not start for other providers")

    monkeypatch.setattr(polish, "QwenPolishService", forbidden)
    service = _subtitle_service(monkeypatch, tmp_path, polish_enabled=True)
    result = service.translate_subtitles(
        _items(), "es", source_language="en", engine="other-provider", parallel=False
    )
    assert [item.text for item in result] == [f"ES:{text}" for text in _SOURCES]
    report = service.last_polish_report
    assert report is not None and report.status == "skipped"
    metrics = service.last_translation_metrics
    assert metrics is not None
    assert metrics.polish_applied is False
    assert metrics.polish_notice is not None and "Marian" in metrics.polish_notice


def test_service_polish_failure_keeps_the_marian_texts(monkeypatch, tmp_path):
    class failing:
        def __init__(self, config_service=None):
            pass

        def polish(self, sources, drafts, *args, **kwargs):
            return list(drafts), polish.PolishReport(
                status="failed",
                model="qwen3.5-4b-q4-k-m",
                total_cues=len(drafts),
                error_type="network",
                notice="Register polish was enabled but could not run (network).",
            )

    monkeypatch.setattr(polish, "QwenPolishService", failing)
    service = _subtitle_service(monkeypatch, tmp_path, polish_enabled=True)
    result = service.translate_subtitles(
        _items(), "es", source_language="en", engine="marian", parallel=False
    )
    assert [item.text for item in result] == [f"ES:{text}" for text in _SOURCES]
    metrics = service.last_translation_metrics
    assert metrics is not None
    assert metrics.success is True
    assert metrics.polish_applied is False
    assert (
        metrics.polish_notice is not None and "could not run" in metrics.polish_notice
    )


def test_real_translation_service_default_config_has_polish_off(monkeypatch, tmp_path):
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path))
    service = TranslationService()
    assert service.config_service.get("polish_enabled", True) is False
