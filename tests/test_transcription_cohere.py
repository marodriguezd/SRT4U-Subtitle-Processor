"""Cohere provider contract tests: stub CrispASR binary, no network, no GPU.

The stub mimics the real binary's CLI contract (``-ojf`` JSON plus the
backend declaration in its log) with payloads trimmed from the desktop-ASR
study's real ``-ojf`` output, so the provider's parsing, chunk loop,
assembly and declared-backend discipline are certified without the runtime.
"""

import hashlib
import io
import json
import shutil
import tarfile
import threading
import wave
import zipfile
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from application.api.app import create_app
from application.services import transcription_cohere as cohere
from application.services.transcription_cohere import (
    COHERE_MODELS,
    MODEL_ID,
    CohereProvider,
    RuntimeAsset,
    assemble_segments,
    chunk_bounds,
    parallel_width,
    parse_backend_declaration,
    parse_ojf_words,
    platform_supported,
    select_runtime_asset,
)
from application.services.transcription_providers import (
    TranscriptionCancelledError,
    TranscriptionConfig,
    TranscriptionError,
    TranscriptionModelError,
    TranscriptionRegistry,
    TranscriptionUnknownError,
)
from application.services.transcription_service import TranscriptionService

FFMPEG = shutil.which("ffmpeg")
requires_ffmpeg = pytest.mark.skipif(FFMPEG is None, reason="ffmpeg is not available")

# Trimmed from the study's real -ojf output (en_base.json, first seconds).
EN_PAYLOAD = {
    "crispasr": {"backend": "cohere_v2", "model": "stub", "language": "en"},
    "transcription": [
        {
            "timestamps": {"from": "00:00:00,170", "to": "00:00:07,340"},
            "offsets": {"from": 170, "to": 7340},
            "text": "Hi, I'm Hawkshaw and I'm all alone. Or",
            "words": [
                {
                    "text": "Hi,",
                    "t0": 17,
                    "t1": 58,
                    "offsets": {"from": 170, "to": 580},
                },
                {
                    "text": "I'm",
                    "t0": 93,
                    "t1": 110,
                    "offsets": {"from": 930, "to": 1100},
                },
                {
                    "text": "Hawkshaw",
                    "t0": 110,
                    "t1": 160,
                    "offsets": {"from": 1100, "to": 1600},
                },
                {
                    "text": "and",
                    "t0": 160,
                    "t1": 170,
                    "offsets": {"from": 1600, "to": 1700},
                },
                {
                    "text": "I'm",
                    "t0": 170,
                    "t1": 199,
                    "offsets": {"from": 1700, "to": 1990},
                },
                {
                    "text": "all",
                    "t0": 572,
                    "t1": 593,
                    "offsets": {"from": 5720, "to": 5930},
                },
                {
                    "text": "alone.",
                    "t0": 593,
                    "t1": 643,
                    "offsets": {"from": 5930, "to": 6430},
                },
                {
                    "text": "Or",
                    "t0": 723,
                    "t1": 734,
                    "offsets": {"from": 7230, "to": 7340},
                },
            ],
        }
    ],
}

EMPTY_PAYLOAD = {
    "crispasr": {"backend": "cohere_v2", "model": "stub", "language": "en"},
    "transcription": [],
}

STUB_SOURCE = """
import json
import os
import sys


def _vad_stage(args):
    # A --vad-only run: speech segment lines on stderr, no JSON, and it
    # must not consume the payload/backend counter of transcription runs.
    import wave as _wave

    spec = os.environ.get("STUB_VAD_SEGMENTS")
    if spec is None:
        media = args[args.index("-f") + 1]
        with _wave.open(media) as handle:
            duration = handle.getnframes() / handle.getframerate()
        spans = [(0.1, max(0.2, duration - 0.1))]
    elif spec == "none":
        spans = []
    else:
        spans = [
            tuple(float(part) for part in item.split("-"))
            for item in spec.split(",")
        ]
    for index, (start, end) in enumerate(spans):
        print(
            "whisper_vad_segments_from_probs: VAD segment %d: "
            "start = %.2f, end = %.2f (duration: %.2f)"
            % (index, start, end, end - start),
            file=sys.stderr,
        )
    print(
        "whisper_vad_segments_from_probs: "
        "Final speech segments after filtering: %d" % len(spans),
        file=sys.stderr,
    )
    return 0


def main():
    args = sys.argv[1:]
    if "--vad" in args:
        return _vad_stage(args)
    out_prefix = args[args.index("-of") + 1]
    counter_path = os.environ["STUB_COUNTER"]
    try:
        count = int(open(counter_path).read().strip())
    except Exception:
        count = 0
    with open(counter_path, "w") as handle:
        handle.write(str(count + 1))
    if os.environ.get("STUB_FAIL"):
        hostile_tail = os.environ.get("STUB_FAIL_TAIL")
        if hostile_tail:
            print(hostile_tail, file=sys.stderr)
        print("stub failure", file=sys.stderr)
        return 3
    if not os.environ.get("STUB_NO_BACKEND"):
        sequence = os.environ.get("STUB_BACKEND_SEQUENCE")
        if sequence:
            options = [item.strip() for item in sequence.split(",") if item.strip()]
            backend = options[min(count, len(options) - 1)]
        else:
            backend = os.environ.get("STUB_BACKEND", "CPU")
        print(
            "crispasr 0.8.61 (git 1c8cfaab, Release) [backends: cpu,cuda]",
            file=sys.stderr,
        )
        print(
            "cohere_v2: encoder 24 x d=768, decoder 4 x d=1024 (8/4 heads), "
            "vocab 16384, 14 languages, backend " + backend,
            file=sys.stderr,
        )
    with open(os.environ["STUB_PAYLOADS"]) as handle:
        payloads = json.load(handle)
    payload = payloads[min(count, len(payloads) - 1)]
    with open(out_prefix + ".json", "w") as handle:
        json.dump(payload, handle)
    return 0


sys.exit(main())
"""


def _write_wav(path: Path, seconds: float) -> str:
    with wave.open(str(path), "wb") as handle:
        handle.setnchannels(1)
        handle.setsampwidth(2)
        handle.setframerate(16000)
        handle.writeframes(b"\x00\x00" * int(16000 * seconds))
    return str(path)


@pytest.fixture()
def stub_env(tmp_path, monkeypatch):
    """Point the provider at the stub binary and a dummy model file."""
    stub = tmp_path / "crispasr-stub"
    stub.write_text("#!/usr/bin/env python3\n" + STUB_SOURCE, encoding="utf-8")
    stub.chmod(0o755)
    model = tmp_path / "model.gguf"
    model.write_bytes(b"stub model")
    counter = tmp_path / "counter.txt"
    payloads = tmp_path / "payloads.json"
    monkeypatch.setenv("SRT4U_COHERE_BIN", str(stub))
    monkeypatch.setenv("SRT4U_COHERE_MODEL", str(model))
    monkeypatch.setenv("STUB_COUNTER", str(counter))
    monkeypatch.setenv("STUB_PAYLOADS", str(payloads))
    monkeypatch.setenv("SRT4U_COHERE_DIR", str(tmp_path / "cohere-home"))

    def set_payloads(*items):
        payloads.write_text(json.dumps(list(items)), encoding="utf-8")

    set_payloads(EMPTY_PAYLOAD, EN_PAYLOAD)
    return set_payloads


def _config(**overrides):
    values = {"model": MODEL_ID, "language": "auto", "device": "cpu"}
    values.update(overrides)
    return TranscriptionConfig(**values)


def test_backend_declaration_parsing():
    banner = (
        "crispasr 0.8.61 (git 1c8cfaab, Release) [backends: cpu,cuda]\n"
        "cohere_v2: encoder 24 x d=768, decoder 4 x d=1024 (8/4 heads), "
        "vocab 16384, 14 languages, backend CUDA0\n"
    )
    assert parse_backend_declaration(banner) == "cuda"
    assert parse_backend_declaration(banner.replace("CUDA0", "CPU")) == "cpu"
    assert parse_backend_declaration(banner.replace("CUDA0", "Vulkan0")) == "vulkan"
    assert parse_backend_declaration(banner.replace("CUDA0", "MTL0")) == "metal"
    loads = (
        "load_backend: loaded CUDA backend from /x/libggml-cuda.so\n"
        "load_backend: loaded CPU backend from /x/libggml-cpu.so\n"
    )
    assert parse_backend_declaration(loads) == "cuda"
    assert (
        parse_backend_declaration(
            "load_backend: loaded CPU backend from /x/libggml-cpu.so\n"
        )
        == "cpu"
    )
    assert parse_backend_declaration("no declaration here") is None
    assert parse_backend_declaration("") is None


def test_chunk_bounds_follow_the_60_plus_5_design():
    assert chunk_bounds(0) == [(0, 0)]
    assert chunk_bounds(30_000) == [(0, 30_000)]
    assert chunk_bounds(60_000) == [(0, 60_000)]
    assert chunk_bounds(61_000) == [(0, 60_000), (55_000, 61_000)]
    assert chunk_bounds(130_000) == [
        (0, 60_000),
        (55_000, 115_000),
        (110_000, 130_000),
    ]


def test_ojf_words_parse_and_fallback():
    words, language = parse_ojf_words(EN_PAYLOAD)
    assert language == "en"
    assert len(words) == 8
    assert (words[0].start_ms, words[0].end_ms, words[0].text) == (170, 580, "Hi,")
    assert (words[-1].start_ms, words[-1].end_ms) == (7230, 7340)
    block_only = {
        "transcription": [
            {"text": " whole block ", "offsets": {"from": 100, "to": 900}}
        ]
    }
    words, language = parse_ojf_words(block_only)
    assert language is None
    assert [(w.start_ms, w.end_ms, w.text) for w in words] == [
        (100, 900, "whole block")
    ]
    assert parse_ojf_words("junk") == ([], None)
    assert parse_ojf_words({}) == ([], None)


def test_assembly_breaks_on_sentence_pause_and_ownership():
    words, _language = parse_ojf_words(EN_PAYLOAD)
    segments = assemble_segments([words], [(0, 120_000)])
    assert [segment.text for segment in segments] == [
        "Hi, I'm Hawkshaw and I'm",
        "all alone.",
        "Or",
    ]
    assert (segments[0].start_ms, segments[0].end_ms) == (170, 1990)
    assert (segments[1].start_ms, segments[1].end_ms) == (5720, 6430)

    from application.services.transcription_cohere import _Word

    first = [_Word(100, 900, "Alpha"), _Word(59_000, 59_500, "stale")]
    second = [_Word(59_000, 59_600, "Gamma")]
    segments = assemble_segments([first, second], [(0, 60_000), (55_000, 70_000)])
    assert [segment.text for segment in segments] == ["Alpha", "Gamma"]
    assert segments[1].start_ms == 59_000


def test_variant_selection_and_width_rule():
    cuda = select_runtime_asset(
        "linux", "x86_64", "auto", has_nvidia=True, has_vulkan_gpu=False
    )
    assert cuda is not None and cuda.variant == "linux-x86_64-cuda13"
    assert cuda.backend == "cuda"
    vulkan = select_runtime_asset(
        "linux", "x86_64", "auto", has_nvidia=False, has_vulkan_gpu=True
    )
    assert vulkan is not None and vulkan.variant == "linux-x86_64-vulkan"
    cpu = select_runtime_asset(
        "linux", "x86_64", "auto", has_nvidia=False, has_vulkan_gpu=False
    )
    assert cpu is not None and cpu.variant == "linux-x86_64"
    forced = select_runtime_asset(
        "win32", "AMD64", "cpu", has_nvidia=True, has_vulkan_gpu=True
    )
    assert forced is not None and forced.variant == "windows-x86_64"
    metal = select_runtime_asset(
        "darwin", "arm64", "auto", has_nvidia=False, has_vulkan_gpu=False
    )
    assert metal is not None and metal.backend == "metal"
    assert (
        select_runtime_asset(
            "linux", "aarch64", "auto", has_nvidia=False, has_vulkan_gpu=False
        )
        is None
    )
    assert platform_supported("linux", "x86_64")
    assert not platform_supported("linux", "aarch64")
    assert parallel_width("cuda", 4096) == 3
    assert parallel_width("cuda", 8192) == 3
    assert parallel_width("cuda", 2048) == 1
    assert parallel_width("cuda", None) == 1
    assert parallel_width("cpu", 8192) == 1
    assert parallel_width("vulkan", 8192) == 1


def test_cohere_pins_are_complete_and_well_formed():
    hex64 = set("0123456789abcdef")
    for asset in cohere.RUNTIME_ASSETS.values():
        assert len(asset.sha256) == 64 and set(asset.sha256) <= hex64
        assert asset.size_bytes > 0
        assert asset.url.endswith(asset.filename)
    assert len(cohere.MODEL_SHA256) == 64 and set(cohere.MODEL_SHA256) <= hex64
    assert len(cohere.MODEL_REVISION) == 40
    for wheel in cohere.CUDA_WHEELS:
        assert len(wheel.sha256) == 64 and set(wheel.sha256) <= hex64
    provider = CohereProvider()
    assert provider.supported_models() == list(COHERE_MODELS) == [MODEL_ID]
    assert "cohere" in TranscriptionRegistry.names()
    assert TranscriptionService()._default_model(provider) == MODEL_ID


def test_provider_rejects_unknown_model_and_language_before_acquiring():
    provider = CohereProvider()
    with pytest.raises(TranscriptionModelError):
        provider.transcribe("x.wav", _config(model="small"))
    with pytest.raises(TranscriptionError):
        provider.transcribe("x.wav", _config(language="eu"))


@requires_ffmpeg
def test_stub_run_single_chunk_declares_cpu(stub_env, tmp_path):
    media = _write_wav(tmp_path / "clip.wav", 3)
    result = CohereProvider().transcribe(media, _config())
    assert result.success
    assert [segment.text for segment in result.segments] == [
        "Hi, I'm Hawkshaw and I'm",
        "all alone.",
        "Or",
    ]
    assert result.language == "en"
    assert result.metrics is not None and result.metrics.device == "cpu"
    assert result.metadata["backend"] == "cpu"
    assert result.metadata["backend_expected"] == "cpu"
    assert result.metadata["backend_mismatch"] is False
    assert result.metadata["runtime_variant"] == "external"
    items = result.to_subtitle_items()
    assert len(items) == 3


@requires_ffmpeg
def test_stub_run_routed_windows_keep_all_words(stub_env, tmp_path, monkeypatch):
    # P2 supersedes the clock-chunk scenario: two speech segments split by
    # a silence become two routing windows and every word survives the cut.
    monkeypatch.setenv("STUB_VAD_SEGMENTS", "0.10-30.00,31.00-69.90")
    window0 = {
        "crispasr": {"backend": "cohere_v2", "model": "stub", "language": "en"},
        "transcription": [
            {
                "text": "Alpha stale",
                "offsets": {"from": 100, "to": 29500},
                "words": [
                    {"text": "Alpha", "offsets": {"from": 100, "to": 900}},
                    {"text": "stale", "offsets": {"from": 29000, "to": 29500}},
                ],
            }
        ],
    }
    window1 = {
        "crispasr": {"backend": "cohere_v2", "model": "stub", "language": "en"},
        "transcription": [
            {
                "text": "Gamma",
                "offsets": {"from": 4000, "to": 4600},
                "words": [{"text": "Gamma", "offsets": {"from": 4000, "to": 4600}}],
            }
        ],
    }
    stub_env(EMPTY_PAYLOAD, window0, window1)
    media = _write_wav(tmp_path / "long.wav", 70)
    result = CohereProvider().transcribe(media, _config())
    assert [segment.text for segment in result.segments] == [
        "Alpha",
        "stale",
        "Gamma",
    ]
    assert result.segments[2].start_ms == 35_000
    assert result.metadata["routed_windows"] == 2
    assert result.metadata["vad_speech_segments"] == 2


@requires_ffmpeg
def test_stub_run_declared_cpu_under_cuda_request_is_visible(
    stub_env, tmp_path, monkeypatch
):
    monkeypatch.setenv("STUB_BACKEND", "CPU")
    media = _write_wav(tmp_path / "clip.wav", 3)
    result = CohereProvider().transcribe(media, _config(device="cuda"))
    # The declared backend is the truth that reaches the user, never hidden.
    assert result.metadata["backend"] == "cpu"
    assert result.metadata["backend_expected"] == "cuda"
    assert result.metadata["backend_mismatch"] is True
    assert result.metrics is not None and result.metrics.device == "cpu"


@requires_ffmpeg
def test_stub_run_chunk_divergence_headlines_the_work_backend(
    stub_env, tmp_path, monkeypatch
):
    # Probe declares CUDA0, the only chunk declares CPU: the headline must
    # name the backend the work ran on, never the probe's.
    monkeypatch.setenv("STUB_BACKEND_SEQUENCE", "CUDA0,CPU")
    media = _write_wav(tmp_path / "clip.wav", 3)
    events = []
    result = CohereProvider().transcribe(
        media,
        _config(device="cuda"),
        progress_callback=lambda step, payload: events.append((step, payload)),
    )
    assert result.metadata["backend"] == "cpu"
    assert result.metadata["backend_probe"] == "cuda"
    assert result.metadata["backend_mismatch"] is True
    assert result.metadata["backend_declarations"] == ["cpu", "cuda"]
    assert result.metrics is not None and result.metrics.device == "cpu"
    diverged = [payload for step, payload in events if step == "backend_diverged"]
    assert len(diverged) == 1
    assert diverged[0]["backend"] == "cpu"
    assert diverged[0]["probe_backend"] == "cuda"


@requires_ffmpeg
def test_stub_run_split_chunk_backends_headline_mixed(stub_env, tmp_path, monkeypatch):
    # Two windows split across backends: no single headline is honest.
    monkeypatch.setenv("STUB_BACKEND_SEQUENCE", "CUDA0,CPU,CUDA0")
    monkeypatch.setenv("STUB_VAD_SEGMENTS", "0.10-30.00,31.00-69.90")
    media = _write_wav(tmp_path / "long.wav", 70)
    result = CohereProvider().transcribe(media, _config(device="cuda"))
    assert result.metadata["backend"] == "mixed"
    assert result.metadata["backend_probe"] == "cuda"
    assert result.metadata["backend_mismatch"] is True
    assert result.metadata["backend_declarations"] == ["cpu", "cuda"]
    assert result.metrics is not None and result.metrics.device == "mixed"


@requires_ffmpeg
def test_cli_transcribe_reports_chunk_backend_divergence(
    stub_env, tmp_path, capsys, monkeypatch
):
    from application import cli

    monkeypatch.setenv("STUB_BACKEND_SEQUENCE", "CUDA0,CPU")
    media = _write_wav(tmp_path / "clip.wav", 3)
    out = str(tmp_path / "out.srt")
    code = cli.main(
        [
            "transcribe",
            media,
            "--provider",
            "cohere",
            "--device",
            "cuda",
            "-o",
            out,
            "--no-history",
        ]
    )
    assert code == 0
    err = capsys.readouterr().err
    assert "backend: cuda" in err
    assert "backend diverged: chunks running on cpu" in err
    assert "probe declared cuda" in err


@requires_ffmpeg
def test_stub_run_without_declaration_fails(stub_env, tmp_path, monkeypatch):
    monkeypatch.setenv("STUB_NO_BACKEND", "1")
    media = _write_wav(tmp_path / "clip.wav", 3)
    with pytest.raises(TranscriptionUnknownError):
        CohereProvider().transcribe(media, _config())


@requires_ffmpeg
def test_stub_run_nonzero_exit_fails(stub_env, tmp_path, monkeypatch):
    monkeypatch.setenv("STUB_FAIL", "1")
    media = _write_wav(tmp_path / "clip.wav", 3)
    with pytest.raises(TranscriptionUnknownError):
        CohereProvider().transcribe(media, _config())


@requires_ffmpeg
def test_stub_failure_tail_is_bounded_and_never_reaches_safe_detail(
    stub_env, tmp_path, monkeypatch
):
    """A failing run's stderr tail is capped at 300 chars in the local
    exception and fully hidden from the API's public detail."""
    from application.api.deps import safe_detail

    hostile = "EARLY-MARKER " + "x" * 500 + " LATE-MARKER"
    monkeypatch.setenv("STUB_FAIL", "1")
    monkeypatch.setenv("STUB_FAIL_TAIL", hostile)
    media = _write_wav(tmp_path / "clip.wav", 3)
    with pytest.raises(TranscriptionUnknownError) as caught:
        CohereProvider().transcribe(media, _config())
    message = str(caught.value)
    assert "EARLY-MARKER" not in message
    assert "LATE-MARKER" in message
    assert len(message) <= len("CrispASR exited with code 3: ") + 300
    detail = safe_detail(caught.value)
    assert detail == "transcription error (unknown)"
    assert "LATE-MARKER" not in detail


@requires_ffmpeg
def test_stub_run_cancelled(stub_env, tmp_path):
    media = _write_wav(tmp_path / "clip.wav", 3)
    event = threading.Event()
    event.set()
    with pytest.raises(TranscriptionCancelledError):
        CohereProvider().transcribe(media, _config(), cancel_event=event)


@requires_ffmpeg
def test_cli_transcribe_with_cohere_stub(stub_env, tmp_path, capsys):
    from application import cli

    media = _write_wav(tmp_path / "clip.wav", 3)
    out = str(tmp_path / "out.srt")
    code = cli.main(
        [
            "transcribe",
            media,
            "--provider",
            "cohere",
            "-o",
            out,
            "--no-history",
        ]
    )
    assert code == 0
    content = Path(out).read_text(encoding="utf-8")
    assert "Hawkshaw" in content
    err = capsys.readouterr().err
    assert "cohere/cohere-transcribe-2-nano" in err
    assert "backend: cpu" in err


class _Mirror:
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


def _runtime_tarball() -> bytes:
    buffer = io.BytesIO()
    with tarfile.open(fileobj=buffer, mode="w:gz") as bundle:
        data = b"#!/bin/sh\nexit 0\n"
        info = tarfile.TarInfo("pkg/crispasr")
        info.size = len(data)
        info.mode = 0o755
        bundle.addfile(info, io.BytesIO(data))
    return buffer.getvalue()


def test_runtime_acquisition_verifies_hash_and_caches(mirror, tmp_path, monkeypatch):
    blob = _runtime_tarball()
    mirror.files["/crispasr-linux-x86_64.tar.gz"] = blob
    monkeypatch.setattr(cohere, "_CRISPASR_RELEASE", mirror.base)
    monkeypatch.setenv("SRT4U_COHERE_DIR", str(tmp_path / "home"))
    asset = RuntimeAsset(
        "linux-x86_64",
        "crispasr-linux-x86_64.tar.gz",
        hashlib.sha256(blob).hexdigest(),
        len(blob),
        "cpu",
    )
    provider = CohereProvider()
    binary = provider._ensure_runtime(asset, None)
    assert binary.is_file() and binary.name == "crispasr"
    marker = json.loads(
        (tmp_path / "home/runtime/linux-x86_64/install.json").read_text(
            encoding="utf-8"
        )
    )
    assert marker["variant"] == "linux-x86_64"
    again = provider._ensure_runtime(asset, None)
    assert again == binary
    assert mirror.hits["/crispasr-linux-x86_64.tar.gz"] == 1

    bad = RuntimeAsset(
        "linux-x86_64-vulkan",
        "crispasr-linux-x86_64.tar.gz",
        "0" * 64,
        len(blob),
        "vulkan",
    )
    with pytest.raises(TranscriptionModelError):
        provider._ensure_runtime(bad, None)


def test_model_acquisition_verifies_hash_and_caches(mirror, tmp_path, monkeypatch):
    blob = b"gguf-stub-bytes"
    mirror.files["/model.gguf"] = blob
    monkeypatch.setenv("SRT4U_COHERE_DIR", str(tmp_path / "home"))
    monkeypatch.delenv("SRT4U_COHERE_MODEL", raising=False)
    monkeypatch.setattr(cohere, "MODEL_URL", f"{mirror.base}/model.gguf")
    monkeypatch.setattr(cohere, "MODEL_SHA256", hashlib.sha256(blob).hexdigest())
    monkeypatch.setattr(cohere, "MODEL_SIZE_BYTES", len(blob))
    monkeypatch.setattr(cohere, "MODEL_FILENAME", "model.gguf")
    provider = CohereProvider()
    path = provider._ensure_model(None)
    assert path.read_bytes() == blob
    assert provider._ensure_model(None) == path
    assert mirror.hits["/model.gguf"] == 1


def test_model_cache_revalidates_checksum_not_just_size(mirror, tmp_path, monkeypatch):
    blob = b"gguf-stub-bytes"
    mirror.files["/model.gguf"] = blob
    monkeypatch.setenv("SRT4U_COHERE_DIR", str(tmp_path / "home"))
    monkeypatch.delenv("SRT4U_COHERE_MODEL", raising=False)
    monkeypatch.setattr(cohere, "MODEL_URL", f"{mirror.base}/model.gguf")
    monkeypatch.setattr(cohere, "MODEL_SHA256", hashlib.sha256(blob).hexdigest())
    monkeypatch.setattr(cohere, "MODEL_SIZE_BYTES", len(blob))
    monkeypatch.setattr(cohere, "MODEL_FILENAME", "model.gguf")
    models_dir = tmp_path / "home" / "models"
    models_dir.mkdir(parents=True)
    cached = models_dir / "model.gguf"
    cached.write_bytes(b"x" * len(blob))
    provider = CohereProvider()
    # Right size, wrong bytes: the cache is not accepted, it re-downloads.
    path = provider._ensure_model(None)
    assert path.read_bytes() == blob
    assert mirror.hits["/model.gguf"] == 1
    # A verified cache is accepted without another download.
    assert provider._ensure_model(None) == path
    assert mirror.hits["/model.gguf"] == 1


def test_cuda_libs_extraction_keeps_only_the_shared_objects(
    mirror, tmp_path, monkeypatch
):
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as bundle:
        bundle.writestr("nvidia/cu13/lib/libcudart.so.13", b"cudart")
        bundle.writestr("nvidia/cu13/lib/libcublas.so.13", b"cublas")
        bundle.writestr("nvidia/cu13/include/cuda.h", b"header")
    blob = buffer.getvalue()
    mirror.files["/wheel.whl"] = blob
    wheel = cohere.CudaWheel(
        filename="wheel.whl",
        url=f"{mirror.base}/wheel.whl",
        sha256=hashlib.sha256(blob).hexdigest(),
        size_bytes=len(blob),
    )
    monkeypatch.setattr(cohere, "CUDA_WHEELS", (wheel,))
    provider = CohereProvider()
    lib_dir = provider._ensure_cuda_libs(tmp_path / "runtime", None)
    assert (lib_dir / "libcudart.so.13").read_bytes() == b"cudart"
    assert (lib_dir / "libcublas.so.13").read_bytes() == b"cublas"
    assert not (lib_dir / "cuda.h").exists()
    assert provider._ensure_cuda_libs(tmp_path / "runtime", None) == lib_dir
    assert mirror.hits["/wheel.whl"] == 1


@pytest.fixture()
def api_client():
    app = create_app()
    with TestClient(app) as client:
        yield client


def test_api_transcribe_cohere_validation(api_client, tmp_path):
    media = _write_wav(tmp_path / "clip.wav", 1)
    with open(media, "rb") as handle:
        response = api_client.post(
            "/api/v1/transcribe",
            files={"file": ("clip.wav", handle, "audio/wav")},
            data={"provider": "cohere", "model": "small"},
        )
    assert response.status_code == 422
    with open(media, "rb") as handle:
        response = api_client.post(
            "/api/v1/transcribe",
            files={"file": ("clip.wav", handle, "audio/wav")},
            data={"provider": "bogus", "model": MODEL_ID},
        )
    assert response.status_code == 422


def test_api_transcribe_cohere_exposes_backend_divergence(
    api_client, stub_env, tmp_path, monkeypatch
):
    from _waits import _wait_job

    # Probe declares CUDA0, the chunk declares CPU: the job result must
    # carry the divergence, not just the metrics of the probe.
    monkeypatch.setenv("STUB_BACKEND_SEQUENCE", "CUDA0,CPU")
    media = _write_wav(tmp_path / "clip.wav", 1)
    with open(media, "rb") as handle:
        response = api_client.post(
            "/api/v1/transcribe",
            files={"file": ("clip.wav", handle, "audio/wav")},
            data={"provider": "cohere", "model": MODEL_ID},
        )
    assert response.status_code == 202
    job = _wait_job(api_client, response.json()["job_id"])
    assert job["status"] == "completed", job
    result = job["result"]
    assert result["metrics"]["device"] == "cpu"
    assert result["backend_mismatch"] is True
    assert result["backend_declarations"] == ["cpu", "cuda"]


def test_api_transcribe_cohere_announces_model(api_client, stub_env, tmp_path):
    from _waits import _wait_job

    media = _write_wav(tmp_path / "clip.wav", 1)
    with open(media, "rb") as handle:
        response = api_client.post(
            "/api/v1/transcribe",
            files={"file": ("clip.wav", handle, "audio/wav")},
            data={"provider": "cohere", "model": MODEL_ID},
        )
    assert response.status_code == 202
    payload = response.json()
    assert payload["model"] == MODEL_ID
    assert payload["model_size"] == "481 MB"
    job = _wait_job(api_client, payload["job_id"])
    assert job["status"] == "completed", job
    result = job["result"]
    assert result["processed_items_count"] == 3
    # The declared backend travels in the job result metrics, visible via API.
    assert result["metrics"]["device"] == "cpu"
    assert result["metrics"]["provider"] == "cohere"


def test_gui_offers_only_the_cohere_model(qtbot, qapp):
    from application.ui.main_window import MainWindow

    win = MainWindow()
    qtbot.addWidget(win)
    # Cohere is the only engine: no provider selector remains on either page.
    assert not hasattr(win, "cb_transcribe_provider")
    assert not hasattr(win, "cb_pipeline_asr_provider")
    assert win.cb_transcribe_model.count() == 1
    assert win.cb_transcribe_model.currentData() == MODEL_ID
    assert win.cb_pipeline_model.count() == 1
    assert win.cb_pipeline_model.currentData() == MODEL_ID
